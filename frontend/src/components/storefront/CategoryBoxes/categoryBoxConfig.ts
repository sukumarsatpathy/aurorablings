/**
 * How each category's box looks on the homepage, in display order.
 *
 * Which categories appear comes from Admin → Categories ("Show on website").
 * A category that is not listed here still gets a box, after these ones, with
 * a tint from EXTRA_TINTS.
 */
export interface CategoryBoxStyle {
  slugs: string[];
  title: string;
  tint: string;
}

export const CATEGORY_BOXES: CategoryBoxStyle[] = [
  { slugs: ['necklace', 'necklaces'], title: 'Necklaces', tint: '#fbf5dc' },
  { slugs: ['bracelet', 'bracelets'], title: 'Bracelets', tint: '#fbeaf3' },
  { slugs: ['bangle', 'bangles'], title: 'Bangles', tint: '#e3f6ec' },
  { slugs: ['earring', 'earrings'], title: 'Earrings', tint: '#fde9e7' },
  { slugs: ['ring', 'rings'], title: 'Rings', tint: '#e6f0fb' },
  { slugs: ['nail', 'nails'], title: 'Nails', tint: '#fdeedf' },
  { slugs: ['keyring', 'keyrings', 'key-ring', 'key-rings'], title: 'Key Rings', tint: '#ece8fb' },
];

export const EXTRA_TINTS = ['#e4f4f6', '#f1f4de', '#f6ebe2'];
