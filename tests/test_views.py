import pytest
from django_scopes import scopes_disabled
from pretix.base.models import Question, QuestionAnswer

from pretix_sequential_ids.models import SequenceRule

URL = "/control/event/org/rally/settings/sequential-numbers/"


@pytest.fixture
def client_admin(client, admin_user):
    client.login(email="admin@example.org", password="admin")
    return client


def form_data(**kwargs):
    d = {
        "name": "Cars",
        "active": "on",
        "trigger": "order_paid",
        "question": "__new__",
        "all_products": "on",
        "prefix": "A-",
        "suffix": "",
        "zero_pad": "3",
        "start_from": "1",
    }
    d.update(kwargs)
    return {k: v for k, v in d.items() if v is not None}


@pytest.mark.django_db
def test_index_empty_and_nav(client_admin, event):
    r = client_admin.get(URL)
    assert r.status_code == 200
    c = r.content.decode()
    assert "Add a numbering rule" in c
    assert "Sequential numbers" in c


@pytest.mark.django_db
def test_index_with_rule(client_admin, event, make_rule):
    make_rule()
    r = client_admin.get(URL)
    assert r.status_code == 200
    assert "A-001" in r.content.decode()  # next number preview


@pytest.mark.django_db
def test_add_page_renders(client_admin, event, item, question):
    r = client_admin.get(URL + "add")
    assert r.status_code == 200
    c = r.content.decode()
    assert "preview.js" in c
    assert "car_number" in c


@pytest.mark.django_db
def test_create_with_new_question(client_admin, event, item, other_item):
    r = client_admin.post(URL + "add", form_data())
    assert r.status_code == 302, r.content.decode()
    with scopes_disabled():
        rule = SequenceRule.objects.get(event=event)
        q = rule.question
        assert q.hidden and not q.required and q.type == Question.TYPE_STRING
        assert str(q.question) == "Cars"
        assert set(q.items.all()) == {item, other_item}
        assert event.logentry_set.filter(
            action_type="pretix_sequential_ids.rule.added"
        ).exists()


@pytest.mark.django_db
def test_create_limited_products(client_admin, event, item, other_item, question):
    r = client_admin.post(
        URL + "add",
        form_data(
            question=str(question.pk),
            all_products=None,
            limit_products=[str(other_item.pk)],
        ),
    )
    assert r.status_code == 302
    with scopes_disabled():
        rule = SequenceRule.objects.get(event=event)
        assert rule.question == question
        assert list(rule.limit_products.all()) == [other_item]


@pytest.mark.django_db
def test_create_validation(client_admin, event, item, question):
    r = client_admin.post(URL + "add", form_data(all_products=None))
    assert r.status_code == 200
    assert "at least one product" in r.content.decode()
    r = client_admin.post(URL + "add", form_data(suffix="/{yaer}"))
    assert "Unknown placeholder" in r.content.decode()
    with scopes_disabled():
        question.type = Question.TYPE_NUMBER
        question.save()
    r = client_admin.post(URL + "add", form_data(question=str(question.pk)))
    assert "cannot store a prefix" in r.content.decode()
    r = client_admin.post(URL + "add", form_data(zero_pad="50"))
    assert r.status_code == 200
    with scopes_disabled():
        assert not SequenceRule.objects.exists()


@pytest.mark.django_db
def test_question_from_other_event_rejected(client_admin, event, item, organizer):
    from django.utils.timezone import now
    from pretix.base.models import Event

    with scopes_disabled():
        other = Event.objects.create(
            organizer=organizer, name="O", slug="o", date_from=now()
        )
        foreign = other.questions.create(question="X", type=Question.TYPE_STRING)
    r = client_admin.post(URL + "add", form_data(question=str(foreign.pk)))
    assert r.status_code == 200
    with scopes_disabled():
        assert not SequenceRule.objects.exists()


@pytest.mark.django_db
def test_edit_and_delete(client_admin, event, item, question, make_rule):
    rule = make_rule()
    r = client_admin.get(URL + f"{rule.pk}/")
    assert r.status_code == 200
    r = client_admin.post(
        URL + f"{rule.pk}/", form_data(question=str(question.pk), prefix="B-")
    )
    assert r.status_code == 302
    rule.refresh_from_db()
    assert rule.prefix == "B-"
    r = client_admin.post(URL + f"{rule.pk}/delete")
    assert r.status_code == 302
    with scopes_disabled():
        assert not SequenceRule.objects.exists()
        assert Question.objects.filter(pk=question.pk).exists()


@pytest.mark.django_db
def test_rule_of_other_event_404(client_admin, event, organizer, make_rule):
    from django.utils.timezone import now
    from pretix.base.models import Event

    with scopes_disabled():
        other = Event.objects.create(
            organizer=organizer, name="O", slug="o", date_from=now()
        )
        q = other.questions.create(question="X", type=Question.TYPE_STRING)
        foreign = SequenceRule.objects.create(event=other, name="F", question=q)
    assert client_admin.get(URL + f"{foreign.pk}/").status_code == 404
    assert client_admin.post(URL + f"{foreign.pk}/delete").status_code == 404


@pytest.mark.django_db
def test_permission_denied(client, make_team, event, make_rule):
    from pretix.base.models import User

    rule = make_rule()
    user = User.objects.create_user("viewer@example.org", "viewer")
    team = make_team(full=False)
    team.members.add(user)
    client.login(email="viewer@example.org", password="viewer")
    assert client.get(URL).status_code == 403
    assert client.get(URL + "add").status_code == 403
    assert client.post(URL + f"{rule.pk}/delete").status_code == 403
    assert client.post(URL + "backfill").status_code == 403


@pytest.mark.django_db
def test_backfill_view(client_admin, event, item, question, make_order, make_rule):
    with scopes_disabled():
        o = make_order(item)
        p = o.payments.create(amount=o.total, provider="manual", state="created")
        p.confirm()
    make_rule()
    r = client_admin.post(URL + "backfill", follow=True)
    assert r.status_code == 200
    assert "1 number has been assigned" in r.content.decode()
    with scopes_disabled():
        assert QuestionAnswer.objects.get(orderposition__order=o).answer == "A-001"
        log = event.logentry_set.get(action_type="pretix_sequential_ids.backfill")
        assert log.user.email == "admin@example.org"
        assert "1 numbers assigned" in str(log.display())


@pytest.mark.django_db
def test_polish_translation(client_admin, event, admin_user):
    admin_user.locale = "pl"
    admin_user.save()
    r = client_admin.get(URL)
    c = r.content.decode()
    assert "Numeracja biletów" in c
    assert "Dodaj regułę numeracji" in c


@pytest.mark.django_db
def test_settings_link_in_plugin_list(client_admin, event):
    r = client_admin.get("/control/event/org/rally/settings/plugins")
    assert r.status_code == 200
    assert URL in r.content.decode()


@pytest.mark.django_db
def test_new_question_name_in_all_languages_and_readable_identifier(
    client_admin, event, item
):
    event.settings.locales = ["en", "pl"]
    with scopes_disabled():
        event.questions.create(
            question="X", identifier="CAR_NUMBERS", type=Question.TYPE_STRING
        )
    r = client_admin.post(URL + "add", form_data(name="Car numbers"))
    assert r.status_code == 302
    with scopes_disabled():
        q = SequenceRule.objects.get(event=event).question
        assert q.question.data == {"en": "Car numbers", "pl": "Car numbers"}
        assert q.identifier == "CAR_NUMBERS_2"


@pytest.mark.django_db
def test_two_rules_on_same_question_rejected(
    client_admin, event, item, other_item, question, make_rule
):
    make_rule(name="Cars")  # all products of the question (= item)
    r = client_admin.post(
        URL + "add", form_data(name="Other", question=str(question.pk), prefix="B-")
    )
    assert r.status_code == 200
    assert "already stores its numbers in this question" in r.content.decode()
    r = client_admin.post(
        URL + "add",
        form_data(
            name="Other",
            question=str(question.pk),
            prefix="B-",
            all_products=None,
            limit_products=[str(other_item.pk)],
        ),
    )
    assert r.status_code == 302
    r = client_admin.post(
        URL + "add", form_data(name="Third", question=str(question.pk), active=None)
    )
    assert r.status_code == 302


@pytest.mark.django_db
@pytest.mark.parametrize(
    "locale,expected",
    [
        ("de", "Sie haben noch keine Nummerierungsregeln angelegt."),
        ("de-informal", "Du hast noch keine Nummerierungsregeln angelegt."),
    ],
)
def test_german_translations(client_admin, event, admin_user, locale, expected):
    admin_user.locale = locale
    admin_user.save()
    assert expected in client_admin.get(URL).content.decode()
