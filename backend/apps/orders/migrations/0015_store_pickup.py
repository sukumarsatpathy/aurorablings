"""
Store pickup: a third fulfilment type, the "ready for pickup" timestamp, and the
admin switch (on by default) for offering it at checkout and in the POS.
"""

from django.db import migrations, models


ROW = {
    "key": "checkout_store_pickup_enabled",
    "value": "true",
    "value_type": "boolean",
    "category": "shipping",
    "label": "Checkout: allow pick up from store",
    "description": (
        "Offers \"Pick up from store\" at website checkout and \"Collect later\" in the POS. "
        "No shipping is charged and no courier is booked. Set to false to hide it."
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
        ("orders", "0014_seed_guest_checkout_setting"),
        ("features", "0006_seed_clarity_tracking_settings"),
    ]

    operations = [
        migrations.AlterField(
            model_name="order",
            name="fulfilment_type",
            field=models.CharField(
                choices=[
                    ("ship", "Ship to customer"),
                    ("carry_away", "Carried away from counter"),
                    ("pickup", "Pick up from store"),
                ],
                db_index=True, default="ship", max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="order",
            name="ready_for_pickup_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(seed, noop),
    ]
