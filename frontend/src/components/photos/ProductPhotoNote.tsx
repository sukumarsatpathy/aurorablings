import { useEffect, useState } from 'react';
import { Camera } from 'lucide-react';

import { photoUploadService, type ProductPhotoSummary } from '@/services/api/personalisation';

/** Product page: tells the shopper this piece is made from their photos. */
export function ProductPhotoNote({ productId, variantId }: { productId?: string; variantId?: string }) {
  const [summary, setSummary] = useState<ProductPhotoSummary | null>(null);
  useEffect(() => {
    if (!productId) return;
    let cancelled = false;
    photoUploadService.productSummary(productId).then((s) => { if (!cancelled) setSummary(s); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [productId]);
  if (!summary) return null;
  let text: string;
  if (summary.kind === 'fixed') {
    const n = summary.photo_count || 1;
    text = `Personalised with your photos — after ordering, we'll email you a private link to upload ${n} photo${n === 1 ? '' : 's'}.`;
  } else {
    const pages = variantId ? summary.variant_pages?.[variantId] : 0;
    text = `Personalised photo book${pages ? ` (${pages} pages)` : ''} — after ordering, choose a design and upload your photos from a private link we email you.`;
  }
  return (
    <p className="flex items-start gap-2 pt-2 text-sm text-muted-foreground">
      <Camera size={16} className="mt-0.5 shrink-0 text-primary" aria-hidden="true" />
      <span>{text}</span>
    </p>
  );
}
