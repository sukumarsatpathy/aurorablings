import { useState } from 'react';

interface Props {
  /** The customer's name, when the sale has one. */
  defaultLabel?: string;
  /** Anything staff should know before holding. */
  warning?: string;
  onClose: () => void;
  /** Rejects when the bill could not be held; the dialog stays open and says so. */
  onHold: (label: string) => Promise<void>;
}

/**
 * Put a bill aside.
 *
 * The name is optional but asked for: with two or three bills waiting, "red
 * saree" is how staff find the right one again.
 */
export function HoldBillDialog({ defaultLabel = '', warning, onClose, onHold }: Props) {
  const [label, setLabel] = useState(defaultLabel.slice(0, 80));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await onHold(label.trim());
    } catch (err) {
      const data = (err as { response?: { data?: { detail?: string; message?: string } } })?.response?.data;
      setError(data?.detail || data?.message || 'Could not hold the bill. Check the connection and try again.');
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-black/50 p-5">
      <form
        role="dialog"
        aria-label="Hold bill"
        className="w-full max-w-sm rounded-xl border border-border bg-card p-5 shadow-xl"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <h3 className="text-base font-semibold">Hold this bill</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          The till is freed for the next customer. Open it again from Held bills.
        </p>

        <label htmlFor="hold-label" className="mt-4 block text-sm font-medium">
          Name to find it by (optional)
        </label>
        <input
          id="hold-label"
          value={label}
          maxLength={80}
          autoComplete="off"
          placeholder="e.g. Asha, or red saree"
          onChange={(e) => setLabel(e.target.value)}
          className="mt-1 w-full rounded-lg border border-border bg-background px-3 py-2.5 text-sm"
        />

        <p className="mt-3 text-xs text-muted-foreground">Held pieces are not reserved: they can still sell elsewhere.</p>
        {warning && <p className="mt-2 rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-800">{warning}</p>}
        {error && <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

        <div className="mt-4 flex gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={onClose}
            className="flex-1 rounded-lg border border-border px-4 py-2.5 text-sm font-semibold disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy}
            className="flex-1 rounded-lg bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground disabled:opacity-50"
          >
            {busy ? 'Holding…' : 'Hold bill'}
          </button>
        </div>
      </form>
    </div>
  );
}
