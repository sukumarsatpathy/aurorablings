import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import { errorText, photoAdminService, type PhotoTemplate } from '@/services/api/personalisation';

interface VariationRef {
  id: string;
  label: string;
}

/**
 * Product form: does this product need customer photos, and which template?
 * Saved on its own (no change to the product's own save), so it only works on
 * a product that already exists.
 */
export function PhotoTemplateCard({ productId, variations }: { productId?: string; variations: VariationRef[] }) {
  const [templates, setTemplates] = useState<PhotoTemplate[]>([]);
  const [templateId, setTemplateId] = useState<string>('');
  const [pages, setPages] = useState<Record<string, number>>({});
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const run = async () => {
      try {
        const list = await photoAdminService.templates();
        if (cancelled) return;
        setTemplates(list);
        if (productId) {
          const link = await photoAdminService.productTemplate(productId);
          if (cancelled) return;
          setTemplateId(link.template_id || '');
          setPages(link.variant_pages || {});
        }
      } catch {
        /* the card simply stays empty */
      } finally {
        if (!cancelled) setLoaded(true);
      }
    };
    void run();
    return () => { cancelled = true; };
  }, [productId]);

  const selected = templates.find((t) => t.id === templateId);

  const save = async (nextId: string, nextPages = pages) => {
    if (!productId) return;
    setError('');
    setStatus('Saving…');
    try {
      await photoAdminService.setProductTemplate(productId, nextId || null, nextPages);
      setStatus('Saved');
      window.setTimeout(() => setStatus(''), 1500);
    } catch (err) {
      setStatus('');
      setError(errorText(err, 'Could not save.'));
    }
  };

  const guess = (label: string) => {
    const m = label.match(/(\d+)/);
    return m ? Number(m[1]) : 0;
  };

  return (
    <div className="space-y-3 rounded-xl border border-border/80 bg-white p-4">
      <div className="flex items-center justify-between border-b pb-2">
        <h3 className="text-sm font-bold text-foreground">Personalisation (customer photos)</h3>
        {status && <span className="text-xs text-muted-foreground">{status}</span>}
      </div>
      {!productId ? (
        <p className="text-xs text-muted-foreground">Save the product first, then choose whether it needs customer photos.</p>
      ) : !loaded ? (
        <p className="text-xs text-muted-foreground">Loading…</p>
      ) : (
        <>
          <select
            value={templateId}
            onChange={(e) => { setTemplateId(e.target.value); void save(e.target.value); }}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm"
          >
            <option value="">No photos needed</option>
            {templates.filter((t) => t.is_active || t.id === templateId).map((t) => (
              <option key={t.id} value={t.id}>
                {t.name} — {t.kind === 'book' ? `photo book ${t.book_size}` : `${t.photo_count} photo${t.photo_count === 1 ? '' : 's'}`}
              </option>
            ))}
          </select>
          {selected?.kind === 'book' && (
            <div className="space-y-2">
              <p className="text-xs text-muted-foreground">Pages per variant (read from the variant name; change if needed):</p>
              {variations.map((v) => (
                <label key={v.id} className="flex items-center justify-between gap-2 text-xs">
                  <span className="truncate">{v.label}</span>
                  <input
                    type="number"
                    min={0}
                    className="w-20 rounded-lg border border-border bg-background px-2 py-1 text-sm"
                    value={pages[v.id] ?? guess(v.label)}
                    onChange={(e) => setPages((p) => ({ ...p, [v.id]: Number(e.target.value) }))}
                    onBlur={() => void save(templateId)}
                  />
                </label>
              ))}
            </div>
          )}
          {selected && (
            <p className="text-[11px] text-muted-foreground">
              After payment the customer gets a private link to upload these photos. A POS sale with this product can't be "handed over" — choose Courier or Collect later.
            </p>
          )}
          {!templates.length && (
            <p className="text-xs text-muted-foreground">
              No templates yet — create one in <Link to="/admin/photo-products" className="underline">Photo Templates</Link>.
            </p>
          )}
          {error && <p className="text-xs text-destructive">{error}</p>}
        </>
      )}
    </div>
  );
}
