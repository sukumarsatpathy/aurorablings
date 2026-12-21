"""Seed the hamper delivery-date lead time (public: the checkout date picker reads it)."""

from django.db import migrations

ROW = {
    "key": "hamper_min_delivery_days",
    "value": "2",
    "value_type": "integer",
    "category": "general",
    "label": "Hampers: earliest delivery date (days from today)",
    "description": (
        "Website hamper orders ask the customer for a preferred delivery (or pickup) date. "
        "This is how many days ahead the earliest choice is. The exact time is confirmed by "
        "call / WhatsApp before dispatch."
    ),
    "is_public": True,
    "is_editable": True,
}


def seed(apps, schema_editor):
    AppSetting = apps.get_model("features", "AppSetting")
    AppSetting.objects.get_or_create(key=ROW["key"], defaults=ROW)


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0017_order_requested_delivery_date"),
        ("features", "0006_seed_clarity_tracking_settings"),
    ]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
