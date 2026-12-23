import type { DealProduct } from '@/types/product';

type Money = string | number | null | undefined;

/** A row of GET /catalog/products/. */
export interface ProductRow {
  id: string;
  name: string;
  slug?: string;
  short_description?: string;
  category_name?: string;
  brand_name?: string | null;
  rating?: string | number;
  primary_image?: string | null;
  hover_image?: string | null;
  default_variant?: {
    id?: string;
    sku?: string;
    price?: Money;
    effective_price?: Money;
    compare_at_price?: Money;
    display_compare_at_price?: Money;
    stock_quantity?: number;
  } | null;
  price_range?: { min?: Money; max?: Money } | null;
  variants?: DealProduct['variants'];
  total_stock?: number;
  has_active_offer?: boolean;
  is_featured?: boolean;
}

const toNumber = (value: Money): number => {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) ? parsed : 0;
};

/** Product list row → what DealProductCard needs. */
export const toDealProduct = (item: ProductRow): DealProduct => {
  const row = item.default_variant;
  const price = toNumber(row?.effective_price ?? row?.price ?? item.price_range?.min).toFixed(2);
  // Only a real compare-at price counts as "was": the top of price_range may
  // just be a dearer variant, not a discount.
  const compareAt = toNumber(row?.display_compare_at_price ?? row?.compare_at_price);
  const compareAtPrice = compareAt > Number(price) ? compareAt.toFixed(2) : null;
  const stock = item.total_stock ?? row?.stock_quantity ?? 0;

  const variant: DealProduct['variants'][number] = item.variants?.[0] ?? {
    id: row?.id || item.id,
    sku: row?.sku || '',
    name: item.name,
    price: toNumber(row?.price ?? price).toFixed(2),
    compare_at_price: compareAtPrice,
    offer_price: null,
    offer_starts_at: null,
    offer_ends_at: null,
    offer_label: '',
    offer_is_active: false,
    has_active_offer: Boolean(item.has_active_offer),
    effective_price: price,
    display_compare_at_price: compareAtPrice,
    stock_quantity: stock,
    is_active: true,
    is_default: true,
    discount_percentage: null,
    is_in_stock: stock > 0,
    is_low_stock: false,
  };

  return {
    id: item.id,
    name: item.name,
    slug: item.slug || item.id,
    short_description: item.short_description || '',
    category_name: item.category_name || 'General',
    brand_name: item.brand_name || null,
    is_featured: Boolean(item.is_featured),
    rating: String(item.rating || '0'),
    primary_image: item.primary_image || null,
    hover_image: item.hover_image || null,
    price_range: { min: price, max: compareAtPrice ?? price },
    default_variant: { id: variant.id, sku: variant.sku, price, stock_quantity: variant.stock_quantity },
    variants: [variant],
    total_stock: stock,
  };
};
