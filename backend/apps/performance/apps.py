from django.apps import AppConfig


class PerformanceConfig(AppConfig):
    name = "apps.performance"
    label = "performance"

    def ready(self):
        from . import checks  # noqa: F401  (registers performance.E001)
