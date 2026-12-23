import { useCallback, useEffect, useState } from 'react';

import posService, { type HeldBill, type PartPaidSale } from '@/services/api/pos';

import { money } from './money';

interface Props {
  onClose: () => void;
  /** Rejects with a message staff can act on; the bill then stays on the list. */
  onOpenBill: (bill: HeldBill) => Promise<void>;
  onOpenSale: (sale: PartPaidSale) => Promise<void>;
  /** The till has unsold pieces on it: they are held before another bill opens. */
  cartInUse: boolean;
  /** A sale is on the payment screen; it must be finished or held first. */
  blockedReason?: string;
  onChanged: () => void;
}

const message = (err: unknown, fallback: string) => {
  const data = (err as { response?: { data?: { detail?: string; message?: string } } })?.response?.data;
  return data?.detail || data?.message || fallback;
};

const when = (iso: string) => {
  const at = new Date(iso);
  const time = at.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' });
  return at.toDateString() === new Date().toDateString()
    ? time
    : `${at.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}, ${time}`;
};

/**
 * Everything waiting: bills on hold, and sales with part of the money taken.
 *
 * Shared by every till, so a bill held on the phone can be opened on the laptop.
 */
export function HeldBillsDialog({ onClose, onOpenBill, onOpenSale, cartInUse, blockedReason, onChanged }: Props) {
  const [bills, setBills] = useState<HeldBill[]>([]);
  const [sales, setSales] = useState<PartPaidSale[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      const [held, partPaid] = await Promise.all([posService.heldBills(), posService.partPaidOrders()]);
      setBills(held);
      setSales(partPaid);
    } catch (err) {
      setError(message(err, 'Could not load the held bills.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (id: string, action: () => Promise<void>, fallback: string) => {
    setBusyId(id);
    setError('');
    try {
      await action();
    } catch (err) {
      setError(message(err, fallback));
      void load();
    } finally {
      setBusyId('');
      onChanged();
    }
  };

  const discard = (bill: HeldBill) => {
    if (!window.confirm(`Throw away the held bill ${bill.label ? `"${bill.label}"` : `of ${money(bill.subtotal)}`}?`)) return;
    void run(
      bill.id,
      async () => {
        await posService.discardHeldBill(bill.id);
        await load();
      },
      'Could not discard the bill.',
    );
  };

  const disabled = Boolean(blockedReason) || Boolean(busyId);

  return (
    <div className="fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-black/50 p-5">
      <div role="dialog" aria-label="Held bills" className="w-full max-w-lg rounded-xl border border-border bg-card p-5 shadow-xl">
        <div className="flex items-center justify-between">
          <h3 className="text-base font-semibold">Held bills</h3>
          <button
            type="button"
            onClick={onClose}
            disabled={Boolean(busyId)}
            className="rounded-md border border-border px-2.5 py-1 text-xs font-semibold disabled:opacity-50"
          >
            Close
          </button>
        </div>

        {blockedReason ? (
          <p className="mt-3 rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-800">{blockedReason}</p>
        ) : (
          cartInUse && (
            <p className="mt-3 rounded-lg bg-sky-500/10 px-3 py-2 text-xs text-sky-900">
              The bill on the till now is held automatically when you open another.
            </p>
          )
        )}
        {error && <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

        <div className="mt-3 max-h-[60vh] divide-y divide-border overflow-y-auto rounded-lg border border-border">
          {loading ? (
            <p className="p-6 text-center text-sm text-muted-foreground">Loading…</p>
          ) : bills.length + sales.length === 0 ? (
            <p className="p-6 text-center text-sm text-muted-foreground">No bills on hold.</p>
          ) : (
            <>
              {bills.map((bill) => (
                <div key={bill.id} className="flex flex-wrap items-center gap-3 p-3">
                  <div className="min-w-0 flex-1 basis-40">
                    <p className="break-words text-sm font-semibold">
                      {bill.label || bill.data.customer?.name || bill.data.customer?.phone || 'No name'}
                    </p>
                    <p className="text-xs text-muted-foreground tabular-nums">
                      {bill.item_count} {bill.item_count === 1 ? 'item' : 'items'} · {money(bill.subtotal)}
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      {[when(bill.created_at), bill.held_by, bill.terminal].filter(Boolean).join(' · ')}
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={disabled}
                      onClick={() => void run(bill.id, () => onOpenBill(bill), 'Could not open the bill. Check the connection and try again.')}
                      className="rounded-lg bg-primary px-4 py-2 text-xs font-semibold text-primary-foreground disabled:opacity-40"
                    >
                      {busyId === bill.id ? 'Please wait…' : 'Open'}
                    </button>
                    <button
                      type="button"
                      disabled={Boolean(busyId)}
                      onClick={() => discard(bill)}
                      className="rounded-lg border border-dashed border-border px-3 py-2 text-xs font-semibold text-muted-foreground disabled:opacity-40"
                    >
                      Discard
                    </button>
                  </div>
                </div>
              ))}
              {sales.map((sale) => (
                <div key={sale.id} className="flex flex-wrap items-center gap-3 p-3">
                  <div className="min-w-0 flex-1 basis-40">
                    <p className="break-words text-sm font-semibold">
                      {sale.contact_name || sale.contact_phone || sale.order_number}
                      <span className="ml-2 whitespace-nowrap rounded-full bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold text-amber-700">
                        Part paid
                      </span>
                    </p>
                    <p className="text-xs text-muted-foreground tabular-nums">
                      Paid {money(sale.amount_paid)} of {money(sale.grand_total)} ·{' '}
                      <strong className="text-foreground">{money(sale.balance_due)} to collect</strong>
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      {[when(sale.created_at), sale.order_number, sale.terminal].filter(Boolean).join(' · ')}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={disabled}
                    onClick={() => void run(sale.id, () => onOpenSale(sale), 'Could not open the sale. Check the connection and try again.')}
                    className="rounded-lg bg-primary px-4 py-2 text-xs font-semibold text-primary-foreground disabled:opacity-40"
                  >
                    {busyId === sale.id ? 'Please wait…' : 'Collect balance'}
                  </button>
                </div>
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
