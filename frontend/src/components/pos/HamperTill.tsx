import { useState } from 'react';

import { hamperUsage, type PosHamper } from '@/hooks/usePosCart';
import type { HamperTemplate } from '@/services/api/hampers';

interface Props {
  templates: HamperTemplate[];
  hampers: PosHamper[];
  /** The hamper that scans and taps go into; null = loose items. */
  activeKey: string | null;
  hasLoose: boolean;
  onStart: (template: HamperTemplate) => void;
  onActivate: (key: string | null) => void;
  onRemove: (key: string) => void;
  onMessage: (key: string, message: string) => void;
  onSetQuantity: (key: string, variantId: string, quantity: number) => void;
  onPackLoose: (key: string) => void;
}

const money = (value: number | string) =>
  `₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;

/**
 * Hampers on the bill.
 *
 * "+ Hamper" picks a box; while a hamper is open (highlighted), every scan or
 * tile tap goes into it — into the slot for that kind of piece — instead of
 * the loose list. "Done" goes back to ringing up loose items. A piece the box
 * has no room for is refused with a message, never silently added loose.
 */
export function HamperTill({
  templates,
  hampers,
  activeKey,
  hasLoose,
  onStart,
  onActivate,
  onRemove,
  onMessage,
  onSetQuantity,
  onPackLoose,
}: Props) {
  const [picking, setPicking] = useState(false);

  if (!templates.length && !hampers.length) return null;

  return (
    <div className="border-b border-border">
      {templates.length > 0 && (
        <div className="flex items-center gap-2 px-4 py-2">
          <button
            type="button"
            onClick={() => setPicking((v) => !v)}
            className="rounded-md border border-primary/40 bg-primary/5 px-3 py-1.5 text-xs font-semibold text-primary"
          >
            🎁 + Hamper
          </button>
          {activeKey && (
            <span className="text-[11px] text-muted-foreground">Scans now go into the open hamper.</span>
          )}
        </div>
      )}

      {picking && (
        <div className="grid gap-2 px-4 pb-3 sm:grid-cols-2">
          {templates.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => {
                setPicking(false);
                onStart(t);
              }}
              className="rounded-lg border border-border bg-card p-3 text-left hover:border-primary"
            >
              <p className="text-sm font-semibold">{t.name}</p>
              <p className="text-[11px] text-muted-foreground">
                Box {money(t.box.price)} · {t.slots.map((s) => `${s.quantity} ${s.display_label}`).join(', ')}
              </p>
              {t.box.available_quantity <= 0 && <p className="text-[11px] text-destructive">Box out of stock</p>}
            </button>
          ))}
        </div>
      )}

      {hampers.map((h) => {
        const usage = hamperUsage(h.template, h.entries);
        const active = h.key === activeKey;
        const total =
          Number(h.template.box.price) + h.entries.reduce((n, e) => n + Number(e.row.price) * e.quantity, 0);
        return (
          <div
            key={h.key}
            className={`mx-3 mb-3 rounded-xl border p-3 ${active ? 'border-primary bg-primary/5 ring-2 ring-primary/30' : 'border-border bg-card'}`}
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <p className="text-sm font-semibold">🎁 {h.template.name}</p>
                <p className="font-mono text-[11px] text-muted-foreground">
                  {h.template.box.sku} · box {money(h.template.box.price)}
                </p>
              </div>
              <span className="text-sm font-bold tabular-nums">{money(total)}</span>
            </div>

            <div className="mt-2 flex flex-wrap gap-1.5">
              {usage.slots.map((s) => (
                <span
                  key={s.slotId}
                  className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${s.used >= s.capacity ? 'bg-emerald-100 text-emerald-800' : 'bg-muted text-muted-foreground'}`}
                >
                  {s.label} {s.used}/{s.capacity}
                </span>
              ))}
            </div>

            {h.entries.length > 0 && (
              <ul className="mt-2 divide-y divide-border/60">
                {h.entries.map((e) => (
                  <li key={e.row.variant_id} className="flex items-center gap-2 py-1.5 text-xs">
                    <span className="flex-1 truncate">{e.row.product_name}</span>
                    <button
                      type="button"
                      aria-label="Decrease"
                      className="grid h-6 w-6 place-items-center rounded border border-border"
                      onClick={() => onSetQuantity(h.key, e.row.variant_id, e.quantity - 1)}
                    >
                      −
                    </button>
                    <span className="w-5 text-center font-semibold tabular-nums">{e.quantity}</span>
                    <span className="w-16 text-right tabular-nums">{money(Number(e.row.price) * e.quantity)}</span>
                  </li>
                ))}
              </ul>
            )}

            <input
              value={h.giftMessage}
              maxLength={300}
              onChange={(ev) => onMessage(h.key, ev.target.value)}
              placeholder="Gift message (optional)"
              className="mt-2 w-full rounded-md border border-border bg-background px-2 py-1.5 text-xs"
            />

            {h.entries.length === 0 && (
              <p className="mt-2 text-[11px] text-amber-700">Scan or tap at least one piece into this hamper.</p>
            )}

            <div className="mt-2 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => onActivate(active ? null : h.key)}
                className={`rounded-md px-2.5 py-1 text-[11px] font-semibold ${active ? 'bg-primary text-primary-foreground' : 'border border-border'}`}
              >
                {active ? 'Done packing' : 'Add pieces'}
              </button>
              {hasLoose && (
                <button
                  type="button"
                  onClick={() => onPackLoose(h.key)}
                  className="rounded-md border border-border px-2.5 py-1 text-[11px] font-semibold"
                >
                  Pack loose items
                </button>
              )}
              <button
                type="button"
                onClick={() => onRemove(h.key)}
                className="rounded-md border border-dashed border-border px-2.5 py-1 text-[11px] text-muted-foreground"
              >
                remove hamper
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
