import React, { useEffect, useRef, useState } from 'react';
import { Gift } from 'lucide-react';

import { useCurrency } from '@/hooks/useCurrency';
import cartService, { type CartHamper, type GiftBoxOption } from '@/services/api/cart';

const FALLBACK_IMAGE = 'https://placehold.co/600x600/f3f4f6/517b4b?text=Hamper';
/** The offer appears from this many pieces. */
const MIN_PIECES = 2;

interface Props {
  /** The cart's hamper, once a box is chosen. */
  hamper: CartHamper | null;
  /** Units in the cart outside the hamper. */
  looseUnits: number;
  /** Changes whenever the cart's contents change, so the boxes are checked again. */
  cartKey: string;
  /** Called with the cart API response after any change. */
  onChange: (response: unknown) => void;
  /** True while the option is ticked but no box is chosen: checkout waits. */
  onPendingChange: (pending: boolean) => void;
}

const apiMessage = (err: unknown, fallback: string) =>
  (err as { response?: { data?: { message?: string } } })?.response?.data?.message || fallback;

const pieces = (n: number) => `${n} piece${n === 1 ? '' : 's'}`;

/**
 * "Pack my order as a gift hamper": offers the boxes that hold everything in
 * the cart. Choosing one packs the cart into it; unticking takes the box out
 * and keeps the pieces.
 */
export const GiftPackagingPanel: React.FC<Props> = ({ hamper, looseUnits, cartKey, onChange, onPendingChange }) => {
  const { formatCurrency } = useCurrency();
  const [options, setOptions] = useState<GiftBoxOption[]>([]);
  const [wanted, setWanted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const onPendingRef = useRef(onPendingChange);

  const units = looseUnits + (hamper?.packed_count || 0);
  const offered = units >= MIN_PIECES || Boolean(hamper);
  const hamperId = hamper?.id;
  const ticked = Boolean(hamper) || (wanted && offered);
  const visible = offered && options.length > 0;
  const pending = visible && wanted && !hamper;

  useEffect(() => {
    onPendingRef.current = onPendingChange;
  }, [onPendingChange]);

  useEffect(() => {
    onPendingRef.current(pending);
  }, [pending]);
  useEffect(() => () => onPendingRef.current(false), []);

  useEffect(() => {
    if (!offered) return;
    let active = true;
    cartService
      .listGiftBoxes(hamperId)
      .then((rows) => active && setOptions(rows))
      .catch(() => active && setOptions([]));
    return () => {
      active = false;
    };
  }, [offered, hamperId, cartKey]);

  if (!visible) return null;

  const run = async (fn: () => Promise<unknown>, fallback: string) => {
    setBusy(true);
    setError('');
    try {
      onChange(await fn());
      cartService.emitCartUpdated();
      return true;
    } catch (err) {
      setError(apiMessage(err, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const toggle = async (checked: boolean) => {
    setError('');
    if (checked) {
      setWanted(true);
      return;
    }
    if (hamper && !(await run(() => cartService.removeHamper(hamper.id), 'Could not remove the gift box.'))) return;
    setWanted(false);
  };

  const choose = (option: GiftBoxOption) => {
    if (option.is_current && looseUnits === 0) return;
    void run(() => cartService.giftWrap(option.id, hamperId), 'Could not use this box. Please try another one.');
  };

  const holdsAll = options.some((o) => o.fits_all);
  const current = options.find((o) => o.is_current);
  const cheapest = Math.min(...options.map((o) => Number(o.box.price)));

  return (
    <section
      aria-label="Gift packaging"
      className="rounded-3xl border border-border bg-white/85 p-4 backdrop-blur-sm md:p-5"
    >
      <label className="flex cursor-pointer items-start gap-3">
        <input
          type="checkbox"
          checked={ticked}
          disabled={busy}
          onChange={(e) => void toggle(e.target.checked)}
          className="mt-0.5 h-5 w-5 shrink-0 accent-primary"
        />
        <span>
          <span className="flex items-center gap-2 font-semibold text-foreground">
            Pack my order as a gift hamper <Gift size={16} className="text-primary" aria-hidden="true" />
          </span>
          <span className="block text-sm text-muted-foreground">
            Choose a box for your {pieces(units)}. Boxes from {formatCurrency(cheapest)}.
          </span>
        </span>
      </label>

      {ticked ? (
        <div className="mt-4 space-y-3">
          {!holdsAll ? (
            <p className="rounded-xl bg-amber-50 px-3 py-2.5 text-sm text-amber-900">
              No single box holds everything. The pieces that don't fit are sent outside the box.
            </p>
          ) : current && !current.fits_all ? (
            <p className="rounded-xl bg-amber-50 px-3 py-2.5 text-sm text-amber-900">
              The {current.name} can't hold everything now. Choose a bigger box, or the extra pieces are sent outside it.
            </p>
          ) : null}

          <fieldset disabled={busy} className="space-y-3">
            <legend className="sr-only">Gift boxes</legend>
            {options.map((option) => (
              <label
                key={option.id}
                className={`grid cursor-pointer grid-cols-[1.25rem_4.75rem_minmax(0,1fr)] gap-x-3 rounded-2xl border p-3 transition-colors md:grid-cols-[1.25rem_7.5rem_minmax(0,1fr)_auto] md:gap-x-4 ${
                  option.is_current ? 'border-primary bg-primary/5 ring-1 ring-inset ring-primary' : 'border-border bg-white hover:border-primary/40'
                }`}
              >
                <input
                  type="radio"
                  name="gift-box"
                  checked={option.is_current}
                  onChange={() => choose(option)}
                  className="mt-1 h-5 w-5 accent-primary"
                />
                <img
                  src={option.box.image_url || FALLBACK_IMAGE}
                  alt=""
                  className="aspect-[1/0.9] w-full rounded-xl border border-border object-cover"
                />
                <span className="min-w-0 text-sm text-muted-foreground">
                  <span className="block text-base font-semibold text-foreground">{option.name}</span>
                  {option.info.map((row) => (
                    <span key={row.title} className="mt-0.5 block">{row.title}: {row.value}</span>
                  ))}
                  <span className="mt-0.5 block">
                    Holds up to {option.slots.map((s) => `${s.quantity} ${s.display_label.toLowerCase()}`).join(', ')}
                  </span>
                  {option.included.length ? (
                    <span className="mt-0.5 block">Included: {option.included.join(', ')}</span>
                  ) : null}
                  {option.fits_all && option.room_left.length ? (
                    <span className="mt-0.5 block">
                      Room for {option.room_left.map((r) => `${r.remaining} ${r.label.toLowerCase()}`).join(', ')} more
                    </span>
                  ) : null}
                  {option.outside.length ? (
                    <span className="mt-0.5 block font-medium text-amber-800">
                      Sent outside the box: {option.outside.map((o) => `${o.quantity} × ${o.product_name}`).join(', ')}
                    </span>
                  ) : null}
                </span>
                <span className="col-start-3 mt-1.5 font-bold text-foreground md:col-start-auto md:mt-0">
                  {formatCurrency(Number(option.box.price))}
                </span>
              </label>
            ))}
          </fieldset>

          <p className="text-xs text-muted-foreground">
            Hampers are non-returnable. Untick the option above to remove the box and keep your pieces.
          </p>
        </div>
      ) : null}
      {error ? <p role="alert" className="mt-3 text-sm text-red-700">{error}</p> : null}
    </section>
  );
};
