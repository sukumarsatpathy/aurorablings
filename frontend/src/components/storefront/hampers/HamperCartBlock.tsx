import React, { useEffect, useState } from 'react';
import { Gift, Minus, PackageOpen, Plus, Trash2, X } from 'lucide-react';

import { Button } from '@/components/ui/Button';
import { useCurrency } from '@/hooks/useCurrency';
import type { HamperTemplate } from '@/services/api/hampers';
import cartService, { getHamperTemplates, openHamperPack, type CartHamper } from '@/services/api/cart';

const FALLBACK_IMAGE = 'https://placehold.co/600x600/f3f4f6/517b4b?text=Hamper';

interface Props {
  hamper: CartHamper;
  hasLooseItems: boolean;
  /** The gift packaging panel below already offers the boxes. */
  hideBoxSelect?: boolean;
  /** Called with the cart API response after any change. */
  onChange: (response: unknown) => void;
}

const apiMessage = (err: unknown, fallback: string) =>
  (err as { response?: { data?: { message?: string } } })?.response?.data?.message || fallback;

/** One hamper in the cart: its box, what is packed, room left, and its actions. */
export const HamperCartBlock: React.FC<Props> = ({ hamper, hasLooseItems, hideBoxSelect = false, onChange }) => {
  const { formatCurrency } = useCurrency();
  const [templates, setTemplates] = useState<HamperTemplate[]>([]);
  const [message, setMessage] = useState(hamper.gift_message || '');
  const [editingMessage, setEditingMessage] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    void getHamperTemplates().then(setTemplates);
  }, []);

  useEffect(() => {
    setMessage(hamper.gift_message || '');
  }, [hamper.gift_message]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError('');
    try {
      const response = await fn();
      onChange(response);
      cartService.emitCartUpdated();
    } catch (err) {
      setError(apiMessage(err, 'Could not update the hamper.'));
    } finally {
      setBusy(false);
    }
  };

  const problem = !hamper.template.is_active
    ? 'This box is no longer available. Remove it or change the box.'
    : hamper.is_over_capacity
      ? 'This box holds more than it has room for. Change the box or take some items out.'
      : hamper.is_empty
        ? 'Pack at least one item into this hamper, or remove it.'
        : '';

  const box = hamper.box;

  return (
    <article className="rounded-3xl border border-primary/30 bg-white/90 p-4 md:p-5" data-cart-item>
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <img
            src={box?.thumbnail || FALLBACK_IMAGE}
            alt={hamper.template.name}
            className="h-16 w-16 rounded-2xl border border-border object-cover"
          />
          <div>
            <p className="flex items-center gap-1.5 font-semibold text-foreground">
              <Gift size={16} className="text-primary" /> {hamper.template.name}
            </p>
            <p className="text-xs text-muted-foreground">
              {hamper.packed_count} of {hamper.capacity} filled
              {box ? ` · Box ${formatCurrency(Number(box.unit_price))}` : ''}
            </p>
          </div>
        </div>
        <div className="text-right">
          <p className="text-xs text-muted-foreground">Hamper total</p>
          <p className="text-lg font-bold text-foreground">{formatCurrency(Number(hamper.total))}</p>
        </div>
      </header>

      {problem ? <p className="mt-3 rounded-xl bg-red-50 px-3 py-2 text-sm text-red-700">{problem}</p> : null}

      {hamper.items.length ? (
        <ul className="mt-4 divide-y divide-border/70 rounded-2xl border border-border/70">
          {hamper.items.map((item) => (
            <li key={item.id} className="flex flex-wrap items-center gap-3 p-3">
              <img
                src={item.thumbnail || FALLBACK_IMAGE}
                alt={item.product_name}
                className="h-12 w-12 rounded-xl border border-border object-cover"
              />
              <div className="min-w-[8rem] flex-1">
                <p className="line-clamp-2 text-sm font-medium">{item.product_name}</p>
                <p className="truncate text-xs text-muted-foreground">
                  {item.hamper_slot_label} · {item.variant_name}
                </p>
              </div>
              <div className="inline-flex items-center overflow-hidden rounded-xl border border-border bg-white">
                <button
                  type="button"
                  disabled={busy || Number(item.quantity) <= 1}
                  onClick={() => void act(() => cartService.updatePackedItem(hamper.id, item.id, Number(item.quantity) - 1))}
                  className="px-3 py-2 hover:bg-muted disabled:opacity-40"
                  aria-label={`Decrease quantity of ${item.product_name}`}
                >
                  <Minus size={14} />
                </button>
                <span className="w-7 text-center text-sm font-semibold">{item.quantity}</span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void act(() => cartService.updatePackedItem(hamper.id, item.id, Number(item.quantity) + 1))}
                  className="px-3 py-2 hover:bg-muted disabled:opacity-40"
                  aria-label={`Increase quantity of ${item.product_name}`}
                >
                  <Plus size={14} />
                </button>
              </div>
              <span className="text-sm font-semibold">{formatCurrency(Number(item.line_total))}</span>
              <button
                type="button"
                disabled={busy}
                onClick={() => void act(() => cartService.unpackHamper(hamper.id, [item.id]))}
                className="rounded-full p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                aria-label={`Take ${item.product_name} out of the hamper`}
                title="Take out of the hamper (stays in your cart)"
              >
                <X size={16} />
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      {hamper.room_left.length && !hamper.is_over_capacity ? (
        <p className="mt-3 text-sm text-muted-foreground">
          Room for {hamper.room_left.map((r) => `${r.remaining} ${r.label.toLowerCase()}`).join(', ')} more.
        </p>
      ) : null}

      <div className="mt-3">
        {editingMessage ? (
          <div className="space-y-2">
            <textarea
              value={message}
              maxLength={300}
              rows={2}
              onChange={(e) => setMessage(e.target.value)}
              className="w-full rounded-xl border border-border bg-white px-3 py-2 text-sm"
              placeholder="Gift message"
            />
            <div className="flex gap-2">
              <Button
                type="button"
                size="sm"
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    const r = await cartService.setHamperGiftMessage(hamper.id, message.trim());
                    setEditingMessage(false);
                    return r;
                  })
                }
              >
                Save message
              </Button>
              <Button type="button" size="sm" variant="ghost" onClick={() => setEditingMessage(false)}>
                Cancel
              </Button>
            </div>
          </div>
        ) : (
          <button type="button" onClick={() => setEditingMessage(true)} className="text-left text-sm">
            <span className="text-muted-foreground">Gift message: </span>
            {hamper.gift_message ? (
              <span className="italic">“{hamper.gift_message}”</span>
            ) : (
              <span className="text-primary underline underline-offset-4">Add a message</span>
            )}
          </button>
        )}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        {hasLooseItems ? (
          <Button type="button" size="sm" disabled={busy} onClick={() => openHamperPack(hamper.id)}>
            Pack items into hamper
          </Button>
        ) : null}
        {templates.length > 1 && !hideBoxSelect ? (
          <label className="inline-flex items-center gap-2 text-sm">
            <span className="text-muted-foreground">Box:</span>
            <select
              value={hamper.template.id}
              disabled={busy}
              onChange={(e) => void act(() => cartService.swapHamperBox(hamper.id, e.target.value))}
              className="rounded-lg border border-border bg-white px-2 py-1.5 text-sm"
              aria-label="Change hamper box"
            >
              {!templates.some((t) => t.id === hamper.template.id) ? (
                <option value={hamper.template.id}>{hamper.template.name}</option>
              ) : null}
              {templates.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name} ({formatCurrency(Number(t.box.price))}, up to {t.capacity} items)
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {hamper.items.length ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void act(() => cartService.unpackHamper(hamper.id))}
          >
            <PackageOpen size={14} /> Unpack all
          </Button>
        ) : null}
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={busy}
          onClick={() => void act(() => cartService.removeHamper(hamper.id))}
          className="text-muted-foreground hover:text-red-600"
        >
          <Trash2 size={14} /> Remove hamper
        </Button>
      </div>

      {error ? <p className="mt-2 text-sm text-red-600">{error}</p> : null}
      <p className="mt-3 text-xs text-muted-foreground">
        Removing the hamper keeps its items in your cart. Hampers are non-returnable.
      </p>
    </article>
  );
};
