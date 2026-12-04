from django import forms
from django.core.validators import MaxValueValidator
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from i18nfield.strings import LazyI18nString
from pretix.base.models import Question
from pretix.control.forms import ItemMultipleChoiceField

from .models import MAX_ZERO_PAD, SequenceRule
from .validation import SUPPORTED_QUESTION_TYPES, rule_errors

NEW_QUESTION = "__new__"


def unique_question_identifier(event, name):
    base = slugify(name).replace("-", "_").upper()[:180] or "NUMBER"
    identifier, n = base, 1
    while event.questions.filter(identifier=identifier).exists():
        n += 1
        identifier = f"{base}_{n}"
    return identifier


class QuestionChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, q):
        label = f"{q.question} ({q.identifier})"
        if not q.hidden:
            label += " – " + str(_("visible to customers"))
        return label

    def to_python(self, value):
        if value == NEW_QUESTION:
            return NEW_QUESTION
        return super().to_python(value)

    def validate(self, value):
        if value == NEW_QUESTION:
            return
        super().validate(value)


class SequenceRuleForm(forms.ModelForm):
    class Meta:
        model = SequenceRule
        fields = [
            "name",
            "active",
            "trigger",
            "all_products",
            "limit_products",
            "prefix",
            "suffix",
            "zero_pad",
            "start_from",
            "per_subevent",
        ]
        widgets = {
            "trigger": forms.RadioSelect,
            "limit_products": forms.CheckboxSelectMultiple(
                attrs={
                    "data-inverse-dependency": "<[name$=all_products]",
                }
            ),
            "prefix": forms.TextInput(
                attrs={"placeholder": "A-", "data-seqid-preview": "prefix"}
            ),
            "suffix": forms.TextInput(
                attrs={"placeholder": "/{year}", "data-seqid-preview": "suffix"}
            ),
            "zero_pad": forms.NumberInput(
                attrs={"min": 0, "max": MAX_ZERO_PAD, "data-seqid-preview": "zero_pad"}
            ),
            "start_from": forms.NumberInput(
                attrs={"min": 0, "data-seqid-preview": "start_from"}
            ),
        }
        field_classes = {
            "limit_products": ItemMultipleChoiceField,
        }

    def __init__(self, *args, **kwargs):
        self.event = kwargs.pop("event")
        super().__init__(*args, **kwargs)
        self.fields["question"] = QuestionChoiceField(
            queryset=self.event.questions.filter(
                type__in=SUPPORTED_QUESTION_TYPES
            ).order_by("position", "pk"),
            label=_("Question that stores the number"),
            empty_label=None,
            help_text=_(
                "The number is saved as the answer to this question, so it is shown in the order details, "
                "exports, the check-in app and can be printed on tickets and badges. Only questions of type "
                "“Text” or “Number” are listed."
            ),
        )
        self.fields["question"].choices = [
            (NEW_QUESTION, _("– Create a new hidden question automatically –")),
            *list(self.fields["question"].choices),
        ]
        self.initial["question"] = (
            self.instance.question_id if self.instance.pk else NEW_QUESTION
        )

        self.fields["limit_products"].queryset = self.event.items.all()
        self.fields["limit_products"].required = False
        self.fields["all_products"].help_text = _(
            "If unchecked, numbers are only assigned to tickets of the products selected below. "
            "A newly created question is assigned to all admission products (or the selected ones). "
            "Add-on products are separate tickets and get their own number if they are included."
        )
        self.fields["prefix"].help_text = _(
            "Text before the number. You can use {year}, {yy} and {month} (date of assignment) – "
            "e.g. a suffix of “/{year}” starts a new counter every year."
        )
        self.fields["start_from"].help_text = _(
            "Used for the first ticket. Afterwards the plugin continues after the highest existing number in "
            "the same format, so numbers you correct by hand are taken into account."
        )
        self.fields["zero_pad"].validators.append(MaxValueValidator(MAX_ZERO_PAD))
        if not self.event.has_subevents:
            del self.fields["per_subevent"]

    def clean(self):
        d = super().clean()
        question = d.get("question")
        data = {
            **d,
            "question": question if isinstance(question, Question) else None,
            "limit_products": d.get("limit_products") or [],
        }
        for field, message in rule_errors(self.event, data, instance=self.instance):
            if field in self.fields and field not in self._errors:
                self.add_error(field, message)
        return d

    @property
    def creates_question(self):
        return self.cleaned_data.get("question") == NEW_QUESTION

    def save(self, commit=True):
        rule = super().save(commit=False)
        rule.event = self.event
        if self.creates_question:
            question = Question(
                event=self.event,
                # All event languages, otherwise the name only shows in the first one.
                question=LazyI18nString(
                    {lng: rule.name for lng in self.event.settings.locales}
                ),
                identifier=unique_question_identifier(self.event, rule.name),
                type=Question.TYPE_STRING,
                # "required" would block editing orders in the backend before a number exists.
                required=False,
                hidden=True,
            )
            question.save()
            if rule.all_products:
                question.items.set(
                    self.event.items.filter(admission=True) or self.event.items.all()
                )
            else:
                question.items.set(self.cleaned_data["limit_products"])
            rule.question = question
            self.created_question = question
        else:
            rule.question = self.cleaned_data["question"]
        if commit:
            rule.save()
            self.save_m2m()
        return rule
