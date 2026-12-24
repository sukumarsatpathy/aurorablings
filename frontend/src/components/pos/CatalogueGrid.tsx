import { useEffect, useMemo, useRef, useState } from 'react';

import posService, { quickItemService, quickItemToRow, type CatalogueRow } from '@/services/api/pos';

interface Props {
  onAdd: (row: CatalogueRow) => void;
  inCart: Record<string, number>;
  /**
   * Enter in the search box. A scanner aimed at the till while this box has
   * focus types the code here and presses Enter, so this is where most scans
   * arrive. Resolves true when the code matched something (added or refused
   * for stock), false when it matched nothing.
   */
  onScanCode?: (code: string) => Promise<boolean>;
  /** Opens the phone-camera scanner. The button is hidden when not given. */
  onOpenCamera?: () => void;
  /** Opens "quick add" for a piece with no barcode, pre-filled with the search text. */
  onQuickAdd?: (name: string) => void;
  /** Bump to re-run the current search (after a quick item is saved). */
  refreshKey?: number;
}

/** A typed/scanned code is not a useful name for a new piece. */
const LOOKS_LIKE_CODE = /^\d{6,}$/;

/** A label barcode at the end of whatever was already in the box. */
const TRAILING_BARCODE = /(\d{8})$/;

/** Pieces fetched at a time. */
const PAGE = 40;

const money = (value: string | number) =>
  `₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;

/**
 * Search and tap to add.
 *
 * Speed is the product here: the box is focused on mount, results come as you
 * type, and adding is one tap with no dialog to dismiss. A two-item sale should
 * take under thirty seconds from empty cart to paid, and this is where most of
 * that budget is either spent or saved.
 */
export function CatalogueGrid({ onAdd, inCart, onScanCode, onOpenCamera, onQuickAdd, refreshKey = 0 }: Props) {
  const [query, setQuery] = useState('');
  /** '' = everything, 'quick' = pieces with no barcode, else a category id. */
  const [category, setCategory] = useState('');
  const [categories, setCategories] = useState<Array<{ id: string; name: string }>>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  // Which search the rows on screen belong to, so a slow "show more" from the
  // previous one is dropped instead of being added to the wrong list.
  const generation = useRef(0);
  const [rows, setRows] = useState<CatalogueRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const searchRef = useRef<HTMLInputElement>(null);

  const hideQuick = async (row: CatalogueRow) => {
    if (!row.quick_item_id) return;
    if (!window.confirm(`Hide "${row.product_name}" from the till? You can bring it back from Admin → Quick Items.`)) return;
    try {
      await quickItemService.update(row.quick_item_id, { is_active: false });
      setRows((current) => current.filter((r) => r.variant_id !== row.variant_id));
    } catch {
      setError('Could not hide that quick item — check the connection.');
    }
  };

  useEffect(() => {
    searchRef.current?.focus();
  }, []);

  useEffect(() => {
    posService
      .categories()
      .then(setCategories)
      .catch(() => undefined); // no filter is better than no till
  }, [refreshKey]);

  useEffect(() => {
    let active = true;
    generation.current += 1;
    // Debounced: a stall on 4G should not fire a request per keystroke.
    const timer = window.setTimeout(async () => {
      setLoading(true);
      try {
        // Quick items (no barcode) are searched alongside, and listed first so a
        // piece photographed a minute ago is easy to find again. Their failure
        // never hides the catalogue.
        const [results, quick] = await Promise.all([
          category === 'quick'
            ? Promise.resolve<CatalogueRow[]>([])
            : posService.catalogue(query, { category: category || undefined, limit: PAGE }),
          category === '' || category === 'quick' ? quickItemService.search(query).catch(() => []) : Promise.resolve([]),
        ]);
        if (active) {
          setRows([...quick.map(quickItemToRow), ...results]);
          setHasMore(results.length === PAGE);
          setError('');
        }
      } catch {
        if (active) setError('Could not load the catalogue.');
      } finally {
        if (active) setLoading(false);
      }
    }, query ? 200 : 0);

    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [query, category, refreshKey]);

  const showMore = async () => {
    const mine = generation.current;
    setLoadingMore(true);
    try {
      const next = await posService.catalogue(query, {
        category: category || undefined,
        limit: PAGE,
        offset: rows.filter((r) => !r.quick_item_id).length,
      });
      if (mine !== generation.current) return;
      setRows((current) => {
        const have = new Set(current.map((r) => r.variant_id));
        return [...current, ...next.filter((r) => !have.has(r.variant_id))];
      });
      setHasMore(next.length === PAGE);
      setError('');
    } catch {
      if (mine === generation.current) setError('Could not load more — check the connection.');
    } finally {
      setLoadingMore(false);
    }
  };

  const chosen = category === 'quick' ? 'Quick items' : categories.find((c) => c.id === category)?.name;

  const empty = useMemo(() => !loading && rows.length === 0, [loading, rows]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 gap-2 border-b border-border p-3 md:p-4">
        <input
          ref={searchRef}
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={async (e) => {
            if (e.key !== 'Enter' || !onScanCode) return;
            // Read the box, not state: a scanner types faster than renders.
            const text = e.currentTarget.value.trim();
            if (!text) return;
            e.preventDefault();
            // The scanner types after whatever is already in the box, so
            // "ring10000123" is someone who searched, then scanned: look up
            // just the trailing barcode.
            const tail = text.match(TRAILING_BARCODE)?.[1];
            const code = tail && /\D/.test(text.slice(0, -8)) ? tail : text;
            const matched = await onScanCode(code);
            if (matched) setQuery('');
            searchRef.current?.focus();
          }}
          placeholder="Scan a barcode, or search name, SKU or stock ID…"
          // 16px on phones: iPhone Safari zooms the whole page into any
          // smaller text box on tap, which throws the counter off screen.
          className="min-w-0 flex-1 rounded-lg border border-border bg-background px-3 py-2 text-base outline-none focus:border-primary md:text-sm"
          aria-label="Search catalogue"
          enterKeyHint="search"
          autoComplete="off"
        />
        {onOpenCamera && (
          <button
            type="button"
            onClick={onOpenCamera}
            className="flex shrink-0 items-center gap-1.5 rounded-lg border border-border bg-card px-3 text-sm font-semibold text-foreground hover:border-primary"
            aria-label="Scan with camera"
            title="Scan a barcode with this device's camera"
          >
            <svg aria-hidden="true" viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M3 7V5a2 2 0 0 1 2-2h2M17 3h2a2 2 0 0 1 2 2v2M21 17v2a2 2 0 0 1-2 2h-2M7 21H5a2 2 0 0 1-2-2v-2" />
              <path d="M7 8v8M10 8v8M13 8v8M16 8v8" />
            </svg>
            <span className="hidden sm:inline">Camera</span>
          </button>
        )}
        {onQuickAdd && (
          <button
            type="button"
            onClick={() => onQuickAdd(LOOKS_LIKE_CODE.test(query.trim()) ? '' : query.trim())}
            className="flex shrink-0 items-center gap-1.5 rounded-lg border border-border bg-card px-3 text-sm font-semibold text-foreground hover:border-primary"
            aria-label="Quick add an item without a barcode"
            title="Sell a piece that has no barcode — take a photo, name and price"
          >
            <svg aria-hidden="true" viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M12 5v14M5 12h14" />
            </svg>
            <span className="hidden sm:inline">Quick add</span>
          </button>
        )}
      </div>

      {categories.length > 0 && (
        <div role="group" aria-label="Category" className="flex shrink-0 gap-2 overflow-x-auto border-b border-border px-3 py-2 md:px-4">
          {[{ id: '', name: 'All' }, ...categories, { id: 'quick', name: 'Quick items' }].map((c) => (
            <button
              key={c.id}
              type="button"
              aria-pressed={category === c.id}
              onClick={() => setCategory(c.id)}
              className={`shrink-0 whitespace-nowrap rounded-full border px-3 py-1.5 text-xs font-semibold ${
                category === c.id ? 'border-primary bg-primary text-primary-foreground' : 'border-border bg-card text-foreground'
              }`}
            >
              {c.name}
            </button>
          ))}
        </div>
      )}

      <div className="grid min-h-0 flex-1 auto-rows-min grid-cols-[repeat(auto-fill,minmax(140px,1fr))] gap-3 overflow-y-auto p-3 md:p-4">
        {rows.map((row) => {
          const taken = inCart[row.variant_id] || 0;
          const left = row.track_inventory ? row.stock - taken : Infinity;
          const soldOut = left <= 0;

          return (
            <div key={row.variant_id} className="relative flex">
            {/*
              A quick item added by mistake (or never sold) can be hidden from
              here. Hidden, not deleted: it stays on any past sale and can be
              brought back from Admin → Quick Items. Not offered while it's in
              the cart.
            */}
            {row.quick_item_id && !taken && (
              <button
                type="button"
                title="Hide this quick item from the till"
                aria-label={`Hide ${row.product_name}`}
                onClick={() => void hideQuick(row)}
                className="absolute right-1.5 top-1.5 z-10 rounded-full border border-border bg-card/90 px-2 py-0.5 text-[10px] font-semibold text-muted-foreground shadow-sm hover:text-destructive"
              >
                hide
              </button>
            )}
            <button
              type="button"
              disabled={soldOut}
              onClick={() => onAdd(row)}
              className="flex w-full flex-col gap-1 rounded-lg border border-border bg-card p-3 text-left transition hover:border-primary disabled:cursor-not-allowed disabled:opacity-45"
            >
              {/*
                Staff pick by sight, not by SKU. A jewellery stall carries forty
                variations of the same shape, and a text-only grid makes someone
                read every line to find the pair the customer is holding.

                Fixed aspect box so a missing image doesn't reflow the grid —
                tiles must not move under a finger that is already reaching for
                one. loading="lazy" keeps a long scroll cheap on 4G.
              */}
              <span className="mb-1 block aspect-square w-full overflow-hidden rounded-md bg-muted">
                {row.image ? (
                  <img
                    src={row.image}
                    alt=""
                    loading="lazy"
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <span className="flex h-full w-full items-center justify-center text-[10px] text-muted-foreground">
                    no image
                  </span>
                )}
              </span>
              <span className="flex items-center gap-1.5 font-mono text-[10px] text-muted-foreground">
                <span>{row.sku}</span>
                {row.stock_id != null && (
                  <span className="rounded bg-muted px-1 py-0.5 font-semibold text-foreground/70">
                    #{row.stock_id}
                  </span>
                )}
              </span>
              <span className="text-sm font-semibold leading-tight">{row.product_name}</span>
              {row.variant_name && (
                <span className="text-xs text-muted-foreground">{row.variant_name}</span>
              )}
              <span className="mt-auto flex items-baseline justify-between pt-2">
                <span className="text-sm font-bold tabular-nums">{money(row.price)}</span>
                <span
                  className={
                    soldOut && taken > 0
                      ? 'rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-semibold text-primary'
                      : soldOut
                      ? 'rounded-full bg-destructive/10 px-2 py-0.5 text-[10px] font-semibold text-destructive'
                      : left <= 2
                        ? 'rounded-full bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold text-amber-600'
                        : 'rounded-full bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold text-emerald-700'
                  }
                >
                  {!row.track_inventory
                    ? 'untracked'
                    : soldOut && taken > 0
                      ? `all ${taken} in cart`
                      : soldOut
                        ? 'out of stock'
                        : taken > 0
                          ? `${left} more · ${taken} in cart`
                          : `${left} in stock`}
                </span>
              </span>
            </button>
            </div>
          );
        })}

        {loading && rows.length === 0 && (
          <p className="col-span-full p-10 text-center text-sm text-muted-foreground">Loading…</p>
        )}
        {empty && (
          <div className="col-span-full p-10 text-center text-sm text-muted-foreground">
            <p>
              {query ? `Nothing matches “${query}”${chosen ? ` in ${chosen}` : ''}.` : chosen ? `Nothing in ${chosen}.` : 'No active products found.'}
            </p>
            {category && (
              <button type="button" onClick={() => setCategory('')} className="mt-2 font-semibold text-foreground underline">
                Look in all categories
              </button>
            )}
            {onQuickAdd && (
              <button
                type="button"
                onClick={() => onQuickAdd(LOOKS_LIKE_CODE.test(query.trim()) ? '' : query.trim())}
                className="mt-3 rounded-lg border border-border bg-card px-4 py-2 text-sm font-semibold text-foreground hover:border-primary"
              >
                + Quick add an item without barcode
              </button>
            )}
          </div>
        )}
        {hasMore && !loading && rows.length > 0 && (
          <div className="col-span-full py-2 text-center">
            <button
              type="button"
              disabled={loadingMore}
              onClick={() => void showMore()}
              className="rounded-lg border border-border bg-card px-5 py-2.5 text-sm font-semibold hover:border-primary disabled:opacity-50"
            >
              {loadingMore ? 'Loading…' : 'Show more'}
            </button>
          </div>
        )}
        {error && <p className="col-span-full p-4 text-center text-sm text-destructive">{error}</p>}
      </div>
    </div>
  );
}
