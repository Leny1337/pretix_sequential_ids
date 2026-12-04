import pytest
from datetime import timedelta
from decimal import Decimal
from django.utils.timezone import now
from django_scopes import scopes_disabled
from pretix.base.models import Event, Order, Organizer, Question, Team, User


@pytest.fixture
def organizer():
    return Organizer.objects.create(name="Org", slug="org")


@pytest.fixture
def event(organizer):
    with scopes_disabled():
        return Event.objects.create(
            organizer=organizer,
            name="Rally",
            slug="rally",
            date_from=now() + timedelta(days=10),
            plugins="pretix.plugins.banktransfer,pretix_sequential_ids",
        )


@pytest.fixture
def item(event):
    with scopes_disabled():
        return event.items.create(name="Car", default_price=Decimal("10.00"))


@pytest.fixture
def other_item(event):
    with scopes_disabled():
        return event.items.create(name="Spectator", default_price=Decimal("5.00"))


@pytest.fixture
def question(event, item):
    with scopes_disabled():
        q = event.questions.create(
            question="Car number",
            identifier="car_number",
            type=Question.TYPE_STRING,
            required=False,
            hidden=True,
        )
        q.items.add(item)
        return q


@pytest.fixture
def make_order(event):
    counter = {"n": 0}

    @scopes_disabled()
    def _make(*items, status=Order.STATUS_PENDING):
        counter["n"] += 1
        total = sum(i.default_price for i in items)
        order = Order.objects.create(
            code=f"ORD{counter['n']:02d}",
            event=event,
            email="test@example.org",
            status=status,
            datetime=now(),
            expires=now() + timedelta(days=10),
            total=total,
            locale="en",
            sales_channel=event.organizer.sales_channels.get(identifier="web"),
        )
        for idx, i in enumerate(items, start=1):
            order.positions.create(item=i, price=i.default_price, positionid=idx)
        return order

    return _make


@pytest.fixture
def make_team(organizer):
    def create(full=True):
        # Older pretix has one boolean per permission instead of all_event_permissions.
        fields = {f.name for f in Team._meta.get_fields()}
        if "all_event_permissions" in fields:
            perms = {"all_event_permissions": full}
        else:
            perms = {f: full for f in fields if f.startswith("can_")}
        return Team.objects.create(organizer=organizer, all_events=True, **perms)

    return create


@pytest.fixture
def admin_user(make_team, event):
    user = User.objects.create_user("admin@example.org", "admin")
    team = make_team()
    team.members.add(user)
    return user


@pytest.fixture
def make_rule(event, question):
    from pretix_sequential_ids.models import SequenceRule

    @scopes_disabled()
    def _make(**kwargs):
        products = kwargs.pop("limit_products", None)
        defaults = {"name": "Cars", "question": question, "prefix": "A-", "zero_pad": 3}
        defaults.update(kwargs)
        rule = SequenceRule.objects.create(event=event, **defaults)
        if products:
            rule.all_products = False
            rule.save()
            rule.limit_products.set(products)
        return rule

    return _make
