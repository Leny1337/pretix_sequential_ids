import json
from django.utils.translation import gettext_lazy as _
from pretix.base.shredder import BaseDataShredder, shred_log_fields

from .numbering import LOG_ACTION


class SequentialNumbersShredder(BaseDataShredder):
    verbose_name = _("Sequential numbers in the order log")
    identifier = "pretix_sequential_ids"
    description = _(
        "Removes the assigned numbers from the order log. The numbers themselves are answers to "
        "questions and are removed together with all other question answers."
    )

    def _log_entries(self):
        return self.event.logentry_set.filter(action_type=LOG_ACTION, shredded=False)

    def generate_files(self):
        data = [
            {
                "datetime": le.datetime.isoformat(),
                "order": getattr(le.content_object, "code", le.object_id),
                **le.parsed_data,
            }
            for le in self._log_entries().order_by("datetime")
        ]
        yield "sequential-numbers.json", "application/json", json.dumps(data, indent=4)

    def shred_data(self, progress_callback=None):
        for le in self._log_entries():
            shred_log_fields(le, banlist=["value"])
