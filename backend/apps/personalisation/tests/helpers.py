from decimal import Decimal
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.catalog.models import Category, Product, ProductVariant
from apps.inventory.models import Warehouse, WarehouseStock
from apps.orders.models import Order, OrderItem, OrderStatus, PaymentStatus
from apps.personalisation.models import BookDesign, BookDesignPage, PhotoTemplate, ProductPhotoTemplate, TemplateKind


def jpeg(w=1200, h=1200, name="p.jpg", exif_gps=False):
    img = Image.new("RGB", (w, h), (200, 120, 80))
    buf = BytesIO()
    kwargs = {}
    if exif_gps:
        exif = Image.Exif()
        exif[0x010F] = "PhoneMaker"          # Make
        exif[0x8825] = {2: (20.0, 0.0, 0.0)}  # GPSInfo
        kwargs["exif"] = exif.tobytes()
    img.save(buf, format="JPEG", **kwargs)
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


_n = [0]


def product(name, *, variants=("Default",), price="299.00", stock=50):
    _n[0] += 1
    cat, _ = Category.objects.get_or_create(slug="photo", defaults={"name": "Photo"})
    p = Product.objects.create(name=name, slug=f"{name.lower().replace(' ', '-')}-{_n[0]}", category=cat, is_active=True)
    wh = Warehouse.objects.filter(is_default=True).first() or Warehouse.objects.create(
        name="Puri", code="puri", is_active=True, is_default=True,
    )
    out = []
    for i, vname in enumerate(variants):
        v = ProductVariant.objects.create(
            product=p, sku=f"SKU-{_n[0]}-{i}", name=vname, price=Decimal(price),
            stock_quantity=0, is_active=True, is_default=(i == 0),
        )
        WarehouseStock.objects.create(variant=v, warehouse=wh, on_hand=stock, reserved=0, available=stock)
        out.append(v)
    return p, out


def keychain_template(count=6):
    return PhotoTemplate.objects.create(name="Photo keychain", kind=TemplateKind.FIXED, photo_count=count,
                                        min_width=600, min_height=600, production_days=1)


def book_template(size="A5"):
    return PhotoTemplate.objects.create(name=f"{size} photo book", kind=TemplateKind.BOOK, book_size=size,
                                        min_width=1240, min_height=1748, production_days=1)


def design(template, pages=8, per_page=(3, 4, 5), name="Birthday", cover=True):
    d = BookDesign.objects.create(template=template, name=name, page_count=pages, canva_url="https://canva.com/x")
    pos = 0
    if cover:
        BookDesignPage.objects.create(design=d, position=pos, title="Cover", is_cover=True, photo_count=1)
        pos += 1
    for i in range(pages):
        BookDesignPage.objects.create(design=d, position=pos, title=f"Page {i + 1}", photo_count=per_page[i % len(per_page)])
        pos += 1
    return d


def link(product_obj, template, variant_pages=None):
    return ProductPhotoTemplate.objects.create(product=product_obj, template=template, variant_pages=variant_pages or {})


def order_with(lines, *, status=OrderStatus.PLACED, email="asha@example.com", fulfilment="ship", **kw):
    """lines: [(variant, qty)]"""
    o = Order.objects.create(
        status=status, payment_status=PaymentStatus.PENDING, guest_email=email,
        subtotal=Decimal("0"), grand_total=Decimal("0"), fulfilment_type=fulfilment,
        shipping_address={"full_name": "Asha Rao", "phone": "9876543210"}, **kw,
    )
    for v, qty in lines:
        OrderItem.objects.create(order=o, variant=v, sku=v.sku, product_name=v.product.name, variant_name=v.name,
                                 quantity=qty, unit_price=v.price, line_total=v.price * qty)
    return o
