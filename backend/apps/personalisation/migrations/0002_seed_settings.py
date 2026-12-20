"""Admin-editable settings for photo personalisation (create-only; edits survive)."""

from django.db import migrations

ROWS = [
    {
        "key": "personalisation_link_days", "value": "7", "value_type": "integer", "category": "general",
        "label": "Photo upload link: days valid",
        "description": "How long a customer's photo upload link works. Staff can extend or renew a link.",
    },
    {
        "key": "personalisation_ready_cutoff", "value": "12:00", "value_type": "string", "category": "general",
        "label": "Photo orders: cutoff time (HH:MM)",
        "description": "Photos received before this time are ready on the morning slot; after it, the evening slot.",
    },
    {
        "key": "personalisation_ready_morning", "value": "11:00", "value_type": "string", "category": "general",
        "label": "Photo orders: morning ready time (HH:MM)", "description": "",
    },
    {
        "key": "personalisation_ready_evening", "value": "17:00", "value_type": "string", "category": "general",
        "label": "Photo orders: evening ready time (HH:MM)", "description": "",
    },
    {
        "key": "personalisation_reminder_hours", "value": "48", "value_type": "integer", "category": "general",
        "label": "Photo orders: reminder after (hours)",
        "description": "One reminder email if the customer hasn't submitted photos. 0 turns reminders off.",
    },
]


def seed(apps, schema_editor):
    AppSetting = apps.get_model("features", "AppSetting")
    for row in ROWS:
        AppSetting.objects.get_or_create(key=row["key"], defaults={**row, "is_public": False, "is_editable": True})


def noop(apps, schema_editor):
    return


class Migration(migrations.Migration):
    dependencies = [
        ("personalisation", "0001_initial"),
        ("features", "0006_seed_clarity_tracking_settings"),
    ]
    operations = [migrations.RunPython(seed, noop)]
