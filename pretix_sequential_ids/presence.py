from collections import defaultdict
from django.db.models import OuterRef, Subquery
from django.utils.translation import gettext_lazy as _

STATUS_MISSING = "missing"
STATUS_PRESENT = "present"
STATUS_LEFT = "left"
STATUS_LABELS = {
    STATUS_MISSING: _("not scanned"),
    STATUS_PRESENT: _("present"),
    STATUS_LEFT: _("left"),
}

GROUP_COMPLETE = "complete"
GROUP_INCOMPLETE = "incomplete"
GROUP_NOT_ARRIVED = "not_arrived"
GROUP_LABELS = {
    GROUP_COMPLETE: _("complete"),
    GROUP_INCOMPLETE: _("incomplete"),
    GROUP_NOT_ARRIVED: _("not arrived"),
}


def annotate_presence(qs, checkin_list=None):
    from pretix.base.models import Checkin

    scans = Checkin.objects.filter(position_id=OuterRef("pk"), successful=True)
    if checkin_list is not None:
        scans = scans.filter(list_id=checkin_list.pk)
    return qs.annotate(
        first_entry=Subquery(
            scans.filter(type=Checkin.TYPE_ENTRY)
            .order_by("datetime", "pk")
            .values("datetime")[:1]
        ),
        last_scan_type=Subquery(scans.order_by("-datetime", "-pk").values("type")[:1]),
    )


def presence_status(position):
    from pretix.base.models import Checkin

    if not position.first_entry:
        return STATUS_MISSING
    if position.last_scan_type == Checkin.TYPE_EXIT:
        return STATUS_LEFT
    return STATUS_PRESENT


def _rule_question_ids(event):
    from .models import SequenceRule

    return list(
        dict.fromkeys(
            SequenceRule.objects.filter(event=event)
            .order_by("pk")
            .values_list("question_id", flat=True)
        )
    )


def answers_by_position(event, positions_qs):
    from pretix.base.models import QuestionAnswer

    question_ids = _rule_question_ids(event)
    answers = defaultdict(dict)
    if not question_ids:
        return answers
    for pid, qid, answer in QuestionAnswer.objects.filter(
        orderposition__in=positions_qs.values("pk"), question_id__in=question_ids
    ).values_list("orderposition_id", "question_id", "answer"):
        if answer and answer.strip():
            answers[pid][qid] = answer.strip()
    return answers


def numbers_by_position(event, positions_qs):
    question_ids = _rule_question_ids(event)
    return {
        pid: [a[q] for q in question_ids if q in a]
        for pid, a in answers_by_position(event, positions_qs).items()
    }


def rule_product_ids(rule):
    if rule.all_products:
        return set(rule.question.items.values_list("pk", flat=True))
    return set(rule.limit_products.values_list("pk", flat=True))


class Member:
    def __init__(self, position, answers, question_ids):
        self.position = position
        self.answers = answers  # {question_id: number}
        self.numbers = [answers[q] for q in question_ids if q in answers]
        self.status = presence_status(position)

    @property
    def status_label(self):
        return STATUS_LABELS[self.status]

    @property
    def scanned(self):
        return self.status != STATUS_MISSING

    def has_number_of(self, rule, product_ids):
        return rule.question_id in self.answers and self.position.item_id in product_ids


class Group:

    def __init__(self, main, addons):
        self.main = main
        self.addons = addons

    @property
    def members(self):
        return [self.main, *self.addons]

    @property
    def status(self):
        scanned = [m.scanned for m in self.members]
        if all(scanned):
            return GROUP_COMPLETE
        if any(scanned):
            return GROUP_INCOMPLETE
        return GROUP_NOT_ARRIVED

    @property
    def status_label(self):
        return GROUP_LABELS[self.status]

    @property
    def missing(self):
        return [m for m in self.members if not m.scanned]

    def has_number_of(self, rule, product_ids):
        return any(m.has_number_of(rule, product_ids) for m in self.members)


def build_groups(event, checkin_list):
    # Add-ons whose main ticket is not valid on the list form their own group.
    qs = annotate_presence(
        checkin_list.positions.select_related("order", "item", "variation", "addon_to"),
        checkin_list,
    ).order_by("order__code", "positionid")
    positions = list(qs)
    answers = answers_by_position(event, checkin_list.positions)
    question_ids = _rule_question_ids(event)

    members = {p.pk: Member(p, answers.get(p.pk, {}), question_ids) for p in positions}
    addons = defaultdict(list)
    for p in positions:
        if p.addon_to_id and p.addon_to_id in members:
            addons[p.addon_to_id].append(members[p.pk])

    groups = []
    for p in positions:
        if p.addon_to_id and p.addon_to_id in members:
            continue  # rendered as part of its main ticket's group
        groups.append(Group(members[p.pk], addons.get(p.pk, [])))
    return groups
