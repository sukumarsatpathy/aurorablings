import { useState } from 'react';

import { entryPrice, entrySaving, type CartEntry } from '@/hooks/usePosCart';
import posService, {
  PRICE_REASONS,
  STAFF_PRICE_CEILING_PCT,
  type BillDiscount,
  type DiscountApproval,
} from '@/services/api/pos';

import { money } from './money';
import { apiError } from './photo';

interface Props {
  entries: CartEntry[];
  /** What a whole-bill discount can be taken from. */
  billBase: number;
  billDiscount: BillDiscount | null;
  billOff: number;
  /** Admins may go past the staff limit; the server checks either way. */
  isAdmin: boolean;
  /** The bill already has a discount past the limit and nobody has approved it. */
  needsApproval: boolean;
  onClose: () => void;
  /** Prices for this sale by cart line; null puts the usual price back. */
  onItems: (overrides: Record<string, { price: string; reason: string } | null>) => void;
  onBill: (discount: BillDiscount | null) => void;
  onApproved: (approval: DiscountApproval) => void;
}

/** A correction isn't a discount; it stays under "edit". */
const REASONS = PRICE_REASONS.filter((r) => r.value !== 'price_correction');

const field = 'mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-base text-foreground';

/**
 * Every discount on the bill, in one place: some of the items, or all of it.
 *
 * Item discounts are worked out from the usual price, so discounting an item
 * again replaces its discount rather than adding to it, and a percentage is
 * rounded up to a whole rupee so 10% never becomes more than 10%. A whole-bill
 * discount skips items that already have one, and products marked "No discount".
 *
 * Past the staff limit a manager types their own login. It is checked now, kept
 * only in memory, and checked again by the server when the sale is created.
 */
export function DiscountDialog({
  entries,
  billBase,
  billDiscount,
  billOff,
  isAdmin,
  needsApproval,
  onClose,
  onItems,
  onBill,
  onApproved,
}: Props) {
  const [scope, setScope] = useState<'items' | 'bill'>(entries.length && !billDiscount ? 'items' : 'bill');
  const [ticked, setTicked] = useState<string[]>([]);
  const [mode, setMode] = useState<'percent' | 'amount'>('percent');
  const [value, setValue] = useState('');
  const [reason, setReason] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const allowed = entries.filter((e) => !e.row.no_discount);
  const chosen = allowed.filter((e) => ticked.includes(e.row.variant_id));
  const amount = Number(value || 0);

  const newPrice = (e: CartEntry) => {
    const list = Number(e.row.price);
    if (mode === 'amount') return Math.round((list - amount) * 100) / 100;
    return Math.min(list, Math.ceil((list * (100 - amount)) / 100 - 1e-9));
  };
  const itemsOff = entries.reduce((total, e) => total + entrySaving(e), 0);
  const newBillOff = mode === 'percent' ? Math.round(billBase * amount) / 100 : amount;

  const pastLimit = (off: number, from: number) => from > 0 && (off / from) * 100 > STAFF_PRICE_CEILING_PCT + 0.004;
  const over =
    !isAdmin &&
    amount > 0 &&
    (scope === 'items'
      ? chosen.some((e) => pastLimit(Number(e.row.price) - newPrice(e), Number(e.row.price)))
      : pastLimit(newBillOff, billBase));
  const askManager = over || needsApproval;

  const change = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setError('');
  };

  /** False (with the reason on screen) unless a manager's login is right. */
  const approve = async (): Promise<boolean> => {
    if (!email.trim() || !password) {
      setError("Enter the manager's email and password.");
      return false;
    }
    const approval = { approver_email: email.trim(), approver_password: password };
    try {
      await posService.checkApproval(approval);
    } catch (err) {
      setError(apiError(err, 'Could not check the manager. Try again.'));
      return false;
    }
    onApproved(approval);
    setPassword('');
    return true;
  };

  const check = (): string => {
    if (scope === 'items' && !chosen.length) return 'Tick the items to discount.';
    if (scope === 'bill' && billBase <= 0) return 'Nothing is left to discount on this bill.';
    if (!(amount > 0)) return mode === 'percent' ? 'Enter the percent off.' : 'Enter the ₹ off.';
    if (!reason) return 'Choose a reason.';
    if (scope === 'bill') return newBillOff >= billBase ? 'Enter a smaller discount.' : '';
    const free = chosen.find((e) => newPrice(e) <= 0);
    if (free) return `${free.row.product_name} would cost nothing. Enter a smaller discount.`;
    const same = chosen.find((e) => newPrice(e) >= Number(e.row.price));
    return same ? `${same.row.product_name}: this is less than ₹1 off. Use ₹ off, or untick it.` : '';
  };

  const apply = async () => {
    const problem = check();
    if (problem) return setError(problem);
    setBusy(true);
    try {
      if (over && !(await approve())) return;
      if (scope === 'items') {
        onItems(Object.fromEntries(chosen.map((e) => [e.row.variant_id, { price: newPrice(e).toFixed(2), reason }])));
        setTicked([]);
      } else {
        onBill({ [mode]: amount.toFixed(2), reason });
      }
      setValue('');
      setError('');
    } finally {
      setBusy(false);
    }
  };

  const approveOnly = async () => {
    setBusy(true);
    if (await approve()) onClose();
    setBusy(false);
  };

  const tab = (on: boolean) =>
    `min-h-10 rounded-md px-2 text-sm font-semibold ${on ? 'bg-card shadow-sm' : 'text-muted-foreground'}`;
  const removable = chosen.filter((e) => e.priceOverride);

  return (
    <div className="fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-black/50 p-4">
      <div role="dialog" aria-label="Discount" className="w-full max-w-md rounded-xl border border-border bg-card p-4 shadow-xl">
        <h3 className="text-base font-semibold">Discount</h3>

        <div role="tablist" className="mt-3 grid grid-cols-2 gap-1 rounded-lg bg-muted p-1">
          <button type="button" role="tab" aria-selected={scope === 'items'} disabled={!entries.length} className={`${tab(scope === 'items')} disabled:opacity-40`} onClick={() => change(setScope)('items')}>
            Selected items
          </button>
          <button type="button" role="tab" aria-selected={scope === 'bill'} className={tab(scope === 'bill')} onClick={() => change(setScope)('bill')}>
            Whole bill
          </button>
        </div>

        {scope === 'items' ? (
          <>
            {allowed.length > 1 && (
              <button
                type="button"
                className="mt-2 text-xs font-semibold underline"
                onClick={() => setTicked(chosen.length === allowed.length ? [] : allowed.map((e) => e.row.variant_id))}
              >
                {chosen.length === allowed.length ? 'Untick all' : 'Tick all'}
              </button>
            )}
            <ul className="mt-2 max-h-[32vh] divide-y divide-border overflow-y-auto rounded-lg border border-border">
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
                        onChange={() => {
                          setError('');
                          setTicked((on) => (on.includes(id) ? on.filter((x) => x !== id) : [...on, id]));
                        }}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block break-words text-sm font-semibold leading-tight">{e.row.product_name}</span>
                        <span className="text-xs text-muted-foreground">
                          {[e.row.variant_name, `Qty ${e.quantity}`, e.row.no_discount ? 'No discount' : ''].filter(Boolean).join(' · ')}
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
          </>
        ) : (
          <div className="mt-3 rounded-lg bg-muted/60 px-3 py-2.5 text-sm">
            <p>
              Taken from <strong className="tabular-nums">{money(billBase)}</strong>. Items that already have a discount, and
              products marked No discount, are left out.
            </p>
            {billDiscount && (
              <p className="mt-2 flex items-center justify-between gap-3 font-semibold text-emerald-700">
                <span>
                  Now: {billDiscount.percent ? `${Number(billDiscount.percent)}%` : money(billDiscount.amount || 0)} off the bill ({money(billOff)})
                </span>
                <button type="button" className="rounded-md border border-border bg-card px-2.5 py-1 text-xs text-foreground" onClick={() => onBill(null)}>
                  Remove
                </button>
              </p>
            )}
          </div>
        )}

        <div className="mt-3 grid grid-cols-2 gap-2">
          {(['percent', 'amount'] as const).map((m) => (
            <button
              key={m}
              type="button"
              aria-pressed={mode === m}
              onClick={() => change(setMode)(m)}
              className={`rounded-lg border px-3 py-2 text-sm font-semibold ${
                mode === m ? 'border-primary bg-primary text-primary-foreground' : 'border-border bg-background'
              }`}
            >
              {m === 'percent' ? '% off' : scope === 'items' ? '₹ off each' : '₹ off the bill'}
            </button>
          ))}
          <label className="text-xs font-semibold text-muted-foreground">
            {mode === 'percent' ? 'Percent off' : scope === 'items' ? '₹ off each piece' : 'Amount off'}
            <input type="number" inputMode="decimal" min={0} value={value} onChange={(e) => change(setValue)(e.target.value)} className={`${field} font-semibold tabular-nums`} />
          </label>
          <label className="text-xs font-semibold text-muted-foreground">
            Reason
            <select value={reason} onChange={(e) => change(setReason)(e.target.value)} className={field}>
              <option value="">Choose…</option>
              {REASONS.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        {scope === 'bill' && amount > 0 && billBase > 0 && (
          <p className="mt-2 text-sm font-semibold tabular-nums">{money(newBillOff)} off</p>
        )}

        {askManager ? (
          <div className="mt-3 space-y-2 rounded-lg bg-amber-500/10 p-3">
            <p className="text-sm font-medium text-amber-800">
              More than {STAFF_PRICE_CEILING_PCT}% off: a manager must approve{needsApproval && !over ? ' this bill' : ''}.
            </p>
            <input className={field} type="email" placeholder="Manager email" aria-label="Manager email" autoComplete="off" value={email} onChange={(e) => change(setEmail)(e.target.value)} />
            <input className={field} type="password" placeholder="Manager password" aria-label="Manager password" autoComplete="new-password" value={password} onChange={(e) => change(setPassword)(e.target.value)} />
            {needsApproval && !over && (
              <button type="button" disabled={busy} onClick={() => void approveOnly()} className="w-full rounded-lg bg-primary px-3 py-2.5 text-sm font-semibold text-primary-foreground disabled:opacity-50">
                Approve
              </button>
            )}
          </div>
        ) : (
          <p className="mt-2 text-xs text-muted-foreground">
            {isAdmin ? 'Only for this bill.' : `Only for this bill. Up to ${STAFF_PRICE_CEILING_PCT}% off; more needs a manager.`}
            {itemsOff + billOff > 0 && <strong className="text-emerald-700"> {money(itemsOff + billOff)} off so far.</strong>}
          </p>
        )}
        {error && <p role="alert" className="mt-2 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

        <div className="mt-3 flex gap-2">
          <button type="button" onClick={onClose} className="flex-1 rounded-lg border border-border px-3 py-2.5 text-sm font-semibold">
            Done
          </button>
          {scope === 'items' && removable.length > 0 && (
            <button
              type="button"
              onClick={() => {
                onItems(Object.fromEntries(removable.map((e) => [e.row.variant_id, null])));
                setTicked([]);
              }}
              className="flex-1 rounded-lg border border-border px-3 py-2.5 text-sm font-semibold"
            >
              Remove discount
            </button>
          )}
          <button type="button" disabled={busy} onClick={() => void apply()} className="flex-1 rounded-lg bg-primary px-3 py-2.5 text-sm font-semibold text-primary-foreground disabled:opacity-50">
            {busy ? 'Checking…' : scope === 'items' && chosen.length ? `Apply to ${chosen.length}` : 'Apply'}
          </button>
        </div>
      </div>
    </div>
  );
}
