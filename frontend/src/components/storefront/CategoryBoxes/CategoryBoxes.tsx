import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft, ArrowRight } from 'lucide-react';

import { DealProductCard } from '@/components/storefront/Deals/DealProductCard';
import { whatsappLink } from '@/lib/contact';
import catalogService from '@/services/api/catalog';
import type { DealProduct } from '@/types/product';
import { CATEGORY_BOXES, EXTRA_TINTS } from './categoryBoxConfig';
import { toDealProduct, type ProductRow } from './toDealProduct';

const PER_PAGE = 4;

interface CategoryRow {
  id: string;
  name: string;
  slug: string;
  parent: string | null;
  is_active?: boolean;
  visible_on_website?: boolean;
  sort_order?: number;
}

interface BoxCategory {
  id: string;
  slug: string;
  title: string;
  tint: string;
}

interface LoadedPage {
  items: DealProduct[];
  total: number;
}

const loadPage = async (categoryId: string, page: number): Promise<LoadedPage> => {
  const response = await catalogService.listProducts({
    category: categoryId,
    ordering: '-created_at',
    page,
    page_size: PER_PAGE,
  });
  const rows: ProductRow[] = Array.isArray(response?.data) ? response.data : [];
  return { items: rows.map(toDealProduct), total: Number(response?.meta?.total_count ?? rows.length) };
};

/** Categories to show, in the homepage's order. */
const toBoxes = (rows: CategoryRow[]): BoxCategory[] => {
  const visible = rows.filter((c) => !c.parent && c.is_active !== false && c.visible_on_website !== false);
  const rank = (c: CategoryRow) => {
    const index = CATEGORY_BOXES.findIndex((box) => box.slugs.includes(c.slug));
    return index === -1 ? CATEGORY_BOXES.length : index;
  };
  let extra = 0;
  return [...visible]
    .sort((a, b) => rank(a) - rank(b) || (a.sort_order || 0) - (b.sort_order || 0) || a.name.localeCompare(b.name))
    .map((c) => {
      const style = CATEGORY_BOXES[rank(c)];
      return {
        id: c.id,
        slug: c.slug,
        title: style?.title ?? c.name,
        tint: style?.tint ?? EXTRA_TINTS[extra++ % EXTRA_TINTS.length],
      };
    });
};

const ComingSoonBox: React.FC<{ box: BoxCategory }> = ({ box }) => (
  <section
    aria-label={box.title}
    className="rounded-3xl px-6 py-9 text-center"
    style={{ backgroundColor: box.tint }}
  >
    <h2 className="text-2xl font-bold tracking-tight text-foreground md:text-3xl">{box.title}</h2>
    <p className="mt-2 text-sm text-slate-600">Coming soon</p>
    <a
      href={whatsappLink(`Hi Aurora Blings! When will ${box.title.toLowerCase()} be available?`)}
      target="_blank"
      rel="noopener noreferrer"
      className="mt-4 inline-flex min-h-11 items-center rounded-xl bg-white px-5 text-sm font-semibold text-[#3f6639] hover:underline"
    >
      Ask us on WhatsApp
    </a>
  </section>
);

const arrowClass =
  'h-12 w-12 items-center justify-center rounded-full border border-border bg-white text-foreground shadow-md transition-colors hover:bg-[#517b4b] hover:text-white disabled:cursor-default disabled:opacity-40 disabled:hover:bg-white disabled:hover:text-foreground';

const CategoryBox: React.FC<{ box: BoxCategory; first: LoadedPage }> = ({ box, first }) => {
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState<Record<number, DealProduct[]>>({ 1: first.items });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const totalPages = Math.max(1, Math.ceil(first.total / PER_PAGE));
  const label = box.title.toLowerCase();

  const goTo = async (next: number) => {
    if (loading || next < 1 || next > totalPages) return;
    setError('');
    if (!pages[next]) {
      setLoading(true);
      try {
        const loaded = await loadPage(box.id, next);
        // A short last page is topped up from the page before it, so the row
        // never ends with empty places.
        const items =
          loaded.items.length < PER_PAGE
            ? [...(pages[next - 1] || []), ...loaded.items].slice(-PER_PAGE)
            : loaded.items;
        setPages((current) => ({ ...current, [next]: items }));
      } catch {
        setError(`Could not load more ${label}. Please try again.`);
        return;
      } finally {
        setLoading(false);
      }
    }
    setPage(next);
  };

  const items = pages[page] || [];
  const arrow = (direction: 'previous' | 'next', position: string) => {
    const next = direction === 'next' ? page + 1 : page - 1;
    return (
      <button
        type="button"
        onClick={() => void goTo(next)}
        disabled={loading || next < 1 || next > totalPages}
        aria-label={`${direction === 'next' ? 'Next' : 'Previous'} ${label}`}
        className={`${arrowClass} ${position}`}
      >
        {direction === 'next' ? <ArrowRight size={20} /> : <ArrowLeft size={20} />}
      </button>
    );
  };

  return (
    <section
      aria-label={box.title}
      className="relative rounded-3xl px-3 pb-5 pt-7 md:rounded-[2.25rem] md:px-8 md:pb-6 md:pt-9"
      style={{ backgroundColor: box.tint }}
    >
      <div className="mb-5 text-center md:mb-6">
        <h2 className="text-[1.75rem] font-bold leading-tight tracking-tight text-foreground md:text-4xl">{box.title}</h2>
        <p className="mt-1.5 text-sm text-slate-600">
          {first.total === 1 ? '1 piece' : `${first.total} pieces, newest first`}
        </p>
      </div>

      <div
        aria-busy={loading}
        className={
          items.length < PER_PAGE
            ? 'flex flex-wrap justify-center gap-3 md:gap-5'
            : `grid grid-cols-2 gap-3 transition-opacity lg:grid-cols-4 md:gap-5 ${loading ? 'opacity-60' : ''}`
        }
      >
        {items.map((product) => (
          <div
            key={product.id}
            className={items.length < PER_PAGE ? 'w-[calc(50%-0.375rem)] md:w-[calc(50%-0.625rem)] lg:w-[calc(25%-0.9375rem)]' : 'min-w-0'}
          >
            <DealProductCard product={product} compact />
          </div>
        ))}
      </div>

      {totalPages > 1 ? (
        <>
          {arrow('previous', 'absolute -left-3 top-1/2 hidden -translate-y-1/2 lg:flex')}
          {arrow('next', 'absolute -right-3 top-1/2 hidden -translate-y-1/2 lg:flex')}
        </>
      ) : null}

      <div className="mt-4 flex min-h-12 items-center justify-center gap-4 text-sm">
        {totalPages > 1 ? (
          <>
            {arrow('previous', 'flex shrink-0 lg:hidden')}
            <span aria-live="polite" className="whitespace-nowrap text-slate-600">{page} of {totalPages}</span>
            {arrow('next', 'flex shrink-0 lg:hidden')}
          </>
        ) : null}
        <Link
          to={`/products/?category=${box.slug}`}
          className="py-3 font-semibold text-[#3f6639] underline underline-offset-4 hover:text-[#2c4a28]"
        >
          View all {label}
        </Link>
      </div>
      {error ? <p role="alert" className="text-center text-sm text-red-700">{error}</p> : null}
    </section>
  );
};

/**
 * Homepage: one light-coloured box per category with its newest products.
 * Categories with nothing to sell yet become small "Coming soon" boxes.
 */
export const CategoryBoxes: React.FC = () => {
  const [boxes, setBoxes] = useState<BoxCategory[] | null>(null);
  const [firstPages, setFirstPages] = useState<Record<string, LoadedPage | 'failed'>>({});
  const [near, setNear] = useState(() => typeof IntersectionObserver === 'undefined');
  const rootRef = useRef<HTMLDivElement>(null);

  // Wait until the shopper is close to this part of the page.
  useEffect(() => {
    const node = rootRef.current;
    if (!node || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setNear(true);
          observer.disconnect();
        }
      },
      { rootMargin: '600px' }
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!near) return;
    let active = true;
    const setFirst = (id: string, page: LoadedPage | 'failed') => {
      if (active) setFirstPages((current) => ({ ...current, [id]: page }));
    };
    catalogService
      .listAllCategories()
      .then((rows) => {
        if (!active) return;
        const next = toBoxes(rows as CategoryRow[]);
        setBoxes(next);
        next.forEach((box) => {
          loadPage(box.id, 1)
            .then((page) => setFirst(box.id, page))
            .catch(() => setFirst(box.id, 'failed'));
        });
      })
      .catch((error) => {
        console.error('Failed to load homepage categories:', error);
        if (active) setBoxes([]);
      });
    return () => {
      active = false;
    };
  }, [near]);

  // Neighbouring "Coming soon" boxes share a row.
  const groups = useMemo(() => {
    const result: Array<{ soon: boolean; boxes: BoxCategory[] }> = [];
    for (const box of boxes || []) {
      const page = firstPages[box.id];
      if (page === 'failed') continue;
      const soon = page?.total === 0;
      const last = result[result.length - 1];
      if (soon && last?.soon) last.boxes.push(box);
      else result.push({ soon, boxes: [box] });
    }
    return result;
  }, [boxes, firstPages]);

  if (boxes && groups.length === 0) return null;

  return (
    <div ref={rootRef} className="container mx-auto flex flex-col gap-5 px-4 py-12 md:gap-8 md:py-20">
      {!boxes ? (
        <div className="h-[34rem] animate-pulse rounded-3xl bg-muted/40" />
      ) : (
        groups.map((group) => {
          if (group.soon) {
            const columns = ['', 'sm:grid-cols-2', 'sm:grid-cols-2 lg:grid-cols-3'][Math.min(group.boxes.length, 3) - 1];
            return (
              <div key={group.boxes[0].id} className={`grid grid-cols-1 gap-4 md:gap-6 ${columns}`}>
                {group.boxes.map((box) => <ComingSoonBox key={box.id} box={box} />)}
              </div>
            );
          }
          const box = group.boxes[0];
          const page = firstPages[box.id];
          return page && page !== 'failed' ? (
            <CategoryBox key={box.id} box={box} first={page} />
          ) : (
            <div key={box.id} className="h-[34rem] animate-pulse rounded-3xl" style={{ backgroundColor: box.tint }} />
          );
        })
      )}
    </div>
  );
};

export default CategoryBoxes;
