import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { ArrowDown, ArrowUp, ExternalLink, ImagePlus, Plus, Trash2, X } from 'lucide-react';

import {
  errorText,
  photoAdminService,
  type BookDesign,
  type BookDesignPageInput,
  type PhotoTemplate,
} from '@/services/api/personalisation';

const input = 'mt-1 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm';
const labelCls = 'text-xs font-semibold text-muted-foreground';

const EMPTY_TEMPLATE: Partial<PhotoTemplate> = {
  name: '', kind: 'fixed', photo_count: 6, slot_labels: [], book_size: '', instructions: '',
  min_width: 600, min_height: 600, production_days: 1, is_active: true,
};

/**
 * Photo templates (what a product asks the customer for) and book designs
 * (the Canva layouts customers choose for photo books).
 */
export function PhotoProducts() {
  const [templates, setTemplates] = useState<PhotoTemplate[]>([]);
  const [designs, setDesigns] = useState<BookDesign[]>([]);
  const [error, setError] = useState('');
  const [editingTemplate, setEditingTemplate] = useState<Partial<PhotoTemplate> | null>(null);
  const [editingDesign, setEditingDesign] = useState<EditableDesign | null>(null);
  const [filter, setFilter] = useState('');

  const load = useCallback(async () => {
    try {
      const [t, d] = await Promise.all([photoAdminService.templates(), photoAdminService.designs()]);
      setTemplates(t);
      setDesigns(d);
    } catch (err) {
      setError(errorText(err, 'Could not load photo templates.'));
    }
  }, []);

  useEffect(() => {
    const t = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(t);
  }, [load]);

  const bookTemplates = templates.filter((t) => t.kind === 'book');
  const shownDesigns = useMemo(
    () => designs.filter((d) => !filter || d.template_id === filter),
    [designs, filter],
  );

  const saveTemplate = async () => {
    if (!editingTemplate) return;
    setError('');
    try {
      await photoAdminService.saveTemplate(editingTemplate as PhotoTemplate);
      setEditingTemplate(null);
      await load();
    } catch (err) {
      setError(errorText(err, 'Could not save the template.'));
    }
  };

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-semibold">Photo Templates &amp; Book Designs</h1>
        <p className="text-sm text-muted-foreground">
          A template says what a product needs from the customer (e.g. Photo Keychain = 6 photos, A5 Photo Book).
          Choose the template on the product (Products → edit → Personalisation). Book designs are your Canva layouts.
        </p>
      </div>

      {error && <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

      {/* Templates */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">Photo templates</h2>
          <button type="button" onClick={() => setEditingTemplate({ ...EMPTY_TEMPLATE })}
            className="inline-flex items-center gap-1 rounded-lg bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground">
            <Plus className="h-4 w-4" /> New template
          </button>
        </div>
        <div className="overflow-x-auto rounded-xl border border-border bg-card">
          <table className="w-full text-sm">
            <thead className="border-b border-border text-left text-xs uppercase tracking-wider text-muted-foreground">
              <tr>
                <th className="px-4 py-3">Name</th><th className="px-4 py-3">Type</th><th className="px-4 py-3">Photos</th>
                <th className="px-4 py-3">Production</th><th className="px-4 py-3">Products</th><th className="px-4 py-3">Active</th><th />
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {templates.map((t) => (
                <tr key={t.id}>
                  <td className="px-4 py-3 font-semibold">{t.name}</td>
                  <td className="px-4 py-3">{t.kind === 'book' ? `Photo book (${t.book_size})` : 'Fixed photos'}</td>
                  <td className="px-4 py-3">{t.kind === 'book' ? `${t.design_count} design${t.design_count === 1 ? '' : 's'}` : t.photo_count}</td>
                  <td className="px-4 py-3">{t.production_days} day{t.production_days === 1 ? '' : 's'}</td>
                  <td className="px-4 py-3">{t.product_count}</td>
                  <td className="px-4 py-3">{t.is_active ? 'Yes' : 'No'}</td>
                  <td className="px-4 py-3 text-right">
                    <button type="button" className="text-xs font-semibold underline" onClick={() => setEditingTemplate({ ...t })}>Edit</button>
                  </td>
                </tr>
              ))}
              {!templates.length && (
                <tr><td colSpan={7} className="px-4 py-8 text-center text-muted-foreground">No templates yet. Start with “Photo Keychain — 6 photos”.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Book designs */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">Book designs</h2>
          <div className="flex items-center gap-2">
            <select value={filter} onChange={(e) => setFilter(e.target.value)} className="rounded-lg border border-border bg-background px-3 py-2 text-sm">
              <option value="">All sizes</option>
              {bookTemplates.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
            <button type="button" disabled={!bookTemplates.length}
              onClick={() => setEditingDesign(newDesign(filter || bookTemplates[0]?.id || ''))}
              className="inline-flex items-center gap-1 rounded-lg bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-50">
              <Plus className="h-4 w-4" /> New design
            </button>
          </div>
        </div>
        {!bookTemplates.length && (
          <p className="text-sm text-muted-foreground">Create a photo-book template (e.g. “A5 Photo Book”) first.</p>
        )}
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
          {shownDesigns.map((d) => {
            const cover = d.pages.find((p) => p.is_cover && p.preview) || d.pages.find((p) => p.preview);
            return (
              <button key={d.id} type="button" onClick={() => setEditingDesign(toEditable(d))}
                className={`overflow-hidden rounded-xl border border-border bg-card text-left ${d.is_active ? '' : 'opacity-50'}`}>
                {cover ? <img src={cover.preview} alt={d.name} className="aspect-[3/4] w-full object-cover" />
                  : <div className="grid aspect-[3/4] w-full place-items-center bg-muted text-xs text-muted-foreground">No preview</div>}
                <div className="p-3">
                  <p className="font-semibold">{d.name}</p>
                  <p className="text-xs text-muted-foreground">
                    {d.book_size} · {d.page_count} pages · {d.photos_needed} photos{d.is_active ? '' : ' · hidden'}
                  </p>
                  {d.used_by_orders > 0 && <p className="text-[11px] text-muted-foreground">Used by {d.used_by_orders} order item(s)</p>}
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {editingTemplate && (
        <Modal title={editingTemplate.id ? 'Edit template' : 'New template'} onClose={() => setEditingTemplate(null)}>
          <TemplateForm value={editingTemplate} onChange={setEditingTemplate} />
          <div className="mt-5 flex items-center justify-between">
            {editingTemplate.id ? (
              <button type="button" className="text-xs text-destructive underline"
                onClick={async () => {
                  if (!window.confirm('Delete this template?')) return;
                  try { await photoAdminService.deleteTemplate(editingTemplate.id as string); setEditingTemplate(null); await load(); }
                  catch (err) { setError(errorText(err, 'Could not delete.')); setEditingTemplate(null); }
                }}>Delete</button>
            ) : <span />}
            <button type="button" onClick={() => void saveTemplate()} className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground">Save</button>
          </div>
        </Modal>
      )}

      {editingDesign && (
        <DesignEditor
          value={editingDesign}
          templates={bookTemplates}
          onClose={() => { setEditingDesign(null); void load(); }}
        />
      )}
    </div>
  );
}

function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4" onClick={onClose}>
      <div className={`mt-10 w-full ${wide ? 'max-w-3xl' : 'max-w-lg'} rounded-2xl bg-background p-5 shadow-xl`} onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold">{title}</h2>
          <button type="button" onClick={onClose} className="rounded-lg p-1 hover:bg-muted" aria-label="Close"><X className="h-5 w-5" /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

function TemplateForm({ value, onChange }: { value: Partial<PhotoTemplate>; onChange: (v: Partial<PhotoTemplate>) => void }) {
  const set = (patch: Partial<PhotoTemplate>) => onChange({ ...value, ...patch });
  const isBook = value.kind === 'book';
  return (
    <div className="space-y-3">
      <label className="block"><span className={labelCls}>Name</span>
        <input className={input} value={value.name || ''} onChange={(e) => set({ name: e.target.value })} placeholder="Photo Keychain" />
      </label>
      <label className="block"><span className={labelCls}>Type</span>
        <select className={input} value={value.kind} onChange={(e) => {
          const kind = e.target.value as 'fixed' | 'book';
          set(kind === 'book' ? { kind, book_size: value.book_size || 'A5', min_width: 1240, min_height: 1748 } : { kind, min_width: 600, min_height: 600 });
        }}>
          <option value="fixed">Fixed number of photos (keychain, pendant…)</option>
          <option value="book">Photo book (pages come from a book design)</option>
        </select>
      </label>
      {isBook ? (
        <label className="block"><span className={labelCls}>Book size</span>
          <input className={input} value={value.book_size || ''} onChange={(e) => set({ book_size: e.target.value.toUpperCase() })} placeholder="A5" />
          <span className="mt-1 block text-[11px] text-muted-foreground">
            Page counts come from the product's variants (e.g. “4 Pages”, “8 Pages”). Designs with the same page count are offered to the customer.
          </span>
        </label>
      ) : (
        <>
          <label className="block"><span className={labelCls}>Number of photos</span>
            <input type="number" min={1} className={input} value={value.photo_count ?? 1} onChange={(e) => set({ photo_count: Number(e.target.value) })} />
          </label>
          <label className="block"><span className={labelCls}>Box labels (optional, comma separated)</span>
            <input className={input} value={(value.slot_labels || []).join(', ')}
              onChange={(e) => set({ slot_labels: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} placeholder="Front, Back" />
          </label>
        </>
      )}
      <label className="block"><span className={labelCls}>Instructions for the customer (optional)</span>
        <textarea className={input} rows={3} value={value.instructions || ''} onChange={(e) => set({ instructions: e.target.value })}
          placeholder="Use clear, well-lit photos. Faces in the centre work best." />
      </label>
      <div className="grid grid-cols-3 gap-3">
        <label className="block"><span className={labelCls}>Min width (px)</span>
          <input type="number" className={input} value={value.min_width ?? 0} onChange={(e) => set({ min_width: Number(e.target.value) })} />
        </label>
        <label className="block"><span className={labelCls}>Min height (px)</span>
          <input type="number" className={input} value={value.min_height ?? 0} onChange={(e) => set({ min_height: Number(e.target.value) })} />
        </label>
        <label className="block"><span className={labelCls}>Production days</span>
          <input type="number" min={0} className={input} value={value.production_days ?? 1} onChange={(e) => set({ production_days: Number(e.target.value) })} />
        </label>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={value.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} /> Active
      </label>
    </div>
  );
}

type EditableDesign = {
  id?: string;
  template_id: string;
  name: string;
  canva_url: string;
  sort_order: number;
  is_active: boolean;
  used_by_orders: number;
  pages: (BookDesignPageInput & { preview?: string })[];
};

const newDesign = (templateId: string): EditableDesign => ({
  template_id: templateId, name: '', canva_url: '', sort_order: 0, is_active: true, used_by_orders: 0,
  pages: [
    { title: 'Cover', is_cover: true, photo_count: 1, hint: '' },
    ...Array.from({ length: 4 }, (_, i) => ({ title: `Page ${i + 1}`, is_cover: false, photo_count: 1, hint: '' })),
  ],
});

const toEditable = (d: BookDesign): EditableDesign => ({
  id: d.id, template_id: d.template_id, name: d.name, canva_url: d.canva_url, sort_order: d.sort_order,
  is_active: d.is_active, used_by_orders: d.used_by_orders,
  pages: d.pages.map((p) => ({ id: p.id, title: p.title, is_cover: p.is_cover, photo_count: p.photo_count, hint: p.hint, preview: p.preview })),
});

function DesignEditor({ value, templates, onClose }: { value: EditableDesign; templates: PhotoTemplate[]; onClose: () => void }) {
  const [d, setD] = useState<EditableDesign>(value);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const set = (patch: Partial<EditableDesign>) => setD((prev) => ({ ...prev, ...patch }));
  const setPage = (i: number, patch: Partial<BookDesignPageInput>) =>
    setD((prev) => ({ ...prev, pages: prev.pages.map((p, j) => (j === i ? { ...p, ...patch } : p)) }));
  const insidePages = d.pages.filter((p) => !p.is_cover).length;
  const totalPhotos = d.pages.reduce((n, p) => n + (Number(p.photo_count) || 0), 0);

  const renumber = (pages: EditableDesign['pages']) => {
    let n = 0;
    return pages.map((p) => {
      if (p.is_cover) return p;
      n += 1;
      return !p.title || /^Page \d+$/.test(p.title) ? { ...p, title: `Page ${n}` } : p;
    });
  };
  const move = (i: number, dir: -1 | 1) => setD((prev) => {
    const pages = [...prev.pages];
    const j = i + dir;
    if (j < 0 || j >= pages.length) return prev;
    [pages[i], pages[j]] = [pages[j], pages[i]];
    return { ...prev, pages: renumber(pages) };
  });

  const save = async (): Promise<EditableDesign | null> => {
    setSaving(true);
    setError('');
    try {
      const saved = await photoAdminService.saveDesign({
        id: d.id, template_id: d.template_id, name: d.name, canva_url: d.canva_url, sort_order: d.sort_order,
        is_active: d.is_active,
        pages: d.pages.map(({ id, title, is_cover, photo_count, hint }) => ({ id, title, is_cover, photo_count: Number(photo_count), hint })),
      });
      const next = toEditable(saved);
      setD(next);
      return next;
    } catch (err) {
      setError(errorText(err, 'Could not save the design.'));
      return null;
    } finally {
      setSaving(false);
    }
  };

  const uploadPreview = async (i: number, file: File) => {
    let current = d;
    if (!current.id || !current.pages[i].id) {
      const saved = await save();
      if (!saved) return;
      current = saved;
    }
    try {
      setD(toEditable(await photoAdminService.uploadPagePreview(current.id as string, current.pages[i].id as string, file)));
    } catch (err) {
      setError(errorText(err, 'Could not upload the preview.'));
    }
  };

  return (
    <Modal title={d.id ? `Edit design: ${d.name}` : 'New book design'} onClose={onClose} wide>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <label className="block"><span className={labelCls}>Name</span>
          <input className={input} value={d.name} onChange={(e) => set({ name: e.target.value })} placeholder="Birthday" />
        </label>
        <label className="block"><span className={labelCls}>Book</span>
          <select className={input} value={d.template_id} onChange={(e) => set({ template_id: e.target.value })} disabled={d.used_by_orders > 0}>
            {templates.map((t) => <option key={t.id} value={t.id}>{t.name} ({t.book_size})</option>)}
          </select>
        </label>
        <label className="block md:col-span-2"><span className={labelCls}>Canva link (staff only)</span>
          <div className="flex gap-2">
            <input className={input} value={d.canva_url} onChange={(e) => set({ canva_url: e.target.value })} placeholder="https://www.canva.com/design/…" />
            {d.canva_url && <a href={d.canva_url} target="_blank" rel="noreferrer" className="mt-1 grid place-items-center rounded-lg border border-border px-2"><ExternalLink className="h-4 w-4" /></a>}
          </div>
        </label>
        <label className="block"><span className={labelCls}>Order shown to customers (lower first)</span>
          <input type="number" className={input} value={d.sort_order} onChange={(e) => set({ sort_order: Number(e.target.value) })} />
        </label>
        <label className="mt-6 flex items-center gap-2 text-sm">
          <input type="checkbox" checked={d.is_active} onChange={(e) => set({ is_active: e.target.checked })} />
          Show to customers (untick to hide — orders already using it are not affected)
        </label>
      </div>

      <div className="mt-5 flex items-center justify-between">
        <p className="text-sm font-semibold">Pages <span className="font-normal text-muted-foreground">· {insidePages} inside pages · {totalPhotos} photos in total</span></p>
        <div className="flex gap-2">
          {!d.pages.some((p) => p.is_cover) && (
            <button type="button" className="rounded-lg border border-border px-2.5 py-1 text-xs"
              onClick={() => set({ pages: [{ title: 'Cover', is_cover: true, photo_count: 1, hint: '' }, ...d.pages] })}>+ Cover</button>
          )}
          <button type="button" className="rounded-lg border border-border px-2.5 py-1 text-xs"
            onClick={() => set({ pages: [...d.pages, { title: `Page ${insidePages + 1}`, is_cover: false, photo_count: 1, hint: '' }] })}>+ Page</button>
        </div>
      </div>
      <p className="text-[11px] text-muted-foreground">
        Customers see this design for the product variant with {insidePages} pages. Upload each page's preview exported from Canva.
      </p>

      <div className="mt-3 space-y-2">
        {d.pages.map((p, i) => (
          <div key={p.id || i} className="flex items-center gap-3 rounded-xl border border-border p-2">
            <label className="relative grid h-16 w-12 shrink-0 cursor-pointer place-items-center overflow-hidden rounded-md border border-dashed border-border bg-muted">
              {p.preview ? <img src={p.preview} alt="" className="h-full w-full object-cover" /> : <ImagePlus className="h-4 w-4 text-muted-foreground" />}
              <input type="file" accept="image/*" className="hidden" onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = '';
                if (f) void uploadPreview(i, f);
              }} />
            </label>
            <input className="w-28 rounded-lg border border-border bg-background px-2 py-1.5 text-sm" value={p.title}
              onChange={(e) => setPage(i, { title: e.target.value })} />
            <label className="flex items-center gap-1 text-xs">
              Photos
              <input type="number" min={1} max={50} className="w-16 rounded-lg border border-border bg-background px-2 py-1.5 text-sm"
                value={p.photo_count} onChange={(e) => setPage(i, { photo_count: Number(e.target.value) })} />
            </label>
            <input className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2 py-1.5 text-xs" value={p.hint}
              placeholder="Hint (optional), e.g. group photo" onChange={(e) => setPage(i, { hint: e.target.value })} />
            {p.is_cover && <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] font-semibold">COVER</span>}
            <div className="flex">
              <button type="button" className="p-1" onClick={() => move(i, -1)} aria-label="Move up"><ArrowUp className="h-3.5 w-3.5" /></button>
              <button type="button" className="p-1" onClick={() => move(i, 1)} aria-label="Move down"><ArrowDown className="h-3.5 w-3.5" /></button>
              <button type="button" className="p-1 text-destructive" aria-label="Remove page"
                onClick={() => set({ pages: renumber(d.pages.filter((_, j) => j !== i)) })}><Trash2 className="h-3.5 w-3.5" /></button>
            </div>
          </div>
        ))}
      </div>

      {error && <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

      <div className="mt-5 flex items-center justify-between">
        {d.id ? (
          <button type="button" className="text-xs text-destructive underline"
            onClick={async () => {
              if (!window.confirm(d.used_by_orders ? 'Orders used this design, so it can only be hidden. Hide it now?' : 'Delete this design?')) return;
              try {
                if (d.used_by_orders) await photoAdminService.saveDesign({ id: d.id, is_active: false });
                else await photoAdminService.deleteDesign(d.id as string);
                onClose();
              } catch (err) { setError(errorText(err, 'Could not delete.')); }
            }}>{d.used_by_orders ? 'Hide design' : 'Delete design'}</button>
        ) : <span />}
        <button type="button" disabled={saving} onClick={async () => { if (await save()) onClose(); }}
          className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-50">
          {saving ? 'Saving…' : 'Save design'}
        </button>
      </div>
    </Modal>
  );
}
