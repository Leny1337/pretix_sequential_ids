from collections import OrderedDict
from django import forms
from django.db.models import OuterRef, Subquery
from django.utils.translation import gettext_lazy as _, pgettext_lazy
from pretix.base.exporter import ListExporter
from pretix.base.models import Order, OrderPosition, QuestionAnswer

from .models import SequenceRule
from .numbering import natural_key
from .presence import (
    STATUS_LABELS,
    STATUS_MISSING,
    STATUS_PRESENT,
    annotate_presence,
    numbers_by_position,
    presence_status,
)

FILTER_ALL = ""
FILTER_SCANNED = "scanned"
FILTER_PRESENT = "present"


class SequentialNumbersExporter(ListExporter):
    identifier = "sequential_numbers"
    verbose_name = _("Sequential numbers (e.g. for a raffle)")
    category = pgettext_lazy("export_category", "Check-in")
    description = _(
        "Download a spreadsheet with one line per assigned sequential number, including the "
        "attendee, the main ticket of add-ons and the check-in status. Filter it to people who "
        "have been scanned in to get a list for a raffle."
    )

    @property
    def additional_form_fields(self):
        return OrderedDict(
            [
                (
                    "rules",
                    forms.ModelMultipleChoiceField(
                        queryset=SequenceRule.objects.filter(event=self.event),
                        label=_("Numbering rules"),
                        widget=forms.CheckboxSelectMultiple,
                        required=False,
                        help_text=_("Leave empty to export all rules."),
                    ),
                ),
                (
                    "status",
                    forms.ChoiceField(
                        label=_("Check-in status"),
                        choices=(
                            (FILTER_ALL, _("All tickets with a number")),
                            (FILTER_SCANNED, _("Scanned in at least once")),
                            (FILTER_PRESENT, _("Currently present (not scanned out)")),
                        ),
                        required=False,
                        widget=forms.RadioSelect,
                        initial=FILTER_SCANNED,
                    ),
                ),
                (
                    "checkin_list",
                    forms.ModelChoiceField(
                        queryset=self.event.checkin_lists.all(),
                        label=_("Check-in list"),
                        required=False,
                        empty_label=_("Any check-in list"),
                    ),
                ),
            ]
        )

    def get_filename(self):
        return f"{self.event.slug}_sequential_numbers"

    def _rule_positions(self, rule, checkin_list):
        if rule.all_products:
            item_ids = rule.question.items.values_list("pk", flat=True)
        else:
            item_ids = rule.limit_products.values_list("pk", flat=True)
        answer = QuestionAnswer.objects.filter(
            orderposition_id=OuterRef("pk"), question_id=rule.question_id
        ).values("answer")[:1]
        qs = (
            OrderPosition.objects.filter(
                order__event=self.event,
                item_id__in=item_ids,
                answers__question_id=rule.question_id,
            )
            .exclude(order__status__in=[Order.STATUS_CANCELED, Order.STATUS_EXPIRED])
            .annotate(number=Subquery(answer))
            .select_related("order", "item", "variation", "addon_to", "addon_to__item")
        )
        return annotate_presence(qs, checkin_list)

    def iterate_list(self, form_data):
        checkin_list = form_data.get("checkin_list")
        if checkin_list and not hasattr(checkin_list, "pk"):
            checkin_list = self.event.checkin_lists.filter(pk=checkin_list).first()
        rules = SequenceRule.objects.filter(event=self.event).select_related("question")
        if form_data.get("rules"):
            rules = rules.filter(
                pk__in=[getattr(r, "pk", r) for r in form_data["rules"]]
            )
        status_filter = form_data.get("status") or FILTER_ALL
        tz = self.event.timezone

        yield [
            _("Rule"),
            _("Number"),
            _("Name"),
            _("Email"),
            _("Product"),
            _("Order code"),
            _("Position ID"),
            _("Main ticket"),
            _("Numbers of the main ticket"),
            _("Check-in status"),
            _("First entry"),
        ]

        for rule in rules.order_by("name", "pk"):
            positions = [
                p
                for p in self._rule_positions(rule, checkin_list)
                if (p.number or "").strip()
            ]
            main_numbers = numbers_by_position(
                self.event,
                OrderPosition.all.filter(
                    pk__in={p.addon_to_id for p in positions if p.addon_to_id}
                ),
            )
            rows = []
            for p in positions:
                status = presence_status(p)
                if status_filter == FILTER_SCANNED and status == STATUS_MISSING:
                    continue
                if status_filter == FILTER_PRESENT and status != STATUS_PRESENT:
                    continue
                main = p.addon_to
                rows.append(
                    [
                        rule.name,
                        p.number.strip(),
                        p.attendee_name or (main.attendee_name if main else "") or "",
                        p.attendee_email or p.order.email or "",
                        str(p.item) + (f" – {p.variation}" if p.variation else ""),
                        p.order.code,
                        p.positionid,
                        f"#{main.positionid} {main.item}" if main else "",
                        ", ".join(main_numbers.get(main.pk, [])) if main else "",
                        str(STATUS_LABELS[status]),
                        (
                            p.first_entry.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")
                            if p.first_entry
                            else ""
                        ),
                    ]
                )
            rows.sort(key=lambda r: natural_key(r[1]))
            yield from rows
