from django.utils.translation import gettext_lazy as _

from . import __version__

try:
    from pretix.base.plugins import PluginConfig
except ImportError:
    raise RuntimeError("Please use pretix 2.7 or above to run this plugin!")


class PluginApp(PluginConfig):
    default = True
    name = "pretix_sequential_ids"
    verbose_name = _("Sequential numbers")

    class PretixPluginMeta:
        name = _("Sequential numbers")
        author = "Leny1337"
        description = _(
            "Give every ticket a consecutive number with a custom format (e.g. A-001, 2026/0042) "
            "when an order is placed or paid or a ticket is checked in – for start numbers, "
            "car or table numbers, membership numbers and more."
        )
        visible = True
        version = __version__
        category = "FEATURE"
        compatibility = "pretix>=2025.1.0"
        settings_links = [
            (
                (_("Settings"), _("Sequential numbers")),
                "plugins:pretix_sequential_ids:index",
                {},
            ),
        ]
        navigation_links = []

    def ready(self):
        from . import signals  # NOQA
