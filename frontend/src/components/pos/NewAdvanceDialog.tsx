import { useRef, useState } from 'react';

import { newKey } from '@/hooks/usePosCart';
import posService, { type PosAdvance } from '@/services/api/pos';

import { money } from './money';

interface Props {
  shiftId: string;
  /** The customer on the till, if there is one. */
  customer?: { name: string; phone: string; email: string } | null;
  onClose: () => void;
  onTaken: (advance: PosAdvance) => void;
}

const localToday = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const apiError = (err: unknown, fallback: string) => {
  const data = (err as { response?: { data?: { detail?: string; message?: string } } })?.response?.data;
  return data?.detail || data?.message || fallback;
};

const METHODS: Array<{ key: PosAdvance['method']; label: string }> = [
  { key: 'cash', label: 'Cash' },
  { key: 'paytm', label: 'Paytm' },
  { key: 'phonepe', label: 'PhonePe' },
];

const field = 'mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground';
const label = 'block text-xs font-semibold text-muted-foreground';

/**
 * Take money from a customer who hasn't chosen anything yet.
 *
 * No products, no order, no stock held. Name and phone are required: they are
 * how the advance is found again when the customer comes back.
 */
export function NewAdvanceDialog({ shiftId, customer, onClose, onTaken }: Props) {
  const [name, setName] = useState(customer?.name || '');
  const [phone, setPhone] = useState((customer?.phone || '').replace(/\D/g, '').slice(-10));
  const [amount, setAmount] = useState('');
  const [method, setMethod] = useState<PosAdvance['method']>('cash');
  const [reference, setReference] = useState('');
  const [date, setDate] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // Same id until something on the form changes, so a second tap after a
  // dropped connection doesn't take the money twice.
  const pending = useRef({ id: '', content: '' });

  const submit = async () => {
    setError('');
    if (!name.trim() || phone.length !== 10) return setError("Enter the customer's name and 10-digit phone number.");
    if (!(Number(amount) > 0)) return setError('Enter the advance amount.');
    if (method !== 'cash' && reference.trim().length < 4) {
      return setError('Enter the UPI reference (at least the last 4 characters).');
    }
    if (!date) return setError('Choose the date the customer plans to choose the products.');
    if (date < localToday()) return setError("The date can't be in the past.");

    const details = {
      shift: shiftId,
      contact_name: name.trim(),
      contact_phone: phone,
      contact_email: customer?.phone.endsWith(phone) ? customer.email : '',
      amount: Number(amount).toFixed(2),
      method,
      upi_reference: method === 'cash' ? '' : reference.trim(),
      expected_date: date,
      note: note.trim(),
    };
    const content = JSON.stringify(details);
    if (pending.current.content !== content) pending.current = { id: newKey(), content };
    setBusy(true);
    try {
      onTaken(await posService.takeAdvance({ id: pending.current.id, ...details }));
    } catch (err) {
      setError(apiError(err, 'Could not save the advance. Check the connection and tap again — it is only taken once.'));
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 grid place-items-center overflow-y-auto bg-black/50 p-5">
      <div className="w-full max-w-md rounded-xl border border-border bg-card p-5 shadow-xl">
        <h3 className="text-base font-semibold">New advance · products chosen later</h3>
        <p className="mt-1 text-xs text-muted-foreground">
          Tell the customer: the advance is non-refundable, and products are charged at the price on the day
          they choose them.
        </p>

        <div className="mt-4 grid grid-cols-2 gap-3">
          <label className={label}>
            Customer name
            <input value={name} maxLength={150} onChange={(e) => setName(e.target.value)} className={field} />
          </label>
          <label className={label}>
            Phone
            <input
              value={phone}
              inputMode="numeric"
              onChange={(e) => setPhone(e.target.value.replace(/\D/g, '').slice(-10))}
              className={field}
              placeholder="10 digits"
            />
          </label>
        </div>

        <label className={`mt-3 ${label}`}>
          Advance amount (₹)
          <input
            type="number"
            inputMode="decimal"
            min={1}
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            className={`${field} text-lg font-semibold tabular-nums`}
          />
        </label>

        <div className="mt-3 grid grid-cols-3 gap-2">
          {METHODS.map((m) => (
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

        {method !== 'cash' && (
          <label className={`mt-3 ${label}`}>
            UPI reference from the {method === 'paytm' ? 'Paytm' : 'PhonePe'} app
            <input value={reference} onChange={(e) => setReference(e.target.value)} className={`${field} font-mono`} />
          </label>
        )}

        <div className="mt-3 grid grid-cols-2 gap-3">
          <label className={label}>
            Will choose products by
            <input type="date" min={localToday()} value={date} onChange={(e) => setDate(e.target.value)} className={field} />
          </label>
          <label className={label}>
            Note (optional)
            <input
              value={note}
              maxLength={255}
              onChange={(e) => setNote(e.target.value)}
              className={field}
              placeholder="e.g. birthday hamper"
            />
          </label>
        </div>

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
            {busy ? 'Saving…' : Number(amount) > 0 ? `Take ${money(amount)}` : 'Take advance'}
          </button>
        </div>
      </div>
    </div>
  );
}
