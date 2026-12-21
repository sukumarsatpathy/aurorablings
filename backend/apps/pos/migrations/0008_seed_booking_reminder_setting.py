"""Seed the switch for booking balance-due reminder emails (on by default)."""

from django.db import migrations

ROW = {
    "key": "booking_reminders_enabled",
    "value": "true",
    "value_type": "boolean",
    "category": "general",
    "label": "POS bookings: email balance-due reminders",
    "description": (
        "Emails customers with an advance booking 2 days before the due date, on the due date, "
        "and the day after if still unpaid. Only for bookings with a customer email."
    ),
    "is_public": False,
    "is_editable": True,
}


def seed(apps, schema_editor):
    AppSetting = apps.get_model("features", "AppSetting")
    AppSetting.objects.get_or_create(key=ROW["key"], defaults=ROW)


class Migration(migrations.Migration):
    dependencies = [
        ("pos", "0007_booking_reminders"),
        ("features", "0006_seed_clarity_tracking_settings"),
    ]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
