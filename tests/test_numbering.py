import pytest
from datetime import timedelta
from decimal import Decimal
from django.utils.timezone import now
from django_scopes import scopes_disabled
from pretix.base.models import Checkin, Event, Order, QuestionAnswer
from pretix.base.signals import checkin_created, order_paid
from unittest import mock

from pretix_sequential_ids.models import SequenceRule
from pretix_sequential_ids.numbering import backfill


def pay(order):
    p = order.payments.create(amount=order.total, provider="manual", state="created")
    p.confirm()
    order.refresh_from_db()
    assert order.status == Order.STATUS_PAID


def answers(question):
    return list(
        QuestionAnswer.objects.filter(question=question)
        .order_by("orderposition__order__code", "orderposition__positionid")
        .values_list("answer", flat=True)
    )


@pytest.mark.django_db
def test_assign_on_paid(event, item, other_item, question, make_order, make_rule):
    with scopes_disabled():
        make_rule()
        pay(make_order(item, other_item, item))
        pay(make_order(item))
        assert answers(question) == ["A-001", "A-002", "A-003"]
        logs = event.logentry_set.filter(
            action_type="pretix_sequential_ids.assigned"
        ).order_by("pk")
        assert logs.count() == 3
        assert "A-001" in str(logs.first().display())


@pytest.mark.django_db
def test_pending_order_gets_no_number(event, item, question, make_order, make_rule):
    with scopes_disabled():
        make_rule()
        make_order(item)
        assert answers(question) == []


@pytest.mark.django_db
def test_limit_products_and_suffix(
    event, item, other_item, question, make_order, make_rule
):
    with scopes_disabled():
        make_rule(
            prefix="U-",
            suffix="/2026",
            zero_pad=4,
            start_from=7,
            limit_products=[other_item],
        )
        pay(make_order(item, other_item))
        pay(make_order(other_item))
        assert answers(question) == ["U-0007/2026", "U-0008/2026"]


@pytest.mark.django_db
def test_year_placeholder(event, item, question, make_order, make_rule):
    with scopes_disabled():
        make_rule(prefix="", suffix="/{year}", zero_pad=2)
        y = now().year
        old = make_order(item)
        QuestionAnswer.objects.create(
            orderposition=old.positions.first(), question=question, answer=f"55/{y - 1}"
        )
        pay(make_order(item))
        assert answers(question)[-1] == f"01/{y}"


@pytest.mark.django_db
def test_continues_from_manual_max_and_ignores_other_formats(
    event, item, question, make_order, make_rule
):
    with scopes_disabled():
        make_rule()
        manual = make_order(item)
        QuestionAnswer.objects.create(
            orderposition=manual.positions.first(), question=question, answer="A-041"
        )
        other = make_order(item)
        QuestionAnswer.objects.create(
            orderposition=other.positions.first(), question=question, answer="B-900"
        )
        o = make_order(item)
        pay(o)
        assert QuestionAnswer.objects.get(orderposition__order=o).answer == "A-042"


@pytest.mark.django_db
def test_existing_answer_kept_empty_answer_filled(
    event, item, question, make_order, make_rule
):
    with scopes_disabled():
        make_rule()
        o1 = make_order(item)
        QuestionAnswer.objects.create(
            orderposition=o1.positions.first(), question=question, answer="CUSTOM"
        )
        o2 = make_order(item)
        QuestionAnswer.objects.create(
            orderposition=o2.positions.first(), question=question, answer="  "
        )
        pay(o1)
        pay(o2)
        assert answers(question) == ["CUSTOM", "A-001"]
        order_paid.send(event, order=o2)  # e.g. reactivation
        assert answers(question) == ["CUSTOM", "A-001"]


@pytest.mark.django_db
def test_error_does_not_break_payment(event, item, question, make_order, make_rule):
    with scopes_disabled():
        make_rule()
        o = make_order(item)
        with mock.patch(
            "pretix_sequential_ids.numbering.next_number",
            side_effect=RuntimeError("boom"),
        ):
            pay(o)
        assert answers(question) == []


@pytest.mark.django_db
def test_inactive_rule(event, item, question, make_order, make_rule):
    with scopes_disabled():
        make_rule(active=False)
        pay(make_order(item))
        assert answers(question) == []


@pytest.mark.django_db
def test_plugin_disabled(event, item, question, make_order, make_rule):
    with scopes_disabled():
        make_rule()
        event.disable_plugin("pretix_sequential_ids")
        event.save()
        pay(make_order(item))
        assert answers(question) == []


@pytest.mark.django_db
def test_order_placed_trigger(event, item, question, make_order, make_rule):
    from pretix.base.signals import order_placed

    with scopes_disabled():
        make_rule(trigger=SequenceRule.TRIGGER_ORDER_PLACED)
        o = make_order(item)
        order_placed.send(event, order=o, bulk=False)
        assert answers(question) == ["A-001"]


@pytest.mark.django_db
def test_position_added_to_paid_order(event, item, question, make_order, make_rule):
    from pretix.base.services.orders import OrderChangeManager

    with scopes_disabled():
        quota = event.quotas.create(name="Q", size=None)
        quota.items.add(item)
        make_rule()
        o = make_order(item)
        pay(o)
        ocm = OrderChangeManager(o)
        ocm.add_position(item, None, Decimal("0.00"))
        ocm.commit()
        assert answers(question) == ["A-001", "A-002"]


@pytest.mark.django_db
def test_checkin_trigger(event, item, question, make_order, make_rule):
    with scopes_disabled():
        make_rule(trigger=SequenceRule.TRIGGER_CHECKIN)
        o = make_order(item)
        pay(o)
        assert answers(question) == []  # not at payment
        cl = event.checkin_lists.create(name="Default")
        pos = o.positions.first()
        exit_ci = Checkin.objects.create(
            position=pos, list=cl, type=Checkin.TYPE_EXIT, datetime=now()
        )
        checkin_created.send(event, checkin=exit_ci)
        assert answers(question) == []
        ci = Checkin.objects.create(
            position=pos, list=cl, type=Checkin.TYPE_ENTRY, datetime=now()
        )
        checkin_created.send(event, checkin=ci)
        assert answers(question) == ["A-001"]


@pytest.mark.django_db
def test_per_subevent(event, item, question, make_order, make_rule):
    with scopes_disabled():
        event.has_subevents = True
        event.save()
        se1 = event.subevents.create(name="Day 1", date_from=now() + timedelta(days=1))
        se2 = event.subevents.create(name="Day 2", date_from=now() + timedelta(days=2))
        make_rule(per_subevent=True)
        for se in (se1, se2, se1):
            o = make_order(item)
            o.positions.update(subevent=se)
            pay(o)
        assert answers(question) == ["A-001", "A-001", "A-002"]


@pytest.mark.django_db
def test_backfill(event, item, question, make_order, make_rule):
    with scopes_disabled():
        o1 = make_order(item)
        pay(o1)  # paid before the rule existed
        make_order(item)  # pending, skipped
        o3 = make_order(item, item)
        pay(o3)
        make_rule()
        assert backfill(event) == 3
        assert backfill(event) == 0
        assert QuestionAnswer.objects.get(orderposition__order=o1).answer == "A-001"
        assert sorted(answers(question)) == ["A-001", "A-002", "A-003"]


@pytest.mark.django_db
def test_placeholders_and_pdf_variable(event, item, question, make_order, make_rule):
    from pretix.base.services.placeholders import get_available_placeholders

    from pretix_sequential_ids.signals import pdf_variables

    with scopes_disabled():
        make_rule()
        o = make_order(item, item)
        pay(o)
        ph = get_available_placeholders(event, ["order", "position", "event"])
        assert (
            ph["sequential_numbers"].render({"order": o, "event": event})
            == "A-001, A-002"
        )
        pos = o.positions.get(positionid=2)
        assert (
            ph["sequential_number"].render({"position": pos, "event": event}) == "A-002"
        )
        var = pdf_variables(event)["sequential_number"]
        assert var["evaluate"](pos, o, event) == "A-002"


@pytest.mark.django_db
def test_event_copy(event, item, other_item, question, make_rule):
    with scopes_disabled():
        make_rule(limit_products=[item], prefix="X-")
        new = Event.objects.create(
            organizer=event.organizer,
            name="Copy",
            slug="copy",
            date_from=now(),
            plugins=event.plugins,
        )
        new.copy_data_from(event)
        rule = new.sequence_rules.get()
        assert rule.question.event == new
        assert rule.question.identifier == question.identifier
        assert [i.event for i in rule.limit_products.all()] == [new]
        assert rule.prefix == "X-"


@pytest.mark.django_db
def test_backfill_uses_payment_date_for_year(
    event, item, question, make_order, make_rule
):
    with scopes_disabled():
        o = make_order(item)
        pay(o)
        last_year = now().replace(year=now().year - 1)
        o.payments.update(payment_date=last_year)
        make_rule(prefix="", suffix="/{year}", zero_pad=0)
        assert backfill(event) == 1
        assert answers(question) == [f"1/{last_year.year}"]


@pytest.mark.django_db
def test_car_and_attendee_numbers_with_addon(event, item, other_item, make_order):
    from pretix.base.models import Question

    with scopes_disabled():
        car_q = event.questions.create(
            question="Car", type=Question.TYPE_STRING, hidden=True
        )
        car_q.items.add(item)
        att_q = event.questions.create(
            question="Attendee", type=Question.TYPE_STRING, hidden=True
        )
        att_q.items.add(item, other_item)
        SequenceRule.objects.create(
            event=event, name="Car", question=car_q, prefix="CAR-", zero_pad=3
        )
        SequenceRule.objects.create(
            event=event, name="Attendee", question=att_q, prefix="ATTENDEE-", zero_pad=3
        )

        o = make_order(item)
        main = o.positions.get()
        o.positions.create(
            item=other_item, price=other_item.default_price, positionid=2, addon_to=main
        )
        pay(o)

        def num(pos, q):
            return QuestionAnswer.objects.get(orderposition=pos, question=q).answer

        addon = o.positions.get(positionid=2)
        assert num(main, car_q) == "CAR-001"
        assert num(main, att_q) == "ATTENDEE-001"
        assert num(addon, att_q) == "ATTENDEE-002"
        assert not QuestionAnswer.objects.filter(
            orderposition=addon, question=car_q
        ).exists()


@pytest.mark.django_db
def test_cloned_product_joins_limited_rules(event, item, other_item, question):
    from pretix.base.signals import item_copy_data

    with scopes_disabled():
        rule = SequenceRule.objects.create(
            event=event, name="Cars", question=question, all_products=False
        )
        rule.limit_products.add(item)
        clone = event.items.create(name="Car ticket (copy)", default_price=10)
        item_copy_data.send(sender=event, source=item, target=clone)
        item_copy_data.send(sender=event, source=other_item, target=other_item)
        assert set(rule.limit_products.all()) == {item, clone}


@pytest.mark.django_db
def test_shredder_removes_numbers_from_log(
    event, item, question, make_order, make_rule
):
    import json
    from pretix.base.signals import register_data_shredders

    from pretix_sequential_ids.shredder import SequentialNumbersShredder

    with scopes_disabled():
        assert SequentialNumbersShredder in [
            r for _, r in register_data_shredders.send(event)
        ]
        make_rule()
        o = make_order(item)
        pay(o)
        shredder = SequentialNumbersShredder(event)
        name, ctype, content = list(shredder.generate_files())[0]
        exported = json.loads(content)
        assert exported[0]["order"] == o.code
        assert exported[0]["value"] == "A-001"

        shredder.shred_data()
        le = event.logentry_set.get(action_type="pretix_sequential_ids.assigned")
        assert le.shredded
        assert le.parsed_data["value"] == "█"
        assert "A-001" not in str(le.display())
        assert list(shredder.generate_files())[0][2] == "[]"
