import pytest
from datetime import timedelta
from django.utils.timezone import now
from django_scopes import scopes_disabled
from pretix.base.models import Checkin, Order, Question, QuestionAnswer
from pretix.base.signals import checkin_created

from pretix_sequential_ids.exporters import SequentialNumbersExporter
from pretix_sequential_ids.models import SequenceRule

PRESENCE_URL = "/control/event/org/rally/sequential-numbers/groups/"


@pytest.fixture
def setup(event, item, other_item, make_order):
    with scopes_disabled():
        car_q = event.questions.create(
            question="Car", type=Question.TYPE_STRING, hidden=True
        )
        car_q.items.add(item)
        att_q = event.questions.create(
            question="Attendee", type=Question.TYPE_STRING, hidden=True
        )
        att_q.items.add(item, other_item)
        for name, q, prefix in (("Car", car_q, "CAR-"), ("Attendee", att_q, "U-")):
            SequenceRule.objects.create(
                event=event,
                name=name,
                question=q,
                prefix=prefix,
                zero_pad=3,
                trigger=SequenceRule.TRIGGER_CHECKIN,
            )
        cl = event.checkin_lists.create(name="Gate", all_products=True)

        orders = []
        for driver, passenger in (
            ("Anna Driver", "Piotr Passenger"),
            ("Ewa Driver", "Jan Late"),
        ):
            o = make_order(item, status=Order.STATUS_PAID)
            main = o.positions.get()
            main.attendee_name_parts = {"_legacy": driver}
            main.save()
            o.positions.create(
                item=other_item,
                price=other_item.default_price,
                positionid=2,
                addon_to=main,
                attendee_name_parts={"_legacy": passenger},
            )
            orders.append(o)

        def scan(pos, type=Checkin.TYPE_ENTRY, minutes=0):
            ci = Checkin.objects.create(
                position=pos,
                list=cl,
                type=type,
                datetime=now() + timedelta(minutes=minutes),
            )
            checkin_created.send(event, checkin=ci)

        complete, incomplete = orders
        scan(complete.positions.get(positionid=1), minutes=1)
        scan(complete.positions.get(positionid=2), minutes=2)
        scan(incomplete.positions.get(positionid=1), minutes=3)
        return {
            "cl": cl,
            "complete": complete,
            "incomplete": incomplete,
            "scan": scan,
            "car_q": car_q,
            "att_q": att_q,
        }


def export(event, **form_data):
    exporter = SequentialNumbersExporter(event, event.organizer)
    rows = list(
        exporter.iterate_list(
            {"rules": [], "status": "", "checkin_list": None, **form_data}
        )
    )
    header, rows = rows[0], [r for r in rows[1:] if isinstance(r, list)]
    return [dict(zip(header, r)) for r in rows]


@pytest.mark.django_db
def test_numbers_assigned_in_scan_order(event, setup):
    with scopes_disabled():
        att = setup["att_q"]
        assert sorted(
            QuestionAnswer.objects.filter(question=att).values_list("answer", flat=True)
        ) == ["U-001", "U-002", "U-003"]
        late = setup["incomplete"].positions.get(positionid=2)
        assert not QuestionAnswer.objects.filter(orderposition=late).exists()


@pytest.mark.django_db
def test_export_raffle_list(event, setup):
    with scopes_disabled():
        rows = export(event, status="scanned")
        attendees = [r for r in rows if r["Rule"] == "Attendee"]
        assert [r["Number"] for r in attendees] == ["U-001", "U-002", "U-003"]
        assert [r["Name"] for r in attendees] == [
            "Anna Driver",
            "Piotr Passenger",
            "Ewa Driver",
        ]
        passenger = attendees[1]
        assert passenger["Main ticket"].startswith("#1 ")
        assert passenger["Numbers of the main ticket"] == "CAR-001, U-001"
        cars = [r for r in rows if r["Rule"] == "Car"]
        assert [r["Number"] for r in cars] == ["CAR-001", "CAR-002"]

        rule = SequenceRule.objects.get(name="Car")
        assert {r["Rule"] for r in export(event, rules=[rule])} == {"Car"}


@pytest.mark.django_db
def test_export_present_excludes_people_who_left(event, setup):
    with scopes_disabled():
        setup["scan"](
            setup["complete"].positions.get(positionid=2),
            type=Checkin.TYPE_EXIT,
            minutes=10,
        )
        present = [
            r["Name"]
            for r in export(event, status="present")
            if r["Rule"] == "Attendee"
        ]
        assert present == ["Anna Driver", "Ewa Driver"]
        scanned = [
            r["Name"]
            for r in export(event, status="scanned")
            if r["Rule"] == "Attendee"
        ]
        assert "Piotr Passenger" in scanned


@pytest.fixture
def client_admin(client, admin_user):
    client.login(email="admin@example.org", password="admin")
    return client


@pytest.mark.django_db
def test_presence_page_incomplete_by_default(client_admin, event, setup):
    r = client_admin.get(PRESENCE_URL)
    assert r.status_code == 200
    c = r.content.decode()
    assert "Group presence" in c  # heading + navigation entry
    assert setup["incomplete"].code in c
    assert "Jan Late" in c
    assert setup["complete"].code not in c

    c = client_admin.get(PRESENCE_URL + "?status=").content.decode()
    assert setup["complete"].code in c and setup["incomplete"].code in c

    c = client_admin.get(PRESENCE_URL + "?status=&query=CAR-001").content.decode()
    assert setup["complete"].code in c and setup["incomplete"].code not in c


@pytest.mark.django_db
def test_exporter_listed(client_admin, event, setup):
    r = client_admin.get(
        "/control/event/org/rally/orders/export/?identifier=sequential_numbers"
    )
    assert r.status_code == 200
    assert "Sequential numbers (e.g. for a raffle)" in r.content.decode()


@pytest.mark.django_db
def test_scan_response_contains_new_number(
    client, event, item, question, make_order, make_team
):
    with scopes_disabled():
        SequenceRule.objects.create(
            event=event,
            name="Cars",
            question=question,
            prefix="A-",
            zero_pad=3,
            trigger=SequenceRule.TRIGGER_CHECKIN,
        )
        cl = event.checkin_lists.create(name="Gate", all_products=True)
        o = make_order(item, status=Order.STATUS_PAID)
        pos = o.positions.get()
        team = make_team()
        token = team.tokens.create(name="Scanner")

    r = client.post(
        "/api/v1/organizers/org/checkinrpc/redeem/?pdf_data=true",
        {"secret": pos.secret, "lists": [cl.pk]},
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Token {token.token}",
    )
    assert r.status_code == 201, r.content
    assert r.json()["position"]["pdf_data"]["sequential_number"] == "A-001"


@pytest.mark.django_db
def test_passenger_arrived_before_driver(
    client_admin, event, item, other_item, make_order
):
    from decimal import Decimal

    with scopes_disabled():
        event.checkin_lists.create(name="Gate", all_products=True)
        o = make_order(item, status=Order.STATUS_PAID)
        driver = o.positions.get()
        driver.attendee_name_parts = {"_legacy": "Kierowca Spóźniony"}
        driver.save()
        passenger = o.positions.create(
            item=other_item,
            price=Decimal("0.00"),
            positionid=2,
            addon_to=driver,
            attendee_name_parts={"_legacy": "Pasażer Szybki"},
        )
        Checkin.objects.create(
            position=passenger, list=event.checkin_lists.get(), datetime=now()
        )

    c = client_admin.get(PRESENCE_URL).content.decode()  # default filter: incomplete
    assert o.code in c
    assert "Kierowca Spóźniony" in c and "Pasażer Szybki" in c


@pytest.mark.django_db
def test_presence_filter_by_rule(client_admin, event, other_item, make_order, setup):
    with scopes_disabled():
        solo = make_order(other_item, status=Order.STATUS_PAID)
        setup["scan"](solo.positions.get(), minutes=5)
        car = SequenceRule.objects.get(name="Car")
        attendee = SequenceRule.objects.get(name="Attendee")

    c = client_admin.get(PRESENCE_URL + f"?status=&rule={car.pk}").content.decode()
    assert setup["complete"].code in c and setup["incomplete"].code in c
    assert solo.code not in c
    assert "complete: 1" in c and "incomplete: 1" in c  # counts follow the rule filter
    assert f"sequential_numbers-rules={car.pk}" in c  # export button keeps the filter

    c = client_admin.get(PRESENCE_URL + f"?status=&rule={attendee.pk}").content.decode()
    assert solo.code in c
