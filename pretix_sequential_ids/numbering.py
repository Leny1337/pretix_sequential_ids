import logging
import re
from django.db import transaction
from django.db.models import F, Min, Q
from django.utils.timezone import now

from .models import SequenceRule

logger = logging.getLogger(__name__)

LOG_ACTION = "pretix_sequential_ids.assigned"
LOG_BACKFILL = "pretix_sequential_ids.backfill"


def natural_key(value):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", value or "")]


def active_rules(event, trigger):
    return list(
        SequenceRule.objects.filter(event=event, active=True, trigger=trigger)
        .select_related("question")
        .order_by("pk")
    )


def next_number(rule, position=None, when=None):
    from pretix.base.models import QuestionAnswer

    prefix, suffix = rule.affixes(position, when)
    pattern = rule.pattern(prefix, suffix)

    qs = QuestionAnswer.objects.filter(question_id=rule.question_id)
    if rule.per_subevent and position is not None:
        qs = qs.filter(orderposition__subevent_id=position.subevent_id)
    if prefix:
        qs = qs.filter(answer__startswith=prefix)
    if suffix:
        qs = qs.filter(answer__endswith=suffix)

    max_existing = None
    for answer in qs.values_list("answer", flat=True).iterator():
        m = pattern.match(answer.strip())
        if m:
            n = int(m.group(1))
            if max_existing is None or n > max_existing:
                max_existing = n

    if max_existing is None or max_existing < rule.start_from:
        return rule.start_from
    return max_existing + 1


def apply_rule_to_position(rule, position, when=None):
    from pretix.base.models import Question, QuestionAnswer

    if not rule.applies_to_item(position.item_id):
        return None

    with transaction.atomic():
        # Locking the question serialises assignments; locking answers would not block INSERTs.
        Question.objects.select_for_update().filter(pk=rule.question_id).first()

        existing = QuestionAnswer.objects.filter(
            orderposition=position, question_id=rule.question_id
        ).first()
        if existing is not None and existing.answer.strip():
            return None

        when = when or now()
        value = rule.format(next_number(rule, position, when), position, when)
        if existing is not None:
            existing.answer = value
            existing.save(update_fields=["answer"])
        else:
            QuestionAnswer.objects.create(
                orderposition=position, question_id=rule.question_id, answer=value
            )

        position.order.log_action(
            LOG_ACTION,
            data={
                "position": position.pk,
                "positionid": position.positionid,
                "question": rule.question_id,
                "rule": rule.pk,
                "rule_name": rule.name,
                "value": value,
            },
        )
        return value


def safe_apply(rule, position, when=None):
    # order_paid runs inside the payment transaction: never raise, roll back only our savepoint.
    try:
        return apply_rule_to_position(rule, position, when)
    except Exception:
        logger.exception(
            "Sequential IDs: could not assign number for position %s (rule %s)",
            position.pk,
            rule.pk,
        )
        return None


def assign_for_order(order, rules, when=None):
    assigned = 0
    if not rules:
        return assigned
    for position in order.positions.select_related("order").order_by("positionid"):
        for rule in rules:
            if safe_apply(rule, position, when):
                assigned += 1
    return assigned


def handle_order_event(event, order, triggers):
    try:
        rules = []
        for t in triggers:
            rules += active_rules(event, t)
    except Exception:
        logger.exception("Sequential IDs: could not load rules for event %s", event.pk)
        return 0
    return assign_for_order(order, rules)


def backfill(event, rule_ids=None):
    from django.db.models import Max
    from pretix.base.models import Checkin, Order, OrderPayment, OrderPosition

    rules = (
        SequenceRule.objects.filter(event=event, active=True)
        .select_related("question")
        .order_by("pk")
    )
    if rule_ids is not None:
        rules = rules.filter(pk__in=rule_ids)
    rules = list(rules)
    assigned = 0

    order_rules = {
        SequenceRule.TRIGGER_ORDER_PLACED: [Order.STATUS_PENDING, Order.STATUS_PAID],
        SequenceRule.TRIGGER_ORDER_PAID: [Order.STATUS_PAID],
    }
    for trigger, statuses in order_rules.items():
        trigger_rules = [r for r in rules if r.trigger == trigger]
        if not trigger_rules:
            continue
        orders = event.orders.filter(status__in=statuses)
        if trigger == SequenceRule.TRIGGER_ORDER_PAID:
            # Payment date, so that {year} and the order of numbers match reality.
            orders = orders.annotate(
                when=Max(
                    "payments__payment_date",
                    filter=Q(payments__state=OrderPayment.PAYMENT_STATE_CONFIRMED),
                )
            ).order_by(F("when").asc(nulls_last=True), "datetime", "pk")
        else:
            orders = orders.annotate(when=F("datetime")).order_by("datetime", "pk")
        for order in orders.iterator():
            assigned += assign_for_order(
                order, trigger_rules, order.when or order.datetime
            )

    checkin_rules = [r for r in rules if r.trigger == SequenceRule.TRIGGER_CHECKIN]
    if checkin_rules:
        positions = (
            OrderPosition.objects.filter(
                order__event=event,
                checkins__type=Checkin.TYPE_ENTRY,
                checkins__successful=True,
            )
            .annotate(first_checkin=Min("checkins__datetime"))
            .select_related("order")
            .order_by("first_checkin", "pk")
        )
        for position in positions.iterator():
            for rule in checkin_rules:
                if safe_apply(rule, position, position.first_checkin):
                    assigned += 1

    return assigned


def numbers_for(position):
    from pretix.base.models import QuestionAnswer

    question_ids = [
        r.question_id
        for r in SequenceRule.objects.filter(event_id=position.order.event_id).order_by(
            "pk"
        )
    ]
    if not question_ids:
        return []
    answers = dict(
        QuestionAnswer.objects.filter(
            orderposition=position, question_id__in=question_ids
        ).values_list("question_id", "answer")
    )
    seen, result = set(), []
    for qid in question_ids:
        if qid in answers and qid not in seen and answers[qid].strip():
            seen.add(qid)
            result.append(answers[qid])
    return result


def find_duplicates(question):
    from django.db.models import Count
    from django.db.models.functions import Trim
    from pretix.base.models import Order, QuestionAnswer

    answers = (
        QuestionAnswer.objects.filter(question=question, orderposition__canceled=False)
        .exclude(
            orderposition__order__status__in=[
                Order.STATUS_CANCELED,
                Order.STATUS_EXPIRED,
            ]
        )
        .annotate(value=Trim("answer"))
        .exclude(value="")
    )
    dup_values = list(
        answers.values("value")
        .annotate(n=Count("pk"))
        .filter(n__gt=1)
        .values_list("value", flat=True)
    )
    if not dup_values:
        return []
    result = {}
    for qa in (
        answers.filter(value__in=dup_values)
        .select_related("orderposition", "orderposition__order")
        .order_by("orderposition__order__code", "orderposition__positionid")
    ):
        result.setdefault(qa.value, []).append(qa.orderposition)
    return sorted(result.items(), key=lambda kv: natural_key(kv[0]))


def log_backfill(event, assigned, rule_ids=None, user=None, auth=None):
    event.log_action(
        LOG_BACKFILL,
        data={"assigned": assigned, "rules": rule_ids},
        user=user,
        auth=auth,
    )
