"""
"Show on website" on a category.

Off means shoppers see neither the category nor its products (home, listing,
search, offers, product page, sitemap), including anything under it. Admin,
POS stock lookups and gift hamper boxes keep working.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.catalog.hampers import list_templates
from apps.catalog.models import Category, HamperSlot, HamperTemplate, Product, ProductVariant
from core.sitemaps import ProductPagesSitemap

CATEGORIES = "/api/v1/catalog/categories/"
PRODUCTS = "/api/v1/catalog/products/"


class CategoryVisibilityTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.admin = get_user_model().objects.create_user(
            email="owner@aurorablings.com", password="password123", role="admin",
        )
        self.boxes = Category.all_objects.create(name="Hamper Box", slug="hamper-box", show_on_website=False)
        self.sub = Category.all_objects.create(name="Mini Boxes", slug="mini-boxes", parent=self.boxes)
        self.rings = Category.all_objects.create(name="Rings", slug="rings")
        self.box = self._product(self.boxes, "Sky Blue Box", offer=True)
        self.mini = self._product(self.sub, "Mini Box")
        self.ring = self._product(self.rings, "Kundan Ring", offer=True)

    def _product(self, category, name, offer=False):
        slug = name.lower().replace(" ", "-")
        product = Product.all_objects.create(name=name, slug=slug, category=category, is_active=True)
        extra = {}
        if offer:
            extra = {"offer_price": Decimal("50"), "offer_is_active": True,
                     "offer_starts_at": timezone.now() - timedelta(days=1)}
        ProductVariant.objects.create(
            product=product, sku=slug, price=Decimal("100"), is_active=True, is_default=True, **extra,
        )
        return product

    def names(self, url, **params):
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200, response.data)
        return {row["name"] for row in response.data["data"]}

    def test_shopper_listing_search_and_offers(self):
        self.assertEqual(self.names(PRODUCTS), {"Kundan Ring"})
        self.assertEqual(self.names(PRODUCTS, search="box"), set())
        self.assertEqual(self.names(PRODUCTS, category=str(self.boxes.id)), set())
        self.assertEqual(self.names(PRODUCTS + "deals/"), {"Kundan Ring"})

    def test_shopper_category_list_and_tree(self):
        self.assertEqual(self.names(CATEGORIES), {"Rings"})
        self.assertEqual(self.names(CATEGORIES + "tree/"), {"Rings"})
        self.assertEqual(self.client.get(f"{CATEGORIES}{self.sub.id}/").status_code, 404)

    def test_direct_links_are_closed(self):
        for product in (self.box, self.mini):
            self.assertEqual(self.client.get(f"{PRODUCTS}slug/{product.slug}/").status_code, 404)
            self.assertEqual(self.client.get(f"{PRODUCTS}{product.id}/").status_code, 404)
            self.assertEqual(self.client.get(f"{PRODUCTS}{product.id}/gallery/").status_code, 404)
        self.assertEqual(self.client.get(f"{PRODUCTS}slug/{self.ring.slug}/").status_code, 200)

    def test_sitemap(self):
        slugs = {p.slug for p in ProductPagesSitemap().items()}
        self.assertEqual(slugs, {self.ring.slug})

    def test_admin_sees_everything_but_not_while_browsing_the_shop(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.names(CATEGORIES), {"Hamper Box", "Mini Boxes", "Rings"})
        rows = {r["name"]: r for r in self.client.get(CATEGORIES).data["data"]}
        self.assertTrue(rows["Mini Boxes"]["show_on_website"])
        self.assertFalse(rows["Mini Boxes"]["visible_on_website"])   # its parent is hidden
        self.assertIn("Sky Blue Box", self.names(PRODUCTS, include_drafts="true"))
        self.assertNotIn("Sky Blue Box", self.names(PRODUCTS))

    def test_switching_it_back_on(self):
        self.client.force_authenticate(self.admin)
        r = self.client.patch(f"{CATEGORIES}{self.boxes.id}/", {"show_on_website": "true"}, format="multipart")
        self.assertEqual(r.status_code, 200, r.data)
        self.client.force_authenticate(None)
        self.assertIn("Sky Blue Box", self.names(PRODUCTS))

    def test_form_post_without_the_field_leaves_it_visible(self):
        self.client.force_authenticate(self.admin)
        r = self.client.post(CATEGORIES, {"name": "Anklets", "is_active": "true"}, format="multipart")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(Category.all_objects.get(name="Anklets").show_on_website)

        r = self.client.patch(f"{CATEGORIES}{self.boxes.id}/", {"description": "x"}, format="multipart")
        self.assertEqual(r.status_code, 200, r.data)
        self.boxes.refresh_from_db()
        self.assertFalse(self.boxes.show_on_website)

    def test_hidden_boxes_still_work_as_gift_packaging(self):
        template = HamperTemplate.objects.create(
            box_variant=self.box.variants.get(), name="Sky Blue", slug="sky-blue",
        )
        HamperSlot.objects.create(template=template, category=self.rings, quantity=1)
        self.assertEqual(list(list_templates()), [template])
