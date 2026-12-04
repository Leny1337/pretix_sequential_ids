from django.utils.translation import gettext_lazy as _

from .models import MAX_ZERO_PAD, PLACEHOLDER_RE, PLACEHOLDERS, SequenceRule

SUPPORTED_QUESTION_TYPES = ("S", "T", "N")


def placeholder_errors(field, value):
    unknown = sorted(
        {m.group(1) for m in PLACEHOLDER_RE.finditer(value or "")} - set(PLACEHOLDERS)
    )
    if not unknown:
        return []
    return [
        (
            field,
            _("Unknown placeholder(s): {names}. Available: {available}.").format(
                names=", ".join("{%s}" % n for n in unknown),
                available=", ".join("{%s}" % n for n in PLACEHOLDERS),
            ),
        )
    ]


def rule_errors(event, data, instance=None):
    from pretix.base.models import Question

    errors = []
    errors += placeholder_errors("prefix", data.get("prefix"))
    errors += placeholder_errors("suffix", data.get("suffix"))

    zero_pad = data.get("zero_pad") or 0
    if zero_pad > MAX_ZERO_PAD:
        errors.append(
            (
                "zero_pad",
                _("Ensure this value is less than or equal to {max}.").format(
                    max=MAX_ZERO_PAD
                ),
            )
        )

    limit_products = list(data.get("limit_products") or [])
    if not data.get("all_products") and not limit_products:
        errors.append(
            (
                "limit_products",
                _("Please select at least one product or check “All products”."),
            )
        )
    if any(i.event_id != event.pk for i in limit_products):
        errors.append(("limit_products", _("Unknown product.")))

    question = data.get("question")
    if question is None:
        return errors
    if question.event_id != event.pk or question.type not in SUPPORTED_QUESTION_TYPES:
        errors.append(
            (
                "question",
                _("Please choose a question of this event of type “Text” or “Number”."),
            )
        )
        return errors
    if question.type == Question.TYPE_NUMBER and (
        data.get("prefix") or data.get("suffix") or zero_pad
    ):
        errors.append(
            (
                "question",
                _(
                    "A question of type “Number” cannot store a prefix, suffix or leading zeros. "
                    "Change the question type to “Text (one line)” or choose another question."
                ),
            )
        )
    if data.get("active", True):
        errors += overlap_errors(event, question, data, limit_products, instance)
    return errors


def overlap_errors(event, question, data, limit_products, instance=None):
    # A ticket has one answer per question, so two rules must not share it for the same product.
    question_items = set(question.items.values_list("pk", flat=True))
    mine = (
        question_items if data.get("all_products") else {i.pk for i in limit_products}
    )
    others = SequenceRule.objects.filter(
        event=event, question=question, active=True
    ).prefetch_related("limit_products")
    if instance is not None and instance.pk:
        others = others.exclude(pk=instance.pk)
    for other in others:
        theirs = (
            question_items
            if other.all_products
            else {i.pk for i in other.limit_products.all()}
        )
        if mine & theirs:
            return [
                (
                    "question",
                    _(
                        "The rule “{rule}” already stores its numbers in this question for some of "
                        "the same products. A ticket can only have one answer per question, so "
                        "every rule needs its own question – e.g. choose “Create a new hidden "
                        "question automatically”."
                    ).format(rule=other.name),
                )
            ]
    return []
