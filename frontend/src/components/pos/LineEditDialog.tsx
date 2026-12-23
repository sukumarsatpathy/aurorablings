import { useEffect, useState } from 'react';

import type { CartEntry } from '@/hooks/usePosCart';
import posService, {
  PRICE_REASONS,
  STAFF_PRICE_CEILING_PCT,
  quickItemService,
  quickItemToRow,
  type CatalogueRow,
} from '@/services/api/pos';

import { money } from './money';

type Tab = 'price' | 'variant' | 'product';

interface Props {
  entry: CartEntry;
  /** Admins may go past the staff price limit; the server checks either way. */
  isAdmin: boolean;
  /** Units of each variant already on the bill (loose + hampers), for stock hints. */
  unitsInCart: Record<string, number>;
  onClose: () => void;
  onSetPrice: (override: { price: string; reason: string } | null) => void;
  onSwitch: (row: CatalogueRow) => void;
  /** The product was changed in the catalogue — refresh this row on the bill. */
  onProductSaved: (row: CatalogueRow) => void;
}

const apiError = (err: unknown, fallback: string) => {
  const data = (err as { response?: { data?: Record<string, unknown> } })?.response?.data;
  if (!data) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  if (typeof data.message === 'string') return data.message;
  const first = Object.values(data).find((v) => Array.isArray(v) && typeof v[0] === 'string') as string[] | undefined;
  return first?.[0] || fallback;
};

const inputClass =
  'mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground';

/**
 * Edit a line on the counter bill.
 *
 * Price — for this sale only; the catalogue price stays. A cut past the staff
 *   limit needs an admin logged in; a reason is always required.
 * Variant — swap to another variant of the same product (gold → silver).
 * Product — fix the catalogue itself: name, regular price (the website shows
 *   it too), shelf count (with a reason; goes through the stock ledger).
 * Quick items have no catalogue entry: name / price / count, and a price for
 * this sale.
 */
export function LineEditDialog({ entry, isAdmin, unitsInCart, onClose, onSetPrice, onSwitch, onProductSaved }: Props) {
  const row = entry.row;
  const isQuick = Boolean(row.quick_item_id);
  const [tab, setTab] = useState<Tab>(isQuick ? 'product' : 'price');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  // price
  const listPrice = Number(row.price);
  const [price, setPrice] = useState(entry.priceOverride?.price ?? String(listPrice));
  const [reason, setReason] = useState(entry.priceOverride?.reason ?? '');
  const priceValue = Number(price);
  const offPct = listPrice > 0 && priceValue < listPrice ? ((listPrice - priceValue) / listPrice) * 100 : 0;
  // Marked "No discount" in the catalogue: staff can't go below the usual price.
  const blocked = Boolean(row.no_discount) && !isAdmin && priceValue < listPrice;
  const overLimit = offPct > STAFF_PRICE_CEILING_PCT && !isAdmin;

  // variants
  const [variants, setVariants] = useState<CatalogueRow[] | null>(null);
  useEffect(() => {
    if (tab !== 'variant' || variants || !row.product_id) return;
    posService
      .catalogueByProduct(row.product_id)
      .then(setVariants)
      .catch((err) => setError(apiError(err, 'Could not load the variants.')));
  }, [tab, variants, row.product_id]);

  // product
  const [name, setName] = useState(row.product_name);
  const [regularPrice, setRegularPrice] = useState(String(Number(row.regular_price ?? row.price)));
  const [onHand, setOnHand] = useState(String(row.stock));
  const [stockReason, setStockReason] = useState('');

  const savePrice = () => {
    setError('');
    if (!(priceValue > 0)) return setError('Enter a price above zero.');
    if (priceValue === listPrice) {
      onSetPrice(null);
      onClose();
      return;
    }
    if (!reason) return setError('Choose a reason for the changed price.');
    if (blocked) return setError('This product is marked No discount. Only an admin can lower its price.');
    if (overLimit) {
      return setError(
        `${offPct.toFixed(1)}% off is over the ${STAFF_PRICE_CEILING_PCT}% staff limit. An admin must set this price, or use Manual discount with approval at payment.`,
      );
    }
    onSetPrice({ price: priceValue.toFixed(2), reason });
    onClose();
  };

  const saveProduct = async () => {
    setError('');
    setBusy(true);
    try {
      if (isQuick && row.quick_item_id) {
        const quantity = Number(onHand);
        if (!name.trim() || !(Number(regularPrice) > 0) || !Number.isInteger(quantity) || quantity < 0) {
          throw new Error('Enter a name, a price above zero and a whole-number count.');
        }
        const item = await quickItemService.update(row.quick_item_id, {
          name: name.trim(),
          price: Number(regularPrice).toFixed(2),
          quantity,
        });
        onProductSaved(quickItemToRow(item));
      } else {
        const payload: { product_name?: string; price?: string; on_hand?: number; stock_reason?: string } = {};
        if (name.trim() !== row.product_name) payload.product_name = name.trim();
        const regular = Number(row.regular_price ?? row.price);
        if (Number(regularPrice) !== regular) payload.price = Number(regularPrice).toFixed(2);
        if (Number(onHand) !== row.stock) {
          payload.on_hand = Number(onHand);
          payload.stock_reason = stockReason.trim();
          if (!payload.stock_reason) throw new Error('Say why the stock count is changing (e.g. recount, damaged).');
        }
        if (!Object.keys(payload).length) {
          onClose();
          return;
        }
        const updated = await posService.editCatalogue(row.variant_id, payload);
        onProductSaved(updated);
      }
      onClose();
    } catch (err) {
      setError(err instanceof Error && !('response' in err) ? err.message : apiError(err, 'Could not save the product.'));
    } finally {
      setBusy(false);
    }
  };

  const tabs: Array<{ key: Tab; label: string }> = isQuick
    ? [
        { key: 'product', label: 'Edit quick item' },
        { key: 'price', label: 'Price for this sale' },
      ]
    : [
        { key: 'price', label: 'Price for this sale' },
        { key: 'variant', label: 'Switch variant' },
        { key: 'product', label: 'Edit product' },
      ];

  return (
    <div className="fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-black/50 p-5">
      <div className="w-full max-w-md rounded-xl border border-border bg-card p-5 shadow-xl">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-base font-semibold">{row.product_name}</h3>
            <p className="font-mono text-[11px] text-muted-foreground">
              {row.sku}
              {row.variant_name ? ` · ${row.variant_name}` : ''} · {money(row.price)}
            </p>
          </div>
          <button type="button" onClick={onClose} className="rounded-md border border-border px-2 py-1 text-xs font-semibold">
            Close
          </button>
        </div>

        <div className="mt-3 flex gap-1 rounded-lg bg-muted p-1">
          {tabs.map((t) => (
            <button
              key={t.key}
              type="button"
              onClick={() => {
                setTab(t.key);
                setError('');
              }}
              className={`flex-1 rounded-md px-2 py-1.5 text-xs font-semibold ${tab === t.key ? 'bg-card shadow-sm' : 'text-muted-foreground'}`}
            >
              {t.label}
            </button>
          ))}
        </div>

        {tab === 'price' && (
          <div className="mt-4 space-y-3">
            <p className="text-xs text-muted-foreground">
              Only for this bill — the product's price stays {money(listPrice)}. Up to {STAFF_PRICE_CEILING_PCT}% off for
              staff; more needs an admin.
            </p>
            <label className="block text-xs font-semibold text-muted-foreground">
              Price each (₹)
              <input
                type="number"
                inputMode="decimal"
                min={1}
                value={price}
                onChange={(e) => setPrice(e.target.value)}
                className={`${inputClass} text-lg font-semibold tabular-nums`}
              />
            </label>
            {priceValue > 0 && priceValue !== listPrice && (
              <p className={`text-xs ${overLimit ? 'text-destructive' : 'text-muted-foreground'}`}>
                {priceValue < listPrice
                  ? `${offPct.toFixed(1)}% off · saves ${money((listPrice - priceValue) * entry.quantity)} on ${entry.quantity}`
                  : `${money((priceValue - listPrice) * entry.quantity)} more than the list price`}
              </p>
            )}
            <label className="block text-xs font-semibold text-muted-foreground">
              Reason
              <select value={reason} onChange={(e) => setReason(e.target.value)} className={inputClass}>
                <option value="">Choose…</option>
                {PRICE_REASONS.map((r) => (
                  <option key={r.value} value={r.value}>
                    {r.label}
                  </option>
                ))}
              </select>
            </label>
            <div className="flex gap-2">
              {entry.priceOverride && (
                <button
                  type="button"
                  onClick={() => {
                    onSetPrice(null);
                    onClose();
                  }}
                  className="flex-1 rounded-lg border border-border px-3 py-2 text-sm font-semibold"
                >
                  Back to {money(listPrice)}
                </button>
              )}
              <button
                type="button"
                onClick={savePrice}
                className="flex-1 rounded-lg bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground"
              >
                Set price
              </button>
            </div>
          </div>
        )}

        {tab === 'variant' && (
          <div className="mt-4 space-y-2">
            {!row.product_id ? (
              <p className="text-sm text-muted-foreground">This piece has no other variants.</p>
            ) : variants === null ? (
              <p className="text-sm text-muted-foreground">Loading…</p>
            ) : variants.length <= 1 ? (
              <p className="text-sm text-muted-foreground">This product has no other variants on sale.</p>
            ) : (
              variants.map((v) => {
                const current = v.variant_id === row.variant_id;
                const taken = (unitsInCart[v.variant_id] || 0) - (current ? entry.quantity : 0);
                const left = v.track_inventory ? v.stock - taken : Infinity;
                const out = left <= 0;
                return (
                  <button
                    key={v.variant_id}
                    type="button"
                    disabled={current || out}
                    onClick={() => {
                      onSwitch(v);
                      onClose();
                    }}
                    className={`flex w-full items-center gap-3 rounded-lg border p-2 text-left disabled:opacity-50 ${current ? 'border-primary' : 'border-border hover:border-primary'}`}
                  >
                    <span className="h-10 w-10 shrink-0 overflow-hidden rounded-md bg-muted">
                      {v.image && <img src={v.image} alt="" className="h-full w-full object-cover" />}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-semibold">{v.variant_name || v.sku}</span>
                      <span className="block font-mono text-[11px] text-muted-foreground">{v.sku}</span>
                    </span>
                    <span className="text-right text-xs">
                      <span className="block font-semibold tabular-nums">{money(v.price)}</span>
                      <span className={out ? 'text-destructive' : 'text-muted-foreground'}>
                        {current ? 'on the bill' : !v.track_inventory ? 'untracked' : out ? 'out of stock' : `${left} in stock`}
                      </span>
                    </span>
                  </button>
                );
              })
            )}
            {entry.priceOverride && (
              <p className="text-[11px] text-muted-foreground">Switching clears the changed price on this line.</p>
            )}
          </div>
        )}

        {tab === 'product' && (
          <div className="mt-4 space-y-3">
            <p className="text-xs text-muted-foreground">
              {isQuick
                ? 'Fixes this quick item for every future sale.'
                : 'Changes the product in the catalogue — the website shows the new name and price too. Use "Price for this sale" for a one-off price.'}
            </p>
            <label className="block text-xs font-semibold text-muted-foreground">
              Name
              <input value={name} onChange={(e) => setName(e.target.value)} className={inputClass} />
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label className="block text-xs font-semibold text-muted-foreground">
                {isQuick ? 'Price (₹)' : 'Regular price (₹)'}
                <input
                  type="number"
                  inputMode="decimal"
                  min={1}
                  value={regularPrice}
                  onChange={(e) => setRegularPrice(e.target.value)}
                  className={inputClass}
                />
              </label>
              <label className="block text-xs font-semibold text-muted-foreground">
                {isQuick ? 'Count left' : 'On the shelf'}
                <input
                  type="number"
                  inputMode="numeric"
                  min={0}
                  value={onHand}
                  onChange={(e) => setOnHand(e.target.value)}
                  className={inputClass}
                />
              </label>
            </div>
            {!isQuick && row.regular_price && Number(row.regular_price) !== Number(row.price) && (
              <p className="text-[11px] text-muted-foreground">
                An offer is running ({money(row.price)}); the regular price must stay above it.
              </p>
            )}
            {!isQuick && Number(onHand) !== row.stock && (
              <label className="block text-xs font-semibold text-muted-foreground">
                Why is the count changing?
                <input
                  value={stockReason}
                  onChange={(e) => setStockReason(e.target.value)}
                  placeholder="e.g. recount, damaged, found more"
                  className={inputClass}
                />
              </label>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={() => void saveProduct()}
              className="w-full rounded-lg bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-50"
            >
              {busy ? 'Saving…' : 'Save product'}
            </button>
          </div>
        )}

        {error && <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
      </div>
    </div>
  );
}
