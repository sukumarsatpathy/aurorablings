import { useState } from 'react';

import { entryPrice, entrySaving, type CartEntry } from '@/hooks/usePosCart';
import { PRICE_REASONS, STAFF_PRICE_CEILING_PCT } from '@/services/api/pos';

import { money } from './money';

interface Props {
  entries: CartEntry[];
  /** Admins may go past the staff limit; the server checks either way. */
  isAdmin: boolean;
  onClose: () => void;
  /** Prices for this sale by cart line; null puts the usual price back. */
  onApply: (overrides: Record<string, { price: string; reason: string } | null>) => void;
}

/** A correction isn't a discount; it stays under "edit". */
const REASONS = PRICE_REASONS.filter((r) => r.value !== 'price_correction');

/**
 * Discount some items on the bill and leave the rest.
 *
 * Always worked out from the usual price, so discounting an item again replaces
 * its discount rather than adding to it. A percentage is rounded up to a whole
 * rupee: change is easy to give, and 10% never becomes more than 10%.
 */
export function DiscountItemsDialog({ entries, isAdmin, onClose, onApply }: Props) {
  const [ticked, setTicked] = useState<string[]>([]);
  const [mode, setMode] = useState<'percent' | 'amount'>('percent');
  const [value, setValue] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');

  const allowed = entries.filter((e) => !e.row.no_discount);
  const chosen = allowed.filter((e) => ticked.includes(e.row.variant_id));
  const amount = Number(value || 0);

  const newPrice = (e: CartEntry) => {
    const list = Number(e.row.price);
    if (mode === 'amount') return Math.round((list - amount) * 100) / 100;
    return Math.min(list, Math.ceil((list * (100 - amount)) / 100 - 1e-9));
  };
  const saved = entries.reduce((total, e) => total + entrySaving(e), 0);

  const toggle = (id: string) => {
    setError('');
    setTicked((now) => (now.includes(id) ? now.filter((x) => x !== id) : [...now, id]));
  };

  const apply = () => {
    if (!chosen.length) return setError('Tick the items to discount.');
    if (!(amount > 0)) return setError(mode === 'percent' ? 'Enter the percent off.' : 'Enter the ₹ off each piece.');
    if (!reason) return setError('Choose a reason.');
    const tooCheap = chosen.find((e) => newPrice(e) <= 0);
    if (tooCheap) return setError(`${tooCheap.row.product_name} would cost nothing. Enter a smaller discount.`);
    const over = chosen.find((e) => {
      const list = Number(e.row.price);
      return ((list - newPrice(e)) / list) * 100 > STAFF_PRICE_CEILING_PCT + 0.004;
    });
    if (over && !isAdmin) {
      return setError(`${over.row.product_name}: more than ${STAFF_PRICE_CEILING_PCT}% off needs an admin to be signed in.`);
    }
    const unchanged = chosen.find((e) => newPrice(e) >= Number(e.row.price));
    if (unchanged) {
      return setError(`${unchanged.row.product_name}: this is less than ₹1 off. Use ₹ off each, or untick it.`);
    }
    onApply(
      Object.fromEntries(chosen.map((e) => [e.row.variant_id, { price: newPrice(e).toFixed(2), reason }])),
    );
    setTicked([]);
    setValue('');
    setError('');
  };

  const removable = chosen.filter((e) => e.priceOverride);

  return (
    <div className="fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-black/50 p-4">
      <div role="dialog" aria-label="Discount items" className="w-full max-w-md rounded-xl border border-border bg-card p-4 shadow-xl">
        <div className="flex items-center justify-between gap-3">
          <h3 className="text-base font-semibold">Discount items</h3>
          {allowed.length > 1 && (
            <button
              type="button"
              className="text-xs font-semibold underline"
              onClick={() => setTicked(chosen.length === allowed.length ? [] : allowed.map((e) => e.row.variant_id))}
            >
              {chosen.length === allowed.length ? 'Untick all' : 'Tick all'}
            </button>
          )}
        </div>

        <ul className="mt-3 max-h-[36vh] divide-y divide-border overflow-y-auto rounded-lg border border-border">
          {entries.map((e) => {
            const id = e.row.variant_id;
            const list = Number(e.row.price);
            const isOn = ticked.includes(id) && !e.row.no_discount;
            const now = isOn && amount > 0 ? newPrice(e) : entryPrice(e);
            return (
              <li key={id}>
                <label className={`flex items-center gap-3 px-3 py-2.5 ${e.row.no_discount ? 'opacity-60' : 'cursor-pointer'}`}>
                  <input
                    type="checkbox"
                    className="h-5 w-5 shrink-0"
                    checked={isOn}
                    disabled={e.row.no_discount}
                    onChange={() => toggle(id)}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block break-words text-sm font-semibold leading-tight">{e.row.product_name}</span>
                    <span className="text-xs text-muted-foreground">
                      {[e.row.variant_name, `Qty ${e.quantity}`, e.row.no_discount ? 'No discount' : '']
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </span>
                  <span className="shrink-0 text-right text-sm tabular-nums">
                    <span className="block font-semibold">{money(Math.max(0, now))}</span>
                    {now < list && <span className="block text-xs text-muted-foreground line-through">{money(list)}</span>}
                  </span>
                </label>
              </li>
            );
          })}
        </ul>

        <div className="mt-3 grid grid-cols-2 gap-2">
          {(['percent', 'amount'] as const).map((m) => (
            <button
              key={m}
              type="button"
              aria-pressed={mode === m}
              onClick={() => {
                setMode(m);
                setError('');
              }}
              className={`rounded-lg border px-3 py-2 text-sm font-semibold ${
                mode === m ? 'border-primary bg-primary text-primary-foreground' : 'border-border bg-background'
              }`}
            >
              {m === 'percent' ? '% off' : '₹ off each'}
            </button>
          ))}
          <label className="text-xs font-semibold text-muted-foreground">
            {mode === 'percent' ? 'Percent off' : '₹ off each piece'}
            <input
              type="number"
              inputMode="decimal"
              min={0}
              value={value}
              onChange={(e) => {
                setValue(e.target.value);
                setError('');
              }}
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-base font-semibold tabular-nums text-foreground"
            />
          </label>
          <label className="text-xs font-semibold text-muted-foreground">
            Reason
            <select
              value={reason}
              onChange={(e) => {
                setReason(e.target.value);
                setError('');
              }}
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2.5 text-sm text-foreground"
            >
              <option value="">Choose…</option>
              {REASONS.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        <p className="mt-2 text-xs text-muted-foreground">
          {isAdmin ? 'Only for this bill.' : `Only for this bill. Up to ${STAFF_PRICE_CEILING_PCT}% off; more needs an admin.`}
          {saved > 0 && <strong className="text-emerald-700"> {money(saved)} off so far.</strong>}
        </p>
        {error && <p role="alert" className="mt-2 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

        <div className="mt-3 flex gap-2">
          <button type="button" onClick={onClose} className="flex-1 rounded-lg border border-border px-3 py-2.5 text-sm font-semibold">
            Done
          </button>
          {removable.length > 0 && (
            <button
              type="button"
              onClick={() => {
                onApply(Object.fromEntries(removable.map((e) => [e.row.variant_id, null])));
                setTicked([]);
              }}
              className="flex-1 rounded-lg border border-border px-3 py-2.5 text-sm font-semibold"
            >
              Remove discount
            </button>
          )}
          <button
            type="button"
            onClick={apply}
            className="flex-1 rounded-lg bg-primary px-3 py-2.5 text-sm font-semibold text-primary-foreground"
          >
            {chosen.length ? `Apply to ${chosen.length}` : 'Apply'}
          </button>
        </div>
      </div>
    </div>
  );
}
