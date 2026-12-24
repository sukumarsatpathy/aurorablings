import { useCallback, useEffect, useMemo, useState } from 'react';

import posService, {
  QUICK_PREFIX,
  quickItemService,
  quickItemToRow,
  type BillDiscount,
  type CartLine,
  type CatalogueRow,
  type PosHamperLine,
} from '@/services/api/pos';
import hamperService, { type HamperTemplate } from '@/services/api/hampers';

export interface CartEntry {
  row: CatalogueRow;
  quantity: number;
  /** A price for this sale only, with its reason. The catalogue price is unchanged. */
  priceOverride?: { price: string; reason: string } | null;
}

/** What a loose line costs on this bill (override if set, else the row's price). */
export const entryPrice = (e: CartEntry) => Number(e.priceOverride?.price ?? e.row.price);

/** What this line's changed price takes off the bill; zero when it isn't lower. */
export const entrySaving = (e: CartEntry) =>
  Math.max(0, Number(e.row.price) - entryPrice(e)) * e.quantity;

/** A hamper being rung up: a box design and the pieces packed into it. */
export interface PosHamper {
  key: string;
  template: HamperTemplate;
  giftMessage: string;
  entries: CartEntry[];
}

export interface HamperSlotUse {
  slotId: string;
  label: string;
  capacity: number;
  used: number;
}

/**
 * Place a hamper's pieces into its slots — most specific category first, the
 * same rule the server applies. Returns slot use and how many units don't fit.
 */
export function hamperUsage(template: HamperTemplate, entries: CartEntry[]) {
  const slots: HamperSlotUse[] = template.slots.map((s) => ({
    slotId: s.id,
    label: s.display_label,
    capacity: s.quantity,
    used: 0,
  }));
  const byCategory = new Map<string, number[]>();
  template.slots.forEach((s, i) => {
    byCategory.set(s.category_id, [...(byCategory.get(s.category_id) || []), i]);
  });
  let overflow = 0;
  for (const { row, quantity } of entries) {
    let left = quantity;
    for (const categoryId of row.category_ids || []) {
      for (const i of byCategory.get(categoryId) || []) {
        const take = Math.min(left, slots[i].capacity - slots[i].used);
        slots[i].used += take;
        left -= take;
      }
      if (!left) break;
    }
    overflow += left;
  }
  const packed = slots.reduce((n, s) => n + s.used, 0);
  return { slots, overflow, packed };
}

export const newKey = () =>
  typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : // Older tablets: still a proper UUID, because the server checks held-bill ids.
      'xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx'.replace(/x/g, () => Math.floor(Math.random() * 16).toString(16));

export const CART_STORAGE_KEY = 'pos_cart_v1';
const STORAGE_KEY = CART_STORAGE_KEY;
/** A cart older than this is yesterday's, not an interrupted sale. */
const MAX_AGE_MS = 4 * 60 * 60 * 1000;

interface Stored {
  savedAt: number;
  /** variant_id is the cart key: a variant id, or "quick:<id>" for a quick item. */
  lines: Array<{ variant_id: string; quantity: number; price?: string; price_reason?: string }>;
  /** Absent in carts saved before hampers existed. */
  hampers?: Array<{ template_id: string; gift_message: string; lines: Array<{ variant_id: string; quantity: number }> }>;
  bill_discount?: BillDiscount | null;
}

/**
 * Today's rows for a set of cart keys. Catalogue variants and quick items are
 * fetched from their own endpoints; a failure on the quick side never costs the
 * catalogue lines — unless `strict`, where any failure is thrown so a held bill
 * is never opened with pieces silently missing.
 */
async function fetchRows(keys: string[], strict = false): Promise<CatalogueRow[]> {
  const variantIds = keys.filter((k) => !k.startsWith(QUICK_PREFIX));
  const quickIds = keys.filter((k) => k.startsWith(QUICK_PREFIX)).map((k) => k.slice(QUICK_PREFIX.length));
  const [variants, quick] = await Promise.all([
    posService.catalogueByIds(variantIds),
    quickItemService.byIds(quickIds).catch((err) => {
      if (strict) throw err;
      return [];
    }),
  ]);
  return [...variants, ...quick.map(quickItemToRow)];
}

/** A server line (variant or quick item) as a cart key. */
function lineKey(line: { variant_id?: string; quick_item_id?: string }): string {
  return line.quick_item_id ? `${QUICK_PREFIX}${line.quick_item_id}` : String(line.variant_id || '');
}

/**
 * The cart for one sale.
 *
 * It survives a refresh, because at a counter a reload is rarely deliberate — a
 * tablet sleeps, a browser is swiped away, someone's thumb finds the wrong
 * corner — and losing a built-up basket in front of a customer is unacceptable.
 *
 * What is *not* restored is any figure. Only variant ids and quantities are kept
 * in the browser; price and stock are re-read from the server on restore, and
 * quantities are capped to whatever is actually on the shelf now. A line whose
 * product has since been deactivated or sold out is dropped and reported, rather
 * than quietly sold at yesterday's price.
 *
 * The store is per-tab (sessionStorage): two tills open on one tablet should not
 * share a basket.
 */
/** Hampers from saved / server lines, with today's templates and rows. */
async function rebuildHampers(
  stored: Array<{ template_id: string | null; gift_message?: string; items: Array<{ variant_id: string; quantity: number }> }>,
  rows: CatalogueRow[],
  strict = false,
): Promise<PosHamper[]> {
  if (!stored.length) return [];
  const templates = await hamperService.list().catch((err) => {
    if (strict) throw err;
    return [] as HamperTemplate[];
  });
  const out: PosHamper[] = [];
  for (const h of stored) {
    const template = templates.find((t) => t.id === h.template_id && t.is_active);
    if (!template) continue;
    const entries: CartEntry[] = [];
    for (const line of h.items) {
      const row = rows.find((r) => r.variant_id === line.variant_id);
      if (row && line.quantity > 0) entries.push({ row, quantity: line.quantity });
    }
    out.push({ key: newKey(), template, giftMessage: h.gift_message || '', entries });
  }
  return out;
}

/** A held bill's cart, re-read against today's catalogue and ready to show. */
export interface PreparedCart {
  entries: CartEntry[];
  hampers: PosHamper[];
  /** What changed while it was held, in words; '' when nothing did. */
  note: string;
}

/**
 * Load a held bill's lines. Throws if anything can't be fetched, so the caller
 * can leave the bill on the list and try again.
 */
export async function prepareCart(lines: CartLine[], heldHampers: PosHamperLine[]): Promise<PreparedCart> {
  const hamperKeys = heldHampers.flatMap((h) => h.items.map((i) => i.variant_id));
  const rows = await fetchRows([...new Set([...lines.map(lineKey), ...hamperKeys])], true);
  const hampers = await rebuildHampers(heldHampers, rows, true);

  // Pieces packed in hampers share the shelf with the loose ones.
  const packed: Record<string, number> = {};
  for (const h of hampers) {
    for (const e of h.entries) packed[e.row.variant_id] = (packed[e.row.variant_id] || 0) + e.quantity;
  }

  const entries: CartEntry[] = [];
  let gone = 0;
  let reduced = 0;
  for (const line of lines) {
    const row = rows.find((r) => r.variant_id === lineKey(line));
    const left = row ? row.stock - (packed[row.variant_id] || 0) : 0;
    const quantity = row?.track_inventory ? Math.min(line.quantity, left) : line.quantity;
    if (!row || quantity <= 0) {
      gone += 1;
      continue;
    }
    if (quantity < line.quantity) reduced += 1;
    entries.push({
      row,
      quantity,
      priceOverride: line.price ? { price: line.price, reason: line.price_reason || '' } : null,
    });
  }
  const lostHampers = heldHampers.length - hampers.length;
  const lostPieces =
    heldHampers.reduce((n, h) => n + h.items.length, 0) -
    hampers.reduce((n, h) => n + h.entries.length, 0);
  const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;
  return {
    entries,
    hampers,
    note: [
      gone ? `${count(gone, 'item')} no longer available` : '',
      reduced ? `${count(reduced, 'item')} reduced to available stock` : '',
      lostHampers ? `${count(lostHampers, 'hamper')} removed — that box is no longer sold` : '',
      lostPieces && !lostHampers ? `${count(lostPieces, 'hamper piece')} no longer available` : '',
    ]
      .filter(Boolean)
      .join(' · '),
  };
}

export function usePosCart() {
  const [entries, setEntries] = useState<CartEntry[]>([]);
  const [hampers, setHampers] = useState<PosHamper[]>([]);
  const [restoring, setRestoring] = useState(true);
  const [restoreNote, setRestoreNote] = useState('');
  /** A discount on the whole bill. Sent with the sale; the server works it out. */
  const [billDiscount, setBillDiscount] = useState<BillDiscount | null>(null);

  // ── restore ───────────────────────────────────────────────
  useEffect(() => {
    let active = true;

    (async () => {
      try {
        const raw = sessionStorage.getItem(STORAGE_KEY);
        if (!raw) return;

        const stored: Stored = JSON.parse(raw);
        if ((!stored?.lines?.length && !stored?.hampers?.length) || Date.now() - stored.savedAt > MAX_AGE_MS) {
          sessionStorage.removeItem(STORAGE_KEY);
          return;
        }

        const hamperLines = (stored.hampers || []).flatMap((h) => h.lines);
        const rows = await fetchRows([...stored.lines, ...hamperLines].map((l) => l.variant_id));
        if (!active) return;
        if (stored.hampers?.length) {
          const restored = await rebuildHampers(
            stored.hampers.map((h) => ({ template_id: h.template_id, gift_message: h.gift_message, items: h.lines })),
            rows,
          );
          if (active) setHampers(restored);
        }

        const rebuilt: CartEntry[] = [];
        let dropped = 0;
        let reduced = 0;

        for (const line of stored.lines) {
          const row = rows.find((r) => r.variant_id === line.variant_id);
          if (!row) {
            dropped += 1;
            continue;
          }
          const capped = row.track_inventory ? Math.min(line.quantity, row.stock) : line.quantity;
          if (capped <= 0) {
            dropped += 1;
            continue;
          }
          if (capped < line.quantity) reduced += 1;
          rebuilt.push({
            row,
            quantity: capped,
            priceOverride: line.price ? { price: line.price, reason: line.price_reason || '' } : null,
          });
        }

        setEntries(rebuilt);
        setBillDiscount(stored.bill_discount || null);
        if (dropped || reduced) {
          setRestoreNote(
            [
              dropped ? `${dropped} item${dropped > 1 ? 's' : ''} no longer available` : '',
              reduced ? `${reduced} reduced to available stock` : '',
            ]
              .filter(Boolean)
              .join(' · '),
          );
        }
      } catch {
        sessionStorage.removeItem(STORAGE_KEY);
      } finally {
        if (active) setRestoring(false);
      }
    })();

    return () => {
      active = false;
    };
  }, []);

  // ── persist ───────────────────────────────────────────────
  useEffect(() => {
    if (restoring) return;
    try {
      if (!entries.length && !hampers.length) {
        sessionStorage.removeItem(STORAGE_KEY);
        // An emptied cart is the next customer's: no discount carries over.
        setBillDiscount(null);
        return;
      }
      const payload: Stored = {
        savedAt: Date.now(),
        lines: entries.map((e) => ({
          variant_id: e.row.variant_id,
          quantity: e.quantity,
          ...(e.priceOverride ? { price: e.priceOverride.price, price_reason: e.priceOverride.reason } : {}),
        })),
        hampers: hampers.map((h) => ({
          template_id: h.template.id,
          gift_message: h.giftMessage,
          lines: h.entries.map((e) => ({ variant_id: e.row.variant_id, quantity: e.quantity })),
        })),
        bill_discount: billDiscount,
      };
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
    } catch {
      // A full or blocked store must never break a sale.
    }
  }, [entries, hampers, billDiscount, restoring]);

  /** Units of each variant across loose lines AND every hamper — they share stock. */
  const unitsInCart = useMemo(() => {
    const totals: Record<string, number> = {};
    for (const e of entries) totals[e.row.variant_id] = (totals[e.row.variant_id] || 0) + e.quantity;
    for (const h of hampers) {
      for (const e of h.entries) totals[e.row.variant_id] = (totals[e.row.variant_id] || 0) + e.quantity;
      const box = h.template.box.variant_id;
      totals[box] = (totals[box] || 0) + 1;
    }
    return totals;
  }, [entries, hampers]);

  const add = useCallback((row: CatalogueRow) => {
    setEntries((current) => {
      const existing = current.find((e) => e.row.variant_id === row.variant_id);
      const packed = hampers.reduce(
        (n, h) => n + h.entries.filter((e) => e.row.variant_id === row.variant_id).reduce((m, e) => m + e.quantity, 0),
        0,
      );
      if (row.track_inventory && (existing?.quantity || 0) + packed >= row.stock) return current;
      if (!existing) return [...current, { row, quantity: 1 }];
      return current.map((e) =>
        e.row.variant_id === row.variant_id ? { ...e, quantity: e.quantity + 1 } : e,
      );
    });
  }, [hampers]);

  const setQuantity = useCallback((variantId: string, quantity: number) => {
    setEntries((current) =>
      current
        .map((e) => {
          if (e.row.variant_id !== variantId) return e;
          const capped = e.row.track_inventory ? Math.min(quantity, e.row.stock) : quantity;
          return { ...e, quantity: capped };
        })
        .filter((e) => e.quantity > 0),
    );
  }, []);

  const remove = useCallback((variantId: string) => {
    setEntries((current) => current.filter((e) => e.row.variant_id !== variantId));
  }, []);

  /**
   * Refill the cart from a set of lines the server gave us.
   *
   * Used when stepping back from a sale to the cart. The tablet's own copy of
   * the basket is gone after a reload — or after the app was rebuilt under the
   * staff member's hands — but the order still knows what was on it, so the
   * lines come back from there. Prices and stock are re-read here, exactly as
   * they are on restore: nothing about a cart is ever trusted from elsewhere.
   */
  const replaceFromLines = useCallback(
    async (
      lines: Array<{ variant_id?: string; quick_item_id?: string; quantity: number; price?: string; price_reason?: string }>,
      serverHampers: Array<{ template_id: string | null; gift_message?: string; items: Array<{ variant_id: string; quantity: number }> }> = [],
    ) => {
      if (!lines.length && !serverHampers.length) return;
      try {
        const hamperKeys = serverHampers.flatMap((h) => h.items.map((i) => i.variant_id));
        const rows = await fetchRows([...lines.map(lineKey), ...hamperKeys]);
        setHampers(await rebuildHampers(serverHampers, rows));
        const rebuilt: CartEntry[] = [];
        for (const line of lines) {
          const key = lineKey(line);
          const row = rows.find((r) => r.variant_id === key);
          if (!row) continue;
          const capped = row.track_inventory ? Math.min(line.quantity, row.stock) : line.quantity;
          if (capped > 0) {
            rebuilt.push({
              row,
              quantity: capped,
              priceOverride: line.price ? { price: line.price, reason: line.price_reason || '' } : null,
            });
          }
        }
        setEntries(rebuilt);
      } catch {
        // The cart on screen is better than no cart. Staff can re-add.
      }
    },
    [],
  );

  /** Put a prepared held bill on the till. */
  const load = useCallback((prepared: PreparedCart, discount: BillDiscount | null = null) => {
    setBillDiscount(discount);
    setEntries(prepared.entries);
    setHampers(prepared.hampers);
    setRestoreNote(prepared.note);
  }, []);

  // ── line edits ────────────────────────────────────────────
  /** Price for this sale only on a loose line; null clears it back to the list price. */
  const setLinePrice = useCallback((variantId: string, override: { price: string; reason: string } | null) => {
    setEntries((current) =>
      current.map((e) => (e.row.variant_id === variantId ? { ...e, priceOverride: override } : e)),
    );
  }, []);

  /** The same for several lines at once (item discounts). */
  const setLinePrices = useCallback(
    (overrides: Record<string, { price: string; reason: string } | null>) => {
      setEntries((current) =>
        current.map((e) =>
          e.row.variant_id in overrides ? { ...e, priceOverride: overrides[e.row.variant_id] } : e,
        ),
      );
    },
    [],
  );

  /**
   * Swap a loose line to another variant of the same product (gold → silver).
   * The quantity carries over, capped to the new variant's stock; a changed
   * price does not (it was set for the other piece). Merges if the new variant
   * is already on the bill.
   */
  const switchVariant = useCallback((fromVariantId: string, row: CatalogueRow) => {
    setEntries((current) => {
      const from = current.find((e) => e.row.variant_id === fromVariantId);
      if (!from) return current;
      const rest = current.filter((e) => e.row.variant_id !== fromVariantId);
      const existing = rest.find((e) => e.row.variant_id === row.variant_id);
      const wanted = from.quantity + (existing?.quantity || 0);
      const capped = row.track_inventory ? Math.min(wanted, Math.max(0, row.stock)) : wanted;
      if (capped <= 0) return rest;
      if (existing) {
        return rest.map((e) => (e.row.variant_id === row.variant_id ? { ...e, row, quantity: capped } : e));
      }
      const index = current.findIndex((e) => e.row.variant_id === fromVariantId);
      const next = [...rest];
      next.splice(index, 0, { row, quantity: capped, priceOverride: null });
      return next;
    });
  }, []);

  /** After the product was edited from the till: refresh its row everywhere on the bill. */
  const refreshRow = useCallback((row: CatalogueRow) => {
    setEntries((current) => current.map((e) => (e.row.variant_id === row.variant_id ? { ...e, row } : e)));
    setHampers((current) =>
      current.map((h) => ({
        ...h,
        entries: h.entries.map((e) => (e.row.variant_id === row.variant_id ? { ...e, row } : e)),
      })),
    );
  }, []);

  // ── hampers ───────────────────────────────────────────────
  const addHamper = useCallback((template: HamperTemplate): string => {
    const key = newKey();
    setHampers((current) => [...current, { key, template, giftMessage: '', entries: [] }]);
    return key;
  }, []);

  const removeHamper = useCallback((key: string) => {
    setHampers((current) => current.filter((h) => h.key !== key));
  }, []);

  const setHamperMessage = useCallback((key: string, giftMessage: string) => {
    setHampers((current) => current.map((h) => (h.key === key ? { ...h, giftMessage } : h)));
  }, []);

  /**
   * Put one unit of `row` into a hamper. Refused (with a reason staff can read
   * out) when the box has no room for that kind of piece or stock is used up.
   */
  const addToHamper = useCallback(
    (key: string, row: CatalogueRow): { ok: boolean; reason?: string } => {
      const hamper = hampers.find((h) => h.key === key);
      if (!hamper) return { ok: false, reason: 'That hamper is no longer on the bill.' };
      if (row.quick_item_id) return { ok: false, reason: 'Quick items cannot go into a hamper.' };
      if (row.track_inventory && (unitsInCart[row.variant_id] || 0) >= row.stock) {
        return { ok: false, reason: `No more ${row.product_name} in stock.` };
      }
      const existing = hamper.entries.find((e) => e.row.variant_id === row.variant_id);
      const next = existing
        ? hamper.entries.map((e) => (e.row.variant_id === row.variant_id ? { ...e, quantity: e.quantity + 1 } : e))
        : [...hamper.entries, { row, quantity: 1 }];
      if (hamperUsage(hamper.template, next).overflow > 0) {
        return { ok: false, reason: `No room for ${row.product_name} in the ${hamper.template.name}.` };
      }
      setHampers((current) => current.map((h) => (h.key === key ? { ...h, entries: next } : h)));
      return { ok: true };
    },
    [hampers, unitsInCart],
  );

  const setHamperQuantity = useCallback((key: string, variantId: string, quantity: number) => {
    setHampers((current) =>
      current.map((h) => {
        if (h.key !== key) return h;
        const next = h.entries
          .map((e) => (e.row.variant_id === variantId ? { ...e, quantity: Math.max(0, quantity) } : e))
          .filter((e) => e.quantity > 0);
        // Growing a line past the box's room is refused; shrinking always works.
        return hamperUsage(h.template, next).overflow > 0 ? h : { ...h, entries: next };
      }),
    );
  }, []);

  /** Move loose pieces into a hamper, as many units as fit. Returns units moved. */
  const packLoose = useCallback(
    (key: string): number => {
      const hamper = hampers.find((h) => h.key === key);
      if (!hamper) return 0;
      let packed = [...hamper.entries];
      const loose = entries.map((e) => ({ ...e }));
      let moved = 0;
      for (const line of loose) {
        if (line.row.quick_item_id) continue;
        while (line.quantity > 0) {
          const existing = packed.find((e) => e.row.variant_id === line.row.variant_id);
          const trial = existing
            ? packed.map((e) => (e.row.variant_id === line.row.variant_id ? { ...e, quantity: e.quantity + 1 } : e))
            : [...packed, { row: line.row, quantity: 1 }];
          if (hamperUsage(hamper.template, trial).overflow > 0) break;
          packed = trial;
          line.quantity -= 1;
          moved += 1;
        }
      }
      if (moved) {
        setHampers((current) => current.map((h) => (h.key === key ? { ...h, entries: packed } : h)));
        setEntries(loose.filter((e) => e.quantity > 0));
      }
      return moved;
    },
    [entries, hampers],
  );

  const clear = useCallback(() => {
    setEntries([]);
    setHampers([]);
    setBillDiscount(null);
    setRestoreNote('');
    try {
      sessionStorage.removeItem(STORAGE_KEY);
    } catch {
      /* ignore */
    }
  }, []);

  const itemCount = useMemo(
    () =>
      entries.reduce((total, e) => total + e.quantity, 0) +
      hampers.reduce((total, h) => total + 1 + h.entries.reduce((n, e) => n + e.quantity, 0), 0),
    [entries, hampers],
  );

  /** Indicative only — the server prices the sale. Box price + packed pieces count too. */
  const indicativeSubtotal = useMemo(
    () =>
      entries.reduce((total, e) => total + entryPrice(e) * e.quantity, 0) +
      hampers.reduce(
        (total, h) =>
          total + Number(h.template.box.price) + h.entries.reduce((n, e) => n + Number(e.row.price) * e.quantity, 0),
        0,
      ),
    [entries, hampers],
  );

  /**
   * What a whole-bill discount is taken from: everything except lines that
   * already have a lower price and products marked "No discount" — the server's
   * rule, so the figure on screen is the one the customer pays.
   */
  const billBase = useMemo(
    () =>
      entries.reduce(
        (total, e) => (entrySaving(e) > 0 || e.row.no_discount ? total : total + entryPrice(e) * e.quantity),
        0,
      ) +
      hampers.reduce(
        (total, h) =>
          total +
          Number(h.template.box.price) +
          h.entries.reduce((n, e) => (e.row.no_discount ? n : n + Number(e.row.price) * e.quantity), 0),
        0,
      ),
    [entries, hampers],
  );
  const billOff = useMemo(() => {
    if (!billDiscount) return 0;
    if (billDiscount.percent) return Math.round(billBase * Number(billDiscount.percent)) / 100;
    return Math.min(billBase, Number(billDiscount.amount || 0));
  }, [billBase, billDiscount]);

  /** Hampers as the server takes them. */
  const hamperLines = useMemo<PosHamperLine[]>(
    () =>
      hampers.map((h) => ({
        template_id: h.template.id,
        gift_message: h.giftMessage,
        items: h.entries.map((e) => ({ variant_id: e.row.variant_id, quantity: e.quantity })),
      })),
    [hampers],
  );

  /** A hamper with nothing in it can't be sold — the server refuses it too. */
  const emptyHamper = hampers.find((h) => h.entries.length === 0) || null;

  /** What is sent to the server: ids, quantities and any price set for this sale. */
  const lines = useMemo<CartLine[]>(
    () =>
      entries.map((e) => ({
        ...(e.row.quick_item_id ? { quick_item_id: e.row.quick_item_id } : { variant_id: e.row.variant_id }),
        quantity: e.quantity,
        ...(e.priceOverride ? { price: e.priceOverride.price, price_reason: e.priceOverride.reason } : {}),
      })),
    [entries],
  );

  return {
    entries,
    lines,
    setLinePrice,
    setLinePrices,
    switchVariant,
    refreshRow,
    hampers,
    hamperLines,
    emptyHamper,
    unitsInCart,
    addHamper,
    removeHamper,
    setHamperMessage,
    addToHamper,
    setHamperQuantity,
    packLoose,
    itemCount,
    indicativeSubtotal,
    billDiscount,
    setBillDiscount,
    billBase,
    billOff,
    restoring,
    restoreNote,
    dismissRestoreNote: () => setRestoreNote(''),
    add,
    setQuantity,
    remove,
    replaceFromLines,
    load,
    clear,
  };
}
