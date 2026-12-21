import { useCallback, useEffect, useMemo, useState } from 'react';

import { apiError } from '@/components/pos/photo';
import { money } from '@/components/pos/money';
import catalogService from '@/services/api/catalog';
import hamperService, {
  type HamperBoxOption,
  type HamperTemplate,
  type HamperTemplateInput,
} from '@/services/api/hampers';

interface CategoryRow {
  id: string;
  name: string;
}

interface SlotDraft {
  category_id: string;
  quantity: number;
  label: string;
}

interface Draft {
  id: string | null;
  name: string;
  description: string;
  is_active: boolean;
  sort_order: number;
  box_category_id: string;
  box_variant_id: string;
  slots: SlotDraft[];
}

const emptyDraft = (boxCategoryId = ''): Draft => ({
  id: null,
  name: '',
  description: '',
  is_active: true,
  sort_order: 0,
  box_category_id: boxCategoryId,
  box_variant_id: '',
  slots: [{ category_id: '', quantity: 1, label: '' }],
});

const inputClass =
  'mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground';

/**
 * Hamper boxes: which box product each hamper uses and what it can hold.
 * The box's price, stock and photos are edited on the box product itself.
 */
export function HamperBoxes() {
  const [templates, setTemplates] = useState<HamperTemplate[]>([]);
  const [categories, setCategories] = useState<CategoryRow[]>([]);
  const [boxOptions, setBoxOptions] = useState<HamperBoxOption[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [formError, setFormError] = useState('');

  const defaultBoxCategoryId = useMemo(
    () => categories.find((c) => /hamper/i.test(c.name))?.id ?? '',
    [categories],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [list, cats] = await Promise.all([
        hamperService.list(),
        catalogService.listAllCategories(),
      ]);
      setTemplates(list);
      setCategories(
        (cats as CategoryRow[])
          .map((c) => ({ id: String(c.id), name: String(c.name) }))
          .sort((a, b) => a.name.localeCompare(b.name)),
      );
    } catch (err) {
      setError(apiError(err, 'Could not load hamper boxes.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Box choices follow the category picked for the box.
  useEffect(() => {
    const categoryId = draft?.box_category_id;
    if (!categoryId) {
      setBoxOptions([]);
      return;
    }
    let cancelled = false;
    hamperService
      .boxOptions(categoryId)
      .then((options) => {
        if (!cancelled) setBoxOptions(options);
      })
      .catch(() => {
        if (!cancelled) setBoxOptions([]);
      });
    return () => {
      cancelled = true;
    };
  }, [draft?.box_category_id]);

  const openNew = () => {
    setFormError('');
    setDraft(emptyDraft(defaultBoxCategoryId));
  };

  const openEdit = (t: HamperTemplate) => {
    setFormError('');
    setDraft({
      id: t.id,
      name: t.name,
      description: t.description,
      is_active: t.is_active,
      sort_order: t.sort_order,
      box_category_id: defaultBoxCategoryId,
      box_variant_id: t.box.variant_id,
      slots: t.slots.map((s) => ({ category_id: s.category_id, quantity: s.quantity, label: s.label })),
    });
  };

  const patch = (changes: Partial<Draft>) => setDraft((d) => (d ? { ...d, ...changes } : d));

  const patchSlot = (index: number, changes: Partial<SlotDraft>) =>
    setDraft((d) =>
      d ? { ...d, slots: d.slots.map((s, i) => (i === index ? { ...s, ...changes } : s)) } : d,
    );

  const save = async () => {
    if (!draft) return;
    setFormError('');
    const slots = draft.slots.filter((s) => s.category_id);
    if (!draft.name.trim()) return setFormError('Give the hamper a name.');
    if (!draft.box_variant_id) return setFormError('Choose the box product.');
    if (!slots.length) return setFormError('Add at least one category the box can hold.');
    if (new Set(slots.map((s) => s.category_id)).size !== slots.length) {
      return setFormError('Each category can be added once — raise its quantity instead.');
    }
    const payload: HamperTemplateInput = {
      box_variant_id: draft.box_variant_id,
      name: draft.name.trim(),
      description: draft.description,
      is_active: draft.is_active,
      sort_order: Number(draft.sort_order) || 0,
      slots: slots.map((s, i) => ({
        category_id: s.category_id,
        quantity: Math.max(1, Number(s.quantity) || 1),
        label: s.label.trim(),
        sort_order: i,
      })),
    };
    setSaving(true);
    try {
      if (draft.id) await hamperService.update(draft.id, payload);
      else await hamperService.create(payload);
      setDraft(null);
      void load();
    } catch (err) {
      setFormError(apiError(err, 'Could not save the hamper.'));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (t: HamperTemplate) => {
    if (!window.confirm(`Delete "${t.name}"? This cannot be undone.`)) return;
    try {
      await hamperService.remove(t.id);
      void load();
    } catch (err) {
      setError(apiError(err, 'Could not delete the hamper.'));
    }
  };

  const toggleActive = async (t: HamperTemplate) => {
    try {
      await hamperService.update(t.id, { is_active: !t.is_active });
      void load();
    } catch (err) {
      setError(apiError(err, 'Could not update the hamper.'));
    }
  };

  const capacity = draft ? draft.slots.reduce((n, s) => n + (s.category_id ? Number(s.quantity) || 0 : 0), 0) : 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Hamper Boxes</h1>
          <p className="text-sm text-muted-foreground">
            Each hamper uses a box product (price, stock and photos are set on that product) and lists what it can hold.
            Customers pay box price + the items they pack; a box can be packed partly.
            Hampers stay hidden from customers until <span className="font-mono">hampers_enabled</span> is turned on in Settings.
          </p>
        </div>
        <button type="button" onClick={openNew}
          className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground">
          New hamper
        </button>
      </div>

      {error && <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

      <div className="overflow-x-auto rounded-xl border border-border bg-card">
        <table className="w-full text-sm">
          <thead className="border-b border-border text-left text-xs uppercase tracking-wider text-muted-foreground">
            <tr>
              <th className="px-4 py-3">Hamper</th>
              <th className="px-4 py-3">Box product</th>
              <th className="px-4 py-3 text-right">Box price</th>
              <th className="px-4 py-3 text-right">Box stock</th>
              <th className="px-4 py-3">Holds</th>
              <th className="px-4 py-3">Status</th>
              <th className="px-4 py-3" />
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {templates.map((t) => (
              <tr key={t.id}>
                <td className="px-4 py-3">
                  <div className="flex items-center gap-3">
                    {t.box.image_url ? (
                      <img src={t.box.image_url} alt="" className="h-10 w-10 rounded-md object-cover" />
                    ) : (
                      <div className="h-10 w-10 rounded-md bg-muted" />
                    )}
                    <div>
                      <p className="font-semibold">{t.name}</p>
                      <p className="text-xs text-muted-foreground">/{t.slug}</p>
                    </div>
                  </div>
                </td>
                <td className="px-4 py-3">
                  {t.box.product_name}
                  <span className="block font-mono text-xs text-muted-foreground">{t.box.sku}</span>
                </td>
                <td className="px-4 py-3 text-right tabular-nums">{money(t.box.price)}</td>
                <td className={`px-4 py-3 text-right tabular-nums ${t.box.available_quantity <= 0 ? 'text-destructive' : ''}`}>
                  {t.box.available_quantity}
                </td>
                <td className="px-4 py-3">
                  {t.slots.map((s) => `${s.quantity} × ${s.display_label}`).join(', ')}
                  <span className="block text-xs text-muted-foreground">up to {t.capacity} items</span>
                </td>
                <td className="px-4 py-3">
                  <button type="button" onClick={() => void toggleActive(t)}
                    className={`rounded-full px-2.5 py-1 text-xs font-semibold ${t.is_active ? 'bg-emerald-100 text-emerald-800' : 'bg-muted text-muted-foreground'}`}>
                    {t.is_active ? 'Active' : 'Inactive'}
                  </button>
                  {!t.box.is_active && <span className="block text-xs text-destructive">Box product is a draft</span>}
                </td>
                <td className="whitespace-nowrap px-4 py-3 text-right">
                  <button type="button" onClick={() => openEdit(t)} className="mr-3 text-sm font-semibold text-primary">
                    Edit
                  </button>
                  <button type="button" onClick={() => void remove(t)} className="text-sm font-semibold text-destructive">
                    Delete
                  </button>
                </td>
              </tr>
            ))}
            {!loading && templates.length === 0 && (
              <tr>
                <td colSpan={7} className="px-4 py-10 text-center text-muted-foreground">
                  No hamper boxes yet. Create the box products (e.g. in a "Hamper Boxes" category) first, then add a hamper here.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {draft && (
        <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4" role="dialog" aria-modal="true">
          <div className="my-8 w-full max-w-2xl space-y-4 rounded-2xl bg-card p-6 shadow-xl">
            <h2 className="text-lg font-semibold">{draft.id ? 'Edit hamper' : 'New hamper'}</h2>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="text-xs font-semibold text-muted-foreground sm:col-span-2">
                Name
                <input value={draft.name} onChange={(e) => patch({ name: e.target.value })}
                  placeholder="Small Hamper" className={inputClass} />
              </label>
              <label className="text-xs font-semibold text-muted-foreground">
                Box category
                <select value={draft.box_category_id}
                  onChange={(e) => patch({ box_category_id: e.target.value })} className={inputClass}>
                  <option value="">Choose…</option>
                  {categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              </label>
              <label className="text-xs font-semibold text-muted-foreground">
                Box product
                <select value={draft.box_variant_id}
                  onChange={(e) => patch({ box_variant_id: e.target.value })} className={inputClass}>
                  <option value="">Choose…</option>
                  {boxOptions.map((o) => {
                    const takenElsewhere = o.used_by && o.used_by.id !== draft.id;
                    return (
                      <option key={o.variant_id} value={o.variant_id} disabled={Boolean(takenElsewhere)}>
                        {o.product_name}{o.variant_name ? ` — ${o.variant_name}` : ''} ({o.sku}, {money(o.price)})
                        {takenElsewhere ? ` · used by ${o.used_by?.name}` : ''}
                        {!o.is_active ? ' · draft' : ''}
                      </option>
                    );
                  })}
                </select>
              </label>
              <label className="text-xs font-semibold text-muted-foreground sm:col-span-2">
                Description (optional)
                <textarea value={draft.description} rows={2}
                  onChange={(e) => patch({ description: e.target.value })} className={inputClass} />
              </label>
              <label className="text-xs font-semibold text-muted-foreground">
                Display order
                <input type="number" min={0} value={draft.sort_order}
                  onChange={(e) => patch({ sort_order: Number(e.target.value) })} className={inputClass} />
              </label>
              <label className="flex items-center gap-2 self-end pb-2 text-sm">
                <input type="checkbox" checked={draft.is_active}
                  onChange={(e) => patch({ is_active: e.target.checked })} />
                Active
              </label>
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <p className="text-sm font-semibold">What the box can hold</p>
                <span className="text-xs text-muted-foreground">up to {capacity} items</span>
              </div>
              {draft.slots.map((slot, index) => (
                <div key={index} className="grid grid-cols-12 gap-2">
                  <select value={slot.category_id} aria-label="Category"
                    onChange={(e) => patchSlot(index, { category_id: e.target.value })}
                    className={`${inputClass} col-span-5 mt-0`}>
                    <option value="">Category…</option>
                    {categories
                      .filter((c) => c.id !== draft.box_category_id)
                      .map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                  </select>
                  <input type="number" min={1} max={50} value={slot.quantity} aria-label="Quantity"
                    onChange={(e) => patchSlot(index, { quantity: Number(e.target.value) })}
                    className={`${inputClass} col-span-2 mt-0`} />
                  <input value={slot.label} placeholder="Label (optional)" aria-label="Label"
                    onChange={(e) => patchSlot(index, { label: e.target.value })}
                    className={`${inputClass} col-span-4 mt-0`} />
                  <button type="button" aria-label="Remove"
                    onClick={() => patch({ slots: draft.slots.filter((_, i) => i !== index) })}
                    className="col-span-1 text-lg text-muted-foreground hover:text-destructive">
                    ×
                  </button>
                </div>
              ))}
              <button type="button"
                onClick={() => patch({ slots: [...draft.slots, { category_id: '', quantity: 1, label: '' }] })}
                className="text-sm font-semibold text-primary">
                + Add category
              </button>
            </div>

            {formError && <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{formError}</p>}

            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setDraft(null)}
                className="rounded-lg border border-border px-4 py-2 text-sm font-semibold">
                Cancel
              </button>
              <button type="button" onClick={() => void save()} disabled={saving}
                className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-50">
                {saving ? 'Saving…' : 'Save'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
