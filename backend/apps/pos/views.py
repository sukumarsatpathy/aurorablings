"""
pos.views
~~~~~~~~~

Staff-only endpoints for the counter.

Every one of these is behind ``IsStaffOrAdmin``. The counter tablet is not a
trusted device: it says how much cash it took and which order it took it for,
and the server decides everything else.
"""

from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import ProtectedError

from apps.accounts.models import UserRole
from apps.accounts.permissions import IsStaffOrAdmin
from apps.orders.models import Order
from apps.payments.tender_service import TenderError
from apps.pos import services
from apps.pos.models import POSShift, POSTerminal, ShiftStatus
from apps.pos.serializers import (
    CashMovementCreateSerializer,
    ManualDiscountSerializer,
    POSOrderCreateSerializer,
    POSQuoteSerializer,
    VoidSaleSerializer,
    CashTenderSerializer,
    UpiTenderSerializer,
    CloseShiftSerializer,
    OpenShiftSerializer,
    POSShiftSerializer,
    POSTerminalSerializer,
    POSTerminalWriteSerializer,
)


def _bad(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"detail": str(message)}, status=code)


def _sale_lines(validated_items) -> list[dict]:
    """
    Catalogue lines exactly as before ({variant_id, quantity}); quick-item lines
    as {quick_item_id, quantity}. Still no price — the server has it.
    """
    lines = []
    for i in validated_items:
        if i.get("quick_item_id"):
            line = {"quick_item_id": str(i["quick_item_id"]), "quantity": i["quantity"]}
        else:
            line = {"variant_id": str(i["variant_id"]), "quantity": i["quantity"]}
        if i.get("price") is not None:
            # A price for this sale only — checked and applied by order_service.
            line["price"] = str(i["price"])
            line["price_reason"] = i.get("price_reason") or ""
        lines.append(line)
    return lines


def _sale_hampers(validated_hampers) -> list[dict]:
    """Hampers as the order pipeline takes them; refused while hampers are switched off."""
    if not validated_hampers:
        return []
    from apps.catalog.hampers import hampers_enabled
    if not hampers_enabled():
        raise ValueError("Hampers are switched off in settings.")
    return [
        {
            "template_id": str(h["template_id"]),
            "gift_message": h.get("gift_message", ""),
            "items": [{"variant_id": str(i["variant_id"]), "quantity": i["quantity"]} for i in h["items"]],
        }
        for h in validated_hampers
    ]


def _category_ids(category) -> list[str]:
    ids, seen = [], set()
    node = category
    while node is not None and node.id not in seen and len(ids) < 10:
        ids.append(str(node.id))
        seen.add(node.id)
        node = node.parent
    return ids


def _is_admin(user) -> bool:
    """Staff run the counter; only an admin changes what the counters are."""
    return getattr(user, "role", None) == UserRole.ADMIN


class TerminalListView(APIView):
    """
    List terminals, and create one.

    The counter calls this with no parameters and must keep getting active
    terminals only — an inactive till appearing in the shift gate is how a shift
    gets opened on a counter nobody is standing at. The settings screen asks for
    everything with ``?include_inactive=true``, which is admin-only, as is
    creating a terminal.
    """

    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        terminals = POSTerminal.objects.all()
        include_inactive = str(request.query_params.get("include_inactive", "")).lower() in (
            "1", "true", "yes",
        )
        if not (include_inactive and _is_admin(request.user)):
            terminals = terminals.filter(is_active=True)
        terminals = terminals.prefetch_related("shifts", "orders")
        return Response(POSTerminalSerializer(terminals, many=True).data)

    def post(self, request):
        if not _is_admin(request.user):
            return _bad("Only an admin can add a terminal.", status.HTTP_403_FORBIDDEN)

        payload = POSTerminalWriteSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        terminal = payload.save()
        return Response(POSTerminalSerializer(terminal).data, status=status.HTTP_201_CREATED)


class TerminalDetailView(APIView):
    """
    Read, edit, deactivate or delete a single terminal. Writes are admin-only.

    Two refusals worth knowing about, both 409:

    * A terminal with an open shift cannot be deactivated or deleted. There is
      counted cash in that drawer; it gets closed first.
    * A terminal that has ever traded cannot be deleted. Shifts ``PROTECT`` it
      and orders would go ``SET_NULL``, quietly detaching sales from the till
      that rang them up. Deactivating hides it from the counter and keeps the
      history intact, which is what deleting was meant to achieve anyway.
    """

    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def _get(self, terminal_id):
        try:
            return POSTerminal.objects.get(pk=terminal_id)
        except POSTerminal.DoesNotExist:
            return None

    def get(self, request, terminal_id):
        terminal = self._get(terminal_id)
        if terminal is None:
            return _bad("Unknown terminal.", status.HTTP_404_NOT_FOUND)
        return Response(POSTerminalSerializer(terminal).data)

    def patch(self, request, terminal_id):
        if not _is_admin(request.user):
            return _bad("Only an admin can edit a terminal.", status.HTTP_403_FORBIDDEN)

        terminal = self._get(terminal_id)
        if terminal is None:
            return _bad("Unknown terminal.", status.HTTP_404_NOT_FOUND)

        payload = POSTerminalWriteSerializer(terminal, data=request.data, partial=True)
        payload.is_valid(raise_exception=True)

        deactivating = payload.validated_data.get("is_active") is False and terminal.is_active
        if deactivating and terminal.shifts.filter(status=ShiftStatus.OPEN).exists():
            return _bad(
                "This terminal has an open shift. Close the shift before deactivating it.",
                status.HTTP_409_CONFLICT,
            )

        terminal = payload.save()
        return Response(POSTerminalSerializer(terminal).data)

    def delete(self, request, terminal_id):
        if not _is_admin(request.user):
            return _bad("Only an admin can delete a terminal.", status.HTTP_403_FORBIDDEN)

        terminal = self._get(terminal_id)
        if terminal is None:
            return _bad("Unknown terminal.", status.HTTP_404_NOT_FOUND)

        if terminal.shifts.exists() or terminal.orders.exists():
            return _bad(
                "This terminal has trading history and cannot be deleted. "
                "Deactivate it instead — it disappears from the counter and the "
                "shifts and sales stay attached to it.",
                status.HTTP_409_CONFLICT,
            )

        try:
            terminal.delete()
        except ProtectedError:
            return _bad(
                "This terminal is referenced by other records and cannot be deleted. "
                "Deactivate it instead.",
                status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class CurrentShiftView(APIView):
    """The open shift for a terminal, or for this staff member across terminals."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        shifts = POSShift.objects.filter(status=ShiftStatus.OPEN).select_related("terminal")
        terminal_id = request.query_params.get("terminal")
        if terminal_id:
            shifts = shifts.filter(terminal_id=terminal_id)
        shift = shifts.first()
        if not shift:
            return Response({"shift": None})
        return Response({"shift": POSShiftSerializer(shift).data})


class OpenShiftView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request):
        payload = OpenShiftSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        try:
            terminal = POSTerminal.objects.get(pk=payload.validated_data["terminal"], is_active=True)
        except POSTerminal.DoesNotExist:
            return _bad("Unknown or inactive terminal.", status.HTTP_404_NOT_FOUND)

        try:
            shift = services.open_shift(
                terminal=terminal,
                staff=request.user,
                opening_float=payload.validated_data["opening_float"],
            )
        except services.ShiftError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)

        return Response(POSShiftSerializer(shift).data, status=status.HTTP_201_CREATED)


class ShiftDetailView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request, shift_id):
        try:
            shift = POSShift.objects.select_related("terminal").get(pk=shift_id)
        except POSShift.DoesNotExist:
            return _bad("Shift not found.", status.HTTP_404_NOT_FOUND)
        return Response(POSShiftSerializer(shift).data)


class CloseShiftView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, shift_id):
        payload = CloseShiftSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        try:
            shift = POSShift.objects.select_related("terminal").get(pk=shift_id)
        except POSShift.DoesNotExist:
            return _bad("Shift not found.", status.HTTP_404_NOT_FOUND)

        try:
            shift = services.close_shift(
                shift=shift,
                staff=request.user,
                counted_cash=payload.validated_data["counted_cash"],
                note=payload.validated_data.get("note", ""),
                force=payload.validated_data["force"],
            )
        except services.ShiftError as exc:
            # 409, not 400: the request is well-formed, the drawer just isn't ready.
            return _bad(exc, status.HTTP_409_CONFLICT)

        return Response(POSShiftSerializer(shift).data)


class CashMovementView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, shift_id):
        payload = CashMovementCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        try:
            shift = POSShift.objects.get(pk=shift_id)
        except POSShift.DoesNotExist:
            return _bad("Shift not found.", status.HTTP_404_NOT_FOUND)

        order = None
        if payload.validated_data.get("order"):
            order = Order.objects.filter(pk=payload.validated_data["order"]).first()

        try:
            movement = services.record_cash_movement(
                shift=shift,
                movement_type=payload.validated_data["movement_type"],
                amount=payload.validated_data["amount"],
                reason=payload.validated_data["reason"],
                staff=request.user,
                order=order,
            )
        except services.ShiftError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)

        return Response(
            {"id": str(movement.id), "expected_cash_now": str(services.expected_cash(shift))},
            status=status.HTTP_201_CREATED,
        )


class CashTenderView(APIView):
    """Take cash for one leg of a sale."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, shift_id):
        payload = CashTenderSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        try:
            shift = POSShift.objects.get(pk=shift_id)
        except POSShift.DoesNotExist:
            return _bad("Shift not found.", status.HTTP_404_NOT_FOUND)

        try:
            order = Order.objects.get(pk=payload.validated_data["order"])
        except Order.DoesNotExist:
            return _bad("Order not found.", status.HTTP_404_NOT_FOUND)

        try:
            tender = services.take_cash_tender(
                order=order,
                shift=shift,
                staff=request.user,
                amount_applied=payload.validated_data["amount_applied"],
                cash_received=payload.validated_data.get("cash_received"),
            )
        except (services.ShiftError, TenderError) as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)

        order.refresh_from_db()
        from apps.payments import tender_service

        return Response(
            {
                "tender_id": str(tender.id),
                "amount_applied": str(tender.amount_applied),
                "cash_received": str(tender.cash_received),
                "change_given": str(tender.change_given),
                "order_payment_status": order.payment_status,
                "balance_due": str(tender_service.balance_due(order)),
                "expected_cash_now": str(services.expected_cash(shift)),
            },
            status=status.HTTP_201_CREATED,
        )


class UpiTenderView(APIView):
    """
    Confirm a UPI payment taken on the shop's Paytm merchant account.

    Paytm's Soundbox has no callback into this system, so this is the one place
    a person, not a webhook, marks UPI as received. It is staff-only, bound to an
    open shift, credits only the outstanding balance, and needs the UPI reference.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, shift_id):
        payload = UpiTenderSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        try:
            shift = POSShift.objects.get(pk=shift_id)
        except POSShift.DoesNotExist:
            return _bad("Shift not found.", status.HTTP_404_NOT_FOUND)

        try:
            order = Order.objects.get(pk=payload.validated_data["order"])
        except Order.DoesNotExist:
            return _bad("Order not found.", status.HTTP_404_NOT_FOUND)

        try:
            tender = services.take_upi_tender(
                order=order,
                shift=shift,
                staff=request.user,
                reference=payload.validated_data["reference"],
                provider=payload.validated_data.get("provider") or "paytm",
                amount=payload.validated_data.get("amount"),
            )
        except (services.ShiftError, TenderError) as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)

        order.refresh_from_db()
        from apps.payments import tender_service

        return Response(
            {
                "tender_id": str(tender.id),
                "amount_applied": str(tender.amount_applied),
                "reference": (tender.raw or {}).get("upi_reference", ""),
                "order_payment_status": order.payment_status,
                "balance_due": str(tender_service.balance_due(order)),
            },
            status=status.HTTP_201_CREATED,
        )


class PartPaidOrderListView(APIView):
    """
    Sales holding cash that were never completed.

    Belongs on the counter screen permanently, not behind a menu — this is the
    list that stops a shift closing on money nobody can account for.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.payments import tender_service

        orders = services.part_paid_orders(
            terminal=request.query_params.get("terminal") or None,
            shift=request.query_params.get("shift") or None,
        )
        return Response([
            {
                "id": str(o.id),
                "order_number": o.order_number,
                "grand_total": str(o.grand_total),
                "amount_paid": str(tender_service.amount_paid(o)),
                "balance_due": str(tender_service.balance_due(o)),
                "terminal": o.pos_terminal.code if o.pos_terminal else None,
                "contact_name": o.contact_name,
                "contact_phone": o.contact_phone,
                "created_at": o.created_at,
            }
            for o in orders
        ])


class VoidSaleView(APIView):
    """Abandon a part-paid sale and take the cash back out of the drawer."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, order_id):
        payload = VoidSaleSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        try:
            order = Order.objects.get(pk=order_id)
        except Order.DoesNotExist:
            return _bad("Order not found.", status.HTTP_404_NOT_FOUND)

        try:
            order = services.void_sale(
                order=order, staff=request.user, reason=payload.validated_data["reason"],
            )
        except services.ShiftError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)
        except Exception as exc:  # ConflictError from the order state machine
            return _bad(exc, status.HTTP_409_CONFLICT)

        upi_to_refund = getattr(order, "paytm_upi_to_refund", None)
        phonepe_to_refund = getattr(order, "phonepe_upi_to_refund", None)
        return Response({
            "order_number": order.order_number,
            "status": order.status,
            "payment_status": order.payment_status,
            # Non-zero means UPI was received on Paytm for this sale and has to be
            # refunded to the customer from the Paytm for Business app.
            "paytm_upi_to_refund": str(upi_to_refund) if upi_to_refund else "0.00",
            # Same, for UPI received on the PhonePe QR (refund from PhonePe Business).
            "phonepe_upi_to_refund": str(phonepe_to_refund) if phonepe_to_refund else "0.00",
            # Put back on the customer's open advance, ready for another bill.
            "advance_returned": str(getattr(order, "advance_returned", "0.00")),
        })


class UpiCollectionView(APIView):
    """
    Raise a dynamic QR for the outstanding balance on a sale.

    The request body carries no amount. On a split sale the customer has already
    paid part in cash, and a QR for the total would charge them twice — so the
    amount comes from the ledger, here, on the server.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, order_id):
        from apps.pos import collection_service

        try:
            order = Order.objects.get(pk=order_id)
        except Order.DoesNotExist:
            return _bad("Order not found.", status.HTTP_404_NOT_FOUND)

        # Regenerating: close the old QR first, so an expired code and its
        # replacement can never both be paid.
        previous = request.data.get("replaces")
        if previous:
            collection_service.cancel_collection(transaction_id=previous)

        shift = None
        if request.data.get("shift"):
            shift = POSShift.objects.filter(pk=request.data["shift"], status=ShiftStatus.OPEN).first()

        try:
            payload = collection_service.create_upi_collection(
                order=order, staff=request.user, shift=shift,
                # An advance: a QR for part of the balance. Omitted = the balance.
                amount=request.data.get("amount") or None,
            )
        except collection_service.CollectionError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)

        return Response(payload, status=status.HTTP_201_CREATED)


class PaymentStateView(APIView):
    """
    What the counter polls while the customer is scanning.

    Reads the tender ledger. It deliberately does not ask Razorpay whether the
    customer paid — only a signature-verified webhook may turn this till green.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request, order_id):
        from apps.pos import collection_service

        try:
            order = Order.objects.get(pk=order_id)
        except Order.DoesNotExist:
            return _bad("Order not found.", status.HTTP_404_NOT_FOUND)

        return Response(collection_service.payment_state(order=order))


class ShiftSummaryView(APIView):
    """The close-out figures: what was traded, by tender, and what the drawer owes."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request, shift_id):
        try:
            shift = POSShift.objects.select_related("terminal").get(pk=shift_id)
        except POSShift.DoesNotExist:
            return _bad("Shift not found.", status.HTTP_404_NOT_FOUND)
        return Response(services.shift_summary(shift))


class ShiftHistoryView(APIView):
    """Recent shifts, newest first. Filterable by terminal."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        shifts = POSShift.objects.select_related("terminal").order_by("-opened_at")
        if request.query_params.get("terminal"):
            shifts = shifts.filter(terminal_id=request.query_params["terminal"])
        if request.query_params.get("status"):
            shifts = shifts.filter(status=request.query_params["status"])

        try:
            limit = min(int(request.query_params.get("limit", 30)), 100)
        except (TypeError, ValueError):
            limit = 30

        return Response(POSShiftSerializer(shifts[:limit], many=True).data)


class POSQuoteView(APIView):
    """Price a cart without creating anything."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request):
        from apps.pos import order_service

        payload = POSQuoteSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        items = _sale_lines(payload.validated_data["items"])
        try:
            hampers = _sale_hampers(payload.validated_data.get("hampers"))
            return Response(order_service.quote(
                items=items,
                hampers=hampers,
                staff=request.user,
                coupon_code=payload.validated_data.get("coupon_code", ""),
                fulfilment_type=payload.validated_data["fulfilment_type"],
            ))
        except Exception as exc:  # pricing/stock validation errors
            return _bad(exc)


def _approver(data, user):
    """
    Whose authority a discount past the staff limit rests on: the admin signed
    in, or a manager who typed their own login at the till. None for staff alone.
    """
    from apps.pos import order_service

    if data.get("approver_email") and data.get("approver_password"):
        approver = order_service.authenticate_approver(
            email=data["approver_email"], password=data["approver_password"],
        )
        if approver is None:
            raise order_service.POSOrderError("The manager's email or password is not right.")
        return approver
    return user if _is_admin(user) else None


class DiscountApprovalView(APIView):
    """
    POST /pos/discount-approval/ {approver_email, approver_password}

    Checks a manager's login while they are still at the till. It grants
    nothing: the same login is checked again when the sale is created.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]
    MAX_FAILURES = 10

    def post(self, request):
        from django.core.cache import cache

        from apps.pos import order_service

        key = f"pos:approval-failures:{request.user.pk}"
        if (cache.get(key) or 0) >= self.MAX_FAILURES:
            return _bad("Too many wrong tries. Wait 15 minutes.", status.HTTP_429_TOO_MANY_REQUESTS)
        approver = order_service.authenticate_approver(
            email=str(request.data.get("approver_email") or ""),
            password=str(request.data.get("approver_password") or ""),
        )
        if approver is None:
            cache.set(key, (cache.get(key) or 0) + 1, 15 * 60)
            return _bad("The manager's email or password is not right.", status.HTTP_403_FORBIDDEN)
        cache.delete(key)
        return Response({"approved_by": approver.get_full_name() or approver.email})


class POSOrderCreateView(APIView):
    """Ring up a sale. Unpaid on creation — money is taken separately."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request):
        from apps.pos import advances, order_service

        payload = POSOrderCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        shift = POSShift.objects.filter(pk=data["shift"], status=ShiftStatus.OPEN).first()
        if shift is None:
            return _bad("No open shift with that id.", status.HTTP_409_CONFLICT)

        items = _sale_lines(data["items"])
        try:
            hampers = _sale_hampers(data.get("hampers"))
            approver = _approver(data, request.user)
            # One unit: a refused discount must not leave a full-price sale behind.
            with transaction.atomic():
                order = order_service.create_pos_order(
                    items=items,
                    hampers=hampers,
                    shift=shift,
                    staff=request.user,
                    approved_by=approver,
                    contact_name=data.get("contact_name", ""),
                    contact_phone=data.get("contact_phone", ""),
                    contact_email=data.get("contact_email", ""),
                    contact_date_of_birth=data.get("contact_date_of_birth"),
                    contact_anniversary_date=data.get("contact_anniversary_date"),
                    create_account=data.get("create_account", True),
                    coupon_code=data.get("coupon_code", ""),
                    fulfilment_type=data["fulfilment_type"],
                    shipping_address=data.get("shipping_address"),
                    notes=data.get("notes", ""),
                )
                bill = data.get("bill_discount")
                if bill:
                    order = order_service.apply_manual_discount(
                        order=order, percent=bill.get("percent"), amount=bill.get("amount"),
                        reason=bill["reason"], staff=request.user, approved_by=approver,
                    )
                # Last: once money is on a sale its price can't change.
                if data.get("advance"):
                    advances.apply_to_order(advance_id=data["advance"], order=order, staff=request.user)
                    order.refresh_from_db()
        except (order_service.POSOrderError, advances.AdvanceError) as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)
        except Exception as exc:  # stock/pricing failures from place_order
            return _bad(exc)

        return Response({
            "order_id": str(order.id),
            "order_number": order.order_number,
            "subtotal": str(order.subtotal),
            "discount_amount": str(order.discount_amount),
            "grand_total": str(order.grand_total),
            "fulfilment_type": order.fulfilment_type,
        }, status=status.HTTP_201_CREATED)


class ManualDiscountView(APIView):
    """
    Apply a staff discount.

    The ceiling is enforced in the service, not here and not in the tablet — a
    counter device is shared and unlocked, and this is the copy that counts.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, order_id):
        from apps.pos import order_service

        payload = ManualDiscountSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        try:
            order = Order.objects.get(pk=order_id)
        except Order.DoesNotExist:
            return _bad("Order not found.", status.HTTP_404_NOT_FOUND)

        approver = None
        if data.get("approver_email") and data.get("approver_password"):
            approver = order_service.authenticate_approver(
                email=data["approver_email"], password=data["approver_password"],
            )
            if approver is None:
                return _bad("Manager approval failed.", status.HTTP_403_FORBIDDEN)

        try:
            order = order_service.apply_manual_discount(
                order=order,
                percent=data.get("percent"),
                amount=data.get("amount"),
                reason=data["reason"],
                staff=request.user,
                approved_by=approver,
            )
        except order_service.POSOrderError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)

        return Response({
            "order_number": order.order_number,
            "manual_discount_amount": str(order.manual_discount_amount),
            "reason": order.manual_discount_reason,
            "approved": approver is not None,
            "grand_total": str(order.grand_total),
        })


def _available(variant) -> int:
    """
    Sellable units for a variant, matching ProductVariant.available_quantity.

    Warehouse rows win when any exist; the legacy `stock_quantity` column is the
    fallback for variants inventory has never touched. Reads the annotations set
    by CatalogueSearchView when present so a page of results is one query.
    """
    rows = getattr(variant, "wh_rows", None)
    if rows is None:
        return int(variant.available_quantity)
    if int(rows or 0) > 0:
        return int(getattr(variant, "wh_available", 0) or 0)
    return int(variant.stock_quantity or 0)


class CatalogueSearchView(APIView):
    """
    Variant-level search for the counter.

    The catalogue API searches products; a till needs the thing with a price and
    a stock count on it, which is the variant. Flat rows, one query, capped —
    a stall on 4G types a couple of characters and expects results, not a tree
    to expand.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    @staticmethod
    def _sellable_variants():
        from django.db.models import Count, Prefetch, Q, Sum

        from apps.catalog.models import ProductMedia, ProductVariant

        # Stock has two possible homes: WarehouseStock rows in the inventory app,
        # and the legacy `stock_quantity` column on the variant. The storefront
        # reads ProductVariant.available_quantity, which prefers the warehouse
        # rows and only falls back to the column. The till must use the same
        # source or it will call a fully stocked variant out of stock — the
        # column is a placeholder that stays at 0 once inventory is in use.
        # Annotated rather than read per row: a search returns up to 100 variants
        # and the property costs a query each.
        _active_wh = Q(stock_records__warehouse__is_active=True)
        variants = (
            ProductVariant.objects
            # deleted_at, not just is_active: soft-deleting a product stamps
            # deleted_at and leaves is_active True, so a product deleted in the
            # admin stayed sellable at the counter while being invisible
            # everywhere else — including to the person trying to work out why
            # the till was offering it.
            .filter(
                is_active=True,
                product__is_active=True,
                product__deleted_at__isnull=True,
            )
            .select_related("product__category__parent")
            # The product's photos with the options each one shows, fetched once
            # for the whole page; _thumbnail picks the variant's own.
            .prefetch_related(
                Prefetch(
                    "product__media",
                    queryset=ProductMedia.objects.order_by("-is_primary", "sort_order")
                    .prefetch_related("attribute_values"),
                    to_attr="pos_media",
                ),
                "attribute_values",
            )
            .annotate(
                wh_available=Sum("stock_records__available", filter=_active_wh),
                wh_rows=Count("stock_records", filter=_active_wh),
            )
        )
        return variants

    def get(self, request):
        from django.db.models import Q

        query = (request.query_params.get("q") or "").strip()
        variants = self._sellable_variants()

        # Restoring a cart after a refresh: the till knows which variants it had,
        # and needs today's price and stock for each rather than whatever it
        # remembered. Prices and stock are re-read here, never restored from the
        # browser.
        ids = [i for i in (request.query_params.get("ids") or "").split(",") if i.strip()]
        if ids:
            return Response(self._rows(variants.filter(id__in=ids[:100])))

        # Every sellable variant of one product — the cart's "switch variant".
        product_id = (request.query_params.get("product") or "").strip()
        if product_id:
            try:
                return Response(self._rows(variants.filter(product_id=product_id).order_by("sku")[:100]))
            except (ValueError, DjangoValidationError):
                return _bad("Unknown product.")

        if query:
            match = (
                Q(sku__icontains=query)
                | Q(name__icontains=query)
                | Q(product__name__icontains=query)
                # A label's barcode typed (or scanned) into the search box.
                | Q(barcode=query)
            )
            # A stock ID is an integer column, so `icontains` on it would ask
            # Postgres to compare an integer to a pattern and error. Only when
            # the whole query is digits does it become an exact match — and it
            # is OR'd in rather than replacing the text search, because "12" is
            # both a plausible stock number and part of a product name.
            if query.isdigit():
                try:
                    match |= Q(product__stock_id=int(query))
                except ValueError:  # pragma: no cover - isdigit already guards
                    pass
            variants = variants.filter(match)

        category = (request.query_params.get("category") or "").strip()
        if category:
            try:
                # A category shows what is in its sub-categories too.
                variants = variants.filter(
                    Q(product__category_id=category)
                    | Q(product__category__parent_id=category)
                    | Q(product__category__parent__parent_id=category)
                )
            except (ValueError, DjangoValidationError):
                return _bad("Unknown category.")

        try:
            limit = max(1, min(int(request.query_params.get("limit", 40)), 100))
            offset = max(0, int(request.query_params.get("offset", 0)))
        except (TypeError, ValueError):
            limit, offset = 40, 0

        # The id settles ties, so "show more" never repeats or skips a piece.
        return Response(self._rows(variants.order_by("product__name", "name", "id")[offset:offset + limit]))

    @staticmethod
    def _thumbnail(variant, request):
        """
        The photo of this variant, at the smallest generated size.

        The same rule as the website: the photo tagged with the variant's
        options, else the product's main photo. The small size is deliberate: a
        stall runs on 4G and a grid of full-size photographs will not load.
        """
        from apps.catalog.media import variant_photo
        from core.media import build_media_url

        media = getattr(variant.product, "pos_media", None) if variant.product_id else None
        photo = variant_photo(variant, media or [])
        return build_media_url(photo.image_small or photo.image, request=request) if photo else None

    def _rows(self, variants):
        request = self.request
        variants = list(variants)
        # Photo pieces are printed after the sale; the till won't let them be
        # "handed over". One query for the whole page of rows.
        from apps.personalisation.models import ProductPhotoTemplate

        photo_products = set(
            ProductPhotoTemplate.objects.filter(
                product_id__in={v.product_id for v in variants if v.product_id}, template__is_active=True,
            ).values_list("product_id", flat=True)
        )
        return [
            {
                "variant_id": str(v.id),
                "sku": v.sku,
                "barcode": v.barcode,
                "stock_id": v.product.stock_id if v.product_id else None,
                "product_name": v.product.name if v.product_id else "",
                "variant_name": v.name or "",
                "price": str(v.effective_price),
                "compare_at_price": str(v.compare_at_price) if v.compare_at_price else None,
                "stock": _available(v),
                "track_inventory": v.track_inventory,
                "low_stock": _available(v) <= v.low_stock_threshold,
                "image": self._thumbnail(v, request),
                "needs_photos": v.product_id in photo_products,
                # Marked "No discount at the counter": staff can't lower its price.
                "no_discount": bool(v.product_id and v.product.no_counter_discount),
                # The product's category and its parents — lets the till tell
                # which hamper slot a scanned piece can go into.
                "category_ids": _category_ids(v.product.category if v.product_id else None),
                "product_id": str(v.product_id) if v.product_id else None,
                # The regular price, when an offer is running (price above is the offer).
                "regular_price": str(v.price),
            }
            for v in variants
        ]


class ScanLookupView(CatalogueSearchView):
    """
    GET /api/v1/pos/scan/?code=10000123

    What the till calls when the scanner fires: one code in, one variant out,
    in the same row shape as the catalogue so the cart treats a scanned item
    exactly like a tapped one.

    Tried in order, first match wins:
      1. the variant's label barcode (what our printed labels carry);
      2. the SKU, exactly (a supplier tag, or someone typing it);
      3. the product's stock ID, but only when that product has a single
         sellable variant — a stock ID names a product, and guessing which
         colour the customer is holding is how the wrong piece gets billed.

    404 when nothing matches, so the till can play the error tone rather than
    adding something close.
    """

    def get(self, request):
        code = (request.query_params.get("code") or "").strip()
        if not code or len(code) > 100:
            return _bad("Scan a barcode.")

        variants = self._sellable_variants()

        hit = list(variants.filter(barcode=code)[:1])
        if not hit:
            hit = list(variants.filter(sku__iexact=code)[:2])
            if len(hit) > 1:  # SKUs are unique; iexact can still tie on case
                hit = [v for v in hit if v.sku == code][:1]
        if not hit and code.isdigit() and len(code) < 10:
            by_stock_id = list(variants.filter(product__stock_id=int(code))[:2])
            if len(by_stock_id) == 1:
                hit = by_stock_id
            elif len(by_stock_id) > 1:
                return Response(
                    {
                        "detail": f"Stock ID {code} has several variations — pick one from the list.",
                        "code": "ambiguous",
                    },
                    status=status.HTTP_409_CONFLICT,
                )

        if not hit:
            return Response(
                {"detail": f"No product has the code {code}.", "code": "not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(self._rows(hit)[0])


class CustomerLookupView(APIView):
    """
    Is this number already a customer?

    Phone is the identity at a counter, so this is the first thing staff do. It
    returns only what a staff member needs to greet someone correctly — name,
    whether an account exists, and how many past orders. Not an address book:
    anything more would make the till a customer-data export.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.accounts.customer_linking import find_customer, phone_digits
        from apps.orders.models import Order

        phone = (request.query_params.get("phone") or "").strip()
        if len(phone_digits(phone)) < 10:
            return _bad("Enter a full phone number.")

        match = find_customer(phone=phone, email=(request.query_params.get("email") or "").strip())

        # What was bought on this number, account or not. Most counter
        # customers give no email, so they have orders but no account.
        from apps.pos import customers
        past = customers.summary(customers.phone_key(phone))
        history = {k: past[k] for k in (
            "key", "name", "email", "orders", "spent", "last_order",
            # So a regular without an account is not asked again either.
            "date_of_birth", "anniversary_date",
        )}

        if match.conflict and match.user is None:
            return Response({
                "found": False,
                "conflict": True,
                "reason": match.reason,
                "history": history,
            })

        if match.user is None:
            return Response({"found": False, "conflict": False, "reason": match.reason, "history": history})

        user = match.user
        # Given on an earlier sale but never saved to the account.
        on_orders = past if past["account_id"] == str(user.id) else {}
        return Response({
            "found": True,
            "conflict": match.conflict,
            "reason": match.reason,
            "history": history,
            "customer": {
                "id": str(user.id),
                "name": user.get_full_name() or user.email,
                "email": user.email,
                "phone": user.phone,
                "orders": Order.objects.filter(user=user).count(),
                # Returned so staff can see a date is already on file rather
                # than asking a regular for their birthday every visit, and so
                # a wrong one can be corrected at the counter. Dates only —
                # this stays a greeting aid, not a customer export.
                "date_of_birth": (
                    user.date_of_birth.isoformat() if user.date_of_birth else on_orders.get("date_of_birth")
                ),
                "anniversary_date": (
                    user.anniversary_date.isoformat() if user.anniversary_date
                    else on_orders.get("anniversary_date")
                ),
            },
        })


class CustomerOccasionsView(APIView):
    """
    Set a known customer's birthday / anniversary from the counter.

    Only for a customer who already has an account. For a brand-new one the
    dates ride along on the sale (``POSOrderCreateSerializer``) and are copied
    across once the account exists, because at the moment staff type them there
    is nothing to attach them to.

    Staff-only, and deliberately narrow: two date fields, nothing else. A till
    that can edit arbitrary customer attributes is a data-integrity problem
    waiting for a busy Saturday.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def patch(self, request, user_id):
        from apps.accounts.models import User
        from apps.accounts.serializers import OccasionDateValidationMixin

        user = User.objects.filter(pk=user_id, role=UserRole.CUSTOMER, is_active=True).first()
        if user is None:
            return _bad("No such customer.", status.HTTP_404_NOT_FOUND)

        class _Payload(OccasionDateValidationMixin, serializers.Serializer):
            date_of_birth = serializers.DateField(required=False, allow_null=True)
            anniversary_date = serializers.DateField(required=False, allow_null=True)

        payload = _Payload(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        if not data:
            return _bad("Nothing to update.")

        for field, value in data.items():
            setattr(user, field, value)
        user.save(update_fields=list(data.keys()))

        return Response({
            "id": str(user.id),
            "date_of_birth": user.date_of_birth.isoformat() if user.date_of_birth else None,
            "anniversary_date": (
                user.anniversary_date.isoformat() if user.anniversary_date else None
            ),
        })


# ─────────────────────────────────────────────────────────────
#  Quick items — barcode-less pieces sold with a photo
# ─────────────────────────────────────────────────────────────

class QuickItemListView(APIView):
    """
    GET  /pos/quick-items/?q=&ids=&include_sold_out=1 — search the counter's quick items.
    POST /pos/quick-items/ (multipart: image, name, price, quantity) — photograph a new one.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.pos.models import POSQuickItem
        from apps.pos.serializers import QuickItemSerializer

        items = POSQuickItem.objects.select_related("created_by")
        ids = [i for i in (request.query_params.get("ids") or "").split(",") if i.strip()]
        if ids:
            # Restoring a cart: today's price and count for what the till remembered.
            items = items.filter(pk__in=ids[:100], is_active=True)
            return Response(QuickItemSerializer(items, many=True, context={"request": request}).data)

        include_inactive = str(request.query_params.get("include_inactive", "")).lower() in ("1", "true", "yes")
        if not include_inactive:
            items = items.filter(is_active=True)
        if str(request.query_params.get("include_sold_out", "")).lower() not in ("1", "true", "yes"):
            items = items.filter(quantity__gt=0)
        query = (request.query_params.get("q") or "").strip()
        if query:
            items = items.filter(name__icontains=query)
        try:
            limit = min(int(request.query_params.get("limit", 60)), 200)
        except (TypeError, ValueError):
            limit = 60
        return Response(QuickItemSerializer(items[:limit], many=True, context={"request": request}).data)

    def post(self, request):
        from apps.pos import quick_items
        from apps.pos.serializers import QuickItemSerializer, QuickItemWriteSerializer

        payload = QuickItemWriteSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        try:
            item = quick_items.create_quick_item(
                name=data["name"], price=data["price"], quantity=data.get("quantity", 1),
                image=data.get("image"), staff=request.user,
            )
        except quick_items.QuickItemError as exc:
            return _bad(exc)
        return Response(
            QuickItemSerializer(item, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class QuickItemDetailView(APIView):
    """PATCH /pos/quick-items/<id>/ — fix the name, price, count or photo; or hide it."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def patch(self, request, item_id):
        from apps.pos import quick_items
        from apps.pos.models import POSQuickItem
        from apps.pos.serializers import QuickItemSerializer, QuickItemWriteSerializer

        item = POSQuickItem.objects.filter(pk=item_id).first()
        if item is None:
            return _bad("Quick item not found.", status.HTTP_404_NOT_FOUND)
        payload = QuickItemWriteSerializer(data=request.data, partial=True)
        payload.is_valid(raise_exception=True)
        data = dict(payload.validated_data)
        image = data.pop("image", None)
        try:
            item = quick_items.update_quick_item(item=item, staff=request.user, image=image, **data)
        except quick_items.QuickItemError as exc:
            return _bad(exc)
        return Response(QuickItemSerializer(item, context={"request": request}).data)

    def delete(self, request, item_id):
        """Delete a never-sold quick item (photo included). Sold ones must be hidden."""
        from apps.pos import quick_items
        from apps.pos.models import POSQuickItem

        item = POSQuickItem.objects.filter(pk=item_id).first()
        if item is None:
            return _bad("Quick item not found.", status.HTTP_404_NOT_FOUND)
        try:
            quick_items.delete_quick_item(item=item, staff=request.user)
        except quick_items.QuickItemError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)
        return Response(status=status.HTTP_204_NO_CONTENT)


class QuickItemManageView(APIView):
    """
    GET /pos/quick-items/manage/?status=active|hidden|all&q= — every quick item
    for Admin → Quick Items, with units sold and whether it can be deleted.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.pos import quick_items
        from apps.pos.serializers import QuickItemManageSerializer

        status_param = (request.query_params.get("status") or "active").strip().lower()
        if status_param not in {"active", "hidden", "all"}:
            return _bad("Unknown status.")
        qs = quick_items.manage_queryset(status=status_param, q=request.query_params.get("q") or "")[:500]
        return Response(QuickItemManageSerializer(qs, many=True, context={"request": request}).data)


class QuickItemCleanupView(APIView):
    """
    POST /pos/quick-items/cleanup/ {older_than_days, dry_run}
    Delete every never-sold quick item older than N days. dry_run only counts.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request):
        from apps.pos import quick_items

        try:
            days = int(request.data.get("older_than_days", 30))
        except (TypeError, ValueError):
            return _bad("older_than_days must be a whole number.")
        if days < 1:
            return _bad("older_than_days must be at least 1.")
        dry_run = str(request.data.get("dry_run", "")).lower() in {"1", "true", "yes"}
        count = quick_items.delete_unsold(older_than_days=days, staff=request.user, dry_run=dry_run)
        return Response({"count": count, "older_than_days": days, "dry_run": dry_run})


# ─────────────────────────────────────────────────────────────
#  Expenses
# ─────────────────────────────────────────────────────────────

class ExpenseListView(APIView):
    """
    GET  /pos/expenses/?shift=&mode=cash|upi&from=YYYY-MM-DD&to=YYYY-MM-DD&include_voided=1
    POST /pos/expenses/ (multipart: payment_mode, amount, remarks, bill_image?, upi_reference?, shift?)
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.pos import expenses
        from apps.pos.models import POSExpense
        from apps.pos.serializers import ExpenseSerializer

        qs = POSExpense.objects.select_related("created_by", "voided_by", "shift__terminal")
        params = request.query_params
        if params.get("shift"):
            qs = qs.filter(shift_id=params["shift"])
        if params.get("mode") in ("cash", "upi"):
            qs = qs.filter(payment_mode=params["mode"])
        if params.get("from"):
            qs = qs.filter(created_at__date__gte=params["from"])
        if params.get("to"):
            qs = qs.filter(created_at__date__lte=params["to"])

        totals = expenses.expense_totals(qs)
        if str(params.get("include_voided", "1")).lower() in ("0", "false", "no"):
            qs = qs.filter(voided_at__isnull=True)
        try:
            limit = min(int(params.get("limit", 100)), 500)
        except (TypeError, ValueError):
            limit = 100
        return Response({
            "totals": totals,
            "results": ExpenseSerializer(qs[:limit], many=True, context={"request": request}).data,
        })

    def post(self, request):
        from apps.pos import expenses
        from apps.pos.serializers import ExpenseCreateSerializer, ExpenseSerializer

        payload = ExpenseCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        shift = None
        if data.get("shift"):
            shift = POSShift.objects.filter(pk=data["shift"]).first()
            if shift is None:
                return _bad("Shift not found.", status.HTTP_404_NOT_FOUND)
        try:
            expense = expenses.record_expense(
                payment_mode=data["payment_mode"],
                amount=data["amount"],
                remarks=data["remarks"],
                staff=request.user,
                shift=shift,
                bill_image=data.get("bill_image"),
                upi_reference=data.get("upi_reference", ""),
            )
        except (expenses.ExpenseError, services.ShiftError) as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)

        body = ExpenseSerializer(expense, context={"request": request}).data
        if expense.shift_id:
            body["expected_cash_now"] = str(services.expected_cash(expense.shift))
        return Response(body, status=status.HTTP_201_CREATED)


class ExpenseVoidView(APIView):
    """POST /pos/expenses/<id>/void/ {reason} — cancel a wrong entry; cash goes back in the drawer total."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, expense_id):
        from apps.pos import expenses
        from apps.pos.models import POSExpense
        from apps.pos.serializers import ExpenseSerializer, ExpenseVoidSerializer

        expense = POSExpense.objects.filter(pk=expense_id).first()
        if expense is None:
            return _bad("Expense not found.", status.HTTP_404_NOT_FOUND)
        payload = ExpenseVoidSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            expense = expenses.void_expense(
                expense=expense, staff=request.user, reason=payload.validated_data["reason"],
            )
        except (expenses.ExpenseError, services.ShiftError) as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)
        body = ExpenseSerializer(expense, context={"request": request}).data
        if expense.shift_id:
            body["expected_cash_now"] = str(services.expected_cash(expense.shift))
        return Response(body)


# ─────────────────────────────────────────────────────────────
#  Receipts (80 mm thermal) — counter sales and online orders
# ─────────────────────────────────────────────────────────────

class OrderReceiptView(APIView):
    """
    GET  /pos/orders/<id>/receipt/ — what the receipt would say (no print logged).
    POST /pos/orders/<id>/receipt/ — log a print and return the receipt with its
         copy number. The first print is the original; later ones are duplicates.

    Read-only on the order. Works for any channel, so the admin order page uses
    it for online orders too.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def _order(self, order_id):
        return (
            Order.objects.select_related("pos_terminal", "created_by_staff", "user")
            .filter(pk=order_id).first()
        )

    def get(self, request, order_id):
        from apps.pos import receipts

        order = self._order(order_id)
        if order is None:
            return _bad("Order not found.", status.HTTP_404_NOT_FOUND)
        try:
            return Response(receipts.build_receipt(order))
        except receipts.ReceiptError as exc:
            return _bad(exc)

    def post(self, request, order_id):
        from apps.pos import receipts

        order = self._order(order_id)
        if order is None:
            return _bad("Order not found.", status.HTTP_404_NOT_FOUND)
        try:
            receipts.build_receipt(order)  # refuse drafts/cancelled before logging
            copy_number = receipts.record_print(order, staff=request.user)
            return Response(receipts.build_receipt(order, copy_number=copy_number))
        except receipts.ReceiptError as exc:
            return _bad(exc)


# ─────────────────────────────────────────────────────────────
#  Phone photo handoff (QR on the laptop, camera on the phone)
# ─────────────────────────────────────────────────────────────

class PhotoHandoffCreateView(APIView):
    """POST /pos/photo-handoff/ — a fresh upload slot for the QR code."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request):
        from apps.pos import photo_handoff

        from urllib.parse import urlparse

        from apps.pos.collection_service import qr_data_uri

        handoff = photo_handoff.create_handoff(
            staff=request.user, purpose=str(request.data.get("purpose", "quick_item")),
        )
        # The phone opens the same site the laptop is on. The origin comes from
        # the (staff) laptop; anything that is not a plain http(s) origin is
        # replaced by the host this request reached.
        origin = str(request.data.get("origin") or "").rstrip("/")
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.path:
            origin = request.build_absolute_uri("/").rstrip("/")
        snap_url = f"{origin}/pos/snap/{handoff.token}"
        data = photo_handoff.describe(handoff)
        data.update({"snap_url": snap_url, "qr": qr_data_uri(snap_url)})
        return Response(data, status=status.HTTP_201_CREATED)


class PhotoHandoffDetailView(APIView):
    """GET /pos/photo-handoff/<id>/ — what the laptop polls while the phone shoots."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request, handoff_id):
        from apps.pos import photo_handoff
        from apps.pos.models import POSPhotoHandoff

        handoff = POSPhotoHandoff.objects.filter(pk=handoff_id).first()
        if handoff is None:
            return _bad("Not found.", status.HTTP_404_NOT_FOUND)
        return Response(photo_handoff.describe(handoff))


class PhotoHandoffFileView(APIView):
    """GET /pos/photo-handoff/<id>/photos/<photo_id>/ — the image bytes, staff only."""
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request, handoff_id, photo_id):
        import mimetypes

        from django.http import FileResponse

        from apps.pos.models import POSHandoffPhoto

        photo = POSHandoffPhoto.objects.filter(pk=photo_id, handoff_id=handoff_id).first()
        if photo is None or not photo.image:
            return _bad("Not found.", status.HTTP_404_NOT_FOUND)
        content_type = mimetypes.guess_type(photo.image.name)[0] or "image/webp"
        return FileResponse(photo.image.open("rb"), content_type=content_type)


class PhotoSnapView(APIView):
    """
    GET  /pos/snap/<token>/ — is this QR still good? (the phone page asks first)
    POST /pos/snap/<token>/ (multipart: image) — add one photo.

    No login, on purpose: the phone in the shopkeeper's hand is not signed in.
    The token is the whole credential and it only ever lets you *add* a photo.
    Authentication is switched off so a stale token on the phone cannot 401.
    """
    authentication_classes = []
    permission_classes = []
    throttle_scope = "pos_photo_upload"

    def get(self, request, token):
        from apps.pos import photo_handoff

        try:
            handoff = photo_handoff.find_open(token)
        except photo_handoff.HandoffError as exc:
            return _bad(exc, status.HTTP_410_GONE)
        return Response({
            "ok": True,
            "expires_at": handoff.expires_at,
            "count": handoff.photos.count(),
            "max_photos": photo_handoff.MAX_PHOTOS,
        })

    def post(self, request, token):
        from apps.pos import photo_handoff

        try:
            photo_handoff.add_photo(token=token, upload=request.FILES.get("image"))
            handoff = photo_handoff.find_open(token)
        except photo_handoff.HandoffError as exc:
            return _bad(exc)
        return Response(
            {"ok": True, "count": handoff.photos.count(), "max_photos": photo_handoff.MAX_PHOTOS},
            status=status.HTTP_201_CREATED,
        )


# ─────────────────────────────────────────────────────────────
#  Orders list on the counter — find a sale, reprint, open the invoice
# ─────────────────────────────────────────────────────────────

class SalesListView(APIView):
    """
    GET /pos/sales/?channel=pos|online|all&date=YYYY-MM-DD&q=&limit=&offset=

    Read-only. Defaults to today's counter sales. ``date`` is the local
    (Asia/Kolkata) day the order was placed; an empty ``date`` with a ``q``
    searches every day. Drafts are never listed.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from datetime import datetime, time, timedelta

        from django.db.models import Count, Q, Sum
        from django.utils import timezone

        from apps.orders.models import OrderStatus, PaymentStatus
        from apps.pos.sales import sale_rows

        params = request.query_params
        qs = Order.objects.exclude(status=OrderStatus.DRAFT)

        channel = (params.get("channel") or "pos").lower()
        if channel in ("pos", "online"):
            qs = qs.filter(channel=channel)

        query = (params.get("q") or "").strip()
        raw_date = (params.get("date") or "").strip()
        if raw_date or not query:
            try:
                day = datetime.strptime(raw_date, "%Y-%m-%d").date() if raw_date else timezone.localdate()
            except ValueError:
                return _bad("Date must be YYYY-MM-DD.")
            tz = timezone.get_current_timezone()
            start = timezone.make_aware(datetime.combine(day, time.min), tz)
            qs = qs.filter(created_at__gte=start, created_at__lt=start + timedelta(days=1))
        if query:
            qs = qs.filter(
                Q(order_number__icontains=query)
                | Q(contact_name__icontains=query)
                | Q(contact_phone__icontains=query)
                | Q(guest_email__icontains=query)
                | Q(user__email__icontains=query)
                | Q(user__phone__icontains=query)
                | Q(user__first_name__icontains=query)
                | Q(user__last_name__icontains=query)
                | Q(shipping_address__full_name__icontains=query)
                | Q(shipping_address__phone__icontains=query)
            )

        paid_states = [PaymentStatus.PAID, PaymentStatus.PARTIALLY_REFUNDED]
        summary = qs.exclude(status=OrderStatus.CANCELLED).aggregate(
            count=Count("id"),
            paid_total=Sum("grand_total", filter=Q(payment_status__in=paid_states)),
        )

        try:
            limit = max(1, min(int(params.get("limit", 50)), 200))
            offset = max(0, int(params.get("offset", 0)))
        except (TypeError, ValueError):
            limit, offset = 50, 0

        rows, has_more = sale_rows(qs, limit=limit, offset=offset)

        return Response({
            "count": summary["count"] or 0,
            "paid_total": str(summary["paid_total"] or 0),
            "has_more": has_more,
            "results": rows,
        })


# ─────────────────────────────────────────────────────────────
#  Advance bookings
#
#  POST /pos/orders/{id}/book/        → mark a sale holding an advance as booked
#  GET  /pos/bookings/?state=open     → open | overdue | settled | cancelled | all
#  POST /pos/bookings/{id}/cancel/    → cancel; the advance is kept (no refund)
# ─────────────────────────────────────────────────────────────

class BookOrderView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, order_id):
        from apps.pos import bookings
        from .serializers import BookOrderSerializer

        payload = BookOrderSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        try:
            order = Order.objects.get(pk=order_id)
        except Order.DoesNotExist:
            return _bad("Order not found.", status.HTTP_404_NOT_FOUND)
        shift = None
        if data.get("shift"):
            shift = POSShift.objects.filter(pk=data["shift"], status=ShiftStatus.OPEN).first()
            if shift is not None:
                services.attach_to_counter(order=order, shift=shift, staff=request.user)
                order.refresh_from_db()
        try:
            booking = bookings.book_order(
                order=order, shift=shift, staff=request.user,
                due_date=data["due_date"], note=data.get("note", ""),
            )
        except bookings.BookingError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)
        return Response(bookings.serialise(booking), status=status.HTTP_201_CREATED)


class BookingListView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.pos import bookings

        state = (request.query_params.get("state") or "open").strip().lower()
        if state not in {"open", "overdue", "settled", "cancelled", "all"}:
            return _bad("Unknown booking state.")
        return Response([bookings.serialise(b) for b in bookings.list_bookings(state=state)])


class BookingCancelView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, booking_id):
        from apps.pos import bookings
        from .models import POSBooking
        from .serializers import CancelBookingSerializer

        payload = CancelBookingSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            booking = POSBooking.objects.select_related("order").get(pk=booking_id)
        except (POSBooking.DoesNotExist, ValueError):
            return _bad("Booking not found.", status.HTTP_404_NOT_FOUND)
        try:
            booking = bookings.cancel_booking(
                booking=booking, staff=request.user, reason=payload.validated_data["reason"],
            )
        except bookings.BookingError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)
        except Exception as exc:  # order state machine refused
            return _bad(exc, status.HTTP_409_CONFLICT)
        return Response(bookings.serialise(booking))


# ─────────────────────────────────────────────────────────────
#  Open advances — money now, products chosen later
#
#  GET  /pos/advances/?state=open     → open (incl. overdue) | overdue | used | cancelled
#  POST /pos/advances/                → take one
#  GET  /pos/advances/{id}/           → one, as it stands now
#  GET  /pos/advances/{id}/slip/      → the paper for the customer
#  POST /pos/advances/{id}/cancel/    → keep the unused part, or undo a wrong entry
#  Using one: POST /pos/orders/ with "advance": id
# ─────────────────────────────────────────────────────────────

class AdvanceListView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.pos import advances

        state = (request.query_params.get("state") or "open").strip().lower()
        if state not in advances.STATES:
            return _bad("Unknown advance state.")
        return Response([advances.serialise(a) for a in advances.list_advances(state=state)])

    def post(self, request):
        from apps.pos import advances
        from .serializers import TakeAdvanceSerializer

        payload = TakeAdvanceSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = dict(payload.validated_data)
        shift = POSShift.objects.filter(pk=data.pop("shift")).first()
        if shift is None:
            return _bad("No open shift with that id.", status.HTTP_409_CONFLICT)
        try:
            advance = advances.take(advance_id=data.pop("id"), shift=shift, staff=request.user, **data)
        except advances.AdvanceError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)
        return Response(advances.serialise(advances.get(advance.pk)), status=status.HTTP_201_CREATED)


class AdvanceDetailView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]
    slip = False

    def get(self, request, advance_id):
        from apps.pos import advances

        advance = advances.get(advance_id)
        if advance is None:
            return _bad("Advance not found.", status.HTTP_404_NOT_FOUND)
        return Response(advances.slip(advance) if self.slip else advances.serialise(advance))


class AdvanceCancelView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def post(self, request, advance_id):
        from apps.pos import advances
        from .serializers import CancelAdvanceSerializer

        payload = CancelAdvanceSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        advance = advances.get(advance_id)
        if advance is None:
            return _bad("Advance not found.", status.HTTP_404_NOT_FOUND)
        try:
            advances.cancel(advance=advance, staff=request.user, **payload.validated_data)
        except advances.AdvanceError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)
        return Response(advances.serialise(advances.get(advance_id)))


# ─────────────────────────────────────────────────────────────
#  Editing a catalogue product from the till
# ─────────────────────────────────────────────────────────────

class CatalogueEditView(APIView):
    """
    PATCH /pos/catalogue/{variant_id}/ {product_name?, price?, on_hand?, stock_reason?}

    Fix a product from the counter: its name, its regular price (the website
    shows the same price), or how many are on the shelf. Stock goes through the
    inventory ledger as an adjustment with a reason — never a bare overwrite.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def patch(self, request, variant_id):
        from apps.pos import catalogue_edit
        from .serializers import CatalogueEditSerializer

        payload = CatalogueEditSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            variant = catalogue_edit.edit_variant(
                variant_id=variant_id, staff=request.user, **payload.validated_data,
            )
        except catalogue_edit.CatalogueEditError as exc:
            return _bad(exc)
        view = CatalogueSearchView()
        view.request = request
        rows = view._rows(CatalogueSearchView._sellable_variants().filter(pk=variant.pk))
        return Response(rows[0] if rows else {})


# ─────────────────────────────────────────────────────────────
#  Held bills — park a cart, serve someone else
#
#  GET/POST /pos/held-bills/            → the list / hold a cart
#  POST /pos/held-bills/{id}/open/      → take it off the list, onto this till
#  POST /pos/held-bills/{id}/discard/   → throw it away
# ─────────────────────────────────────────────────────────────

class HeldBillListView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.pos import held_bills

        return Response([held_bills.serialise(b) for b in held_bills.open_bills()])

    def post(self, request):
        import json

        from django.core.serializers.json import DjangoJSONEncoder

        from apps.pos import held_bills
        from .serializers import HoldBillSerializer

        payload = HoldBillSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        body = payload.validated_data
        terminal = POSTerminal.objects.filter(pk=body["terminal"]).first() if body.get("terminal") else None
        try:
            bill = held_bills.hold(
                bill_id=body["id"], staff=request.user, label=body["label"],
                subtotal=body["subtotal"], terminal=terminal,
                # Validated values as plain JSON (ids and prices become text).
                data=json.loads(json.dumps(body["data"], cls=DjangoJSONEncoder)),
            )
        except held_bills.HeldBillError as exc:
            return _bad(exc)
        return Response(held_bills.serialise(bill), status=status.HTTP_201_CREATED)


class HeldBillCloseView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]
    discard = False

    def post(self, request, bill_id):
        from apps.pos import held_bills

        claim_key = serializers.UUIDField(required=False, allow_null=True).run_validation(
            request.data.get("claim_key"),
        )
        try:
            bill = held_bills.close(
                bill_id=bill_id, staff=request.user, claim_key=claim_key, discard=self.discard,
            )
        except held_bills.HeldBillError as exc:
            return _bad(exc, status.HTTP_409_CONFLICT)
        return Response(held_bills.serialise(bill))


# ─────────────────────────────────────────────────────────────
#  Customers — past purchases by phone, name or email
#
#  GET /pos/customers/search/?q=            → people
#  GET /pos/customers/history/?key=&offset= → one person and their orders
#  GET /pos/categories/                     → categories with something to sell
# ─────────────────────────────────────────────────────────────

class CustomerSearchView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.pos import customers

        return Response(customers.search(request.query_params.get("q") or ""))


class CustomerHistoryView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]
    PAGE = 20

    def get(self, request):
        from apps.pos import customers
        from apps.pos.sales import sale_rows

        key = request.query_params.get("key") or ""
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0
        try:
            person = customers.summary(key)
            rows, has_more = sale_rows(
                customers.orders_for(key), limit=self.PAGE, offset=offset, with_items=True,
            )
        except customers.UnknownCustomer as exc:
            return _bad(exc)
        return Response({"customer": person, "results": rows, "has_more": has_more})


class POSCategoryListView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]

    def get(self, request):
        from apps.catalog.models import Category

        used = set(
            CatalogueSearchView._sellable_variants().order_by()
            .values_list("product__category_id", flat=True).distinct()
        )
        categories = {c.id: c for c in Category.all_objects.all()}
        shown = {}
        for category_id in used:
            node, depth = categories.get(category_id), 0
            # Parents too: picking one shows everything under it.
            while node is not None and depth < 3:
                shown[node.id] = node
                node, depth = categories.get(node.parent_id), depth + 1
        ordered = sorted(shown.values(), key=lambda c: (c.sort_order, c.name.lower()))
        return Response([{"id": str(c.id), "name": c.name} for c in ordered])
