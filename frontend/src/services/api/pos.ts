import apiClient from './client';

/**
 * Counter API.
 *
 * Note what none of these send: a price. The till posts variant ids and
 * quantities, and every figure comes back from the server. A counter tablet is
 * shared, unlocked, and handled by whoever is standing at the stall.
 */

export interface PosTerminal {
  id: string;
  code: string;
  name: string;
  location: string;
  is_active: boolean;
  /** Present on the management endpoints; the counter never reads these. */
  created_at?: string;
  has_open_shift?: boolean;
  shift_count?: number;
  order_count?: number;
}

export interface PosTerminalWrite {
  code: string;
  name: string;
  location?: string;
  is_active?: boolean;
}

export interface PosShift {
  id: string;
  terminal: string;
  terminal_code: string;
  status: 'open' | 'closed';
  opened_at: string;
  opening_float: string;
  closed_at: string | null;
  counted_cash: string | null;
  expected_cash: string | null;
  variance: string | null;
  cash_taken: string;
  expected_cash_now: string;
  part_paid_orders: Array<{ id: string; order_number: string; grand_total: string }>;
}

export interface ShiftSummary {
  shift_id: string;
  terminal: string;
  opened_at: string;
  closed_at: string | null;
  orders: number;
  by_tender: Record<string, { total: string; count?: number }>;
  cash_taken: string;
  cash_movements_net: string;
  opening_float: string;
  expected_cash: string;
  counted_cash: string | null;
  variance: string | null;
  manual_discounts: string;
  coupon_discounts: string;
  part_paid_open: number;
  /** Staff-confirmed Paytm UPI payments, to tick off against the Paytm app at close. */
  paytm_upi?: Array<{ order_number: string; amount: string; reference: string; at: string; by: string }>;
  /** Staff-confirmed PhonePe QR payments, to tick off against the PhonePe Business app at close. */
  phonepe_upi?: Array<{ order_number: string; amount: string; reference: string; at: string; by: string }>;
  /** Money spent during the shift. Cash ones are already inside cash_movements_net. */
  expenses?: ExpenseTotals & { items: ShiftExpenseRow[] };
  /** Advance bookings made on this shift, and booking money taken on it. */
  bookings?: { booked_count: number; advances_booked: string; booking_payments: string };
  /** Open advances taken on this shift. Not sales; the cash is in expected_cash. */
  advances?: { count: number; total: string; cash: string; paytm: string; phonepe: string };
}

/** An advance booking: part paid now, the balance on a due date. */
export interface PosBooking {
  id: string;
  order_id: string;
  order_number: string;
  state: 'open' | 'overdue' | 'settled' | 'cancelled';
  due_date: string;
  note: string;
  advance_amount: string;
  grand_total: string;
  amount_paid: string;
  balance_due: string;
  contact_name: string;
  contact_phone: string;
  fulfilment_type: string;
  hamper_count: number;
  created_at: string;
  created_by: string;
  cancelled_at: string | null;
  cancel_reason: string;
}

/** Money left before choosing any products. Comes off the customer's next bill. */
export interface PosAdvance {
  id: string;
  number: string;
  state: 'open' | 'overdue' | 'used' | 'cancelled';
  contact_name: string;
  contact_phone: string;
  contact_email: string;
  amount: string;
  used: string;
  remaining: string;
  method: 'cash' | 'paytm' | 'phonepe';
  upi_reference: string;
  expected_date: string;
  note: string;
  /** Bills it has been used on. */
  bills: Array<{ order_id: string; order_number: string; amount: string }>;
  created_at: string;
  created_by: string;
  /** Unused and taken on the shift still open: may be removed as a wrong entry. */
  can_void: boolean;
  was_mistake: boolean;
  cancel_reason: string;
}

/** What the advance slip prints. */
export interface AdvanceSlip {
  number: string;
  date: string;
  counter: string;
  customer: { name: string; phone: string };
  amount: string;
  paid_by: string;
  reference: string;
  used: string;
  remaining: string;
  expected_date: string;
  note: string;
  terms: string;
  store: ReceiptData['store'];
}

export interface ExpenseTotals {
  cash: string;
  upi: string;
  total: string;
  count: number;
}

export interface ShiftExpenseRow {
  id: string;
  payment_mode: 'cash' | 'upi';
  amount: string;
  remarks: string;
  upi_reference: string;
  has_bill: boolean;
  voided: boolean;
  at: string;
  by: string;
}

export interface PosExpense {
  id: string;
  payment_mode: 'cash' | 'upi';
  amount: string;
  remarks: string;
  bill_image: string | null;
  upi_reference: string;
  shift: string | null;
  terminal: string;
  created_by: string;
  created_at: string;
  is_voided: boolean;
  voided_at: string | null;
  voided_by: string;
  void_reason: string;
  /** Present when the expense is on a shift: the drawer after it. */
  expected_cash_now?: string;
}

/** A barcode-less piece photographed at the counter. Never a catalogue product. */
export interface QuickItem {
  id: string;
  name: string;
  price: string;
  quantity: number;
  image: string | null;
  is_active: boolean;
  created_by: string;
  created_at: string;
}

/** Admin → Quick Items row: adds units sold and whether it can be deleted (never sold). */
export interface QuickItemAdminRow extends QuickItem {
  sold_units: number;
  can_delete: boolean;
}

/** Cart key for a quick item, so it can never collide with a variant id. */
export const QUICK_PREFIX = 'quick:';

/** A quick item shaped like a catalogue row, so the grid and cart treat it the same. */
export function quickItemToRow(item: QuickItem): CatalogueRow {
  return {
    variant_id: `${QUICK_PREFIX}${item.id}`,
    quick_item_id: item.id,
    sku: 'No barcode',
    barcode: null,
    stock_id: null,
    product_name: item.name,
    variant_name: '',
    price: item.price,
    compare_at_price: null,
    stock: item.quantity,
    track_inventory: true,
    low_stock: item.quantity <= 1,
    image: item.image,
  };
}

export interface CatalogueRow {
  variant_id: string;
  sku: string;
  /** The number on the variant's printed label. */
  barcode?: string | null;
  /** The product's counter stock reference. Null until someone assigns one. */
  stock_id: number | null;
  product_name: string;
  variant_name: string;
  price: string;
  compare_at_price: string | null;
  stock: number;
  track_inventory: boolean;
  low_stock: boolean;
  /** Product's primary image, small derivative. Null when none is uploaded. */
  image: string | null;
  /** Set when this row is a quick item (no barcode); variant_id is then a cart key only. */
  quick_item_id?: string;
  /** A personalised photo piece: printed after the sale, so it can't be handed over. */
  needs_photos?: boolean;
  /** Marked "No discount at the counter": only an admin can lower its price. */
  no_discount?: boolean;
  /** The product's category and its parents, nearest first — for hamper slots. */
  category_ids?: string[];
  /** For "switch variant" on the cart. Absent on quick items. */
  product_id?: string | null;
  /** The catalogue's regular price (price above is the offer price when one runs). */
  regular_price?: string;
}

/** A hamper rung up at the counter, as the server takes it. */
export interface PosHamperLine {
  template_id: string;
  gift_message?: string;
  items: Array<{ variant_id: string; quantity: number }>;
}

/** One sale line: a catalogue variant or a quick item, never a price. */
export interface CartLine {
  variant_id?: string;
  quick_item_id?: string;
  quantity: number;
  /** A price for this sale only. The server checks it. */
  price?: string;
  price_reason?: string;
}

/** Reasons for a changed price on a line — the same list the server accepts. */
export const PRICE_REASONS = [
  { value: 'display_piece', label: 'Display piece' },
  { value: 'minor_defect', label: 'Minor defect' },
  { value: 'bulk_purchase', label: 'Bulk purchase' },
  { value: 'repeat_customer', label: 'Repeat customer' },
  { value: 'price_match', label: 'Price match' },
  { value: 'price_correction', label: 'Price correction (tag says otherwise)' },
] as const;

/** How far below the list price staff may go without an admin (server enforces). */
export const STAFF_PRICE_CEILING_PCT = 10;

/** A cart put aside: ids, quantities and choices. Prices and stock are re-read on opening. */
export interface HeldBillData {
  lines: CartLine[];
  hampers: PosHamperLine[];
  customer: {
    id?: string;
    name: string;
    phone: string;
    email: string;
    createAccount: boolean;
    existing?: boolean;
    orders?: number;
    dateOfBirth?: string;
    anniversaryDate?: string;
  } | null;
  fulfilment: 'carry_away' | 'ship' | 'pickup';
  address: {
    full_name: string;
    phone: string;
    line1: string;
    line2: string;
    city: string;
    state: string;
    pincode: string;
  } | null;
  /** Absent on bills held before whole-bill discounts moved to the cart. */
  bill_discount?: BillDiscount | null;
}

export interface HeldBill {
  id: string;
  label: string;
  data: HeldBillData;
  item_count: number;
  /** What the till showed when it was held; not a price promise. */
  subtotal: string;
  terminal: string;
  held_by: string;
  created_at: string;
}

/** A counter sale holding money with a balance still to collect (not a booking). */
export interface PartPaidSale {
  id: string;
  order_number: string;
  grand_total: string;
  amount_paid: string;
  balance_due: string;
  terminal: string | null;
  contact_name: string;
  contact_phone: string;
  created_at: string;
}

export interface PosOrder {
  order_id: string;
  order_number: string;
  subtotal: string;
  discount_amount: string;
  grand_total: string;
  fulfilment_type: string;
}

export interface PaymentState {
  order_number: string;
  /** Signed, relative link to the A4 invoice PDF (the unsigned URL is refused). */
  invoice_url?: string;
  payment_status: string;
  subtotal: string;
  /** Coupon discount. Separate from the manual one — they report differently. */
  discount_amount: string;
  manual_discount_amount: string;
  manual_discount_reason: string;
  /** What a whole-bill discount may be taken from (absent from older servers). */
  manual_discount_base?: string;
  /** Items a whole-bill discount skips, and why. */
  manual_discount_excluded?: Array<{ name: string; why: 'already_discounted' | 'no_discount' }>;
  /** Taken off by item discounts. Already inside the subtotal. */
  item_savings?: string;
  tax_amount: string;
  shipping_cost: string;
  grand_total: string;
  contact_name: string;
  contact_phone: string;
  contact_email: string;
  contact_date_of_birth?: string | null;
  contact_anniversary_date?: string | null;
  /** The order's own lines — what "back to cart" refills from. */
  items: Array<{ variant_id: string; quantity: number; price?: string; price_reason?: string }>;
  /** Quick-item lines on the order (absent from older servers). */
  quick_items?: Array<{ quick_item_id: string; quantity: number; price?: string; price_reason?: string }>;
  /** Hampers on the order, contents only (the template names the box). */
  hampers?: Array<{
    template_id: string | null;
    name: string;
    gift_message: string;
    items: Array<{ variant_id: string; quantity: number }>;
  }>;
  amount_paid: string;
  balance_due: string;
  /** Set when the sale is an advance booking. */
  booking?: PosBooking | null;
  /** An open advance used on this sale, and how much of it. */
  advance?: (PosAdvance & { used_here: string }) | null;
  /** Handed over at the counter, or sent by courier. */
  fulfilment_type?: 'carry_away' | 'ship' | 'pickup';
  shipping_address?: Record<string, unknown>;
  /** Which rail the counter is using for UPI. 'paytm' = staff confirm with the UPI reference. */
  upi_provider?: 'paytm' | 'razorpay';
  tenders: Array<{
    method: string;
    provider?: string;
    amount: string;
    status: string;
    /** Paytm UPI reference typed by staff, for matching at close. */
    reference?: string;
    at: string;
  }>;
}

/** UPI taken on the shop's own devices and confirmed by staff with the reference. */
export type ManualUpiProvider = 'paytm' | 'phonepe';

/** Display name for a tender's provider. */
export const UPI_PROVIDER_NAMES: Record<string, string> = {
  razorpay: 'Razorpay',
  paytm: 'Paytm',
  phonepe: 'PhonePe',
};

/**
 * What the counter gets back when it asks for UPI.
 *
 *  - 'qr' / 'link' — Razorpay dynamic QR, settled by webhook (legacy rail).
 *  - 'upi_intent'  — QR for the shop's Paytm merchant UPI with the balance
 *                    pre-filled; staff confirm once the Soundbox announces it.
 *  - 'device'      — no merchant UPI ID configured: customer scans the Paytm
 *                    standee; staff confirm the same way.
 */
export interface UpiCollection {
  kind: 'qr' | 'link' | 'upi_intent' | 'device';
  provider?: 'paytm' | 'razorpay';
  transaction_id: string;
  qr_id: string;
  image_url?: string;
  payment_url?: string;
  upi_uri?: string;
  payee?: string;
  vpa?: string;
  amount: string;
  note?: string;
  close_by?: number | null;
  requires_confirmation?: boolean;
}

/** What was bought on a phone number, whether or not it has an account. */
export interface CustomerHistorySummary {
  key: string;
  name: string;
  email: string;
  orders: number;
  spent: string;
  last_order: string | null;
  /** ISO yyyy-mm-dd, from the account or a past sale in the same name. */
  date_of_birth?: string | null;
  anniversary_date?: string | null;
}

/** Someone who has bought here: an account, or just a phone number on past sales. */
export interface PosCustomer extends CustomerHistorySummary {
  other_names: string[];
  phone: string;
  account_id: string | null;
}

/** A discount on the whole bill, chosen in the cart. */
export interface BillDiscount {
  percent?: string;
  amount?: string;
  reason: string;
}

/** A manager's login for a discount past the staff limit. Never stored. */
export interface DiscountApproval {
  approver_email: string;
  approver_password: string;
}

export interface CustomerLookup {
  found: boolean;
  conflict: boolean;
  reason: string;
  /** Absent from older servers. */
  history?: CustomerHistorySummary;
  customer?: {
    id: string;
    name: string;
    email: string;
    phone: string;
    orders: number;
    /** ISO yyyy-mm-dd, or null. Returned so staff don't re-ask a regular. */
    date_of_birth: string | null;
    anniversary_date: string | null;
  };
}

const posService = {
  /** Phone is the identity at a counter, so this runs before anything else. */
  lookupCustomer: async (phone: string): Promise<CustomerLookup> => {
    const { data } = await apiClient.get('/v1/pos/customers/lookup/', { params: { phone } });
    return data;
  },

  /** People by any part of a phone number, a name or an email. */
  searchCustomers: async (q: string): Promise<{ results: PosCustomer[]; has_more: boolean }> => {
    const { data } = await apiClient.get('/v1/pos/customers/search/', { params: { q } });
    return data;
  },

  /** One person and everything they bought, newest first. */
  customerHistory: async (
    key: string,
    offset = 0,
  ): Promise<{ customer: PosCustomer; results: PosPurchase[]; has_more: boolean }> => {
    const { data } = await apiClient.get('/v1/pos/customers/history/', { params: { key, offset } });
    return data;
  },

  /** Categories with something to sell, for the till's filter. */
  categories: async (): Promise<Array<{ id: string; name: string }>> => {
    const { data } = await apiClient.get('/v1/pos/categories/');
    return data;
  },

  /** Checks a manager's login. The sale checks it again. */
  checkApproval: async (approval: DiscountApproval): Promise<{ approved_by: string }> => {
    const { data } = await apiClient.post('/v1/pos/discount-approval/', approval);
    return data;
  },

  /**
   * Set an existing customer's occasion dates from the counter.
   *
   * Only for someone who already has an account. For a new customer the dates
   * go on the sale instead — there is nothing to attach them to until the
   * money lands and the account is created.
   */
  setCustomerOccasions: async (
    userId: string,
    payload: { date_of_birth?: string | null; anniversary_date?: string | null },
  ): Promise<{ id: string; date_of_birth: string | null; anniversary_date: string | null }> => {
    const { data } = await apiClient.patch(`/v1/pos/customers/${userId}/occasions/`, payload);
    return data;
  },

  // ── Terminals and shifts ────────────────────────────────
  terminals: async (): Promise<PosTerminal[]> => {
    const { data } = await apiClient.get('/v1/pos/terminals/');
    return data;
  },

  // ── Terminal management (Settings → POS Terminals, admin only) ──
  /** Includes deactivated terminals. The server serves those to admins only. */
  allTerminals: async (): Promise<PosTerminal[]> => {
    const { data } = await apiClient.get('/v1/pos/terminals/', {
      params: { include_inactive: true },
    });
    return data;
  },

  createTerminal: async (payload: PosTerminalWrite): Promise<PosTerminal> => {
    const { data } = await apiClient.post('/v1/pos/terminals/', payload);
    return data;
  },

  updateTerminal: async (id: string, payload: Partial<PosTerminalWrite>): Promise<PosTerminal> => {
    const { data } = await apiClient.patch(`/v1/pos/terminals/${id}/`, payload);
    return data;
  },

  deleteTerminal: async (id: string): Promise<void> => {
    await apiClient.delete(`/v1/pos/terminals/${id}/`);
  },

  currentShift: async (terminalId?: string): Promise<PosShift | null> => {
    const { data } = await apiClient.get('/v1/pos/shifts/current/', {
      params: terminalId ? { terminal: terminalId } : undefined,
    });
    return data.shift;
  },

  openShift: async (terminal: string, openingFloat: string): Promise<PosShift> => {
    const { data } = await apiClient.post('/v1/pos/shifts/open/', {
      terminal,
      opening_float: openingFloat,
    });
    return data;
  },

  shiftSummary: async (shiftId: string): Promise<ShiftSummary> => {
    const { data } = await apiClient.get(`/v1/pos/shifts/${shiftId}/summary/`);
    return data;
  },

  closeShift: async (
    shiftId: string,
    countedCash: string,
    note = '',
    force = false,
  ): Promise<PosShift> => {
    const { data } = await apiClient.post(`/v1/pos/shifts/${shiftId}/close/`, {
      counted_cash: countedCash,
      note,
      force,
    });
    return data;
  },

  // ── Selling ─────────────────────────────────────────────
  catalogue: async (
    q: string,
    page: { category?: string; limit?: number; offset?: number } = {},
  ): Promise<CatalogueRow[]> => {
    const { data } = await apiClient.get('/v1/pos/catalogue/', { params: { q, ...page } });
    return data;
  },

  /**
   * One scanned code → one sellable variant (label barcode, then exact SKU,
   * then a stock ID that names a single-variant product). Rejects with the
   * server's 404/409 when nothing — or more than one thing — matches.
   */
  scan: async (code: string): Promise<CatalogueRow> => {
    const { data } = await apiClient.get('/v1/pos/scan/', { params: { code } });
    return data;
  },

  /** Re-read price and stock for a restored cart. Never trust what the browser kept. */
  catalogueByIds: async (ids: string[]): Promise<CatalogueRow[]> => {
    if (!ids.length) return [];
    const { data } = await apiClient.get('/v1/pos/catalogue/', { params: { ids: ids.join(',') } });
    return data;
  },

  /** Every sellable variant of one product — the cart's "switch variant". */
  catalogueByProduct: async (productId: string): Promise<CatalogueRow[]> => {
    const { data } = await apiClient.get('/v1/pos/catalogue/', { params: { product: productId } });
    return data;
  },

  /** Fix a product from the till: name, regular price, shelf count (with a reason). */
  editCatalogue: async (
    variantId: string,
    payload: { product_name?: string; price?: string; on_hand?: number; stock_reason?: string },
  ): Promise<CatalogueRow> => {
    const { data } = await apiClient.patch(`/v1/pos/catalogue/${variantId}/`, payload);
    return data;
  },

  quote: async (items: CartLine[], couponCode = '') => {
    const { data } = await apiClient.post('/v1/pos/quote/', {
      items,
      coupon_code: couponCode,
    });
    return data;
  },

  createOrder: async (payload: {
    items: CartLine[];
    /** Optional; omitted when the sale has no hampers. */
    hampers?: PosHamperLine[];
    shift: string;
    coupon_code?: string;
    contact_name?: string;
    contact_phone?: string;
    contact_email?: string;
    /**
     * Optional occasion dates taken at the counter. They ride on the order and
     * are copied onto the customer once the sale is linked to one — which is
     * only after settlement, since a new account does not exist before then.
     */
    date_of_birth?: string | null;
    anniversary_date?: string | null;
    /** Whether a NEW account may be created. An existing one is linked regardless. */
    create_account?: boolean;
    fulfilment_type?: 'carry_away' | 'ship' | 'pickup';
    shipping_address?: Record<string, unknown>;
    bill_discount?: BillDiscount;
    /** An open advance to take off this bill. */
    advance?: string;
    approver_email?: string;
    approver_password?: string;
  }): Promise<PosOrder> => {
    const { data } = await apiClient.post('/v1/pos/orders/', payload);
    return data;
  },

  // ── Taking money ────────────────────────────────────────
  cashTender: async (
    shiftId: string,
    payload: { order: string; amount_applied: string; cash_received?: string },
  ) => {
    const { data } = await apiClient.post(`/v1/pos/shifts/${shiftId}/cash-tender/`, payload);
    return data;
  },

  /** `amount` only for an advance (less than the balance); omitted = the whole balance. */
  upiCollection: async (orderId: string, shiftId: string, replaces?: string, amount?: string): Promise<UpiCollection> => {
    const { data } = await apiClient.post(`/v1/pos/orders/${orderId}/upi/`, {
      shift: shiftId,
      replaces,
      ...(amount ? { amount } : {}),
    });
    return data;
  },

  /**
   * Staff confirming a UPI payment received on the shop's own merchant UPI —
   * the Paytm device (default) or the PhonePe QR.
   * No amount is sent — the server credits the outstanding balance.
   */
  upiTender: async (
    shiftId: string,
    payload: { order: string; reference: string; provider?: ManualUpiProvider; amount?: string },
  ) => {
    const { data } = await apiClient.post(`/v1/pos/shifts/${shiftId}/upi-tender/`, payload);
    return data as {
      tender_id: string;
      amount_applied: string;
      reference: string;
      order_payment_status: string;
      balance_due: string;
    };
  },

  /** Polls our own backend — never Razorpay. Only a verified webhook turns this green. */
  paymentState: async (orderId: string): Promise<PaymentState> => {
    const { data } = await apiClient.get(`/v1/pos/orders/${orderId}/payment-state/`);
    return data;
  },

  // ── Advance bookings ────────────────────────────────────
  bookOrder: async (orderId: string, payload: { shift?: string; due_date: string; note?: string }) => {
    const { data } = await apiClient.post(`/v1/pos/orders/${orderId}/book/`, payload);
    return data as PosBooking;
  },

  bookings: async (state: 'open' | 'overdue' | 'settled' | 'cancelled' | 'all' = 'open') => {
    const { data } = await apiClient.get('/v1/pos/bookings/', { params: { state } });
    return data as PosBooking[];
  },

  cancelBooking: async (bookingId: string, reason: string) => {
    const { data } = await apiClient.post(`/v1/pos/bookings/${bookingId}/cancel/`, { reason });
    return data as PosBooking;
  },

  // ── Open advances (products chosen later) ───────────────
  advances: async (state: PosAdvance['state'] = 'open'): Promise<PosAdvance[]> => {
    const { data } = await apiClient.get('/v1/pos/advances/', { params: { state } });
    return data;
  },

  advance: async (id: string): Promise<PosAdvance> => {
    const { data } = await apiClient.get(`/v1/pos/advances/${id}/`);
    return data;
  },

  /** The till makes the id, so a repeated request can't take the money twice. */
  takeAdvance: async (payload: {
    id: string;
    shift: string;
    contact_name: string;
    contact_phone: string;
    contact_email?: string;
    amount: string;
    method: PosAdvance['method'];
    upi_reference?: string;
    expected_date: string;
    note?: string;
  }): Promise<PosAdvance> => {
    const { data } = await apiClient.post('/v1/pos/advances/', payload);
    return data;
  },

  /** Keeps the unused part. `mistake` removes a wrong entry instead (same shift only). */
  cancelAdvance: async (id: string, reason: string, mistake = false): Promise<PosAdvance> => {
    const { data } = await apiClient.post(`/v1/pos/advances/${id}/cancel/`, { reason, mistake });
    return data;
  },

  advanceSlip: async (id: string): Promise<AdvanceSlip> => {
    const { data } = await apiClient.get(`/v1/pos/advances/${id}/slip/`);
    return data;
  },

  partPaidOrders: async (): Promise<PartPaidSale[]> => {
    const { data } = await apiClient.get('/v1/pos/orders/part-paid/');
    return data;
  },

  // ── Held bills ──────────────────────────────────────────
  heldBills: async (): Promise<HeldBill[]> => {
    const { data } = await apiClient.get('/v1/pos/held-bills/');
    return data;
  },

  holdBill: async (payload: {
    id: string;
    label: string;
    subtotal: string;
    terminal?: string | null;
    data: HeldBillData;
  }): Promise<HeldBill> => {
    const { data } = await apiClient.post('/v1/pos/held-bills/', payload);
    return data;
  },

  /** Takes the bill off the list for this till; 409 if another till got it first. */
  openHeldBill: async (id: string, claimKey: string): Promise<HeldBill> => {
    const { data } = await apiClient.post(`/v1/pos/held-bills/${id}/open/`, { claim_key: claimKey });
    return data;
  },

  discardHeldBill: async (id: string): Promise<HeldBill> => {
    const { data } = await apiClient.post(`/v1/pos/held-bills/${id}/discard/`, {});
    return data;
  },

  voidSale: async (orderId: string, reason: string) => {
    const { data } = await apiClient.post(`/v1/pos/orders/${orderId}/void/`, { reason });
    return data as {
      order_number: string;
      status: string;
      payment_status: string;
      /** UPI received on Paytm for this sale that must be refunded from the Paytm app. */
      paytm_upi_to_refund?: string;
      /** UPI received on the PhonePe QR that must be refunded from the PhonePe Business app. */
      phonepe_upi_to_refund?: string;
    };
  },
};

export interface ExpenseFilters {
  shift?: string;
  mode?: 'cash' | 'upi';
  from?: string;
  to?: string;
  limit?: number;
}

/** Quick items and expenses. Uploads are multipart; everything else is as above. */
export const quickItemService = {
  search: async (q: string): Promise<QuickItem[]> => {
    const { data } = await apiClient.get('/v1/pos/quick-items/', { params: { q } });
    return data;
  },

  /** Re-read price and count for a restored cart. */
  byIds: async (ids: string[]): Promise<QuickItem[]> => {
    if (!ids.length) return [];
    const { data } = await apiClient.get('/v1/pos/quick-items/', { params: { ids: ids.join(',') } });
    return data;
  },

  create: async (payload: { name: string; price: string; quantity: number; image?: Blob | null }): Promise<QuickItem> => {
    const form = new FormData();
    form.append('name', payload.name);
    form.append('price', payload.price);
    form.append('quantity', String(payload.quantity));
    if (payload.image) form.append('image', payload.image, 'photo.jpg');
    const { data } = await apiClient.post('/v1/pos/quick-items/', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return data;
  },

  // ── Housekeeping (Admin → Quick Items, and the till's hide button) ──
  manage: async (params: { status?: 'active' | 'hidden' | 'all'; q?: string } = {}): Promise<QuickItemAdminRow[]> => {
    const { data } = await apiClient.get('/v1/pos/quick-items/manage/', { params });
    return data;
  },

  /** Name / price / count fixes, or hide (is_active: false) / un-hide. */
  update: async (
    id: string,
    payload: Partial<{ name: string; price: string; quantity: number; is_active: boolean }>,
  ): Promise<QuickItem> => {
    const { data } = await apiClient.patch(`/v1/pos/quick-items/${id}/`, payload);
    return data;
  },

  /** Only for a quick item that was never sold; sold ones must be hidden. */
  remove: async (id: string): Promise<void> => {
    await apiClient.delete(`/v1/pos/quick-items/${id}/`);
  },

  /** Delete every never-sold quick item older than N days (dryRun only counts). */
  cleanup: async (olderThanDays: number, dryRun = false): Promise<{ count: number }> => {
    const { data } = await apiClient.post('/v1/pos/quick-items/cleanup/', {
      older_than_days: olderThanDays,
      dry_run: dryRun,
    });
    return data;
  },
};

export const expenseService = {
  list: async (filters: ExpenseFilters = {}): Promise<{ totals: ExpenseTotals; results: PosExpense[] }> => {
    const { data } = await apiClient.get('/v1/pos/expenses/', { params: filters });
    return data;
  },

  create: async (payload: {
    payment_mode: 'cash' | 'upi';
    amount: string;
    remarks: string;
    upi_reference?: string;
    shift?: string;
    bill_image?: Blob | null;
  }): Promise<PosExpense> => {
    const form = new FormData();
    form.append('payment_mode', payload.payment_mode);
    form.append('amount', payload.amount);
    form.append('remarks', payload.remarks);
    if (payload.upi_reference) form.append('upi_reference', payload.upi_reference);
    if (payload.shift) form.append('shift', payload.shift);
    if (payload.bill_image) form.append('bill_image', payload.bill_image, 'bill.jpg');
    const { data } = await apiClient.post('/v1/pos/expenses/', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return data;
  },

  void: async (id: string, reason: string): Promise<PosExpense> => {
    const { data } = await apiClient.post(`/v1/pos/expenses/${id}/void/`, { reason });
    return data;
  },
};

export default posService;

// ─────────────────────────────────────────────────────────────
//  80 mm receipts (counter sales and online orders)
// ─────────────────────────────────────────────────────────────

export interface ReceiptLine {
  name: string;
  quantity: number;
  rate: string;
  amount: string;
  /** The usual price, when this piece was discounted on the bill. */
  list_rate?: string;
}

export interface ReceiptPayment {
  label: string;
  amount: string;
  reference: string;
  cash_received?: string;
  change_given?: string;
}

export type ReceiptFulfilment =
  | { kind: 'handed_over'; at: string }
  | { kind: 'to_be_shipped'; ship_to: string }
  | { kind: 'shipped'; ship_to: string; courier: string; aggregator: string; awb: string; tracking_url: string }
  | { kind: 'local_delivery'; ship_to: string; rider: string }
  | { kind: 'pickup' }
  | { kind: 'pickup_ready'; at: string }
  | { kind: 'collected'; at: string };

/** Photo pieces on the order: where to upload, and when it will be ready. */
export interface ReceiptPhotos {
  url: string;
  /** data: URI of the QR code (SVG). */
  qr: string;
  photos_needed: number;
  submitted: boolean;
  ready_label: string;
  ready_by: string;
  production_days: number;
  link_valid_until: string;
}

export interface ReceiptData {
  order_id: string;
  title: string;
  channel: 'pos' | 'online';
  number_label: string;
  number: string;
  date: string;
  cashier: string;
  counter: string;
  customer: { name: string; phone: string };
  lines: ReceiptLine[];
  item_count: number;
  quantity_total: number;
  subtotal: string;
  adjustments: Array<{ label: string; amount: string }>;
  total: string;
  /** "You saved" figure; empty unless the bill has item discounts. */
  savings?: string;
  payments: ReceiptPayment[];
  balance_due: string;
  /** Left on the customer's open advance after this bill; empty when nothing. */
  advance_left?: string;
  /** Advance booking block, printed under the payments. */
  booking?: {
    due_date: string;
    advance: string;
    balance: string;
    note: string;
    cancelled: boolean;
    terms: string;
  } | null;
  fulfilment: ReceiptFulfilment;
  photos?: ReceiptPhotos | null;
  store: {
    name: string;
    tagline: string;
    address_lines: string[];
    phone: string;
    email: string;
    website: string;
  };
  footer: { policy_lines: string[]; thanks_lines: string[] };
  copy_number: number | null;
  is_duplicate: boolean;
}

export const receiptService = {
  /** What the receipt would say. Logs nothing. */
  preview: async (orderId: string): Promise<ReceiptData> => {
    const { data } = await apiClient.get(`/v1/pos/orders/${orderId}/receipt/`);
    return data;
  },
  /** Log a print and get the receipt with its copy number (1 = original). */
  print: async (orderId: string): Promise<ReceiptData> => {
    const { data } = await apiClient.post(`/v1/pos/orders/${orderId}/receipt/`);
    return data;
  },
};

// ─────────────────────────────────────────────────────────────
//  Phone camera handoff (QR on the laptop, camera on the phone)
// ─────────────────────────────────────────────────────────────

export interface PhotoHandoff {
  id: string;
  token: string;
  expires_at: string;
  expired: boolean;
  photos: Array<{ id: string; created_at: string }>;
  snap_url?: string;
  /** QR image as a data: URI. */
  qr?: string;
}

export const photoHandoffService = {
  create: async (purpose = 'quick_item'): Promise<PhotoHandoff> => {
    const { data } = await apiClient.post('/v1/pos/photo-handoff/', {
      purpose,
      origin: window.location.origin,
    });
    return data;
  },
  poll: async (id: string): Promise<PhotoHandoff> => {
    const { data } = await apiClient.get(`/v1/pos/photo-handoff/${id}/`);
    return data;
  },
  photo: async (id: string, photoId: string): Promise<Blob> => {
    const { data } = await apiClient.get(`/v1/pos/photo-handoff/${id}/photos/${photoId}/`, {
      responseType: 'blob',
    });
    return data;
  },
};

/** Used by the phone. No login — the token in the QR is the only credential. */
export const snapService = {
  check: async (token: string): Promise<{ ok: boolean; count: number; max_photos: number }> => {
    const { data } = await apiClient.get(`/v1/pos/snap/${encodeURIComponent(token)}/`);
    return data;
  },
  upload: async (token: string, image: Blob): Promise<{ ok: boolean; count: number; max_photos: number }> => {
    const form = new FormData();
    form.append('image', image, 'photo.jpg');
    const { data } = await apiClient.post(`/v1/pos/snap/${encodeURIComponent(token)}/`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return data;
  },
};

// ─────────────────────────────────────────────────────────────
//  Orders list on the counter
// ─────────────────────────────────────────────────────────────

export interface PosSaleRow {
  id: string;
  order_number: string;
  channel: 'pos' | 'online';
  status: string;
  status_label: string;
  payment_status: string;
  payment_method: string;
  fulfilment_type: string;
  created_at: string;
  /** Local time, already formatted by the server: "01-12 01:05 PM". */
  time: string;
  customer_name: string;
  customer_phone: string;
  item_qty: number;
  grand_total: string;
  tenders: Array<{ label: string; amount: string }>;
  terminal: string;
  cashier: string;
  print_count: number;
  printable: boolean;
  /** Signed, relative link to the A4 invoice PDF. */
  invoice_url: string;
}

/** A past sale with what was in it. */
export interface PosPurchase extends PosSaleRow {
  items: Array<{ name: string; variant: string; quantity: number; image: string | null }>;
}

export interface PosSalesFilters {
  channel?: 'pos' | 'online' | 'all';
  /** YYYY-MM-DD, local day. Empty + q = search all days. */
  date?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

export const salesService = {
  list: async (
    filters: PosSalesFilters = {},
  ): Promise<{ count: number; paid_total: string; has_more: boolean; results: PosSaleRow[] }> => {
    const { data } = await apiClient.get('/v1/pos/sales/', { params: filters });
    return data;
  },
};
