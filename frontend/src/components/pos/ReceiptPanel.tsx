import { useEffect, useRef, useState } from 'react';

import { printOrderReceipt } from '@/lib/receipt/printReceipt';
import { receiptService, UPI_PROVIDER_NAMES, type ReceiptPhotos } from '@/services/api/pos';

import type { PaymentState } from '@/services/api/pos';

import { money } from './money';

interface Props {
  orderId: string;
  orderNumber: string;
  state: PaymentState | null;
  customerPhone?: string;
  onDone: () => void;
}

/** Per laptop: print the 80 mm receipt as soon as a sale is paid. On unless turned off. */
const AUTO_PRINT_KEY = 'aurora_pos_auto_print_receipt';
const readAutoPrint = () => {
  try {
    return localStorage.getItem(AUTO_PRINT_KEY) !== '0';
  } catch {
    return true;
  }
};

/** The server signs the link; without its token the invoice endpoint returns 404. */
const invoiceUrl = (signedPath?: string) =>
  signedPath ? new URL(signedPath, window.location.origin).toString() : '';

/**
 * The receipt.
 *
 * The tender breakdown is printed, not just a total: on a split sale that line
 * is what stops a customer disputing the charge a week later, and what lets a
 * bank statement be matched to a paper slip.
 *
 * The 80 mm thermal receipt prints straight after payment (per-computer
 * toggle). WhatsApp and the A4 invoice link are still here for customers who
 * want a copy on their phone.
 */
export function ReceiptPanel({ orderId, orderNumber, state, customerPhone, onDone }: Props) {
  const [copied, setCopied] = useState(false);
  const [autoPrint, setAutoPrint] = useState(readAutoPrint);
  const [printing, setPrinting] = useState(false);
  const [printed, setPrinted] = useState(0);
  const [printError, setPrintError] = useState('');
  const autoPrinted = useRef('');
  const url = invoiceUrl(state?.invoice_url);
  const [photos, setPhotos] = useState<ReceiptPhotos | null>(null);

  // Photo pieces: show the upload QR on screen too, so the customer can scan
  // it at the counter. The link is created as the sale is paid, so look twice.
  useEffect(() => {
    let cancelled = false;
    const look = (attempt: number) => {
      receiptService
        .preview(orderId)
        .then((r) => {
          if (cancelled) return;
          if (r.photos) setPhotos(r.photos);
          else if (attempt < 2) window.setTimeout(() => look(attempt + 1), 1500);
        })
        .catch(() => undefined);
    };
    look(0);
    return () => { cancelled = true; };
  }, [orderId]);

  // A failed print never blocks the sale: it is already paid. Staff can retry,
  // or reprint later from the admin order page.
  const print = async () => {
    if (printing) return;
    setPrinting(true);
    setPrintError('');
    try {
      await printOrderReceipt(orderId);
      setPrinted((n) => n + 1);
    } catch (err) {
      setPrintError(
        err instanceof Error && err.message && !('response' in err)
          ? err.message
          : 'Could not print. Check the printer and press Print again.',
      );
    } finally {
      setPrinting(false);
    }
  };

  useEffect(() => {
    if (!autoPrint || autoPrinted.current === orderId) return;
    autoPrinted.current = orderId;
    void print();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId]);

  const toggleAutoPrint = (on: boolean) => {
    setAutoPrint(on);
    try {
      localStorage.setItem(AUTO_PRINT_KEY, on ? '1' : '0');
    } catch {
      /* private mode: the toggle still works for this sale */
    }
  };

  const whatsapp = () => {
    const text = `Thank you for shopping with Aurora Blings. Your invoice for ${orderNumber}: ${url}`;
    const target = customerPhone ? `91${customerPhone}` : '';
    window.open(
      `https://wa.me/${target}?text=${encodeURIComponent(text)}`,
      '_blank',
      'noreferrer',
    );
  };

  return (
    <div className="mt-4 rounded-xl border border-border bg-card p-5">
      <h3 className="text-sm font-semibold">Receipt</h3>

      <dl className="mt-3 space-y-1.5 text-sm">
        <div className="flex justify-between text-muted-foreground">
          <dt>Order</dt>
          <dd className="font-mono text-xs text-foreground">{orderNumber}</dd>
        </div>
        {state?.tenders.map((t, i) => (
          <div key={i} className="flex justify-between text-muted-foreground">
            <dt className="capitalize">
              {t.method === 'upi'
                ? `UPI · ${UPI_PROVIDER_NAMES[t.provider || 'razorpay'] || t.provider}${
                    t.reference ? ` · ref ${t.reference}` : ''
                  }`
                : t.method}
            </dt>
            <dd className="font-mono text-xs text-foreground tabular-nums">{money(t.amount)}</dd>
          </div>
        ))}
        <div className="flex justify-between border-t border-border pt-2 font-semibold">
          <dt>Total</dt>
          <dd className="tabular-nums">{money(state?.grand_total ?? '0')}</dd>
        </div>
      </dl>

      {photos && !photos.submitted && (
        <div className="mt-4 rounded-lg border-2 border-primary/40 bg-primary/5 p-3 text-center">
          <p className="text-sm font-semibold">Customer photos needed ({photos.photos_needed || '…'})</p>
          {photos.qr && <img src={photos.qr} alt="Photo upload QR" className="mx-auto mt-2 h-40 w-40" />}
          <p className="mt-1 text-[11px] text-muted-foreground">
            Customer scans this to upload. It's also printed on the receipt.
          </p>
          {customerPhone && (
            <a
              href={`https://wa.me/91${customerPhone}?text=${encodeURIComponent(`Please upload the photos for your Aurora Blings order here: ${photos.url}`)}`}
              target="_blank"
              rel="noreferrer"
              className="mt-2 inline-block rounded-lg bg-[#25D366] px-3 py-1.5 text-xs font-semibold text-white"
            >
              Send link on WhatsApp
            </a>
          )}
        </div>
      )}

      <button
        type="button"
        className="mt-4 w-full rounded-lg border-2 border-primary px-4 py-3 text-sm font-semibold text-primary disabled:opacity-50"
        onClick={() => void print()}
        disabled={printing}
      >
        {printing ? 'Printing…' : printed > 0 ? 'Print again' : 'Print receipt'}
      </button>
      {printError && <p className="mt-2 text-xs font-semibold text-destructive">{printError}</p>}
      <label className="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
        <input type="checkbox" checked={autoPrint} onChange={(e) => toggleAutoPrint(e.target.checked)} />
        Print automatically after every sale on this device
      </label>

      <div className="mt-4 grid grid-cols-3 gap-2">
        <button
          type="button"
          className="rounded-lg border border-border px-3 py-2 text-xs font-semibold disabled:opacity-50"
          disabled={!url}
          onClick={whatsapp}
        >
          WhatsApp
        </button>
        <button
          type="button"
          className="rounded-lg border border-border px-3 py-2 text-xs font-semibold disabled:opacity-50"
          disabled={!url}
          onClick={() => window.open(url, '_blank', 'noreferrer')}
        >
          A4 invoice
        </button>
        <button
          type="button"
          className="rounded-lg border border-border px-3 py-2 text-xs font-semibold disabled:opacity-50"
          disabled={!url}
          onClick={async () => {
            await navigator.clipboard?.writeText(url);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 2000);
          }}
        >
          {copied ? 'Copied' : 'Copy link'}
        </button>
      </div>

      <button
        type="button"
        className="mt-3 w-full rounded-lg bg-primary px-4 py-3 text-sm font-semibold text-primary-foreground"
        onClick={onDone}
      >
        Next sale
      </button>
    </div>
  );
}
