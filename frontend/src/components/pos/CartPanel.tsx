import type { ReactNode } from 'react';

import { entryPrice, entrySaving, type CartEntry } from '@/hooks/usePosCart';

interface Props {
  entries: CartEntry[];
  itemCount: number;
  indicativeSubtotal: number;
  busy?: boolean;
  onSetQuantity: (variantId: string, quantity: number) => void;
  onRemove: (variantId: string) => void;
  /** Opens the line editor (price for this sale, switch variant, edit product). */
  onEdit?: (variantId: string) => void;
  onCreateOrder: () => void;
  /** Put this bill aside and serve someone else. */
  onHold?: () => void;
  /** Opens the discount window: some items, or the whole bill. */
  onDiscount?: () => void;
  /** Taken off by a whole-bill discount; already out of the subtotal shown. */
  billOff?: number;
  error?: string;
  /** Shown between the lines and the totals — the delivery choice lives here. */
  beforeTotals?: ReactNode;
  /** Wording for the courier case, so the button says what will happen. */
  createLabel?: string;
  /** Hamper controls and blocks, shown above the loose lines. */
  hamperSection?: ReactNode;
  /** True when the bill has hampers, so an empty loose list is not an empty sale. */
  hasHampers?: boolean;
  /** Why the sale can't be created yet (e.g. an empty hamper). */
  blockReason?: string;
  /** The customer's open advance, taken off this bill when the sale is created. */
  advance?: { name: string; number: string; remaining: number; onRemove: () => void } | null;
}

const money = (value: number | string) =>
  `₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;

/**
 * The current sale.
 *
 * The subtotal shown here is indicative and says so. The server prices the sale
 * when the order is created — coupons, surcharges and any price that changed
 * since the tablet loaded are applied there, and that figure is the one money is
 * taken against.
 */
export function CartPanel({
  entries,
  itemCount,
  indicativeSubtotal,
  busy,
  onSetQuantity,
  onRemove,
  onEdit,
  onCreateOrder,
  onHold,
  onDiscount,
  billOff = 0,
  error,
  beforeTotals,
  createLabel,
  hamperSection,
  hasHampers = false,
  blockReason = '',
  advance = null,
}: Props) {
  const isEmpty = entries.length === 0 && !hasHampers;
  const saved = entries.reduce((total, e) => total + entrySaving(e), 0) + billOff;
  return (
    <div className="flex h-full flex-col bg-muted/30">
      <div className="flex items-center justify-between border-b border-border p-4">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
          Current sale
        </h2>
        <span className="text-xs text-muted-foreground tabular-nums">
          {itemCount} {itemCount === 1 ? 'item' : 'items'}
        </span>
      </div>

      <div className="flex-1 overflow-y-auto">
        {hamperSection}
        {isEmpty ? (
          <p className="p-12 text-center text-sm leading-relaxed text-muted-foreground">
            Cart is empty.
            <br />
            Tap a piece to start a sale.
          </p>
        ) : (
          entries.map((entry) => {
            const { row, quantity, priceOverride } = entry;
            return (
            <div
              key={row.variant_id}
              className="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-3 border-b border-border/60 p-4"
            >
              {/*
                A thumbnail in the cart is the check staff make before taking
                money: the line they added is the thing on the counter. Small
                and fixed-size so a long cart still scrolls in one column.
              */}
              <span className="h-11 w-11 shrink-0 overflow-hidden rounded-md bg-muted">
                {row.image && (
                  <img
                    src={row.image}
                    alt=""
                    loading="lazy"
                    className="h-full w-full object-cover"
                  />
                )}
              </span>
              <div className="min-w-0">
                <p className="break-words text-sm font-semibold leading-tight">{row.product_name}</p>
                <p className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                  {row.sku} ·{' '}
                  {priceOverride ? (
                    <>
                      <span className="font-semibold text-violet-700">{money(priceOverride.price)}</span>{' '}
                      <span className="line-through">{money(row.price)}</span>
                    </>
                  ) : (
                    money(row.price)
                  )}
                  {row.no_discount && (
                    <span className="ml-1.5 whitespace-nowrap rounded bg-muted px-1.5 py-0.5 font-sans text-[10px] font-semibold">
                      No discount
                    </span>
                  )}
                </p>
                <div className="mt-2 flex flex-wrap items-center gap-1">
                  <button
                    type="button"
                    aria-label="Decrease"
                    className="grid h-7 w-7 place-items-center rounded-md border border-border"
                    onClick={() => onSetQuantity(row.variant_id, quantity - 1)}
                  >
                    −
                  </button>
                  <span className="min-w-8 text-center text-sm font-semibold tabular-nums">
                    {quantity}
                  </span>
                  <button
                    type="button"
                    aria-label="Increase"
                    className="grid h-7 w-7 place-items-center rounded-md border border-border disabled:opacity-40"
                    disabled={row.track_inventory && quantity >= row.stock}
                    onClick={() => onSetQuantity(row.variant_id, quantity + 1)}
                  >
                    +
                  </button>
                  {onEdit && (
                    <button
                      type="button"
                      className="ml-2 rounded-md border border-border px-2 py-0.5 text-[11px] font-semibold text-foreground"
                      onClick={() => onEdit(row.variant_id)}
                    >
                      edit
                    </button>
                  )}
                  <button
                    type="button"
                    className="ml-2 rounded-md border border-dashed border-border px-2 py-0.5 text-[11px] text-muted-foreground"
                    onClick={() => onRemove(row.variant_id)}
                  >
                    remove
                  </button>
                </div>
              </div>
              <span className="self-center text-sm font-bold tabular-nums">
                {money(entryPrice(entry) * quantity)}
              </span>
            </div>
            );
          })
        )}
      </div>

      {beforeTotals && !isEmpty && (
        <div className="max-h-[55vh] shrink-0 overflow-y-auto">{beforeTotals}</div>
      )}

      <div className="border-t border-border bg-card p-4">
        <div className="flex items-baseline justify-between">
          <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            Subtotal
          </span>
          <span className="text-2xl font-semibold tabular-nums">{money(indicativeSubtotal)}</span>
        </div>
        {saved > 0 && (
          <p className="mt-1 text-xs font-semibold text-emerald-700">
            Discount: {money(saved)} off, already taken from the subtotal
          </p>
        )}
        {advance && (
          <div className="mt-2 rounded-lg bg-violet-500/10 px-3 py-2 text-sm text-violet-900">
            <div className="flex items-baseline justify-between gap-2">
              <span className="min-w-0 truncate">
                Advance · {advance.name} <span className="font-mono text-[11px]">{advance.number}</span>
              </span>
              <span className="tabular-nums">
                − {money(isEmpty ? advance.remaining : Math.min(advance.remaining, indicativeSubtotal))}
              </span>
            </div>
            {!isEmpty && (
              <div className="flex items-baseline justify-between font-semibold">
                <span>Balance to pay</span>
                <span className="tabular-nums">{money(Math.max(0, indicativeSubtotal - advance.remaining))}</span>
              </div>
            )}
            {!isEmpty && advance.remaining > indicativeSubtotal && (
              <p className="mt-1 text-xs font-semibold">
                {money(advance.remaining - indicativeSubtotal)} of the advance is not used. Offer one more piece, or it
                stays for the next bill.
              </p>
            )}
            <button type="button" onClick={advance.onRemove} className="mt-1 text-xs font-semibold underline">
              Don't use the advance on this bill
            </button>
          </div>
        )}
        <p className="mt-1 text-[11px] text-muted-foreground">
          Indicative. Coupons and final pricing are applied when the sale is created.
        </p>

        {error && (
          <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">
            {error}
          </p>
        )}

        {blockReason && !isEmpty && (
          <p className="mt-3 rounded-lg bg-amber-500/10 px-3 py-2 text-sm text-amber-700">{blockReason}</p>
        )}

        <button
          type="button"
          disabled={isEmpty || busy || Boolean(blockReason)}
          onClick={onCreateOrder}
          className="mt-3 w-full rounded-lg bg-primary px-4 py-3 text-sm font-semibold text-primary-foreground disabled:opacity-50"
        >
          {busy ? 'Creating sale…' : createLabel || 'Create sale'}
        </button>
        <div className="mt-2 flex gap-2">
          {onDiscount && (
            <button
              type="button"
              disabled={isEmpty || busy}
              onClick={onDiscount}
              className="flex-1 rounded-lg border border-border px-3 py-2 text-sm font-semibold disabled:opacity-50"
            >
              Discount
            </button>
          )}
          {onHold && (
            <button
              type="button"
              disabled={isEmpty || busy}
              onClick={onHold}
              className="flex-1 rounded-lg border border-border px-3 py-2 text-sm font-semibold disabled:opacity-50"
            >
              Hold bill
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
