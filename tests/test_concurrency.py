# Needs real row locks: PRETIX_CONFIG_FILE=tests/ci_postgres.cfg make test

import pytest
import threading
from django.db import connection
from django_scopes import scopes_disabled
from pretix.base.models import Order, QuestionAnswer

from pretix_sequential_ids.numbering import apply_rule_to_position

pytestmark = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="row locks are only tested on PostgreSQL"
)

PARALLEL = 12


@pytest.mark.django_db(transaction=True)
def test_parallel_assignments_are_unique(event, item, question, make_order, make_rule):
    with scopes_disabled():
        rule = make_rule()
        positions = [
            make_order(item, status=Order.STATUS_PAID).positions.get()
            for _ in range(PARALLEL)
        ]

    barrier = threading.Barrier(PARALLEL)
    errors = []

    def worker(position):
        try:
            with scopes_disabled():
                barrier.wait()  # start all assignments at the same moment
                apply_rule_to_position(rule, position)
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(p,)) for p in positions]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    with scopes_disabled():
        numbers = sorted(
            QuestionAnswer.objects.filter(question=question).values_list(
                "answer", flat=True
            )
        )
    assert numbers == [f"A-{i:03d}" for i in range(1, PARALLEL + 1)]
