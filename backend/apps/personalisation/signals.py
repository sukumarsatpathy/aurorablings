"""
Order lifecycle hooks — channel-neutral, so website and POS orders behave the same.

  paid (or processing)     → create the photo request + send the link
  delivered / completed    → delete every photo straight away
  cancelled / refunded     → cancel the link and delete the photos

Never lets a failure here break saving an order.
"""

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

import structlog

logger = structlog.get_logger(__name__)

CREATE_ON = {"paid", "processing"}
DELETE_ON = {"delivered", "completed"}
REVOKE_ON = {"cancelled", "refunded"}


@receiver(post_save, sender="orders.Order", dispatch_uid="personalisation_order_lifecycle")
def order_lifecycle(sender, instance, created, **kwargs):
    status = str(getattr(instance, "status", "") or "")
    if status not in CREATE_ON | DELETE_ON | REVOKE_ON:
        return
    order_id = instance.pk
    transaction.on_commit(lambda: _handle(order_id, status))


def _handle(order_id, status):
    from apps.orders.models import Order

    from . import services
    from .models import PhotoRequest, RequestStatus

    try:
        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            return
        req = PhotoRequest.objects.filter(order=order).first()
        if status in CREATE_ON:
            if req is None:
                services.create_request_for_order(order)
        elif status in DELETE_ON:
            if req is not None and not req.photos_deleted_at:
                services.delete_photos(req, reason=f"order {status}")
        elif status in REVOKE_ON:
            if req is not None and not req.photos_deleted_at:
                services.delete_photos(req, reason=f"order {status}", final_status=RequestStatus.REVOKED)
    except Exception:
        logger.warning("personalisation_order_hook_failed", order_id=str(order_id), status=status, exc_info=True)
