import { useState } from 'react';

import posService, { UPI_PROVIDER_NAMES, type ManualUpiProvider } from '@/services/api/pos';

import { money } from './money';

interface Props {
  orderId: string;
  shiftId: string;
  provider: ManualUpiProvider;
  balanceDue: string;
  onClose: () => void;
  onTaken: () => void;
}

const HOW_TO_PAY: Record<ManualUpiProvider, string> = {
  paytm: 'Customer pays on the Paytm device. Wait for the Soundbox to announce the amount.',
  phonepe: 'Customer scans the PhonePe QR. Check the PhonePe Business app (or speaker) for the payment.',
};

/**
 * UPI taken on one of the shop's own devices — the Paytm device or the PhonePe
 * QR standee.
 *
 * Neither tells this system anything, so the sale only moves when a staff
 * member confirms the money arrived and types the UPI reference. The reference
 * is what ties the sale to the line in the Paytm / PhonePe app at close, and it
 * prints on the receipt. No amount is sent: the server credits the balance.
 */
export function ManualUpiDialog({ orderId, shiftId, provider, balanceDue, onClose, onTaken }: Props) {
  const name = UPI_PROVIDER_NAMES[provider];
  const [reference, setReference] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const cleanRef = reference.replace(/[^0-9a-z]/gi, '');

  const submit = async () => {
    if (cleanRef.length < 4) {
      setError(`Enter the UPI reference from the ${name} app (at least the last 4 digits).`);
      return;
    }
    setBusy(true);
    setError('');
    try {
      await posService.upiTender(shiftId, { order: orderId, reference: cleanRef, provider });
      onTaken();
    } catch (err: any) {
      setError((err?.response?.data?.detail || err?.response?.data?.message) || 'Could not record the payment.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-black/50 p-5">
      <form
        className="w-full max-w-md rounded-xl border border-border bg-card p-5 shadow-xl"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <h3 className="text-base font-semibold">UPI on {name}</h3>

        <div className="mt-4 flex items-baseline justify-between rounded-lg border border-border bg-muted/40 px-3 py-2.5">
          <span className="text-sm">Amount to collect</span>
          <span className="text-2xl font-semibold tabular-nums">{money(balanceDue)}</span>
        </div>

        <p className="mt-3 rounded-lg bg-sky-500/10 px-3 py-2 text-xs text-sky-900">{HOW_TO_PAY[provider]}</p>

        <label htmlFor="manual-upi-ref" className="mt-4 block text-sm font-medium">
          UPI reference
        </label>
        <input
          id="manual-upi-ref"
          autoFocus
          value={reference}
          onChange={(e) => {
            setReference(e.target.value);
            setError('');
          }}
          inputMode="numeric"
          autoComplete="off"
          placeholder="Last 4+ digits, or the full 12-digit ref"
          className="mt-1 w-full rounded-lg border border-border bg-background px-3 py-2.5 font-mono text-sm"
        />
        <p className="mt-1 text-xs text-muted-foreground">
          From the {name} app. It prints on the receipt and is matched at shift close.
        </p>

        {error && (
          <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>
        )}

        <div className="mt-4 flex gap-2">
          <button
            type="button"
            className="flex-1 rounded-lg border border-border px-4 py-2.5 text-sm font-semibold"
            onClick={onClose}
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy || cleanRef.length < 4}
            className="flex-1 rounded-lg bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground disabled:opacity-50"
          >
            {busy ? 'Recording…' : `Received ${money(balanceDue)}`}
          </button>
        </div>
      </form>
    </div>
  );
}
