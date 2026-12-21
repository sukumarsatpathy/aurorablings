"""
Seed the switch for hampers (website + POS).

Off by default. While it is off the storefront and the till show no hamper
features, so templates can be set up in admin before launch.
"""

from django.db import migrations


ROW = {
    "key": "hampers_enabled",
    "value": "false",
    "value_type": "boolean",
    "category": "general",
    "label": "Hampers: enable hamper boxes",
    "description": (
        "Shows hamper boxes on the website and in the POS, and lets customers pack "
        "items into them. Set up boxes in Admin → Hamper Boxes first. Set to false to "
        "hide hampers again; carts and orders that already contain hampers are unaffected."
    ),
    "is_public": True,
    "is_editable": True,
}


def seed(apps, schema_editor):
    AppSetting = apps.get_model("features", "AppSetting")
    AppSetting.objects.get_or_create(key=ROW["key"], defaults=ROW)


def noop(apps, schema_editor):
    return


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0021_hampertemplate_hamperslot"),
        ("features", "0006_seed_clarity_tracking_settings"),
    ]

    operations = [
        migrations.RunPython(seed, noop),
    ]
