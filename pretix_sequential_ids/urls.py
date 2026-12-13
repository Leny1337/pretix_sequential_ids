from django.urls import path
from pretix.api.urls import event_router

from . import views
from .api import SequenceRuleViewSet

event_router.register("sequence_rules", SequenceRuleViewSet)

BASE = "control/event/<str:organizer>/<str:event>/settings/sequential-numbers/"

urlpatterns = [
    path(BASE, views.RuleListView.as_view(), name="index"),
    path(BASE + "add", views.RuleCreateView.as_view(), name="add"),
    path(BASE + "<int:rule>/", views.RuleUpdateView.as_view(), name="edit"),
    path(BASE + "<int:rule>/delete", views.RuleDeleteView.as_view(), name="delete"),
    path(BASE + "backfill", views.BackfillView.as_view(), name="backfill"),
    path(
        "control/event/<str:organizer>/<str:event>/sequential-numbers/groups/",
        views.GroupPresenceView.as_view(),
        name="presence",
    ),
]
