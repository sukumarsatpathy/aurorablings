from django.apps import AppConfig


class PersonalisationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.personalisation"
    verbose_name = "Photo personalisation"

    def ready(self):
        from apps.personalisation import signals  # noqa: F401
