import { useCallback, useEffect, useState } from 'react';

import posService, { type PosAdvance, type PosBooking } from '@/services/api/pos';

import { AdvancesList } from './AdvancesList';
import { money } from './money';

type Filter = 'open' | 'overdue' | 'settled' | 'cancelled';

interface Props {
  onClose: () => void;
  /** Open the sale on the payment screen to collect the balance. */
  onCollect: (booking: PosBooking) => void;
  /** Collecting needs an empty till; say why when it isn't. */
  collectDisabledReason?: string;
  shiftId: string;
  customer?: { name: string; phone: string; email: string } | null;
  /** Products chosen later: put the advance on the till and start choosing. */
  onChooseProducts: (advance: PosAdvance) => void;
  chooseDisabledReason?: string;
  /** Money was taken or removed. */
  onChanged: () => void;
}

const apiError = (err: unknown, fallback: string) => {
  const data = (err as { response?: { data?: { detail?: string; message?: string } } })?.response?.data;
  return data?.detail || data?.message || fallback;
};

const day = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });

/**
 * Advance bookings waiting for their balance.
 *
 * Opening one puts the sale back on the payment screen, where the balance is
 * taken by any method — cash taken today lands in today's drawer. Cancelling
 * keeps the advance (it is non-refundable) and puts the pieces back on sale.
 */
export function BookingsDialog({
  onClose,
  onCollect,
  collectDisabledReason,
  shiftId,
  customer,
  onChooseProducts,
  chooseDisabledReason,
  onChanged,
}: Props) {
  // Bookings have their products; advances are waiting for theirs.
  const [tab, setTab] = useState<'bookings' | 'advances'>('bookings');
  const [filter, setFilter] = useState<Filter>('open');
  const [rows, setRows] = useState<PosBooking[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setRows(await posService.bookings(filter));
    } catch (err) {
      setError(apiError(err, 'Could not load bookings.'));
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    void load();
  }, [load]);

  const cancel = async (b: PosBooking) => {
    const reason = window.prompt(
      `Cancel booking ${b.order_number}? The advance of ${money(b.amount_paid)} is kept (not refunded) and the pieces go back on sale. Reason:`,
    );
    if (!reason) return;
    try {
      await posService.cancelBooking(b.id, reason);
      void load();
    } catch (err) {
      setError(apiError(err, 'Could not cancel the booking.'));
    }
  };

  return (
    <div className="fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-black/50 p-5">
      <div className="w-full max-w-2xl rounded-xl border border-border bg-card p-5 shadow-xl">
        <div className="flex items-center justify-between">
          <h3 className="text-base font-semibold">Bookings</h3>
          <button type="button" onClick={onClose} className="rounded-md border border-border px-2.5 py-1 text-xs font-semibold">
            Close
          </button>
        </div>

        <div className="mt-3 grid grid-cols-2 border-b border-border text-sm font-semibold" role="tablist">
          {([
            ['bookings', 'Bookings', 'products chosen, balance due'],
            ['advances', 'Advances', 'products chosen later'],
          ] as const).map(([key, name, hint]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              onClick={() => setTab(key)}
              className={`px-2 py-2 ${tab === key ? 'border-b-2 border-primary text-foreground' : 'text-muted-foreground'}`}
            >
              {name}
              <span className="block text-[10px] font-medium text-muted-foreground">{hint}</span>
            </button>
          ))}
        </div>

        {tab === 'advances' ? (
          <AdvancesList
            shiftId={shiftId}
            customer={customer}
            onChoose={onChooseProducts}
            chooseDisabledReason={chooseDisabledReason}
            onChanged={onChanged}
          />
        ) : (
        <>
        <div className="mt-3 flex flex-wrap gap-2">
          {(['open', 'overdue', 'settled', 'cancelled'] as Filter[]).map((f) => (
            <button
              key={f}
              type="button"
              onClick={() => setFilter(f)}
              className={`rounded-full px-3 py-1 text-xs font-semibold capitalize ${filter === f ? 'bg-primary text-primary-foreground' : 'border border-border'}`}
            >
              {f === 'open' ? 'Balance due' : f}
            </button>
          ))}
        </div>

        {error && <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
        {collectDisabledReason && filter !== 'cancelled' && filter !== 'settled' && (
          <p className="mt-3 rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-800">{collectDisabledReason}</p>
        )}

        <div className="mt-3 max-h-[60vh] divide-y divide-border overflow-y-auto rounded-lg border border-border">
          {loading && rows.length === 0 ? (
            <p className="p-6 text-center text-sm text-muted-foreground">Loading…</p>
          ) : rows.length === 0 ? (
            <p className="p-6 text-center text-sm text-muted-foreground">Nothing here.</p>
          ) : (
            rows.map((b) => (
              <div key={b.id} className="grid gap-2 p-3 sm:grid-cols-[1fr_auto] sm:items-center">
                <div className="min-w-0">
                  <p className="text-sm font-semibold">
                    {b.contact_name || 'Walk-in'}
                    {b.contact_phone && <span className="ml-1 font-normal text-muted-foreground">· {b.contact_phone}</span>}
                    {b.hamper_count > 0 && <span className="ml-1">🎁</span>}
                  </p>
                  <p className="font-mono text-[11px] text-muted-foreground">{b.order_number}</p>
                  <p className="mt-0.5 text-xs">
                    Due{' '}
                    <span className={b.state === 'overdue' ? 'font-semibold text-red-700' : 'font-semibold'}>
                      {day(b.due_date)}
                      {b.state === 'overdue' ? ' · overdue' : ''}
                    </span>{' '}
                    · paid {money(b.amount_paid)} of {money(b.grand_total)}
                    {Number(b.balance_due) > 0 && (
                      <span className="font-semibold"> · balance {money(b.balance_due)}</span>
                    )}
                  </p>
                  {b.note && <p className="text-xs text-muted-foreground">{b.note}</p>}
                  {b.state === 'cancelled' && (
                    <p className="text-xs text-muted-foreground">Cancelled — advance kept. {b.cancel_reason}</p>
                  )}
                </div>
                {(b.state === 'open' || b.state === 'overdue') && (
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={Boolean(collectDisabledReason)}
                      onClick={() => onCollect(b)}
                      className="rounded-lg bg-primary px-3 py-2 text-xs font-semibold text-primary-foreground disabled:opacity-40"
                    >
                      Collect balance
                    </button>
                    <button
                      type="button"
                      onClick={() => void cancel(b)}
                      className="rounded-lg border border-dashed border-border px-3 py-2 text-xs font-semibold text-muted-foreground"
                    >
                      Cancel
                    </button>
                  </div>
                )}
              </div>
            ))
          )}
        </div>
        </>
        )}
      </div>
    </div>
  );
}
