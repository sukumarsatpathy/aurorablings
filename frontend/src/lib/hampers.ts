/** Shared display helpers for hamper lines on orders. */

export interface HamperLineLike {
  id: string;
  hamper_id?: string | null;
  hamper_slot_label?: string;
}

export interface HamperSummaryLike {
  id: string;
  name: string;
  gift_message?: string;
}

/**
 * A short label for an order line that belongs to a hamper, e.g.
 * "🎁 Small Hamper box" or "In Small Hamper · Earrings". Empty for loose lines.
 */
export const hamperLineLabel = (item: HamperLineLike, hampers: HamperSummaryLike[] | undefined): string => {
  if (!item.hamper_id) return '';
  const name = hampers?.find((h) => h.id === item.hamper_id)?.name || 'Hamper';
  return item.hamper_slot_label ? `In ${name} · ${item.hamper_slot_label}` : `🎁 ${name} box`;
};

/** Loose lines first, then each hamper's box followed by its packed items. */
export const groupByHamper = <T extends HamperLineLike>(items: T[], hampers: HamperSummaryLike[] | undefined): T[] => {
  const loose = items.filter((i) => !i.hamper_id);
  const grouped: T[] = [];
  for (const hamper of hampers || []) {
    const lines = items.filter((i) => i.hamper_id === hamper.id);
    grouped.push(...lines.filter((i) => !i.hamper_slot_label), ...lines.filter((i) => i.hamper_slot_label));
  }
  const leftovers = items.filter((i) => i.hamper_id && !grouped.includes(i));
  return [...loose, ...grouped, ...leftovers];
};

/** "21 Dec 2026" from "2026-12-21" (date only, no timezone shift). */
export const formatDateOnly = (iso: string | null | undefined): string =>
  iso
    ? new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
    : '';
