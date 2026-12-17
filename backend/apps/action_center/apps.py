from django.apps import AppConfig


class ActionCenterConfig(AppConfig):
    """N6 (27 Oct 2026): the RM Daily Action Center's read-only cards (Rev 2.1 design). No models,
    no migrations, no writes: it only reads existing rows through existing functions."""

    name = "apps.action_center"
    label = "action_center"
