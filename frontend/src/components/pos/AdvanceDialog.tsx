import { useState } from 'react';

import posService, { type PosBooking } from '@/services/api/pos';

import { money } from './money';

type Method = 'cash' | 'paytm' | 'phonepe' | 'qr' | 'none';

interface Props {
  orderId: string;
  shiftId: string;
  balanceDue: string;
  /** Money already on the sale (e.g. a cash leg taken first). */
  alreadyPaid: string;
  /** Reminder emails need it; warn when the sale has none. */
  customerEmail?: string;
  onClose: () => void;
  /** Advance taken and the sale booked. */
  onBooked: (booking: PosBooking) => void;
  /** QR raised for the advance; the sale is booked once the payment lands. */
  onQrRaised: (
    collection: Awaited<ReturnType<typeof posService.upiCollection>>,
    pending: { dueDate: string; note: string },
  ) => void;
}

const localToday = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const apiError = (err: unknown, fallback: string) => {
  const data = (err as { response?: { data?: { detail?: string; message?: string } } })?.response?.data;
  return data?.detail || data?.message || fallback;
};

/**
 * Take an advance and book the sale: the balance is due on a date.
 *
 * Any amount up to the balance, by cash, Paytm, PhonePe or QR. The due date is
 * required. The advance is non-refundable and the pieces are handed over only
 * once the balance is paid — the dialog says so, because the customer is
 * standing there and should hear it before paying.
 */
export function AdvanceDialog({ orderId, shiftId, balanceDue, alreadyPaid, customerEmail, onClose, onBooked, onQrRaised }: Props) {
  const balance = Number(balanceDue);
  const paidBefore = Number(alreadyPaid);
  const [method, setMethod] = useState<Method>(paidBefore > 0 ? 'none' : 'cash');
  const [amount, setAmount] = useState('');
  const [received, setReceived] = useState('');
  const [reference, setReference] = useState('');
  const [dueDate, setDueDate] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const value = Number(amount || 0);
  const takingMoney = method !== 'none';
  const amountOk = !takingMoney || (value > 0 && value <= balance);
  const receivedValue = Number(received || amount || 0);
  const change = method === 'cash' ? receivedValue - value : 0;

  const submit = async () => {
    setError('');
    if (!dueDate) return setError('Choose the date the balance is due.');
    if (dueDate < localToday()) return setError("The due date can't be in the past.");
    if (!amountOk) return setError(`Enter an advance between ₹1 and ${money(balance)}.`);
    if ((method === 'paytm' || method === 'phonepe') && reference.trim().length < 4) {
      return setError('Enter the UPI reference (at least the last 4 characters).');
    }
    if (method === 'cash' && change < 0) return setError('Cash received is less than the advance.');

    setBusy(true);
    try {
      const amountText = value.toFixed(2);
      if (method === 'qr') {
        const collection = await posService.upiCollection(orderId, shiftId, undefined, amountText);
        onQrRaised(collection, { dueDate, note: note.trim() });
        return;
      }
      if (method === 'cash') {
        await posService.cashTender(shiftId, {
          order: orderId,
          amount_applied: amountText,
          cash_received: receivedValue.toFixed(2),
        });
      } else if (method === 'paytm' || method === 'phonepe') {
        await posService.upiTender(shiftId, {
          order: orderId,
          reference: reference.trim(),
          provider: method,
          amount: amountText,
        });
      }
      const booking = await posService.bookOrder(orderId, { shift: shiftId, due_date: dueDate, note: note.trim() });
      onBooked(booking);
    } catch (err) {
      setError(apiError(err, 'Could not take the advance.'));
    } finally {
      setBusy(false);
    }
  };

  const methods: Array<{ key: Method; label: string }> = [
    ...(paidBefore > 0 ? [{ key: 'none' as Method, label: `Use ${money(paidBefore)} already paid` }] : []),
    { key: 'cash', label: 'Cash' },
    { key: 'paytm', label: 'Paytm' },
    { key: 'phonepe', label: 'PhonePe' },
    { key: 'qr', label: 'UPI QR' },
  ];

  return (
    <div className="fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-black/50 p-5">
      <div className="w-full max-w-md rounded-xl border border-border bg-card p-5 shadow-xl">
        <h3 className="text-base font-semibold">Take advance · book for later</h3>
        <p className="mt-1 text-xs text-muted-foreground">
          The rest is collected on the due date. The advance is non-refundable, and the pieces are handed
          over only once the balance is paid.
        </p>

        <div className="mt-4 flex items-baseline justify-between rounded-lg border border-border bg-muted/40 px-3 py-2.5">
          <span className="text-sm">Balance on this sale</span>
          <span className="text-xl font-semibold tabular-nums">{money(balance)}</span>
        </div>

        <div className="mt-3 grid grid-cols-2 gap-2">
          {methods.map((m) => (
            <button
              key={m.key}
              type="button"
              onClick={() => setMethod(m.key)}
              className={`rounded-lg border px-3 py-2 text-sm font-semibold ${method === m.key ? 'border-primary bg-primary text-primary-foreground' : 'border-border'}`}
            >
              {m.label}
            </button>
          ))}
        </div>

        {takingMoney && (
          <label className="mt-3 block text-xs font-semibold text-muted-foreground">
            Advance amount (₹)
            <input
              type="number"
              inputMode="decimal"
              min={1}
              max={balance}
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-lg font-semibold text-foreground tabular-nums"
              placeholder={`up to ${balance.toFixed(0)}`}
            />
            <span className="mt-1 flex gap-2">
              {[0.25, 0.5].map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setAmount(String(Math.round(balance * f)))}
                  className="rounded-md border border-border px-2 py-1 text-[11px] font-semibold text-foreground"
                >
                  {f * 100}% · {money(Math.round(balance * f))}
                </button>
              ))}
            </span>
          </label>
        )}

        {method === 'cash' && (
          <label className="mt-3 block text-xs font-semibold text-muted-foreground">
            Cash received (for change)
            <input
              type="number"
              inputMode="decimal"
              value={received}
              onChange={(e) => setReceived(e.target.value)}
              placeholder={amount || '0'}
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground tabular-nums"
            />
            {value > 0 && change > 0 && (
              <span className="mt-1 block text-emerald-700">Change due: {money(change)}</span>
            )}
          </label>
        )}

        {(method === 'paytm' || method === 'phonepe') && (
          <label className="mt-3 block text-xs font-semibold text-muted-foreground">
            UPI reference from the {method === 'paytm' ? 'Paytm' : 'PhonePe'} app
            <input
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-sm text-foreground"
            />
          </label>
        )}

        <div className="mt-3 grid grid-cols-2 gap-3">
          <label className="text-xs font-semibold text-muted-foreground">
            Balance due on
            <input
              type="date"
              min={localToday()}
              value={dueDate}
              onChange={(e) => setDueDate(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground"
            />
          </label>
          <label className="text-xs font-semibold text-muted-foreground">
            Note (optional)
            <input
              value={note}
              maxLength={255}
              onChange={(e) => setNote(e.target.value)}
              placeholder="e.g. pickup after 5 pm"
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground"
            />
          </label>
        </div>

        {!customerEmail?.trim() && (
          <p className="mt-3 rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-800">
            No customer email on this sale, so no balance-due reminder emails will go out. To send them, cancel here,
            go back, and add the email under Customer before ringing up — or remind the customer yourself.
          </p>
        )}

        {takingMoney && value > 0 && value <= balance && (
          <p className="mt-3 rounded-lg bg-muted/60 px-3 py-2 text-sm">
            Advance {money(value)} now · {money(balance - value)} on the due date
          </p>
        )}

        {error && <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

        <div className="mt-4 flex gap-2">
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="flex-1 rounded-lg border border-border px-4 py-2.5 text-sm font-semibold"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => void submit()}
            disabled={busy}
            className="flex-1 rounded-lg bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground disabled:opacity-50"
          >
            {busy ? 'Working…' : method === 'qr' ? 'Show QR' : 'Take advance & book'}
          </button>
        </div>
      </div>
    </div>
  );
}
