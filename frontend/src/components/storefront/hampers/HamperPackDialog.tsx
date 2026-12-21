import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Gift } from 'lucide-react';

import { Button } from '@/components/ui/Button';
import { Modal, ModalContent, ModalHeader, ModalTitle } from '@/components/ui/Modal';
import { useCurrency } from '@/hooks/useCurrency';
import cartService, {
  type CartHamper,
  type CartLine,
  type HamperFit,
  type HamperPackLine,
} from '@/services/api/cart';

interface Props {
  hamperId: string;
  onClose: () => void;
}

const apiMessage = (err: unknown, fallback: string) => {
  const data = (err as { response?: { data?: { message?: string } } })?.response?.data;
  return data?.message || fallback;
};

const holdsText = (hamper: CartHamper) =>
  hamper.template.slots.map((s) => `${s.capacity} ${s.label.toLowerCase()}`).join(', ');

/**
 * "Pack your cart items into this hamper?"
 *
 * Opens after a hamper box is added (and from the cart's "Pack items" button).
 * Lists the loose cart items with checkboxes, checks live whether the ticked
 * ones fit, and offers: pack, upgrade to the suggested bigger box, keep the
 * extras outside the hamper, or remove the extras from the cart.
 * A partly packed box is fine; the hamper just needs one item by checkout.
 */
export const HamperPackDialog: React.FC<Props> = ({ hamperId, onClose }) => {
  const { formatCurrency } = useCurrency();
  const [hamper, setHamper] = useState<CartHamper | null>(null);
  const [loose, setLoose] = useState<CartLine[]>([]);
  const [chosen, setChosen] = useState<Record<string, number>>({});
  const [giftMessage, setGiftMessage] = useState('');
  const [fit, setFit] = useState<HamperFit | null>(null);
  const [checking, setChecking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const fitRequest = useRef(0);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const response = await cartService.getCart();
        const data = response?.data || {};
        const found = ((data.hampers || []) as CartHamper[]).find((h) => h.id === hamperId) || null;
        const rows = (data.items || []) as CartLine[];
        if (cancelled) return;
        setHamper(found);
        setLoose(rows);
        setGiftMessage(found?.gift_message || '');
        setChosen(Object.fromEntries(rows.map((r) => [r.id, Number(r.quantity) || 1])));
      } catch (err) {
        if (!cancelled) setError(apiMessage(err, 'Could not load your cart.'));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [hamperId]);

  const lines: HamperPackLine[] = useMemo(
    () => Object.entries(chosen).filter(([, q]) => q > 0).map(([item_id, quantity]) => ({ item_id, quantity })),
    [chosen],
  );

  // Live fit check, debounced; stale answers are dropped.
  useEffect(() => {
    if (!hamper) return;
    if (!lines.length) {
      setFit(null);
      return;
    }
    const request = ++fitRequest.current;
    setChecking(true);
    const timer = window.setTimeout(async () => {
      try {
        const result = await cartService.fitHamper(hamper.template.id, lines, hamper.id);
        if (request === fitRequest.current) setFit(result);
      } catch (err) {
        if (request === fitRequest.current) setError(apiMessage(err, 'Could not check the hamper.'));
      } finally {
        if (request === fitRequest.current) setChecking(false);
      }
    }, 250);
    return () => window.clearTimeout(timer);
  }, [hamper, lines]);

  const finish = useCallback(() => {
    cartService.emitCartUpdated();
    onClose();
  }, [onClose]);

  const saveMessage = async () => {
    if (hamper && giftMessage.trim() !== (hamper.gift_message || '')) {
      await cartService.setHamperGiftMessage(hamper.id, giftMessage.trim());
    }
  };

  /** Ticked lines limited to what the fit check placed — the "keep extras outside" set. */
  const placedLines = (): HamperPackLine[] => {
    if (!fit) return [];
    const placedByVariant: Record<string, number> = {};
    for (const p of fit.placed) placedByVariant[p.variant_id] = (placedByVariant[p.variant_id] || 0) + p.quantity;
    // Units already packed in this hamper are counted in `placed` too; take them off first.
    for (const item of hamper?.items || []) {
      if (placedByVariant[item.variant_id]) {
        placedByVariant[item.variant_id] = Math.max(0, placedByVariant[item.variant_id] - Number(item.quantity));
      }
    }
    const out: HamperPackLine[] = [];
    for (const line of lines) {
      const row = loose.find((r) => r.id === line.item_id);
      if (!row) continue;
      const take = Math.min(line.quantity || 0, placedByVariant[row.variant_id] || 0);
      if (take > 0) {
        out.push({ item_id: row.id, quantity: take });
        placedByVariant[row.variant_id] -= take;
      }
    }
    return out;
  };

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError('');
    try {
      await action();
      finish();
    } catch (err) {
      setError(apiMessage(err, 'Something went wrong. Please try again.'));
    } finally {
      setBusy(false);
    }
  };

  const packAll = () =>
    run(async () => {
      await saveMessage();
      if (lines.length) await cartService.packHamper(hamperId, lines);
    });

  const upgradeAndPack = () =>
    run(async () => {
      if (!fit?.suggested_template) return;
      await cartService.swapHamperBox(hamperId, fit.suggested_template.id);
      await saveMessage();
      await cartService.packHamper(hamperId, lines);
    });

  const keepExtrasOutside = () =>
    run(async () => {
      await saveMessage();
      const fitting = placedLines();
      if (fitting.length) await cartService.packHamper(hamperId, fitting);
    });

  const removeExtras = () =>
    run(async () => {
      await saveMessage();
      const fitting = placedLines();
      // Take the overflow units out of the cart, line by line.
      for (const over of fit?.overflow || []) {
        const row = loose.find((r) => r.variant_id === over.variant_id);
        if (!row) continue;
        const left = Number(row.quantity) - over.quantity;
        if (left <= 0) await cartService.removeItem(row.id);
        else await cartService.updateItem(row.id, left);
      }
      // Re-read the cart: removed/updated lines keep their ids, so the packing set still applies.
      if (fitting.length) await cartService.packHamper(hamperId, fitting);
    });

  const closeOnly = () =>
    run(async () => {
      await saveMessage();
    });

  const status = fit?.status;
  const title = hamper ? `Pack your ${hamper.template.name}` : 'Your hamper';

  return (
    <Modal open onOpenChange={(open) => !open && !busy && onClose()}>
      <ModalContent className="max-h-[90vh] max-w-xl overflow-y-auto">
        <ModalHeader>
          <ModalTitle className="flex items-center gap-2">
            <Gift size={20} className="text-primary" /> {title}
          </ModalTitle>
          {hamper ? (
            <p className="text-sm text-muted-foreground">
              This box holds up to {holdsText(hamper)}. You can pack it partly.
            </p>
          ) : null}
        </ModalHeader>

        {loading ? (
          <p className="text-sm text-muted-foreground">Loading your cart…</p>
        ) : !hamper ? (
          <p className="text-sm text-muted-foreground">This hamper is no longer in your cart.</p>
        ) : loose.length === 0 ? (
          <div className="space-y-3 text-sm">
            <p>
              Your {hamper.template.name} is in your cart. Add the pieces you'd like inside, then use
              <span className="font-semibold"> Pack items into hamper</span> in your cart.
            </p>
            {hamper.room_left.length ? (
              <p className="text-muted-foreground">
                Room for: {hamper.room_left.map((r) => `${r.remaining} ${r.label.toLowerCase()}`).join(', ')}
              </p>
            ) : null}
          </div>
        ) : (
          <div className="space-y-4">
            <p className="text-sm font-medium">Pack your cart items into this hamper?</p>
            <ul className="divide-y divide-border rounded-xl border border-border">
              {loose.map((row) => {
                const max = Number(row.quantity) || 1;
                const qty = chosen[row.id] || 0;
                return (
                  <li key={row.id} className="flex items-center gap-3 p-3">
                    <input
                      type="checkbox"
                      checked={qty > 0}
                      onChange={(e) => setChosen((c) => ({ ...c, [row.id]: e.target.checked ? max : 0 }))}
                      aria-label={`Pack ${row.product_name}`}
                    />
                    {row.thumbnail ? (
                      <img src={row.thumbnail} alt="" className="h-12 w-12 rounded-lg border border-border object-cover" />
                    ) : null}
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-semibold">{row.product_name}</p>
                      <p className="truncate text-xs text-muted-foreground">
                        {row.variant_name} · {formatCurrency(Number(row.unit_price))}
                      </p>
                    </div>
                    {max > 1 && qty > 0 ? (
                      <select
                        value={qty}
                        onChange={(e) => setChosen((c) => ({ ...c, [row.id]: Number(e.target.value) }))}
                        className="rounded-lg border border-border bg-white px-2 py-1 text-sm"
                        aria-label="How many to pack"
                      >
                        {Array.from({ length: max }, (_, i) => i + 1).map((n) => (
                          <option key={n} value={n}>{n} of {max}</option>
                        ))}
                      </select>
                    ) : null}
                  </li>
                );
              })}
            </ul>

            <div className="min-h-[3rem] rounded-xl bg-muted/60 p-3 text-sm" aria-live="polite">
              {checking && !fit ? (
                <span className="text-muted-foreground">Checking…</span>
              ) : !lines.length ? (
                <span className="text-muted-foreground">Tick the items to put in the hamper.</span>
              ) : status === 'fits' ? (
                <>
                  <p className="font-semibold text-emerald-700">Everything you ticked fits.</p>
                  {fit && fit.room_left.length ? (
                    <p className="text-muted-foreground">
                      Room for {fit.room_left.map((r) => `${r.remaining} ${r.label.toLowerCase()}`).join(', ')} more.
                    </p>
                  ) : null}
                </>
              ) : status === 'too_many' && fit ? (
                <>
                  <p className="font-semibold text-amber-700">Some items don't fit this box:</p>
                  <ul className="mt-1 list-disc pl-5 text-muted-foreground">
                    {fit.overflow.map((o) => (
                      <li key={o.variant_id}>
                        {o.quantity} × {o.product_name}{' '}
                        {o.reason === 'no_slot' ? '(this box has no space for this kind of item)' : '(no space left for this kind of item)'}
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
            </div>
          </div>
        )}

        {hamper ? (
          <label className="block text-sm font-medium">
            Gift message (optional)
            <textarea
              value={giftMessage}
              maxLength={300}
              rows={2}
              onChange={(e) => setGiftMessage(e.target.value)}
              placeholder="Happy birthday! With love…"
              className="mt-1 w-full rounded-xl border border-border bg-white px-3 py-2 text-sm"
            />
          </label>
        ) : null}

        {error ? <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p> : null}

        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:justify-end">
          {hamper && loose.length > 0 && status === 'too_many' ? (
            <>
              {fit?.suggested_template ? (
                <Button type="button" disabled={busy} onClick={() => void upgradeAndPack()}>
                  Upgrade to {fit.suggested_template.name}
                  {fit.suggested_template.box_price ? ` (${formatCurrency(Number(fit.suggested_template.box_price))})` : ''}
                </Button>
              ) : null}
              <Button type="button" variant="outline" disabled={busy} onClick={() => void keepExtrasOutside()}>
                Keep extras outside the hamper
              </Button>
              <Button type="button" variant="outline" disabled={busy} onClick={() => void removeExtras()}>
                Remove extras from cart
              </Button>
            </>
          ) : null}
          {hamper && loose.length > 0 && status !== 'too_many' ? (
            <Button type="button" disabled={busy || checking || !lines.length || status !== 'fits'} onClick={() => void packAll()}>
              Pack hamper
            </Button>
          ) : null}
          <Button type="button" variant="ghost" disabled={busy} onClick={() => void closeOnly()}>
            {hamper && loose.length > 0 ? 'Not now' : 'OK'}
          </Button>
        </div>
      </ModalContent>
    </Modal>
  );
};

export default HamperPackDialog;
