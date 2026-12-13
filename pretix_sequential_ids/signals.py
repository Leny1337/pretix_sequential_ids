import logging
from django.dispatch import receiver
from django.urls import resolve, reverse
from django.utils.translation import gettext_lazy as _
from pretix.base.models import Checkin, Order
from pretix.base.signals import (
    checkin_created,
    event_copy_data,
    item_copy_data,
    layout_text_variables,
    order_changed,
    order_paid,
    order_placed,
    register_data_exporters,
    register_data_shredders,
    register_text_placeholders,
)
from pretix.control.signals import nav_event, nav_event_settings

from .models import SequenceRule
from .numbering import (
    LOG_ACTION,
    LOG_BACKFILL,
    active_rules,
    handle_order_event,
    numbers_for,
    safe_apply,
)

logger = logging.getLogger(__name__)

try:
    from pretix.base.logentrytypes import (
        EventLogEntryType,
        OrderLogEntryType,
        log_entry_types,
    )

    @log_entry_types.new_from_dict(
        {
            LOG_ACTION: _(
                "Number {value} has been assigned to position #{positionid} (rule “{rule_name}”)."
            ),
        }
    )
    class SequentialIdLogEntryType(OrderLogEntryType):
        pass

    @log_entry_types.new_from_dict(
        {
            "pretix_sequential_ids.rule.added": _(
                "A sequential number rule has been added."
            ),
            "pretix_sequential_ids.rule.changed": _(
                "A sequential number rule has been changed."
            ),
            "pretix_sequential_ids.rule.deleted": _(
                "A sequential number rule has been deleted."
            ),
            LOG_BACKFILL: _(
                "Existing tickets have been numbered ({assigned} numbers assigned)."
            ),
        }
    )
    class SequenceRuleLogEntryType(EventLogEntryType):
        pass

except ImportError:  # pragma: no cover – pretix without the log entry type registry
    pass


@receiver(nav_event_settings, dispatch_uid="pretix_sequential_ids_nav")
def navbar_settings(sender, request, **kwargs):
    from .views import RuleListView

    if not request.user.has_event_permission(
        request.organizer, request.event, RuleListView.permission, request=request
    ):
        return []
    url = resolve(request.path_info)
    return [
        {
            "label": _("Sequential numbers"),
            "url": reverse(
                "plugins:pretix_sequential_ids:index",
                kwargs={
                    "event": request.event.slug,
                    "organizer": request.organizer.slug,
                },
            ),
            "active": url.namespace == "plugins:pretix_sequential_ids"
            and url.url_name != "presence",
        }
    ]


@receiver(nav_event, dispatch_uid="pretix_sequential_ids_nav_presence")
def navbar_presence(sender, request, **kwargs):
    from .views import GroupPresenceView

    if not request.user.has_event_permission(
        request.organizer, request.event, GroupPresenceView.permission, request=request
    ):
        return []
    url = resolve(request.path_info)
    kwargs = {"event": request.event.slug, "organizer": request.organizer.slug}
    return [
        {
            "label": _("Group presence"),
            "url": reverse("plugins:pretix_sequential_ids:presence", kwargs=kwargs),
            "parent": reverse("control:event.orders.checkinlists", kwargs=kwargs),
            "active": url.namespace == "plugins:pretix_sequential_ids"
            and url.url_name == "presence",
        }
    ]


@receiver(order_placed, dispatch_uid="pretix_sequential_ids_order_placed")
def on_order_placed(sender, order, **kwargs):
    handle_order_event(sender, order, [SequenceRule.TRIGGER_ORDER_PLACED])


@receiver(order_paid, dispatch_uid="pretix_sequential_ids_order_paid")
def on_order_paid(sender, order, **kwargs):
    handle_order_event(sender, order, [SequenceRule.TRIGGER_ORDER_PAID])


@receiver(order_changed, dispatch_uid="pretix_sequential_ids_order_changed")
def on_order_changed(sender, order, **kwargs):
    # Added positions do not trigger order_paid / order_placed again.
    triggers = []
    if order.status in (Order.STATUS_PENDING, Order.STATUS_PAID):
        triggers.append(SequenceRule.TRIGGER_ORDER_PLACED)
    if order.status == Order.STATUS_PAID:
        triggers.append(SequenceRule.TRIGGER_ORDER_PAID)
    handle_order_event(sender, order, triggers)


@receiver(checkin_created, dispatch_uid="pretix_sequential_ids_checkin")
def on_checkin_created(sender, checkin, **kwargs):
    # Also sent for exits.
    if checkin.type != Checkin.TYPE_ENTRY or not checkin.successful:
        return
    try:
        rules = active_rules(sender, SequenceRule.TRIGGER_CHECKIN)
    except Exception:
        logger.exception("Sequential IDs: could not load rules for event %s", sender.pk)
        return
    # The scan response's "answers" are stale, its "pdf_data" contains the number.
    for rule in rules:
        safe_apply(rule, checkin.position)


@receiver(register_data_exporters, dispatch_uid="pretix_sequential_ids_exporter")
def register_exporter(sender, **kwargs):
    from .exporters import SequentialNumbersExporter

    return SequentialNumbersExporter


def _position_numbers(position):
    return ", ".join(numbers_for(position))


def _order_numbers(order):
    result = []
    for p in order.positions.order_by("positionid"):
        result += numbers_for(p)
    return ", ".join(result)


def _sample(event):
    rule = SequenceRule.objects.filter(event=event).order_by("pk").first()
    if rule:
        return rule.format(rule.start_from)
    return "A-001"


@receiver(register_text_placeholders, dispatch_uid="pretix_sequential_ids_placeholders")
def register_placeholders(sender, **kwargs):
    from pretix.base.services.placeholders import SimpleFunctionalTextPlaceholder

    return [
        SimpleFunctionalTextPlaceholder(
            "sequential_number", ["position"], _position_numbers, _sample
        ),
        SimpleFunctionalTextPlaceholder(
            "sequential_numbers", ["order"], _order_numbers, _sample
        ),
    ]


@receiver(layout_text_variables, dispatch_uid="pretix_sequential_ids_pdf_variables")
def pdf_variables(sender, **kwargs):
    return {
        "sequential_number": {
            "label": _("Sequential number"),
            "editor_sample": _sample(sender),
            "evaluate": lambda orderposition, order, event: _position_numbers(
                orderposition
            ),
        }
    }


@receiver(event_copy_data, dispatch_uid="pretix_sequential_ids_copy")
def copy_rules(sender, other, item_map, question_map, **kwargs):
    for rule in SequenceRule.objects.filter(event=other).prefetch_related(
        "limit_products"
    ):
        question = question_map.get(rule.question_id)
        if question is None:
            continue
        products = [
            item_map[i.pk] for i in rule.limit_products.all() if i.pk in item_map
        ]
        old_pk = rule.pk
        rule.pk = None
        rule.id = None
        rule.event = sender
        rule.question = question
        rule.save()
        rule.limit_products.set(products)
        logger.debug("Copied sequential number rule %s -> %s", old_pk, rule.pk)


@receiver(item_copy_data, dispatch_uid="pretix_sequential_ids_item_copy")
def copy_item_to_rules(sender, source, target, **kwargs):
    for rule in SequenceRule.objects.filter(event=target.event, limit_products=source):
        rule.limit_products.add(target)


@receiver(register_data_shredders, dispatch_uid="pretix_sequential_ids_shredder")
def register_shredder(sender, **kwargs):
    from .shredder import SequentialNumbersShredder

    return SequentialNumbersShredder
