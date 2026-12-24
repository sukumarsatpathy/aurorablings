import { useCallback, useEffect, useState } from 'react';

import { printOrderReceipt, receiptHtml } from '@/lib/receipt/printReceipt';
import { receiptService, salesService, type PosSaleRow, type PosSalesFilters } from '@/services/api/pos';

import { apiError } from './photo';
import { money } from './money';

interface Props {
  onClose: () => void;
}

type Channel = NonNullable<PosSalesFilters['channel']>;

const PAGE = 50;

/** YYYY-MM-DD for the laptop's local day (the shop is in IST, like the server). */
const localDay = (offsetDays = 0) => {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
};

const absolute = (path: string) => new URL(path, window.location.origin).toString();

const statusTone = (row: PosSaleRow) => {
  if (row.status === 'cancelled' || row.status === 'refunded') return 'bg-destructive/10 text-destructive';
  if (row.payment_status === 'partially_paid' || row.payment_status === 'pending') return 'bg-amber-500/10 text-amber-700';
  return 'bg-emerald-500/10 text-emerald-700';
};

/**
 * Orders on the counter: find a sale, reprint its 80 mm receipt, open the A4
 * invoice. Read-only — nothing here changes an order. Today's counter sales by
 * default; a search looks across every day.
 */
export function PosOrdersDialog({ onClose }: Props) {
  const [channel, setChannel] = useState<Channel>('pos');
  const [date, setDate] = useState(localDay());
  const [query, setQuery] = useState('');
  const [debounced, setDebounced] = useState('');
  const [rows, setRows] = useState<PosSaleRow[]>([]);
  const [summary, setSummary] = useState({ count: 0, paid_total: '0' });
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busyId, setBusyId] = useState('');
  const [notice, setNotice] = useState('');
  const [preview, setPreview] = useState<{ id: string; html: string } | null>(null);

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(query.trim()), 300);
    return () => window.clearTimeout(t);
  }, [query]);

  /**
   * Someone searching wants the sale, whenever and wherever it was made: a
   * search opens up to all days and both channels, and clearing it goes back to
   * today's counter sales. The day and channel can still be picked afterwards.
   */
  const search = (text: string) => {
    if (text.trim() && !query.trim()) {
      setDate('');
      setChannel('all');
    } else if (!text.trim() && query.trim()) {
      setDate(localDay());
      setChannel('pos');
    }
    setQuery(text);
  };

  // A search with no date looks across all days; otherwise the chosen day.
  const filters = useCallback(
    (offset: number): PosSalesFilters => ({
      channel,
      q: debounced || undefined,
      date: debounced && !date ? undefined : date || localDay(),
      limit: PAGE,
      offset,
    }),
    [channel, date, debounced],
  );

  const load = useCallback(
    async (append = false) => {
      setLoading(true);
      setError('');
      try {
        const data = await salesService.list(filters(append ? rows.length : 0));
        setRows((old) => (append ? [...old, ...data.results] : data.results));
        setSummary({ count: data.count, paid_total: data.paid_total });
        setHasMore(data.has_more);
      } catch (err) {
        setError(apiError(err, 'Could not load orders.'));
      } finally {
        setLoading(false);
      }
    },
    [filters, rows.length],
  );

  useEffect(() => {
    void load(false);
    // Reload only when the filters change, not when the row count does.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters]);

  const print = async (row: PosSaleRow) => {
    setBusyId(row.id);
    setNotice('');
    try {
      const receipt = await printOrderReceipt(row.id, { warnIfNotShipped: row.channel === 'online' });
      if (receipt) {
        setRows((old) => old.map((r) => (r.id === row.id ? { ...r, print_count: r.print_count + 1 } : r)));
        setNotice(receipt.is_duplicate ? 'Receipt printed again.' : 'Receipt printed.');
      }
    } catch (err) {
      // A printer error (from the app's printer) says what to do; an API error has a detail.
      const printerMessage = err instanceof Error && !('response' in err) ? err.message : '';
      setNotice(printerMessage || apiError(err, 'Could not print. Check the printer and try again.'));
    } finally {
      setBusyId('');
    }
  };

  const showPreview = async (row: PosSaleRow) => {
    if (preview?.id === row.id) {
      setPreview(null);
      return;
    }
    try {
      const receipt = await receiptService.preview(row.id);
      setPreview({ id: row.id, html: receiptHtml([receipt]) });
    } catch (err) {
      setNotice(apiError(err, 'Could not load the receipt.'));
    }
  };

  const chip = (active: boolean) =>
    `rounded-full border px-3 py-1 text-xs font-semibold ${
      active ? 'border-primary bg-primary text-primary-foreground' : 'border-border text-foreground'
    }`;

  return (
    <div className="fixed inset-0 z-40 flex flex-col bg-background">
      <div className="flex flex-wrap items-center gap-2 border-b border-border bg-card px-3 py-2 md:px-4 md:py-3">
        <h2 className="mr-2 text-base font-semibold">Orders</h2>
        {(['pos', 'online', 'all'] as Channel[]).map((c) => (
          <button key={c} type="button" className={chip(channel === c)} onClick={() => setChannel(c)}>
            {c === 'pos' ? 'Counter' : c === 'online' ? 'Online' : 'All'}
          </button>
        ))}
        <span className="mx-1 hidden h-5 border-l border-border sm:inline" />
        <button type="button" className={chip(date === localDay())} onClick={() => setDate(localDay())}>
          Today
        </button>
        <button type="button" className={chip(date === localDay(-1))} onClick={() => setDate(localDay(-1))}>
          Yesterday
        </button>
        <input
          type="date"
          value={date}
          max={localDay()}
          onChange={(e) => setDate(e.target.value)}
          className="rounded-lg border border-border bg-background px-2 py-1 text-xs"
        />
        <input
          value={query}
          onChange={(e) => search(e.target.value)}
          placeholder="Search order no, name, phone, email…"
          className="min-w-[180px] flex-1 rounded-lg border border-border bg-background px-3 py-1.5 text-sm outline-none focus:border-primary"
        />
        {debounced && date && (
          <button type="button" className="text-xs font-semibold underline" onClick={() => setDate('')}>
            Search all days
          </button>
        )}
        <button
          type="button"
          onClick={onClose}
          className="ml-auto rounded-lg bg-primary px-4 py-1.5 text-sm font-semibold text-primary-foreground"
        >
          Back to counter
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border px-3 py-2 text-xs text-muted-foreground md:px-4">
        <span>
          {summary.count} order{summary.count === 1 ? '' : 's'}
          {date ? '' : ' (all days)'}
        </span>
        <span>
          Paid: <strong className="text-foreground tabular-nums">{money(summary.paid_total)}</strong>
        </span>
        {notice && <span className="min-w-0 flex-1 break-words font-semibold text-foreground">{notice}</span>}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {error && <p className="m-4 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
        {!error && !loading && rows.length === 0 && (
          <p className="p-10 text-center text-sm text-muted-foreground">No orders for this filter.</p>
        )}

        <ul className="divide-y divide-border">
          {rows.map((row) => (
            <li key={row.id} className="px-3 py-3 md:px-4">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <div className="min-w-[150px] flex-1">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold">{row.customer_name || 'Walk-in customer'}</span>
                    <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${statusTone(row)}`}>
                      {row.status_label}
                    </span>
                    {row.channel === 'online' && (
                      <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] font-semibold">Online</span>
                    )}
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] text-muted-foreground" title={row.order_number}>
                    {row.time} · #{row.order_number.slice(0, 8)}
                    {row.customer_phone ? ` · ${row.customer_phone}` : ''}
                    {row.cashier ? ` · ${row.cashier}` : ''}
                  </div>
                </div>
                <div className="text-xs text-muted-foreground">
                  {row.item_qty} pc{row.item_qty === 1 ? '' : 's'}
                  {row.tenders.length > 0 && <> · {row.tenders.map((t) => `${t.label} ${money(t.amount)}`).join(' + ')}</>}
                </div>
                <div className="w-24 text-right text-sm font-bold tabular-nums">{money(row.grand_total)}</div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={!row.printable || busyId === row.id}
                    onClick={() => void print(row)}
                    className="rounded-lg border-2 border-primary px-3 py-1.5 text-xs font-semibold text-primary disabled:opacity-40"
                    title={row.print_count ? `Printed ${row.print_count}× already` : 'Print the 80 mm receipt'}
                  >
                    {busyId === row.id ? 'Printing…' : row.print_count ? `Reprint (${row.print_count})` : 'Print receipt'}
                  </button>
                  <button
                    type="button"
                    disabled={!row.printable}
                    onClick={() => window.open(absolute(row.invoice_url), '_blank', 'noreferrer')}
                    className="rounded-lg border border-border px-3 py-1.5 text-xs font-semibold disabled:opacity-40"
                  >
                    A4 invoice
                  </button>
                  <button
                    type="button"
                    disabled={!row.printable}
                    onClick={() => void showPreview(row)}
                    className="rounded-lg border border-border px-3 py-1.5 text-xs font-semibold disabled:opacity-40"
                  >
                    {preview?.id === row.id ? 'Hide' : 'View'}
                  </button>
                </div>
              </div>
              {preview?.id === row.id && (
                <iframe
                  title={`Receipt ${row.order_number}`}
                  srcDoc={preview.html}
                  className="mt-3 h-[520px] w-[320px] rounded-lg border border-border bg-white"
                />
              )}
            </li>
          ))}
        </ul>

        {loading && <p className="p-4 text-center text-sm text-muted-foreground">Loading…</p>}
        {hasMore && !loading && (
          <div className="p-4 text-center">
            <button
              type="button"
              onClick={() => void load(true)}
              className="rounded-lg border border-border px-4 py-2 text-sm font-semibold"
            >
              Load more
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
