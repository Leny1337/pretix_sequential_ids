from pretix.base.models import Event, User
from pretix.base.services.tasks import EventTask
from pretix.celery_app import app

from .numbering import backfill, log_backfill


@app.task(base=EventTask)
def backfill_task(event: Event, rule_ids=None, user=None):
    assigned = backfill(event, rule_ids=rule_ids)
    log_backfill(
        event,
        assigned,
        rule_ids,
        user=User.objects.filter(pk=user).first() if user else None,
    )
    return assigned
