from django.db import transaction
from pretix.base.models import Item, Question
from pretix.control.views.event import EventSettingsFormView
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from .models import SequenceRule
from .numbering import backfill, find_duplicates, log_backfill, next_number
from .validation import rule_errors


class SequenceRuleSerializer(serializers.ModelSerializer):
    question = serializers.PrimaryKeyRelatedField(queryset=Question.objects.none())
    limit_products = serializers.PrimaryKeyRelatedField(
        queryset=Item.objects.none(), many=True, required=False
    )
    next_number = serializers.SerializerMethodField(
        help_text="The number the next ticket will get (null with a counter per date)."
    )

    class Meta:
        model = SequenceRule
        fields = [
            "id",
            "name",
            "active",
            "trigger",
            "question",
            "all_products",
            "limit_products",
            "prefix",
            "suffix",
            "zero_pad",
            "start_from",
            "per_subevent",
            "next_number",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        event = self.context["event"]
        self.fields["question"].queryset = event.questions.all()
        self.fields["limit_products"].child_relation.queryset = event.items.all()

    def get_next_number(self, rule):
        if rule.per_subevent:
            return None
        return rule.format(next_number(rule))

    def validate(self, data):
        merged = {"all_products": True, "active": True}
        if self.instance is not None:
            merged = {
                "question": self.instance.question,
                "all_products": self.instance.all_products,
                "limit_products": list(self.instance.limit_products.all()),
                "prefix": self.instance.prefix,
                "suffix": self.instance.suffix,
                "zero_pad": self.instance.zero_pad,
                "active": self.instance.active,
            }
        merged.update(data)
        errors = {}
        for field, message in rule_errors(
            self.context["event"], merged, instance=self.instance
        ):
            errors.setdefault(field, []).append(str(message))
        if errors:
            raise serializers.ValidationError(errors)
        return data


class SequenceRuleViewSet(viewsets.ModelViewSet):
    serializer_class = SequenceRuleSerializer
    queryset = SequenceRule.objects.none()
    permission = EventSettingsFormView.permission
    write_permission = EventSettingsFormView.permission

    def get_queryset(self):
        if "pretix_sequential_ids" not in self.request.event.get_plugins():
            raise NotFound("The plugin is not active for this event.")
        return (
            SequenceRule.objects.filter(event=self.request.event)
            .select_related("question")
            .prefetch_related("limit_products")
            .order_by("pk")
        )

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["event"] = self.request.event
        return ctx

    def _log(self, rule, action_type, data=None):
        rule.log_action(
            action_type,
            user=self.request.user,
            auth=self.request.auth,
            data=data,
        )

    @transaction.atomic
    def perform_create(self, serializer):
        serializer.save(event=self.request.event)
        self._log(
            serializer.instance, "pretix_sequential_ids.rule.added", self.request.data
        )

    @transaction.atomic
    def perform_update(self, serializer):
        serializer.save()
        self._log(
            serializer.instance, "pretix_sequential_ids.rule.changed", self.request.data
        )

    @transaction.atomic
    def perform_destroy(self, instance):
        self._log(
            instance, "pretix_sequential_ids.rule.deleted", {"name": instance.name}
        )
        instance.delete()

    def _backfill(self, rule_ids=None):
        assigned = backfill(self.request.event, rule_ids=rule_ids)
        log_backfill(
            self.request.event,
            assigned,
            rule_ids,
            user=self.request.user,
            auth=self.request.auth,
        )
        return Response({"assigned": assigned}, status=status.HTTP_200_OK)

    @action(detail=False, methods=["post"], url_path="backfill")
    def backfill_all(self, request, **kwargs):
        self.get_queryset()  # plugin check
        return self._backfill()

    @action(detail=True, methods=["post"], url_path="backfill")
    def backfill_rule(self, request, **kwargs):
        return self._backfill([self.get_object().pk])

    @action(detail=True, methods=["get"])
    def duplicates(self, request, **kwargs):
        rule = self.get_object()
        return Response(
            [
                {
                    "number": number,
                    "positions": [
                        {"order": p.order.code, "positionid": p.positionid, "id": p.pk}
                        for p in positions
                    ],
                }
                for number, positions in find_duplicates(rule.question)
            ]
        )
