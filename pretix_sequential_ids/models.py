import re
from django.db import models
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _
from pretix.base.models import LoggedModel

MAX_ZERO_PAD = 12

PLACEHOLDERS = {
    "year": lambda position, when: f"{when.year:04d}",
    "yy": lambda position, when: f"{when.year % 100:02d}",
    "month": lambda position, when: f"{when.month:02d}",
}
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


class SequenceRule(LoggedModel):
    TRIGGER_ORDER_PLACED = "order_placed"
    TRIGGER_ORDER_PAID = "order_paid"
    TRIGGER_CHECKIN = "checkin"
    TRIGGERS = (
        (TRIGGER_ORDER_PAID, _("When the order is paid (or confirmed free of charge)")),
        (TRIGGER_ORDER_PLACED, _("When the order is placed (also unpaid orders)")),
        (TRIGGER_CHECKIN, _("At the first successful entry scan")),
    )

    event = models.ForeignKey(
        "pretixbase.Event", on_delete=models.CASCADE, related_name="sequence_rules"
    )
    name = models.CharField(max_length=190, verbose_name=_("Name"))
    active = models.BooleanField(default=True, verbose_name=_("Active"))
    question = models.ForeignKey(
        "pretixbase.Question",
        on_delete=models.CASCADE,
        related_name="sequence_rules",
        verbose_name=_("Question that stores the number"),
    )
    all_products = models.BooleanField(
        default=True,
        verbose_name=_("All products the question is assigned to"),
    )
    limit_products = models.ManyToManyField(
        "pretixbase.Item", blank=True, verbose_name=_("Limit to products")
    )
    prefix = models.CharField(max_length=190, blank=True, verbose_name=_("Prefix"))
    suffix = models.CharField(max_length=190, blank=True, verbose_name=_("Suffix"))
    start_from = models.PositiveIntegerField(default=1, verbose_name=_("First number"))
    zero_pad = models.PositiveSmallIntegerField(
        default=0,
        verbose_name=_("Minimum number of digits"),
        help_text=_(
            "Numbers are padded with leading zeros, e.g. 3 turns 7 into 007. 0 disables padding."
        ),
    )
    trigger = models.CharField(
        max_length=32,
        choices=TRIGGERS,
        default=TRIGGER_ORDER_PAID,
        verbose_name=_("Assign the number"),
    )
    per_subevent = models.BooleanField(
        default=False,
        verbose_name=_("Separate counter for every date"),
        help_text=_(
            "Only relevant for event series: every date starts counting at the first number again."
        ),
    )

    class Meta:
        ordering = ("name", "pk")

    def __str__(self):
        return self.name

    @staticmethod
    def render_affix(text, position=None, when=None):
        when = when or now()

        def repl(m):
            fn = PLACEHOLDERS.get(m.group(1))
            return fn(position, when) if fn else m.group(0)

        return PLACEHOLDER_RE.sub(repl, text)

    def affixes(self, position=None, when=None):
        return self.render_affix(self.prefix, position, when), self.render_affix(
            self.suffix, position, when
        )

    def format(self, number, position=None, when=None):
        prefix, suffix = self.affixes(position, when)
        num_str = f"{number:0{self.zero_pad}d}" if self.zero_pad else str(number)
        return f"{prefix}{num_str}{suffix}"

    def pattern(self, prefix, suffix):
        # Only answers in exactly this format belong to the counter.
        return re.compile(r"^{}(\d+){}$".format(re.escape(prefix), re.escape(suffix)))

    def applies_to_item(self, item_id):
        if self.all_products:
            return self.question.items.filter(pk=item_id).exists()
        return self.limit_products.filter(pk=item_id).exists()
