from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core import signing
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone

from apps.features import services as feature_services

from ..models import Invoice
from .pdf_service import PDFService


@dataclass
class InvoiceComputation:
    subtotal: Decimal
    shipping: Decimal
    tax: Decimal
    discount: Decimal
    total: Decimal


class InvoiceService:
    PUBLIC_TOKEN_SALT = "invoices.public.download"
    PUBLIC_TOKEN_MAX_AGE_SECONDS = 60 * 60 * 24 * 30  # 30 days

    @classmethod
    def _current_template_signature(cls) -> str:
        try:
            template_path = Path(settings.BASE_DIR) / "templates" / "invoices" / "invoice.html"
            return hashlib.sha256(template_path.read_bytes()).hexdigest()
        except Exception:
            return ""

    @classmethod
    def _resolve_customer_name(cls, *, order) -> str:
        if not order.user:
            # Guest checkout or a counter sale. A counter sale keeps what staff
            # typed in contact_name, not in a shipping address; a customer who
            # gave nothing at all is a walk-in, which is a complete sale.
            name = ((order.shipping_address or {}).get("full_name") or "").strip()
            if not name:
                name = (getattr(order, "contact_name", "") or "").strip()
            if name:
                return name
            return "Walk-in Customer" if getattr(order, "channel", "") == "pos" else "Customer"

        full_name = ""
        get_full_name = getattr(order.user, "get_full_name", None)
        if callable(get_full_name):
            full_name = (get_full_name() or "").strip()
        if not full_name:
            full_name = (getattr(order.user, "full_name", "") or "").strip()
        if not full_name:
            first = (getattr(order.user, "first_name", "") or "").strip()
            last = (getattr(order.user, "last_name", "") or "").strip()
            full_name = f"{first} {last}".strip()
        return full_name or getattr(order.user, "email", "Customer")

    @classmethod
    def _invoice_file_exists(cls, *, invoice: Invoice) -> bool:
        if not invoice.file:
            return False
        try:
            return default_storage.exists(invoice.file.name)
        except Exception:
            return False

    @classmethod
    def build_invoice_number(cls, *, order) -> str:
        return f"AB-INV-{order.order_number}"

    @classmethod
    def build_invoice_url(cls, *, order_id: str) -> str:
        return reverse("invoices:order-invoice", kwargs={"order_id": order_id})

    @classmethod
    def _public_signer(cls) -> signing.TimestampSigner:
        return signing.TimestampSigner(salt=cls.PUBLIC_TOKEN_SALT)

    @classmethod
    def build_public_download_token(cls, *, order_id: str) -> str:
        signer = cls._public_signer()
        return signer.sign(str(order_id))

    @classmethod
    def is_valid_public_download_token(cls, *, order_id: str, token: str) -> bool:
        if not token:
            return False
        signer = cls._public_signer()
        try:
            value = signer.unsign(token, max_age=cls.PUBLIC_TOKEN_MAX_AGE_SECONDS)
        except (signing.BadSignature, signing.SignatureExpired):
            return False
        return str(value) == str(order_id)

    @classmethod
    def build_public_invoice_url(cls, *, order_id: str) -> str:
        token = cls.build_public_download_token(order_id=order_id)
        base = reverse("invoices:order-invoice-public", kwargs={"order_id": order_id})
        return f"{base}?token={token}"

    @classmethod
    def build_invoice_context(cls, *, order) -> dict:
        branding = feature_services.get_setting("branding.settings", default={}) or {}
        support_email = (feature_services.get_setting("email.smtp", default={}) or {}).get("reply_to", "connect@aurorablings.com")

        items = []
        hamper_names = {
            h.id: (h.template_snapshot or {}).get("name") or "Hamper" for h in order.hampers.all()
        }
        for item in order.items.all():
            product_name = item.product_name
            if item.hamper_id:
                # Packing staff need to see which box each piece goes into.
                hamper_name = hamper_names.get(item.hamper_id, "Hamper")
                product_name = (
                    f"{product_name} — in {hamper_name}" if item.hamper_slot_label
                    else f"{hamper_name} box: {product_name}"
                )
            items.append(
                {
                    "sku": item.sku,
                    "product_name": product_name,
                    "variant_name": item.variant_name,
                    "quantity": item.quantity,
                    "unit_price": item.unit_price,
                    "line_total": item.line_total,
                }
            )

        shipping_address = order.shipping_address or {}
        billing_address = order.billing_address or shipping_address

        return {
            "brand_name": branding.get("site_name") or "Aurora Blings",
            "brand_color": "#517b4b",
            "logo_url": branding.get("logo_url", ""),
            "branding_tagline": (
                branding.get("tagline")
                or branding.get("site_tagline")
                or branding.get("subtitle")
                or "Jewellery for every story"
            ),
            "support_email": support_email,
            "invoice_number": cls.build_invoice_number(order=order),
            "order_number": order.order_number,
            "order_date": order.placed_at or order.created_at,
            "customer_name": cls._resolve_customer_name(order=order),
            "customer_email": order.user.email if order.user else order.guest_email,
            "customer_phone": shipping_address.get("phone", "") or (getattr(order, "contact_phone", "") or ""),
            "shipping_address": shipping_address,
            "billing_address": billing_address,
            "items": items,
            "subtotal": order.subtotal,
            "shipping": order.shipping_cost,
            "tax": order.tax_amount,
            "discount": order.discount_amount,
            # Taken off the whole bill at the counter. Worded as on the receipt.
            "manual_discount": order.manual_discount_amount,
            "manual_discount_label": cls._manual_discount_label(order=order),
            "total": order.grand_total,
            "currency": order.currency,
            "payment_method": cls._payment_method_label(order=order),
            "payment_status": order.payment_status,
            "order_status": order.status,
            "tracking_number": order.tracking_number,
            "shipping_carrier": order.shipping_carrier,
            "invoice_download_url": cls.build_invoice_url(order_id=str(order.id)),
            "fulfilment_label": cls._fulfilment_label(order=order),
            "photo_info": cls._photo_info(order=order),
        }

    @classmethod
    def _manual_discount_label(cls, *, order) -> str:
        reason = (order.manual_discount_reason or "").replace("_", " ").strip().capitalize()
        return f"Discount ({reason})" if reason else "Discount"

    @classmethod
    def _order_signature(cls, *, order) -> str:
        """
        The money on the invoice, as a fingerprint.

        The PDF is first made when the order is placed. A counter sale can be
        discounted after that, and every order is paid after that, so a saved
        PDF is only reused while these still match.
        """
        parts = [
            order.subtotal, order.shipping_cost, order.tax_amount,
            order.discount_amount, order.manual_discount_amount, order.grand_total,
        ]
        # Same text whether the value is fresh (Decimal("90")) or read back (90.00).
        text = [f"{Decimal(str(p or 0)):.2f}" for p in parts]
        text += [
            order.manual_discount_reason or "", order.payment_status or "",
            cls._payment_method_label(order=order),
        ]
        return hashlib.sha256("|".join(text).encode()).hexdigest()

    @classmethod
    def _payment_method_label(cls, *, order) -> str:
        """
        How the order was paid, as printed on the invoice.

        Counter sales name each tender and the UPI rail it came in on, e.g.
        "Cash + UPI (PhonePe)", matching the thermal receipt. Website orders
        keep the order's own payment method exactly as before.
        """
        fallback = order.get_payment_method_display() if order.payment_method else "-"
        if getattr(order, "channel", "") != "pos":
            return fallback
        try:
            from apps.payments.models import TenderStatus
            from apps.pos.receipts import _tender_label

            labels = []
            for t in order.tenders.filter(status=TenderStatus.CAPTURED).order_by("created_at"):
                label = _tender_label(t.method, t.provider).replace("Paid by ", "").replace("Paid ", "")
                if label not in labels:
                    labels.append(label)
            return " + ".join(labels) or fallback
        except Exception:  # noqa: BLE001 - never fail an invoice over a label
            return fallback

    @classmethod
    def _fulfilment_label(cls, *, order) -> str:
        kind = getattr(order, "fulfilment_type", "") or ""
        if kind == "pickup":
            return "Pick up from store"
        if kind == "carry_away":
            return "Handed over at counter"
        return ""

    @classmethod
    def _photo_info(cls, *, order):
        """The photo-items block (ready date/time). None for ordinary orders."""
        try:
            from apps.personalisation.services import invoice_photo_info

            return invoice_photo_info(order)
        except Exception:
            return None

    @classmethod
    def get_or_generate_invoice(cls, *, order, regenerate: bool = False) -> Invoice:
        invoice, _ = Invoice.objects.get_or_create(
            order=order,
            defaults={"invoice_number": cls.build_invoice_number(order=order)},
        )

        if not invoice.invoice_number:
            invoice.invoice_number = cls.build_invoice_number(order=order)

        template_signature = cls._current_template_signature()
        order_signature = cls._order_signature(order=order)
        if invoice.file and not regenerate and cls._invoice_file_exists(invoice=invoice):
            metadata = invoice.metadata or {}
            render_engine = str(metadata.get("render_engine", "")).lower()
            existing_signature = str(metadata.get("template_signature", ""))
            if (
                render_engine == "weasyprint"
                and existing_signature and existing_signature == template_signature
                and metadata.get("order_signature") == order_signature
            ):
                return invoice
            regenerate = True

        context = cls.build_invoice_context(order=order)
        html = PDFService.render_invoice_html(context=context)
        pdf_bytes, render_engine = PDFService.render_pdf_from_html_with_engine(html=html)

        filename = f"{invoice.invoice_number}.pdf"
        previous_file = invoice.file.name if invoice.file else ""
        invoice.file.save(filename, ContentFile(pdf_bytes), save=False)
        invoice.file_size = len(pdf_bytes)
        invoice.generated_at = timezone.now()
        invoice.metadata = {
            "order_number": order.order_number,
            "regenerated": bool(regenerate),
            "render_engine": render_engine,
            "template_signature": template_signature,
            "order_signature": order_signature,
        }
        invoice.save()
        if previous_file and previous_file != invoice.file.name:
            # Replaced, so don't leave the out-of-date PDF behind.
            try:
                default_storage.delete(previous_file)
            except Exception:
                pass
        return invoice

    @classmethod
    def build_html_response(cls, *, order) -> HttpResponse:
        context = cls.build_invoice_context(order=order)
        html = PDFService.render_invoice_html(context=context)
        return HttpResponse(html, content_type="text/html; charset=utf-8")

    @classmethod
    def invoice_filename(cls, *, invoice: Invoice) -> str:
        # Not the stored name: storage adds random letters when a PDF is replaced.
        return f"{invoice.invoice_number}.pdf"
