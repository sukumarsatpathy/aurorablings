import { useCallback, useEffect, useState } from 'react';

import { printAdvanceSlip } from '@/lib/receipt/printReceipt';
import posService, { type PosAdvance } from '@/services/api/pos';

import { money } from './money';
import { NewAdvanceDialog } from './NewAdvanceDialog';

interface Props {
  shiftId: string;
  customer?: { name: string; phone: string; email: string } | null;
  /** Put the advance on the till so the customer can choose products. */
  onChoose: (advance: PosAdvance) => void;
  /** Why products can't be chosen right now (a sale is on screen). */
  chooseDisabledReason?: string;
  /** The drawer total changed. */
  onChanged: () => void;
}

const FILTERS: Array<{ key: PosAdvance['state']; label: string }> = [
  { key: 'open', label: 'Waiting' },
  { key: 'overdue', label: 'Overdue' },
  { key: 'used', label: 'Used' },
  { key: 'cancelled', label: 'Cancelled' },
];

const METHOD = { cash: 'Cash', paytm: 'Paytm', phonepe: 'PhonePe' };

const message = (err: unknown, fallback: string) => {
  const data = (err as { response?: { data?: { detail?: string; message?: string } } })?.response?.data;
  return data?.detail || data?.message || (err instanceof Error && !('response' in err) && err.message) || fallback;
};

const day = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });

/** Advances from customers who haven't chosen their products yet. */
export function AdvancesList({ shiftId, customer, onChoose, chooseDisabledReason, onChanged }: Props) {
  const [filter, setFilter] = useState<PosAdvance['state']>('open');
  const [rows, setRows] = useState<PosAdvance[]>([]);
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [taking, setTaking] = useState(false);
  const [taken, setTaken] = useState<PosAdvance | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setRows(await posService.advances(filter));
    } catch (err) {
      setError(message(err, 'Could not load advances.'));
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    void load();
  }, [load]);

  const print = async (id: string) => {
    setError('');
    try {
      await printAdvanceSlip(id);
    } catch (err) {
      setError(message(err, 'Could not print the slip. Check the printer and tap Print slip again.'));
    }
  };

  const cancel = async (a: PosAdvance, mistake: boolean) => {
    const reason = window.prompt(
      mistake
        ? `Remove ${a.number} as a wrong entry? ${money(a.amount)} comes out of this shift's total. Reason:`
        : `Cancel ${a.number}? The unused ${money(a.remaining)} is kept by the shop (not refunded). Reason:`,
    );
    if (!reason?.trim()) return;
    try {
      await posService.cancelAdvance(a.id, reason.trim(), mistake);
      if (taken?.id === a.id) setTaken(null);
      onChanged();
      void load();
    } catch (err) {
      setError(message(err, 'Could not cancel the advance.'));
    }
  };

  const q = search.trim().toLowerCase();
  const digits = q.replace(/\D/g, '');
  const shown = q
    ? rows.filter(
        (a) =>
          a.contact_name.toLowerCase().includes(q) ||
          a.number.toLowerCase().includes(q) ||
          (digits.length > 0 && a.contact_phone.includes(digits)),
      )
    : rows;

  return (
    <>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            onClick={() => setFilter(f.key)}
            className={`rounded-full px-3 py-1 text-xs font-semibold ${filter === f.key ? 'bg-primary text-primary-foreground' : 'border border-border'}`}
          >
            {f.label}
          </button>
        ))}
        <button
          type="button"
          onClick={() => setTaking(true)}
          className="ml-auto rounded-lg bg-primary px-3 py-2 text-xs font-semibold text-primary-foreground"
        >
          + New advance
        </button>
      </div>

      <input
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        placeholder="Find by name, phone or advance number"
        aria-label="Find an advance"
        className="mt-3 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm"
      />

      {taken && (
        <p role="status" className="mt-3 rounded-lg bg-emerald-500/10 px-3 py-2 text-sm text-emerald-800">
          Advance of {money(taken.amount)} saved for {taken.contact_name}.{' '}
          <button type="button" onClick={() => void print(taken.id)} className="font-semibold underline">
            Print slip again
          </button>
        </p>
      )}
      {error && <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
      {chooseDisabledReason && (filter === 'open' || filter === 'overdue') && (
        <p className="mt-3 rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-800">{chooseDisabledReason}</p>
      )}

      <div className="mt-3 max-h-[50vh] divide-y divide-border overflow-y-auto rounded-lg border border-border">
        {shown.length === 0 ? (
          <p className="p-6 text-center text-sm text-muted-foreground">
            {loading ? 'Loading…' : q ? 'No advance matches that.' : 'Nothing here.'}
          </p>
        ) : (
          shown.map((a) => (
            <div key={a.id} className="grid gap-2 p-3 sm:grid-cols-[1fr_auto] sm:items-center">
              <div className="min-w-0">
                <p className="text-sm font-semibold">
                  {a.contact_name}
                  <span className="ml-1 font-normal text-muted-foreground">· {a.contact_phone}</span>
                </p>
                <p className="font-mono text-[11px] text-muted-foreground">
                  {a.number} · {METHOD[a.method]}
                </p>
                <p className="mt-0.5 text-xs">
                  Paid {money(a.amount)}
                  {Number(a.used) > 0 && <> · used {money(a.used)}</>}
                  {Number(a.remaining) > 0 && <span className="font-semibold"> · {money(a.remaining)} left</span>}
                  {(a.state === 'open' || a.state === 'overdue') && (
                    <>
                      {' '}
                      · choosing by{' '}
                      <span className={a.state === 'overdue' ? 'font-semibold text-red-700' : ''}>
                        {day(a.expected_date)}
                        {a.state === 'overdue' ? ' · overdue' : ''}
                      </span>
                    </>
                  )}
                </p>
                {a.note && <p className="text-xs text-muted-foreground">{a.note}</p>}
                {a.bills.length > 0 && (
                  <p className="font-mono text-[11px] text-muted-foreground">
                    Used on {a.bills.map((b) => b.order_number).join(', ')}
                  </p>
                )}
                {a.state === 'cancelled' && (
                  <p className="text-xs text-muted-foreground">
                    {a.was_mistake ? 'Removed — wrong entry.' : 'Cancelled — unused part kept.'} {a.cancel_reason}
                  </p>
                )}
              </div>
              {(a.state === 'open' || a.state === 'overdue') && (
                <div className="flex flex-wrap gap-2 sm:max-w-[15rem] sm:justify-end">
                  <button
                    type="button"
                    disabled={Boolean(chooseDisabledReason)}
                    onClick={() => onChoose(a)}
                    className="rounded-lg bg-primary px-3 py-2 text-xs font-semibold text-primary-foreground disabled:opacity-40"
                  >
                    Choose products
                  </button>
                  <button
                    type="button"
                    onClick={() => void print(a.id)}
                    className="rounded-lg border border-border px-3 py-2 text-xs font-semibold"
                  >
                    Print slip
                  </button>
                  {a.can_void && (
                    <button
                      type="button"
                      onClick={() => void cancel(a, true)}
                      className="rounded-lg border border-dashed border-border px-3 py-2 text-xs font-semibold text-muted-foreground"
                    >
                      Wrong entry
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => void cancel(a, false)}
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

      {taking && (
        <NewAdvanceDialog
          shiftId={shiftId}
          customer={customer}
          onClose={() => setTaking(false)}
          onTaken={(a) => {
            setTaking(false);
            setTaken(a);
            onChanged();
            if (filter === 'open') void load();
            else setFilter('open');
            void print(a.id);
          }}
        />
      )}
    </>
  );
}
