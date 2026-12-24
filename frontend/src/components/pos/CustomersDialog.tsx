import { useCallback, useEffect, useRef, useState } from 'react';

import { printOrderReceipt } from '@/lib/receipt/printReceipt';
import posService, { type PosCustomer, type PosPurchase } from '@/services/api/pos';

import { apiError } from './photo';
import { money } from './money';

interface Props {
  /** Open straight on this person's purchases. */
  initialKey?: string;
  onClose: () => void;
  /** Put this customer on the sale. Not given while a sale is being paid for. */
  onAttach?: (customer: PosCustomer) => void;
}

const day = (iso: string | null, year = true) =>
  iso
    ? new Date(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', ...(year ? { year: 'numeric' } : {}) })
    : 'None yet';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/**
 * Find a customer by phone, name or email, and see everything they bought.
 *
 * Most counter customers have no account, only a phone number on past sales;
 * they are found just the same. Read-only.
 */
export function CustomersDialog({ initialKey = '', onClose, onAttach }: Props) {
  const [query, setQuery] = useState('');
  const [people, setPeople] = useState<PosCustomer[]>([]);
  const [more, setMore] = useState(false);
  const [openKey, setOpenKey] = useState(initialKey);
  const [person, setPerson] = useState<PosCustomer | null>(null);
  const [orders, setOrders] = useState<PosPurchase[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busyId, setBusyId] = useState('');
  // Answers can come back out of order on a weak connection; only the newest counts.
  const latest = useRef(0);

  const text = query.trim();
  useEffect(() => {
    if (openKey) return;
    const mine = ++latest.current;
    setError('');
    if (text.length < 3) {
      setPeople([]);
      setLoading(false);
      return;
    }
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const found = await posService.searchCustomers(text);
        if (mine !== latest.current) return;
        setPeople(found.results);
        setMore(found.has_more);
      } catch (err) {
        if (mine === latest.current) setError(apiError(err, 'Could not search. Check the connection.'));
      } finally {
        if (mine === latest.current) setLoading(false);
      }
    }, 300);
    return () => window.clearTimeout(timer);
  }, [text, openKey]);

  const load = useCallback(async (key: string, offset: number) => {
    const mine = ++latest.current;
    setLoading(true);
    setError('');
    try {
      const data = await posService.customerHistory(key, offset);
      if (mine !== latest.current) return;
      setPerson(data.customer);
      setOrders((old) => (offset ? [...old, ...data.results] : data.results));
      setHasMore(data.has_more);
    } catch (err) {
      if (mine === latest.current) setError(apiError(err, 'Could not load the purchases. Check the connection.'));
    } finally {
      if (mine === latest.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    setPerson(null);
    setOrders([]);
    setNotice('');
    if (openKey) void load(openKey, 0);
  }, [openKey, load]);

  const print = async (order: PosPurchase) => {
    setBusyId(order.id);
    setNotice('');
    try {
      if (await printOrderReceipt(order.id, { warnIfNotShipped: order.channel === 'online' })) setNotice('Receipt printed.');
    } catch (err) {
      const printerMessage = err instanceof Error && !('response' in err) ? err.message : '';
      setNotice(printerMessage || apiError(err, 'Could not print. Check the printer and try again.'));
    } finally {
      setBusyId('');
    }
  };

  const small = 'rounded-lg border border-border px-3 py-1.5 text-xs font-semibold disabled:opacity-40';

  return (
    <div role="dialog" aria-label="Customers" className="fixed inset-0 z-40 flex flex-col bg-background">
      <div className="flex flex-wrap items-center gap-2 border-b border-border bg-card px-3 py-2 md:px-4 md:py-3">
        <h2 className="min-w-0 flex-1 truncate text-base font-semibold">{openKey ? person?.name || 'Customer' : 'Customers'}</h2>
        {openKey && (
          <button type="button" className="rounded-lg border border-border px-3 py-1.5 text-sm font-semibold" onClick={() => setOpenKey('')}>
            {initialKey ? 'Find another' : 'Back to search'}
          </button>
        )}
        <button type="button" onClick={onClose} className="rounded-lg bg-primary px-4 py-1.5 text-sm font-semibold text-primary-foreground">
          Back to counter
        </button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3 md:p-4">
        <div className="mx-auto max-w-4xl">
          {!openKey && (
            <>
              <label htmlFor="customer-search" className="text-xs font-semibold text-muted-foreground">
                Phone number, name or email
              </label>
              <input
                id="customer-search"
                type="search"
                autoFocus
                autoComplete="off"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border bg-background px-3 py-2.5 text-base outline-none focus:border-primary"
              />
            </>
          )}

          {error && <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
          {notice && <p role="status" className="mt-3 rounded-lg bg-muted px-3 py-2 text-sm font-semibold">{notice}</p>}

          {!openKey && !error && (
            <>
              {text.length < 3 ? (
                <p className="mt-3 text-sm text-muted-foreground">Type at least 3 letters or numbers.</p>
              ) : loading ? (
                <p className="mt-3 text-sm text-muted-foreground">Searching…</p>
              ) : (
                people.length === 0 && <p className="mt-3 text-sm text-muted-foreground">Nobody found. Check the spelling, or try the phone number.</p>
              )}
              <ul className="mt-3 space-y-2">
                {text.length >= 3 &&
                  people.map((p) => (
                    <li key={p.key}>
                      <button
                        type="button"
                        onClick={() => setOpenKey(p.key)}
                        className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border border-border bg-card p-3 text-left hover:border-primary"
                      >
                        <span className="min-w-0 flex-1 basis-44">
                          <span className="block break-words text-sm font-semibold">
                            {p.name}
                            {p.other_names.length > 0 && (
                              <span className="font-normal text-muted-foreground"> · also {p.other_names.join(', ')}</span>
                            )}
                          </span>
                          <span className="block break-words text-xs text-muted-foreground">
                            {[p.phone || 'no phone', p.email || 'no email'].join(' · ')}
                          </span>
                        </span>
                        <span className="text-xs text-muted-foreground">{p.last_order ? `Last ${day(p.last_order)}` : ''}</span>
                        <span className="rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">
                          {plural(p.orders, 'order')}
                        </span>
                      </button>
                    </li>
                  ))}
              </ul>
              {text.length >= 3 && more && !loading && (
                <p className="mt-3 text-sm text-muted-foreground">More people match. Type more of the name or number.</p>
              )}
            </>
          )}

          {openKey && person && (
            <>
              <div className="flex flex-wrap items-center gap-3">
                <div className="min-w-0 flex-1 basis-52 text-sm">
                  <p className="break-words">
                    {[person.phone || 'No phone', person.email || 'no email'].join(' · ')}{' '}
                    <span className="ml-1 whitespace-nowrap rounded-full bg-muted px-2 py-0.5 text-[11px] font-semibold">
                      {person.account_id ? 'Has an account' : 'No account'}
                    </span>
                  </p>
                  {person.other_names.length > 0 && (
                    <p className="mt-1 text-xs text-muted-foreground">
                      This number was also used by {person.other_names.join(', ')}.
                    </p>
                  )}
                  {openKey.startsWith('n:') && (
                    <p className="mt-1 text-xs text-muted-foreground">Matched by name only, so these may be different people.</p>
                  )}
                </div>
                {onAttach && (
                  <button type="button" onClick={() => onAttach(person)} className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground">
                    Add to this sale
                  </button>
                )}
              </div>
              <dl className="mt-3 grid grid-cols-3 gap-2">
                {[
                  ['Orders', String(person.orders)],
                  ['Spent', money(person.spent)],
                  ['Last order', day(person.last_order, false)],
                ].map(([label, figure]) => (
                  <div key={label} className="flex flex-col-reverse rounded-lg bg-muted/60 px-3 py-2">
                    <dt className="text-xs text-muted-foreground">{label}</dt>
                    <dd className="text-base font-bold tabular-nums sm:text-lg">{figure}</dd>
                  </div>
                ))}
              </dl>

              <ul className="mt-3 space-y-2">
                {orders.map((o) => (
                  <li key={o.id} className="rounded-lg border border-border bg-card p-3">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span className="min-w-0 flex-1 basis-40">
                        <span className="block text-sm font-semibold">{day(o.created_at)}</span>
                        <span className="block break-words text-xs text-muted-foreground">
                          #{o.order_number.slice(0, 8)}
                          {o.tenders.length > 0 && ` · ${o.tenders.map((t) => t.label).join(' + ')}`}
                          {person.other_names.length > 0 && o.customer_name && ` · ${o.customer_name}`}
                        </span>
                      </span>
                      <span className="rounded-full bg-muted px-2 py-0.5 text-[11px] font-semibold">{o.channel === 'online' ? 'Website' : 'Shop'}</span>
                      <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${o.status === 'cancelled' || o.status === 'refunded' ? 'bg-destructive/10 text-destructive' : 'bg-emerald-500/10 text-emerald-700'}`}>
                        {o.status_label}
                      </span>
                      <span className="text-sm font-bold tabular-nums">{money(o.grand_total)}</span>
                    </div>
                    <ul className="mt-2 space-y-1.5">
                      {o.items.map((item, i) => (
                        <li key={i} className="flex items-center gap-2.5 text-sm">
                          <span className="h-10 w-10 shrink-0 overflow-hidden rounded-md bg-muted">
                            {item.image && <img src={item.image} alt="" loading="lazy" className="h-full w-full object-cover" />}
                          </span>
                          <span className="min-w-0 break-words">
                            {item.name}
                            {item.variant && item.variant !== item.name && <span className="text-muted-foreground"> · {item.variant}</span>}
                            {item.quantity > 1 && <strong> × {item.quantity}</strong>}
                          </span>
                        </li>
                      ))}
                    </ul>
                    <div className="mt-2.5 flex gap-2">
                      <button type="button" disabled={!o.printable || busyId === o.id} onClick={() => void print(o)} className={small}>
                        {busyId === o.id ? 'Printing…' : 'Print receipt'}
                      </button>
                      <button
                        type="button"
                        disabled={!o.printable}
                        onClick={() => window.open(new URL(o.invoice_url, window.location.origin).toString(), '_blank', 'noreferrer')}
                        className={small}
                      >
                        A4 invoice
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
              {orders.length === 0 && !loading && <p className="mt-3 text-sm text-muted-foreground">No orders yet.</p>}
            </>
          )}
          {openKey && loading && <p className="p-4 text-center text-sm text-muted-foreground">Loading…</p>}
          {openKey && hasMore && !loading && (
            <div className="p-4 text-center">
              <button type="button" onClick={() => void load(openKey, orders.length)} className="rounded-lg border border-border px-4 py-2 text-sm font-semibold">
                Show older orders
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
