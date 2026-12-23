import apiClient from './client';
import hamperService, { type HamperTemplate } from './hampers';

const CART_TOKEN_KEY = 'aurora_cart_token';

export interface CartCouponSummary {
  id: string;
  code: string;
  discount_type: string;
  value: string;
  max_discount: string | null;
  min_order_amount: string;
  usage_limit: number | null;
  per_user_limit: number | null;
  valid_from: string;
  valid_to: string;
  is_active: boolean;
  is_eligible: boolean;
  disabled_reason: string;
  estimated_discount: string;
  is_applied: boolean;
}

// ── Hampers ────────────────────────────────────────────────────

/** A cart line as the cart API returns it. Loose lines have hamper_id null. */
export interface CartLine {
  id: string;
  variant_id: string;
  sku: string;
  product_name: string;
  product_slug: string;
  variant_name: string;
  quantity: number;
  unit_price: number | string;
  compare_at_price: number | string | null;
  line_total: number | string;
  is_price_stale: boolean;
  thumbnail: string | null;
  hamper_id: string | null;
  hamper_slot_id: string | null;
  hamper_slot_label: string;
}

export interface CartHamperSlot {
  slot_id: string;
  category_id: string;
  label: string;
  capacity: number;
}

export interface CartHamperRoom extends CartHamperSlot {
  remaining: number;
}

export interface CartHamper {
  id: string;
  template: { id: string; name: string; slug: string; is_active: boolean; slots: CartHamperSlot[] };
  gift_message: string;
  box: CartLine | null;
  items: CartLine[];
  capacity: number;
  packed_count: number;
  is_empty: boolean;
  is_over_capacity: boolean;
  room_left: CartHamperRoom[];
  total: number | string;
}

export interface HamperFitLine {
  variant_id: string;
  sku: string;
  product_name: string;
  quantity: number;
}

export interface HamperFit {
  status: 'fits' | 'too_many' | 'empty';
  fits: boolean;
  placed: Array<HamperFitLine & { slot_id: string; label: string }>;
  overflow: Array<HamperFitLine & { reason: 'no_slot' | 'slot_full' }>;
  room_left: CartHamperRoom[];
  template_id: string;
  suggested_template: { id: string; name: string; slug: string; box_price?: string } | null;
}

/** A box offered on the cart page for everything in the cart. */
export interface GiftBoxOption extends HamperTemplate {
  /** The box's product details, e.g. Dimensions. */
  info: Array<{ title: string; value: string }>;
  included: string[];
  fits_all: boolean;
  outside: Array<HamperFitLine & { reason: 'no_slot' | 'slot_full' }>;
  room_left: CartHamperRoom[];
  is_current: boolean;
}

export interface HamperPackLine {
  item_id: string;
  /** 0 / omitted = the whole loose line. */
  quantity?: number;
}

/** Fired with { hamperId } to open the "pack your cart into this hamper" popup. */
export const HAMPER_PACK_EVENT = 'aurora:hamper-pack';

export const openHamperPack = (hamperId: string) =>
  window.dispatchEvent(new CustomEvent(HAMPER_PACK_EVENT, { detail: { hamperId } }));

const TEMPLATE_TTL_MS = 5 * 60 * 1000;
let templateCache: { at: number; promise: Promise<HamperTemplate[]> } | null = null;

/**
 * Active hamper boxes, cached for a few minutes. Empty while hampers are
 * switched off (the API returns nothing), so boxes then add like any product.
 */
export const getHamperTemplates = (): Promise<HamperTemplate[]> => {
  if (!templateCache || Date.now() - templateCache.at > TEMPLATE_TTL_MS) {
    templateCache = {
      at: Date.now(),
      promise: hamperService
        .list()
        .then((rows) => rows.filter((t) => t.is_active && t.box?.is_active !== false))
        .catch(() => {
          templateCache = null;
          return [];
        }),
    };
  }
  return templateCache.promise;
};

export const findHamperTemplateByVariant = async (variantId: string) =>
  (await getHamperTemplates()).find((t) => t.box?.variant_id === variantId) ?? null;

export const findHamperTemplateByProduct = async (productId: string) =>
  (await getHamperTemplates()).find((t) => t.box?.product_id === productId) ?? null;

const isUUID = (value: string) =>
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value);

const getGuestCartToken = (): string => {
  const existing = localStorage.getItem(CART_TOKEN_KEY);
  if (existing) return existing;
  const token = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
  localStorage.setItem(CART_TOKEN_KEY, token);
  return token;
};

const getCartHeaders = () => {
  const isAuthenticated = Boolean(localStorage.getItem('auth_token'));
  if (isAuthenticated) return {};
  return { 'X-Cart-Token': getGuestCartToken() };
};

const cartService = {
  getGuestCartToken,
  emitCartUpdated() {
    window.dispatchEvent(new CustomEvent('aurora:cart-updated'));
  },

  async getCart(couponCode?: string) {
    const response = await apiClient.get('/v1/cart/', {
      headers: getCartHeaders(),
      params: couponCode ? { coupon_code: couponCode } : undefined,
    });
    return response.data;
  },

  async clearCart() {
    const response = await apiClient.delete('/v1/cart/', {
      headers: getCartHeaders(),
    });
    return response.data;
  },

  async addItem(variantId: string, quantity: number) {
    // A hamper box is not a loose item: it becomes a hamper the customer can
    // pack their cart into. Every "Add to cart" button goes through here, so
    // they all get this without knowing about hampers.
    const template = isUUID(variantId) ? await findHamperTemplateByVariant(variantId) : null;
    if (template) {
      return cartService.addHamperBox(template.id, quantity);
    }
    const response = await apiClient.post(
      '/v1/cart/items/',
      { variant_id: variantId, quantity },
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  /** Add `quantity` hamper boxes, then open the pack popup for the last one. */
  async addHamperBox(templateId: string, quantity = 1) {
    let response: { data?: { hampers?: CartHamper[] } } | null = null;
    const count = Math.min(Math.max(1, Number(quantity) || 1), 10);
    for (let i = 0; i < count; i += 1) {
      response = await cartService.addHamper(templateId);
    }
    const hampers = response?.data?.hampers || [];
    const newest = hampers[hampers.length - 1];
    if (newest) openHamperPack(newest.id);
    return response;
  },

  async addHamper(templateId: string, options: { giftMessage?: string; pack?: HamperPackLine[] } = {}) {
    const response = await apiClient.post(
      '/v1/cart/hampers/',
      { template_id: templateId, gift_message: options.giftMessage || '', pack: options.pack || [] },
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  async fitHamper(templateId: string, lines: HamperPackLine[], hamperId?: string) {
    const response = await apiClient.post(
      '/v1/cart/hampers/fit/',
      { template_id: templateId, lines, hamper_id: hamperId || null },
      { headers: getCartHeaders() }
    );
    return (response.data?.data ?? response.data) as HamperFit;
  },

  async packHamper(hamperId: string, lines: HamperPackLine[]) {
    const response = await apiClient.post(
      `/v1/cart/hampers/${hamperId}/pack/`,
      { lines },
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  async unpackHamper(hamperId: string, itemIds?: string[]) {
    const response = await apiClient.post(
      `/v1/cart/hampers/${hamperId}/unpack/`,
      itemIds?.length ? { item_ids: itemIds } : {},
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  async swapHamperBox(hamperId: string, templateId: string) {
    const response = await apiClient.post(
      `/v1/cart/hampers/${hamperId}/box/`,
      { template_id: templateId },
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  /** Boxes to offer for the whole cart; empty while hampers are switched off. */
  async listGiftBoxes(hamperId?: string): Promise<GiftBoxOption[]> {
    const response = await apiClient.get('/v1/cart/hampers/options/', {
      headers: getCartHeaders(),
      params: hamperId ? { hamper_id: hamperId } : undefined,
    });
    const rows = response.data?.data;
    return Array.isArray(rows) ? (rows as GiftBoxOption[]) : [];
  },

  /** Put the whole cart into a box; what does not fit stays outside it. */
  async giftWrap(templateId: string, hamperId?: string) {
    const response = await apiClient.post(
      '/v1/cart/hampers/gift/',
      { template_id: templateId, hamper_id: hamperId || null },
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  async updatePackedItem(hamperId: string, itemId: string, quantity: number) {
    const response = await apiClient.patch(
      `/v1/cart/hampers/${hamperId}/items/${itemId}/`,
      { quantity },
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  async setHamperGiftMessage(hamperId: string, giftMessage: string) {
    const response = await apiClient.patch(
      `/v1/cart/hampers/${hamperId}/`,
      { gift_message: giftMessage },
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  async removeHamper(hamperId: string) {
    const response = await apiClient.delete(`/v1/cart/hampers/${hamperId}/`, {
      headers: getCartHeaders(),
    });
    return response.data;
  },

  async mergeGuestCart(sessionKey: string) {
    const response = await apiClient.post('/v1/cart/merge/', { session_key: sessionKey });
    return response.data;
  },

  async updateItem(itemId: string, quantity: number) {
    const response = await apiClient.patch(
      `/v1/cart/items/${itemId}/`,
      { quantity },
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  async removeItem(itemId: string) {
    const response = await apiClient.delete(`/v1/cart/items/${itemId}/`, {
      headers: getCartHeaders(),
    });
    return response.data;
  },

  async syncLocalCartItems(items: Array<{ variantId: string; quantity: number }>) {
    try {
      await cartService.clearCart();
    } catch {
      // If cart wasn't present yet, continue and add current local items.
    }

    for (const item of items) {
      if (!isUUID(item.variantId)) continue;
      if (!Number.isFinite(item.quantity) || item.quantity < 1) continue;
      await cartService.addItem(item.variantId, item.quantity);
    }
  },

  async calculateSurcharge(payload: {
    shipping_address: { country: string; state: string; pincode: string };
    payment_method?: string;
  }) {
    const isAuthenticated = Boolean(localStorage.getItem('auth_token'));
    const body = {
      ...payload,
      ...(isAuthenticated ? {} : { session_key: getGuestCartToken() }),
    };

    const response = await apiClient.post('/v1/surcharge/calculate/', body, {
      headers: getCartHeaders(),
    });
    return response.data;
  },

  async applyCoupon(couponCode: string) {
    const response = await apiClient.post(
      '/v1/cart/apply-coupon/',
      { coupon_code: couponCode },
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  async removeCoupon() {
    const response = await apiClient.post(
      '/v1/cart/remove-coupon/',
      {},
      { headers: getCartHeaders() }
    );
    return response.data;
  },

  async listCoupons() {
    const response = await apiClient.get('/v1/cart/coupons/', {
      headers: getCartHeaders(),
    });
    return response.data as {
      data?: {
        coupons?: CartCouponSummary[];
        applied_coupon_code?: string | null;
      };
    };
  },
};

export default cartService;
