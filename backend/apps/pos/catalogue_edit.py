"""
pos.catalogue_edit
~~~~~~~~~~~~~~~~~~
Fix a catalogue product from the counter: name, regular price, shelf count.

These are catalogue changes — the website shows the same name and price — so
each one is written to the audit log with who did it. Stock is never
overwritten: the difference to the count staff typed goes through
``inventory.services.adjust_stock`` with a reason, so the stock ledger still
explains every unit.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction

from audit.models import ActorType, AuditAction
from audit.services.activity_logger import log_activity
from core.exceptions import AuroraBaseException
from core.logging import get_logger

logger = get_logger(__name__)


class CatalogueEditError(Exception):
    """A change the counter must be told about in plain words."""


def _actor(staff):
    return ActorType.ADMIN if getattr(staff, "role", "") == "admin" else ActorType.STAFF


def _first_message(exc: DjangoValidationError) -> str:
    if hasattr(exc, "message_dict"):
        for messages in exc.message_dict.values():
            if messages:
                return str(messages[0])
    return "; ".join(str(m) for m in getattr(exc, "messages", [])) or "Invalid value."


@transaction.atomic
def edit_variant(
    *,
    variant_id,
    staff,
    product_name: str | None = None,
    price: Decimal | None = None,
    on_hand: int | None = None,
    stock_reason: str = "",
):
    from apps.catalog.models import ProductVariant
    from apps.inventory.models import WarehouseStock
    from apps.inventory.selectors import get_default_warehouse
    from apps.inventory.services import adjust_stock

    try:
        variant = ProductVariant.objects.select_for_update().select_related("product").get(pk=variant_id)
    except ProductVariant.DoesNotExist:
        raise CatalogueEditError("Product not found.")
    product = variant.product

    if product_name is not None:
        name = product_name.strip()
        if not name:
            raise CatalogueEditError("The name can't be empty.")
        if name != product.name:
            old = product.name
            product.name = name
            product.save(update_fields=["name", "updated_at"])
            log_activity(
                user=staff, actor_type=_actor(staff), action=AuditAction.UPDATE,
                entity_type="product", entity_id=str(product.id),
                description=f"Renamed '{old}' to '{name}' from the POS",
                metadata={"old_name": old, "new_name": name, "source": "pos"},
            )

    if price is not None:
        price = Decimal(price).quantize(Decimal("0.01"))
        if price != variant.price:
            old_price = variant.price
            variant.price = price
            try:
                variant.full_clean(exclude=["barcode"])
            except DjangoValidationError as exc:
                # Most likely: a running offer price that is no longer below the new price.
                raise CatalogueEditError(_first_message(exc))
            variant.save(update_fields=["price", "updated_at"])
            log_activity(
                user=staff, actor_type=_actor(staff), action=AuditAction.UPDATE,
                entity_type="product_price", entity_id=str(variant.id),
                description=f"Price of {variant.sku} changed {old_price} → {price} from the POS",
                metadata={"sku": variant.sku, "old_price": str(old_price), "new_price": str(price), "source": "pos"},
            )

    if on_hand is not None:
        warehouse = get_default_warehouse()
        if warehouse is None:
            raise CatalogueEditError("No default warehouse is set up, so stock can't be changed here.")
        record = WarehouseStock.objects.filter(variant=variant, warehouse=warehouse).first()
        current = record.on_hand if record else 0
        reserved = record.reserved if record else 0
        delta = int(on_hand) - current
        if delta:
            reason = (stock_reason or "").strip()
            if not reason:
                raise CatalogueEditError("Say why the stock count is changing (e.g. recount, damaged).")
            if int(on_hand) < reserved:
                raise CatalogueEditError(
                    f"{reserved} of these are held for open orders — the count can't go below that."
                )
            try:
                adjust_stock(
                    variant_id=variant.id, warehouse_id=warehouse.id, quantity_delta=delta,
                    reason=f"POS edit: {reason}", created_by=staff,
                )
            except AuroraBaseException as exc:
                raise CatalogueEditError(getattr(exc, "message", str(exc)))

    logger.info("pos_catalogue_edited", variant_id=str(variant.id), staff=getattr(staff, "id", None),
                name=product_name is not None, price=price is not None, stock=on_hand is not None)
    variant.refresh_from_db()
    return variant
