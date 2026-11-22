"""
Put the counter back on Razorpay dynamic QR.

Every counter sale gets its own single-use QR for the exact balance, with the
order number in its description and notes, confirmed by the signed webhook.
The Paytm Soundbox flow stays available: set ``pos_upi_provider`` to ``paytm``.

Reversible: rolling back sets the setting to ``paytm`` again.
"""

from django.db import migrations

KEY = "pos_upi_provider"
DESCRIPTION = (
    "'razorpay' (default) = a Razorpay dynamic QR for each sale, for the exact balance, "
    "with the order number in the note, confirmed by webhook. 'paytm' = customers pay "
    "the shop's Paytm merchant UPI (Soundbox announces it) and staff confirm with the "
    "UPI reference. The website always uses Razorpay regardless of this."
)


def _set(apps, value, description=None):
    AppSetting = apps.get_model("features", "AppSetting")
    defaults = {"value": value}
    if description:
        defaults["description"] = description
    updated = AppSetting.objects.filter(key=KEY).update(**defaults)
    if not updated:
        AppSetting.objects.create(
            key=KEY, value=value, value_type="string", category="general",
            label="POS: UPI provider at the counter", description=description or "",
            is_public=False, is_editable=True,
        )
    # get_setting() reads through the cache; drop the stale value so the till
    # switches on the next sale rather than when the cache entry expires.
    try:
        from apps.features import cache as feature_cache
        feature_cache.delete_setting_cache(KEY)
    except Exception:  # noqa: BLE001 - a cold cache is fine; never fail a deploy over it
        pass


def forwards(apps, schema_editor):
    _set(apps, "razorpay", DESCRIPTION)


def backwards(apps, schema_editor):
    _set(apps, "paytm")


class Migration(migrations.Migration):
    dependencies = [
        ("pos", "0003_quick_items_and_expenses"),
        ("features", "0006_seed_clarity_tracking_settings"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
