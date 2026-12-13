import pytest
from django_scopes import scopes_disabled
from pretix.base.models import Order, Question, QuestionAnswer

from pretix_sequential_ids.models import SequenceRule
from pretix_sequential_ids.numbering import find_duplicates

API = "/api/v1/organizers/org/events/rally/sequence_rules/"


@pytest.fixture
def token(make_team, event):
    with scopes_disabled():
        team = make_team()
        return team.tokens.create(name="API").token


@pytest.fixture
def api(client, token):
    def call(method, url, data=None):
        kwargs = {"HTTP_AUTHORIZATION": f"Token {token}"}
        if data is not None:
            kwargs.update(data=data, content_type="application/json")
        return getattr(client, method)(url, **kwargs)

    return call


@pytest.mark.django_db
def test_crud(api, event, item, other_item, question):
    r = api(
        "post",
        API,
        {
            "name": "Cars",
            "question": question.pk,
            "prefix": "A-",
            "zero_pad": 3,
            "trigger": "order_paid",
        },
    )
    assert r.status_code == 201, r.content
    rule_id = r.json()["id"]
    assert r.json()["next_number"] == "A-001"
    assert r.json()["all_products"] is True

    r = api("get", API)
    assert r.status_code == 200
    assert [x["name"] for x in r.json()["results"]] == ["Cars"]

    r = api("patch", f"{API}{rule_id}/", {"prefix": "B-", "start_from": 10})
    assert r.status_code == 200, r.content
    assert r.json()["next_number"] == "B-010"

    r = api("delete", f"{API}{rule_id}/")
    assert r.status_code == 204
    with scopes_disabled():
        assert not SequenceRule.objects.exists()
        assert event.logentry_set.filter(
            action_type="pretix_sequential_ids.rule.deleted"
        ).exists()


@pytest.mark.django_db
def test_validation(api, event, item, other_item, question, organizer):
    from django.utils.timezone import now
    from pretix.base.models import Event

    r = api("post", API, {"name": "X", "question": question.pk, "suffix": "/{yaer}"})
    assert r.status_code == 400
    assert "suffix" in r.json()

    r = api("post", API, {"name": "X", "question": question.pk, "all_products": False})
    assert r.status_code == 400
    assert "limit_products" in r.json()

    with scopes_disabled():
        other = Event.objects.create(
            organizer=organizer, name="O", slug="o", date_from=now()
        )
        foreign = other.questions.create(question="F", type=Question.TYPE_STRING)
    r = api("post", API, {"name": "X", "question": foreign.pk})
    assert r.status_code == 400

    assert api("post", API, {"name": "A", "question": question.pk}).status_code == 201
    r = api("post", API, {"name": "B", "question": question.pk, "prefix": "B-"})
    assert r.status_code == 400
    assert "question" in r.json()


@pytest.mark.django_db
def test_backfill_and_duplicates(api, event, item, question, make_order, make_rule):
    with scopes_disabled():
        orders = [make_order(item, status=Order.STATUS_PAID) for _ in range(3)]
        rule = make_rule()

    r = api("post", f"{API}backfill/")
    assert r.status_code == 200
    assert r.json() == {"assigned": 3}
    with scopes_disabled():
        log = event.logentry_set.get(action_type="pretix_sequential_ids.backfill")
        assert log.api_token is not None

    with scopes_disabled():
        QuestionAnswer.objects.filter(orderposition__order=orders[2]).update(
            answer="A-001"
        )
    r = api("get", f"{API}{rule.pk}/duplicates/")
    assert r.status_code == 200
    assert r.json()[0]["number"] == "A-001"
    assert sorted(p["order"] for p in r.json()[0]["positions"]) == sorted(
        [orders[0].code, orders[2].code]
    )


@pytest.mark.django_db
def test_api_requires_active_plugin(api, event, question):
    event.disable_plugin("pretix_sequential_ids")
    event.save()
    assert api("get", API).status_code == 404


@pytest.mark.django_db
def test_api_permission(client, make_team, event):
    with scopes_disabled():
        team = make_team(full=False)
        token = team.tokens.create(name="Weak").token
    r = client.get(API, HTTP_AUTHORIZATION=f"Token {token}")
    assert r.status_code == 403


@pytest.mark.django_db
def test_find_duplicates_ignores_canceled(event, item, question, make_order, make_rule):
    with scopes_disabled():
        make_rule()
        a, b = make_order(item), make_order(item)
        for o in (a, b):
            QuestionAnswer.objects.create(
                orderposition=o.positions.get(), question=question, answer="A-007 "
            )
        assert [n for n, _ in find_duplicates(question)] == ["A-007"]
        b.status = Order.STATUS_CANCELED
        b.save()
        assert find_duplicates(question) == []


@pytest.mark.django_db
def test_duplicate_warning_on_rule_list(
    client, admin_user, event, item, question, make_order, make_rule
):
    with scopes_disabled():
        make_rule()
        for _ in range(2):
            o = make_order(item)
            QuestionAnswer.objects.create(
                orderposition=o.positions.get(), question=question, answer="A-005"
            )
    client.login(email="admin@example.org", password="admin")
    c = client.get(
        "/control/event/org/rally/settings/sequential-numbers/"
    ).content.decode()
    assert "1 number has been assigned to more than one ticket" in c
    assert "<code>A-005</code>" in c


@pytest.mark.django_db
def test_pdf_variables_for_badges(event, item, other_item, make_order):
    from pretix.base.pdf import get_variables

    with scopes_disabled():
        car_q = event.questions.create(
            question="Car", identifier="CAR", type=Question.TYPE_STRING, hidden=True
        )
        car_q.items.add(item)
        att_q = event.questions.create(
            question="Attendee",
            identifier="ATT",
            type=Question.TYPE_STRING,
            hidden=True,
        )
        att_q.items.add(item, other_item)
        SequenceRule.objects.create(
            event=event, name="Car", question=car_q, prefix="CAR-", zero_pad=3
        )
        SequenceRule.objects.create(
            event=event, name="Attendee", question=att_q, prefix="U-", zero_pad=3
        )
        o = make_order(item)
        main = o.positions.get()
        passenger = o.positions.create(
            item=other_item, price=0, positionid=2, addon_to=main
        )
        p = o.payments.create(amount=o.total, provider="manual", state="created")
        p.confirm()

        v = get_variables(event)
        assert v["sequential_number"]["evaluate"](main, o, event) == "CAR-001, U-001"
        assert v["sequential_number"]["evaluate"](passenger, o, event) == "U-002"
        assert v["question_CAR"]["evaluate"](passenger, o, event) == "CAR-001"
        assert v["question_ATT"]["evaluate"](passenger, o, event) == "U-002"
