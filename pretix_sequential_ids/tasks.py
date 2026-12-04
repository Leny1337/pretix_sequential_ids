from pretix.base.models import Event
from pretix.base.services.tasks import EventTask
from pretix.celery_app import app

from .numbering import backfill


@app.task(base=EventTask)
def backfill_task(event: Event, rule_ids=None):
    return backfill(event, rule_ids=rule_ids)
