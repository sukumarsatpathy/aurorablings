"""
pos.sales
~~~~~~~~~

Past sales as rows for the till: the Orders list and a customer's purchases show
the same thing, so they are built in one place. Read-only.
"""

from __future__ import annotations

from django.db.models import Count, OuterRef, Subquery, Sum
from django.utils import timezone

from apps.orders.models import OrderItem, OrderStatus


def _items(order) -> list[dict]:
    from apps.catalog.media import photo_for_variant
    from core.media import build_media_url

    out = []
    for item in order.items.all():
        photo = photo_for_variant(item.variant) if item.variant_id else None
        image = build_media_url(photo.image_small or photo.image) if photo else (
            (item.product_snapshot or {}).get("image_url") or None
        )
        out.append({
            "name": item.product_name or item.sku,
            "variant": item.variant_name or "",
            "quantity": item.quantity,
            "image": image,
        })
    return out


def sale_rows(qs, *, limit: int, offset: int = 0, with_items: bool = False) -> tuple[list[dict], bool]:
    """Newest first, one page. Returns the rows and whether there are more."""
    from apps.invoices.services.invoice_service import InvoiceService
    from apps.payments.models import TenderStatus
    from apps.pos.models import POSReceiptPrint
    from apps.pos.receipts import _tender_label

    qs = qs.select_related("user", "pos_terminal", "created_by_staff").prefetch_related("tenders")
    if with_items:
        qs = qs.prefetch_related(
            "items__variant__attribute_values",
            "items__variant__product__media__attribute_values",
        )
    page = list(
        # Subqueries, not joins: summing items and counting prints in one
        # join would multiply each by the other.
        qs.annotate(
            item_qty=Subquery(
                OrderItem.objects.filter(order=OuterRef("pk")).values("order")
                .annotate(n=Sum("quantity")).values("n")[:1]
            ),
            print_count=Subquery(
                POSReceiptPrint.objects.filter(order=OuterRef("pk")).values("order")
                .annotate(n=Count("id")).values("n")[:1]
            ),
        )
        .order_by("-created_at")[offset:offset + limit + 1]
    )
    rows = []
    for o in page[:limit]:
        user = o.user if o.user_id else None
        tenders = [
            {"label": _tender_label(t.method, t.provider).replace("Paid by ", "").replace("Paid ", ""),
             "amount": str(t.amount_applied)}
            for t in o.tenders.all() if t.status == TenderStatus.CAPTURED
        ]
        rows.append({
            "id": str(o.id),
            "order_number": o.order_number,
            "channel": o.channel,
            "status": o.status,
            "status_label": o.get_status_display(),
            "payment_status": o.payment_status,
            "payment_method": o.payment_method,
            "fulfilment_type": o.fulfilment_type,
            "created_at": o.created_at,
            "time": timezone.localtime(o.created_at).strftime("%d-%m %I:%M %p"),
            "customer_name": (o.contact_name or (user.get_full_name() if user else "")
                              or (o.shipping_address or {}).get("full_name", "")),
            "customer_phone": o.contact_phone or (getattr(user, "phone", "") if user else ""),
            "item_qty": o.item_qty or 0,
            "grand_total": str(o.grand_total),
            "tenders": tenders,
            "terminal": o.pos_terminal.code if o.pos_terminal_id else "",
            "cashier": (o.created_by_staff.first_name if o.created_by_staff_id else ""),
            "print_count": o.print_count or 0,
            "printable": o.status != OrderStatus.CANCELLED,
            "invoice_url": InvoiceService.build_public_invoice_url(order_id=str(o.id)),
            **({"items": _items(o)} if with_items else {}),
        })
    return rows, len(page) > limit
