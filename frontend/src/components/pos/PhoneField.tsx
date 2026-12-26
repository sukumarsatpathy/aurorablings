import { useEffect, useId, useState } from 'react';

import posService, { type PosCustomer } from '@/services/api/pos';

interface Props {
  value: string;
  onChange: (digits: string) => void;
}

/** The server looks nobody up on fewer digits than this. */
const MIN_DIGITS = 3;
const FULL = 10;

/**
 * The customer's number, with everyone known on the digits typed so far.
 *
 * Choosing someone only completes the number: the panel then looks it up as if
 * it had been typed in full, so there is one way a customer is filled in. No
 * match, or no connection, simply shows no list and never blocks typing.
 */
export function PhoneField({ value, onChange }: Props) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [people, setPeople] = useState<PosCustomer[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [marked, setMarked] = useState(-1);
  const wanted = open && value.length >= MIN_DIGITS && value.length < FULL;

  useEffect(() => {
    if (!wanted) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const found = await posService.searchCustomers(value);
        if (!active) return;
        setPeople(found.results.filter((p) => p.phone.length === FULL));
        setHasMore(found.has_more);
      } catch {
        if (active) setPeople([]);
      }
    }, 200);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [value, wanted]);

  // Narrowed at once from what is already here, then refreshed by the search.
  const shown = wanted ? people.filter((p) => p.phone.includes(value)) : [];

  const choose = (person: PosCustomer) => {
    setOpen(false);
    setMarked(-1);
    onChange(person.phone);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!shown.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const step = e.key === 'ArrowDown' ? 1 : -1;
      setMarked((marked + step + shown.length + (marked < 0 && step < 0 ? 1 : 0)) % shown.length);
    } else if (e.key === 'Enter' && shown[marked]) {
      e.preventDefault();
      choose(shown[marked]);
    } else if (e.key === 'Escape') {
      setOpen(false);
    }
  };

  return (
    <div className="relative">
      <label className="block">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
          Phone — optional, checked first
        </span>
        <input
          className="mt-1 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm"
          inputMode="numeric"
          autoComplete="off"
          maxLength={FULL}
          role="combobox"
          aria-expanded={shown.length > 0}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={shown[marked] ? `${listId}-${marked}` : undefined}
          value={value}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
          onChange={(e) => {
            setOpen(true);
            setMarked(-1);
            onChange(e.target.value.replace(/\D/g, '').slice(0, FULL));
          }}
        />
      </label>

      {shown.length > 0 && (
        <div
          // Keeps the box focused, so the list is still there when the tap lands.
          onMouseDown={(e) => e.preventDefault()}
          className="absolute inset-x-0 top-full z-30 mt-1 max-h-72 overflow-y-auto rounded-lg border border-border bg-background shadow-lg"
        >
          <ul id={listId} role="listbox" aria-label="Customers with these digits">
            {shown.map((p, i) => {
              const at = p.phone.indexOf(value);
              return (
                <li
                  key={p.key}
                  id={`${listId}-${i}`}
                  role="option"
                  aria-selected={i === marked}
                  onClick={() => choose(p)}
                  onMouseEnter={() => setMarked(i)}
                  className={`flex cursor-pointer items-center justify-between gap-3 border-b border-border px-3 py-2.5 last:border-b-0 ${
                    i === marked ? 'bg-muted' : ''
                  }`}
                >
                  <span className="min-w-0">
                    <span className="block text-sm tabular-nums">
                      {p.phone.slice(0, at)}
                      <b className="text-primary">{value}</b>
                      {p.phone.slice(at + value.length)}
                    </span>
                    <span className="block truncate text-xs text-muted-foreground">
                      {[p.name, ...p.other_names].join(', ')}
                    </span>
                  </span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {p.orders} {p.orders === 1 ? 'order' : 'orders'}
                  </span>
                </li>
              );
            })}
          </ul>
          {hasMore && (
            <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
              More customers match. Type another digit to narrow the list.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
