import { useCallback, useEffect, useState } from 'react';

import { apiError } from '@/components/pos/photo';
import { money } from '@/components/pos/money';
import { quickItemService, type QuickItemAdminRow } from '@/services/api/pos';

type Status = 'active' | 'hidden' | 'all';

interface Draft {
  id: string;
  name: string;
  price: string;
  quantity: string;
}

const inputClass = 'rounded-lg border border-border bg-background px-2 py-1.5 text-sm text-foreground';

/**
 * Quick items: pieces photographed at the counter with no barcode.
 *
 * Never sold → can be deleted (photo too). Sold at least once → can only be
 * hidden: past sales, receipts and restocks still point at it. Hidden items
 * disappear from the till's search and can be brought back here.
 */
export function QuickItems() {
  const [status, setStatus] = useState<Status>('active');
  const [q, setQ] = useState('');
  const [rows, setRows] = useState<QuickItemAdminRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [cleanupDays, setCleanupDays] = useState(30);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setRows(await quickItemService.manage({ status, q: q.trim() || undefined }));
    } catch (err) {
      setError(apiError(err, 'Could not load quick items.'));
    } finally {
      setLoading(false);
    }
  }, [status, q]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), q ? 250 : 0);
    return () => window.clearTimeout(timer);
  }, [load, q]);

  const act = async (id: string, fn: () => Promise<unknown>, done: string) => {
    setBusyId(id);
    setError('');
    setNotice('');
    try {
      await fn();
      setNotice(done);
      void load();
    } catch (err) {
      setError(apiError(err, 'Something went wrong.'));
    } finally {
      setBusyId(null);
    }
  };

  const remove = (row: QuickItemAdminRow) => {
    if (!window.confirm(`Delete "${row.name}" and its photo? This can't be undone.`)) return;
    void act(row.id, () => quickItemService.remove(row.id), `Deleted "${row.name}".`);
  };

  const saveDraft = () => {
    if (!draft) return;
    const quantity = Number(draft.quantity);
    if (!draft.name.trim() || !(Number(draft.price) > 0) || !Number.isInteger(quantity) || quantity < 0) {
      setError('Enter a name, a price above zero and a whole-number quantity.');
      return;
    }
    void act(
      draft.id,
      async () => {
        await quickItemService.update(draft.id, { name: draft.name.trim(), price: draft.price, quantity });
        setDraft(null);
      },
      'Saved.',
    );
  };

  const cleanup = async () => {
    setError('');
    setNotice('');
    try {
      const preview = await quickItemService.cleanup(cleanupDays, true);
      if (!preview.count) {
        setNotice(`No unsold quick items older than ${cleanupDays} days.`);
        return;
      }
      if (!window.confirm(`Delete ${preview.count} quick item(s) never sold and added more than ${cleanupDays} days ago? Photos are deleted too.`)) return;
      const result = await quickItemService.cleanup(cleanupDays);
      setNotice(`Deleted ${result.count} unsold quick item(s).`);
      void load();
    } catch (err) {
      setError(apiError(err, 'Clean-up failed.'));
    }
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold">Quick Items</h1>
        <p className="text-sm text-muted-foreground">
          Pieces added at the counter with "Quick add" (no barcode). A piece never sold can be deleted; one that was sold
          can only be hidden — it stays on past sales and receipts. Hidden pieces don't show on the till.
        </p>
      </div>

      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-border bg-card p-4">
        <label className="text-xs font-semibold text-muted-foreground">
          Show
          <select value={status} onChange={(e) => setStatus(e.target.value as Status)} className={`mt-1 block ${inputClass}`}>
            <option value="active">On the till</option>
            <option value="hidden">Hidden</option>
            <option value="all">All</option>
          </select>
        </label>
        <label className="text-xs font-semibold text-muted-foreground">
          Search
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name" className={`mt-1 block ${inputClass}`} />
        </label>
        <div className="ml-auto flex items-end gap-2">
          <label className="text-xs font-semibold text-muted-foreground">
            Delete unsold older than
            <span className="mt-1 flex items-center gap-1">
              <input
                type="number"
                min={1}
                value={cleanupDays}
                onChange={(e) => setCleanupDays(Math.max(1, Number(e.target.value) || 1))}
                className={`w-20 ${inputClass}`}
              />
              <span className="text-sm text-foreground">days</span>
            </span>
          </label>
          <button
            type="button"
            onClick={() => void cleanup()}
            className="rounded-lg border border-destructive/40 px-3 py-2 text-sm font-semibold text-destructive"
          >
            Clean up
          </button>
        </div>
      </div>

      {error && <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
      {notice && <p className="rounded-lg bg-emerald-500/10 px-3 py-2 text-sm text-emerald-800">{notice}</p>}

      <div className="overflow-x-auto rounded-xl border border-border bg-card">
        <table className="w-full text-sm">
          <thead className="border-b border-border text-left text-xs uppercase tracking-wider text-muted-foreground">
            <tr>
              <th className="px-4 py-3">Piece</th>
              <th className="px-4 py-3 text-right">Price</th>
              <th className="px-4 py-3 text-right">Left</th>
              <th className="px-4 py-3 text-right">Sold</th>
              <th className="px-4 py-3">Added</th>
              <th className="px-4 py-3" />
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((row) => {
              const editing = draft?.id === row.id;
              const busy = busyId === row.id;
              return (
                <tr key={row.id} className={row.is_active ? '' : 'opacity-60'}>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-3">
                      {row.image ? (
                        <img src={row.image} alt="" className="h-12 w-12 rounded-md object-cover" />
                      ) : (
                        <div className="h-12 w-12 rounded-md bg-muted" />
                      )}
                      {editing && draft ? (
                        <input
                          value={draft.name}
                          onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                          className={inputClass}
                        />
                      ) : (
                        <div>
                          <p className="font-semibold">{row.name}</p>
                          {!row.is_active && <p className="text-xs text-muted-foreground">Hidden from the till</p>}
                        </div>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">
                    {editing && draft ? (
                      <input
                        type="number"
                        min={1}
                        value={draft.price}
                        onChange={(e) => setDraft({ ...draft, price: e.target.value })}
                        className={`w-24 text-right ${inputClass}`}
                      />
                    ) : (
                      money(row.price)
                    )}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">
                    {editing && draft ? (
                      <input
                        type="number"
                        min={0}
                        value={draft.quantity}
                        onChange={(e) => setDraft({ ...draft, quantity: e.target.value })}
                        className={`w-20 text-right ${inputClass}`}
                      />
                    ) : (
                      row.quantity
                    )}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">{row.sold_units}</td>
                  <td className="px-4 py-3 text-xs text-muted-foreground">
                    {new Date(row.created_at).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}
                    {row.created_by && <span className="block">{row.created_by}</span>}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-right">
                    {editing ? (
                      <>
                        <button type="button" disabled={busy} onClick={saveDraft} className="mr-3 text-sm font-semibold text-primary">
                          Save
                        </button>
                        <button type="button" onClick={() => setDraft(null)} className="text-sm text-muted-foreground">
                          Cancel
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            setDraft({ id: row.id, name: row.name, price: String(Number(row.price)), quantity: String(row.quantity) })
                          }
                          className="mr-3 text-sm font-semibold text-primary"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            void act(
                              row.id,
                              () => quickItemService.update(row.id, { is_active: !row.is_active }),
                              row.is_active ? `Hid "${row.name}".` : `"${row.name}" is back on the till.`,
                            )
                          }
                          className="mr-3 text-sm font-semibold"
                        >
                          {row.is_active ? 'Hide' : 'Un-hide'}
                        </button>
                        {row.can_delete ? (
                          <button type="button" disabled={busy} onClick={() => remove(row)} className="text-sm font-semibold text-destructive">
                            Delete
                          </button>
                        ) : (
                          <span className="text-xs text-muted-foreground" title="Sold at least once — hide it instead">
                            sold · can't delete
                          </span>
                        )}
                      </>
                    )}
                  </td>
                </tr>
              );
            })}
            {!loading && rows.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-10 text-center text-muted-foreground">
                  No quick items here.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
