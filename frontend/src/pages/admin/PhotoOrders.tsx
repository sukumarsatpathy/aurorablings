import { useCallback, useEffect, useState } from 'react';
import { X } from 'lucide-react';

import { PhotoRequestPanel, PhotoStatusChip } from '@/components/photos/PhotoRequestPanel';
import {
  errorText,
  formatDateTime,
  photoAdminService,
  type AdminPhotoRequest,
} from '@/services/api/personalisation';

const TABS = [
  { id: 'to_print', label: 'To print' },
  { id: 'waiting', label: 'Waiting for photos' },
  { id: 'printed', label: 'Printed' },
  { id: 'active', label: 'All open' },
  { id: 'done', label: 'Done / cancelled' },
] as const;

const FULFIL: Record<string, string> = { pickup: 'Store pickup', ship: 'Ship', carry_away: 'Counter' };

/**
 * Photo orders: every order with personalised pieces. "To print" is sorted by
 * ready time so the next job is always at the top.
 */
export function PhotoOrders() {
  const [tab, setTab] = useState<(typeof TABS)[number]['id']>('to_print');
  const [q, setQ] = useState('');
  const [rows, setRows] = useState<AdminPhotoRequest[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [open, setOpen] = useState<AdminPhotoRequest | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await photoAdminService.list({ view: tab, q, limit: 100 });
      setRows(data.results);
      setCounts(data.counts || {});
    } catch (err) {
      setError(errorText(err, 'Could not load photo orders.'));
    } finally {
      setLoading(false);
    }
  }, [tab, q]);

  useEffect(() => {
    const t = window.setTimeout(() => void load(), q ? 300 : 0);
    return () => window.clearTimeout(t);
  }, [load, q]);

  const openRow = async (row: AdminPhotoRequest) => {
    try {
      setOpen(await photoAdminService.get(row.id));
    } catch (err) {
      setError(errorText(err, 'Could not open that order.'));
    }
  };

  const now = Date.now();

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold">Photo Orders</h1>
        <p className="text-sm text-muted-foreground">
          Customer photos for personalised pieces. Photos are deleted automatically when an order is delivered or collected.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {TABS.map((t) => (
          <button key={t.id} type="button" onClick={() => setTab(t.id)}
            className={`rounded-full px-3 py-1.5 text-sm font-semibold ${tab === t.id ? 'bg-primary text-primary-foreground' : 'border border-border'}`}>
            {t.label}{counts[t.id] ? ` (${counts[t.id]})` : ''}
          </button>
        ))}
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search order, name, phone…"
          className="ml-auto w-64 rounded-lg border border-border bg-background px-3 py-2 text-sm" />
      </div>

      {error && <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

      <div className="overflow-x-auto rounded-xl border border-border bg-card">
        <table className="w-full text-sm">
          <thead className="border-b border-border text-left text-xs uppercase tracking-wider text-muted-foreground">
            <tr>
              <th className="px-4 py-3">Ready by</th>
              <th className="px-4 py-3">Order</th>
              <th className="px-4 py-3">Customer</th>
              <th className="px-4 py-3">Photos</th>
              <th className="px-4 py-3">Delivery</th>
              <th className="px-4 py-3">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((r) => {
              const late = r.ready_by && new Date(r.ready_by).getTime() < now && ['submitted', 'approved'].includes(r.status);
              return (
                <tr key={r.id} className="cursor-pointer hover:bg-muted/40" onClick={() => void openRow(r)}>
                  <td className={`whitespace-nowrap px-4 py-3 font-semibold ${late ? 'text-red-600' : ''}`}>
                    {r.ready_by ? formatDateTime(r.ready_by) : <span className="font-normal text-muted-foreground">—</span>}
                  </td>
                  <td className="px-4 py-3 font-mono text-xs">{r.order_number.slice(0, 8).toUpperCase()}</td>
                  <td className="px-4 py-3">
                    {r.customer_name || '—'}
                    {r.customer_phone && <span className="block text-xs text-muted-foreground">{r.customer_phone}</span>}
                  </td>
                  <td className="px-4 py-3 tabular-nums">{r.photos_uploaded}/{r.photos_needed || '?'} · {r.item_count} item{r.item_count === 1 ? '' : 's'}</td>
                  <td className="px-4 py-3 text-xs">{FULFIL[r.fulfilment_type] || r.fulfilment_type}{r.channel === 'pos' ? ' · POS' : ''}</td>
                  <td className="px-4 py-3"><PhotoStatusChip req={r} /></td>
                </tr>
              );
            })}
            {!rows.length && (
              <tr><td colSpan={6} className="px-4 py-10 text-center text-sm text-muted-foreground">{loading ? 'Loading…' : 'Nothing here.'}</td></tr>
            )}
          </tbody>
        </table>
      </div>

      {open && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/40" onClick={() => { setOpen(null); void load(); }}>
          <div className="h-full w-full max-w-3xl overflow-y-auto bg-background p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-4 flex items-start justify-between gap-3">
              <div>
                <h2 className="text-lg font-semibold">Order {open.order_number.slice(0, 8).toUpperCase()}</h2>
                <p className="text-xs text-muted-foreground">
                  {open.customer_name} {open.customer_phone ? `· ${open.customer_phone}` : ''} {open.customer_email ? `· ${open.customer_email}` : ''}
                </p>
              </div>
              <button type="button" onClick={() => { setOpen(null); void load(); }} className="rounded-lg p-1 hover:bg-muted" aria-label="Close">
                <X className="h-5 w-5" />
              </button>
            </div>
            <PhotoRequestPanel req={open} onChange={setOpen} />
          </div>
        </div>
      )}
    </div>
  );
}
