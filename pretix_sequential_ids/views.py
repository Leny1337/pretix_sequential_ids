from collections import Counter
from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _, ngettext
from django.views import View
from django.views.generic import CreateView, ListView, UpdateView
from pretix.base.models import QuestionAnswer
from pretix.base.views.tasks import AsyncAction
from pretix.control.permissions import EventPermissionRequiredMixin
from pretix.control.views import PaginationMixin
from pretix.control.views.checkin import CheckInListShow
from pretix.control.views.event import EventSettingsFormView, EventSettingsViewMixin
from pretix.helpers.compat import CompatDeleteView

from .forms import SequenceRuleForm
from .models import SequenceRule
from .numbering import find_duplicates, next_number
from .presence import (
    GROUP_COMPLETE,
    GROUP_INCOMPLETE,
    GROUP_LABELS,
    GROUP_NOT_ARRIVED,
    build_groups,
    rule_product_ids,
)
from .tasks import backfill_task


def _log_data(cleaned_data):
    data = {}
    for k, v in cleaned_data.items():
        if hasattr(v, "values_list"):  # queryset of products
            v = list(v.values_list("pk", flat=True))
        elif hasattr(v, "pk"):
            v = v.pk
        data[k] = v
    return data


class RuleMixin(EventPermissionRequiredMixin, EventSettingsViewMixin):
    # Inherited, so the permission name matches the installed pretix version.
    permission = EventSettingsFormView.permission

    def index_url(self):
        return reverse(
            "plugins:pretix_sequential_ids:index",
            kwargs={
                "organizer": self.request.event.organizer.slug,
                "event": self.request.event.slug,
            },
        )

    def get_queryset(self):
        return SequenceRule.objects.filter(event=self.request.event).select_related(
            "question"
        )


class RuleListView(RuleMixin, ListView):
    template_name = "pretix_sequential_ids/index.html"
    context_object_name = "rules"

    def get_queryset(self):
        return (
            super().get_queryset().prefetch_related("limit_products", "question__items")
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        for rule in ctx["rules"]:
            rule.assigned_count = QuestionAnswer.objects.filter(
                question_id=rule.question_id
            ).count()
            rule.next_value = (
                None if rule.per_subevent else rule.format(next_number(rule))
            )
            rule.question_visible = not rule.question.hidden
            rule.duplicates = find_duplicates(rule.question)
            rule.products = (
                rule.question.items.all()
                if rule.all_products
                else rule.limit_products.all()
            )
        return ctx


class RuleFormMixin(RuleMixin):
    form_class = SequenceRuleForm
    template_name = "pretix_sequential_ids/edit.html"
    context_object_name = "rule"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["event"] = self.request.event
        return kwargs

    def get_success_url(self):
        return self.index_url()

    def _warnings(self, rule):
        q = rule.question
        if not q.hidden:
            messages.warning(
                self.request,
                _(
                    "The question “{question}” is visible to customers. If they enter something themselves, "
                    "no number will be assigned to their ticket. We recommend marking the question as hidden."
                ).format(question=q.question),
            )
        if not rule.all_products:
            missing = rule.limit_products.exclude(
                pk__in=q.items.values_list("pk", flat=True)
            )
            if missing.exists():
                messages.info(
                    self.request,
                    _(
                        "The question “{question}” is not assigned to all selected products. The number will still "
                        "be stored, but pretix only shows answers to assigned questions in some places."
                    ).format(question=q.question),
                )

    @transaction.atomic
    def form_valid(self, form):
        is_new = not form.instance.pk
        response = super().form_valid(form)
        rule = self.object
        if getattr(form, "created_question", None):
            messages.info(
                self.request,
                _(
                    "A new hidden question “{question}” has been created to store the numbers."
                ).format(question=rule.question.question),
            )
        rule.log_action(
            (
                "pretix_sequential_ids.rule.added"
                if is_new
                else "pretix_sequential_ids.rule.changed"
            ),
            user=self.request.user,
            data=_log_data(form.cleaned_data),
        )
        messages.success(self.request, _("Your changes have been saved."))
        self._warnings(rule)
        return response

    def form_invalid(self, form):
        messages.error(
            self.request, _("We could not save your changes. See below for details.")
        )
        return super().form_invalid(form)


class RuleCreateView(RuleFormMixin, CreateView):
    pass


class RuleUpdateView(RuleFormMixin, UpdateView):
    def get_object(self, queryset=None):
        try:
            return self.get_queryset().get(pk=self.kwargs["rule"])
        except SequenceRule.DoesNotExist:
            raise Http404(_("The requested rule does not exist."))


class RuleDeleteView(RuleMixin, CompatDeleteView):
    template_name = "pretix_sequential_ids/delete.html"
    context_object_name = "rule"

    def get_object(self, queryset=None):
        try:
            return self.get_queryset().get(pk=self.kwargs["rule"])
        except SequenceRule.DoesNotExist:
            raise Http404(_("The requested rule does not exist."))

    def get_success_url(self):
        return self.index_url()

    @transaction.atomic
    def form_valid(self, form):
        rule = self.get_object()
        rule.log_action(
            "pretix_sequential_ids.rule.deleted",
            user=self.request.user,
            data={"name": rule.name},
        )
        rule.delete()
        messages.success(
            self.request,
            _(
                "The rule has been deleted. Numbers that have already been assigned are kept."
            ),
        )
        return redirect(self.get_success_url())


class BackfillView(RuleMixin, AsyncAction, View):
    task = backfill_task

    def get_success_message(self, value):
        if not value:
            return _("All matching tickets already have a number.")
        return ngettext(
            "%(count)d number has been assigned.",
            "%(count)d numbers have been assigned.",
            value,
        ) % {"count": value}

    def get_success_url(self, value):
        return self.index_url()

    def get_error_url(self):
        return self.index_url()

    def post(self, request, *args, **kwargs):
        rule_ids = None
        if "rule" in request.POST:
            rule_ids = [int(r) for r in request.POST.getlist("rule") if r.isdigit()]
        return self.do(self.request.event.pk, rule_ids=rule_ids, user=request.user.pk)


class PresenceFilterForm(forms.Form):
    checkin_list = forms.ModelChoiceField(
        queryset=None, label=_("Check-in list"), empty_label=None, required=False
    )
    rule = forms.ModelChoiceField(
        queryset=None,
        label=_("Numbering rule"),
        required=False,
        empty_label=_("All rules"),
    )
    status = forms.ChoiceField(
        label=_("Groups"),
        required=False,
        choices=(
            (GROUP_INCOMPLETE, _("Incomplete – someone is still missing")),
            ("", _("All")),
            (GROUP_COMPLETE, _("Complete")),
            (GROUP_NOT_ARRIVED, _("Not arrived")),
        ),
    )
    with_addons = forms.BooleanField(
        label=_("Only tickets with add-ons"), required=False
    )
    query = forms.CharField(
        label=_("Search"),
        required=False,
        widget=forms.TextInput(attrs={"placeholder": _("Order code, name or number")}),
    )

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["checkin_list"].queryset = event.checkin_lists.order_by(
            "name", "pk"
        )
        self.fields["rule"].queryset = SequenceRule.objects.filter(event=event)


class GroupPresenceView(EventPermissionRequiredMixin, PaginationMixin, ListView):

    permission = CheckInListShow.permission
    template_name = "pretix_sequential_ids/presence.html"
    context_object_name = "groups"
    paginate_by = 50

    @cached_property
    def filter_form(self):
        data = self.request.GET.copy() if self.request.GET else None
        if data is not None and "status" not in data:
            data["status"] = GROUP_INCOMPLETE
        form = PresenceFilterForm(
            data=data,
            event=self.request.event,
            initial={"status": GROUP_INCOMPLETE},
        )
        form.is_valid()
        return form

    @cached_property
    def checkin_list(self):
        cl = None
        if self.filter_form.is_bound:
            cl = self.filter_form.cleaned_data.get("checkin_list")
        return cl or self.request.event.checkin_lists.order_by("name", "pk").first()

    def get_queryset(self):
        if not self.checkin_list:
            return []
        groups = build_groups(self.request.event, self.checkin_list)
        d = (
            self.filter_form.cleaned_data
            if self.filter_form.is_bound
            else {"status": GROUP_INCOMPLETE}
        )
        rule = d.get("rule")
        if rule:
            products = rule_product_ids(rule)
            groups = [g for g in groups if g.has_number_of(rule, products)]
        self.counts = Counter(g.status for g in groups)
        if d.get("status"):
            groups = [g for g in groups if g.status == d["status"]]
        if d.get("with_addons"):
            groups = [g for g in groups if g.addons]
        q = (d.get("query") or "").strip().lower()
        if q:
            groups = [g for g in groups if _group_matches(g, q)]
        return groups

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["filter_form"] = self.filter_form
        ctx["checkin_list"] = self.checkin_list
        ctx["selected_rule"] = (
            self.filter_form.cleaned_data.get("rule")
            if self.filter_form.is_bound
            else None
        )
        ctx["counts"] = [
            (GROUP_LABELS[k], getattr(self, "counts", {}).get(k, 0))
            for k in (GROUP_COMPLETE, GROUP_INCOMPLETE, GROUP_NOT_ARRIVED)
        ]
        return ctx


def _group_matches(group, q):
    if q in group.main.position.order.code.lower():
        return True
    for m in group.members:
        if q in (m.position.attendee_name or "").lower():
            return True
        if any(q in n.lower() for n in m.numbers):
            return True
    return False
