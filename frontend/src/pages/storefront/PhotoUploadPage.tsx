import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { AlertTriangle, Camera, Check, CheckCircle2, ImagePlus, Loader2, MessageCircle, X } from 'lucide-react';

import { prepareForPrint } from '@/components/photos/imagePrep';
import {
  apiUrl,
  errorText,
  formatDateTime,
  photoUploadService,
  type DesignCard,
  type PhotoItem,
  type PublicPhotoRequest,
} from '@/services/api/personalisation';

const SHOP_WHATSAPP = '917847090866';

type SlotKey = string; // `${itemId}:${page}:${slot}`
const key = (itemId: string, page: number, slot: number): SlotKey => `${itemId}:${page}:${slot}`;

/**
 * The customer's private photo upload page (/p/<token>).
 *
 * Not linked from anywhere on the site and not indexed. The token in the
 * address is the only credential; it reaches this one order's photos and
 * nothing else. One section per personalised piece; a photo book shows its
 * chosen design page by page with the right number of boxes on each page.
 */
export function PhotoUploadPage() {
  const { token = '' } = useParams();
  const [data, setData] = useState<PublicPhotoRequest | null>(null);
  const [fatal, setFatal] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<Record<SlotKey, number>>({});
  const [notice, setNotice] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const target = useRef<{ itemId: string; slots: { page: number; slot: number }[] } | null>(null);

  useEffect(() => {
    // Private page: keep it out of search engines even if a link leaks.
    const meta = document.createElement('meta');
    meta.name = 'robots';
    meta.content = 'noindex, nofollow';
    document.head.appendChild(meta);
    const prevTitle = document.title;
    document.title = 'Upload your photos · Aurora Blings';
    return () => {
      meta.remove();
      document.title = prevTitle;
    };
  }, []);

  const load = useCallback(async () => {
    try {
      setData(await photoUploadService.get(token));
      setFatal('');
    } catch (err) {
      setFatal(errorText(err, 'This link is not valid.'));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!notice) return;
    const t = window.setTimeout(() => setNotice(null), notice.kind === 'ok' ? 2500 : 6000);
    return () => window.clearTimeout(t);
  }, [notice]);

  const totals = useMemo(() => {
    const items = data?.items || [];
    const needed = items.reduce((n, i) => n + i.progress.needed, 0);
    const uploaded = items.reduce((n, i) => n + i.progress.uploaded, 0);
    const designsMissing = items.filter((i) => i.needs_design).length;
    return { needed, uploaded, designsMissing, complete: designsMissing === 0 && needed > 0 && uploaded >= needed };
  }, [data]);

  const editable = Boolean(data?.editable);
  const anyBusy = Object.keys(busy).length > 0;

  /** Open the gallery for one box, or several (fills the empty ones in order). */
  const pick = (itemId: string, slots: { page: number; slot: number }[]) => {
    if (!editable || !slots.length) return;
    target.current = { itemId, slots };
    if (fileRef.current) {
      fileRef.current.multiple = slots.length > 1;
      fileRef.current.click();
    }
  };

  const uploadFiles = async (files: File[]) => {
    const t = target.current;
    target.current = null;
    if (!t || !files.length) return;
    const pairs = t.slots.slice(0, files.length).map((s, i) => ({ ...s, file: files[i] }));
    if (files.length > t.slots.length) {
      setNotice({ kind: 'error', text: `Only ${t.slots.length} photo${t.slots.length === 1 ? '' : 's'} fit here — the extra ones were skipped.` });
    }
    setBusy((b) => {
      const next = { ...b };
      pairs.forEach((p) => { next[key(t.itemId, p.page, p.slot)] = 0; });
      return next;
    });
    let failed = 0;
    let lastError = '';
    // One at a time: phones on mobile data cope far better than with parallel uploads.
    for (const p of pairs) {
      const k = key(t.itemId, p.page, p.slot);
      try {
        const blob = await prepareForPrint(p.file);
        await photoUploadService.upload(token, t.itemId, p.page, p.slot, blob, (pct) =>
          setBusy((b) => (k in b ? { ...b, [k]: pct } : b)),
        );
      } catch (err) {
        failed += 1;
        lastError = errorText(err, 'Upload failed.');
      } finally {
        setBusy((b) => {
          const next = { ...b };
          delete next[k];
          return next;
        });
      }
    }
    await load();
    if (failed) setNotice({ kind: 'error', text: failed === 1 ? lastError : `${failed} photos didn't upload: ${lastError}` });
    else setNotice({ kind: 'ok', text: pairs.length === 1 ? 'Photo added' : `${pairs.length} photos added` });
  };

  const removePhoto = async (photoId: string) => {
    try {
      await photoUploadService.remove(token, photoId);
      await load();
    } catch (err) {
      setNotice({ kind: 'error', text: errorText(err, "Couldn't remove that photo.") });
    }
  };

  const chooseDesign = async (itemId: string, designId: string) => {
    try {
      setData(await photoUploadService.chooseDesign(token, itemId, designId));
    } catch (err) {
      setNotice({ kind: 'error', text: errorText(err, "Couldn't choose that design.") });
    }
  };

  const submit = async () => {
    setSubmitting(true);
    try {
      setData(await photoUploadService.submit(token));
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (err) {
      setNotice({ kind: 'error', text: errorText(err, 'Some photos are still missing.') });
    } finally {
      setSubmitting(false);
    }
  };

  const whatsapp = `https://wa.me/${SHOP_WHATSAPP}?text=${encodeURIComponent(
    `Hi, I need help with the photos for my order ${data?.order_short || ''}`.trim(),
  )}`;

  return (
    <div className="min-h-screen bg-[#f7f6f2] pb-32 text-foreground">
      <header className="border-b border-border bg-white px-5 py-4 text-center">
        <p className="text-base font-bold tracking-[0.2em] text-[#517b4b]">AURORA BLINGS</p>
        <p className="text-xs text-muted-foreground">Photos for your personalised order</p>
      </header>

      <input
        ref={fileRef}
        type="file"
        accept="image/*,.heic,.heif"
        className="hidden"
        onChange={(e) => {
          const files = Array.from(e.target.files || []);
          e.target.value = '';
          void uploadFiles(files);
        }}
      />

      <main className="mx-auto max-w-2xl px-4 pt-5">
        {loading && (
          <div className="grid place-items-center py-24 text-sm text-muted-foreground">
            <Loader2 className="mb-2 h-6 w-6 animate-spin" />
            Loading your order…
          </div>
        )}

        {!loading && fatal && (
          <div className="mt-8 rounded-2xl border border-border bg-white p-6 text-center">
            <AlertTriangle className="mx-auto mb-2 h-7 w-7 text-amber-500" />
            <p className="font-semibold">{fatal}</p>
            <a href={whatsapp} className="mt-5 inline-flex items-center gap-2 rounded-xl bg-[#25D366] px-4 py-3 text-sm font-semibold text-white">
              <MessageCircle className="h-4 w-4" /> Message us on WhatsApp
            </a>
          </div>
        )}

        {!loading && data && (
          <>
            <Intro data={data} totals={totals} whatsapp={whatsapp} />

            {data.items.map((item) => (
              <ItemSection
                key={item.id}
                item={item}
                editable={editable}
                busy={busy}
                changesRequested={data.changes_requested}
                onPick={pick}
                onRemove={(id) => void removePhoto(id)}
                onChooseDesign={(designId) => void chooseDesign(item.id, designId)}
              />
            ))}

            <p className="mt-8 text-center text-xs text-muted-foreground">
              Your photos are only used for this order and are deleted as soon as it is delivered or collected.
            </p>
          </>
        )}
      </main>

      {notice && (
        <div
          className={`fixed inset-x-4 bottom-24 z-30 mx-auto max-w-md rounded-xl px-4 py-3 text-center text-sm font-semibold shadow-lg ${
            notice.kind === 'ok' ? 'bg-[#517b4b] text-white' : 'bg-red-600 text-white'
          }`}
        >
          {notice.text}
        </div>
      )}

      {data && editable && (
        <div className="fixed inset-x-0 bottom-0 z-20 border-t border-border bg-white/95 px-4 py-3 backdrop-blur">
          <div className="mx-auto flex max-w-2xl items-center gap-3">
            <div className="min-w-0 flex-1">
              <div className="h-2 overflow-hidden rounded-full bg-muted">
                <div
                  className="h-full rounded-full bg-[#517b4b] transition-all"
                  style={{ width: `${totals.needed ? Math.min(100, (totals.uploaded / totals.needed) * 100) : 0}%` }}
                />
              </div>
              <p className="mt-1 text-xs text-muted-foreground">
                {totals.designsMissing > 0
                  ? `Choose a design for ${totals.designsMissing} book${totals.designsMissing === 1 ? '' : 's'}`
                  : `${totals.uploaded} of ${totals.needed} photos`}
              </p>
            </div>
            <button
              type="button"
              disabled={!totals.complete || submitting || anyBusy}
              onClick={() => void submit()}
              className="rounded-xl bg-[#517b4b] px-5 py-3 text-sm font-semibold text-white disabled:opacity-40"
            >
              {submitting ? 'Sending…' : data.changes_requested ? 'Send replacements' : 'Submit photos'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function Intro({
  data, totals, whatsapp,
}: { data: PublicPhotoRequest; totals: { needed: number; uploaded: number }; whatsapp: string }) {
  const name = data.customer_first_name ? `Hi ${data.customer_first_name}, ` : '';
  if (data.status === 'submitted' || data.status === 'approved' || data.status === 'printed' || data.status === 'done') {
    return (
      <div className="rounded-2xl border border-[#517b4b]/30 bg-white p-5 text-center">
        <CheckCircle2 className="mx-auto mb-2 h-8 w-8 text-[#517b4b]" />
        <p className="text-lg font-bold">Photos received — thank you!</p>
        <p className="mt-1 text-sm text-muted-foreground">Order {data.order_short}</p>
        {data.ready_by && (
          <p className="mt-3 text-base font-semibold">
            {data.ready_label}: {formatDateTime(data.ready_by)}
          </p>
        )}
        <p className="mt-3 text-xs text-muted-foreground">
          If a photo won't print well we'll let you know. Need to change something?{' '}
          <a href={whatsapp} className="font-semibold text-[#517b4b] underline">WhatsApp us</a>.
        </p>
      </div>
    );
  }
  if (data.expired && !data.editable) {
    return (
      <div className="rounded-2xl border border-amber-300 bg-amber-50 p-5 text-center">
        <p className="font-semibold">This upload link has expired.</p>
        <a href={whatsapp} className="mt-4 inline-flex items-center gap-2 rounded-xl bg-[#25D366] px-4 py-3 text-sm font-semibold text-white">
          <MessageCircle className="h-4 w-4" /> Ask us for a new link
        </a>
      </div>
    );
  }
  return (
    <div className="rounded-2xl border border-border bg-white p-5">
      {data.changes_requested ? (
        <>
          <p className="text-lg font-bold">{name}a few photos need replacing</p>
          <p className="mt-1 text-sm text-muted-foreground">
            The photos marked in red won't print well. Replace just those, then tap "Send replacements".
          </p>
        </>
      ) : (
        <>
          <p className="text-lg font-bold">{name}add your photos</p>
          <p className="mt-1 text-sm text-muted-foreground">
            Tap a box to choose a photo from your phone. You can add some now and finish later from the same link.
          </p>
        </>
      )}
      <p className="mt-3 text-xs text-muted-foreground">
        Order {data.order_short} · {totals.uploaded} of {totals.needed || '…'} photos · link works until {formatDateTime(data.expires_at)}
      </p>
    </div>
  );
}

function ItemSection({
  item, editable, busy, changesRequested, onPick, onRemove, onChooseDesign,
}: {
  item: PhotoItem;
  editable: boolean;
  busy: Record<SlotKey, number>;
  changesRequested: boolean;
  onPick: (itemId: string, slots: { page: number; slot: number }[]) => void;
  onRemove: (photoId: string) => void;
  onChooseDesign: (designId: string) => void;
}) {
  const emptySlots = (pageIndex?: number) =>
    item.pages.flatMap((p) =>
      (pageIndex === undefined || p.index === pageIndex)
        ? p.slots.filter((s) => !s.photo || s.photo.rejected).map((s) => ({ page: p.index, slot: s.index }))
        : [],
    );
  const remaining = emptySlots();

  return (
    <section className="mt-5 rounded-2xl border border-border bg-white p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-base font-bold">{item.label}</h2>
          {item.design && <p className="text-xs text-muted-foreground">Design: {item.design.name}</p>}
        </div>
        <span
          className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ${
            item.progress.complete ? 'bg-[#517b4b]/10 text-[#517b4b]' : 'bg-muted text-muted-foreground'
          }`}
        >
          {item.progress.complete ? (
            <span className="inline-flex items-center gap-1"><Check className="h-3 w-3" /> Done</span>
          ) : item.needs_design ? 'Choose design' : `${item.progress.uploaded}/${item.progress.needed}`}
        </span>
      </div>
      {item.instructions && <p className="mt-2 whitespace-pre-line text-xs text-muted-foreground">{item.instructions}</p>}

      {item.needs_design ? (
        <DesignPicker designs={item.designs} editable={editable} onChoose={onChooseDesign} />
      ) : (
        <>
          {editable && !changesRequested && remaining.length > 1 && (
            <button
              type="button"
              onClick={() => onPick(item.id, remaining)}
              className="mt-3 inline-flex w-full items-center justify-center gap-2 rounded-xl border-2 border-dashed border-[#517b4b]/40 px-3 py-3 text-sm font-semibold text-[#517b4b]"
            >
              <ImagePlus className="h-4 w-4" /> Add several photos ({remaining.length} to go)
            </button>
          )}
          {item.pages.map((page) => (
            <div key={page.index} className="mt-4">
              {(item.kind === 'book' || item.pages.length > 1) && (
                <div className="mb-2 flex items-center justify-between gap-2">
                  <p className="text-sm font-semibold">
                    {page.title} <span className="font-normal text-muted-foreground">· {page.photo_count} photo{page.photo_count === 1 ? '' : 's'}</span>
                  </p>
                  {editable && !changesRequested && emptySlots(page.index).length > 1 && (
                    <button type="button" className="text-xs font-semibold text-[#517b4b]" onClick={() => onPick(item.id, emptySlots(page.index))}>
                      Fill this page
                    </button>
                  )}
                </div>
              )}
              <div className="flex gap-3">
                {page.preview && (
                  <img src={page.preview} alt={`${page.title} layout`} className="h-24 w-auto shrink-0 rounded-md border border-border object-contain" />
                )}
                <div className="grid flex-1 grid-cols-3 gap-2 sm:grid-cols-4">
                  {page.slots.map((slot) => {
                    const k = key(item.id, page.index, slot.index);
                    const progress = busy[k];
                    const photo = slot.photo;
                    const canChange = editable && (!changesRequested || !photo || photo.rejected);
                    return (
                      <div key={slot.index} className="relative">
                        <button
                          type="button"
                          disabled={!canChange || progress !== undefined}
                          onClick={() => onPick(item.id, [{ page: page.index, slot: slot.index }])}
                          className={`relative grid aspect-square w-full place-items-center overflow-hidden rounded-xl border-2 ${
                            photo?.rejected ? 'border-red-500' : photo ? 'border-transparent' : 'border-dashed border-border bg-muted/40'
                          }`}
                          aria-label={photo ? `Replace photo ${slot.index + 1}` : `Add photo ${slot.index + 1}`}
                        >
                          {photo ? (
                            <img src={apiUrl(photo.preview_url)} alt="" className="h-full w-full object-cover" loading="lazy" />
                          ) : (
                            <span className="flex flex-col items-center text-muted-foreground">
                              <Camera className="h-5 w-5" />
                              <span className="mt-1 text-[10px]">{slot.label || `Photo ${slot.index + 1}`}</span>
                            </span>
                          )}
                          {progress !== undefined && (
                            <span className="absolute inset-0 grid place-items-center bg-white/80 text-xs font-semibold">
                              <Loader2 className="mb-1 h-4 w-4 animate-spin" />
                              {progress ? `${progress}%` : ''}
                            </span>
                          )}
                        </button>
                        {photo && canChange && progress === undefined && (
                          <button
                            type="button"
                            onClick={() => onRemove(photo.id)}
                            className="absolute -right-1.5 -top-1.5 grid h-6 w-6 place-items-center rounded-full bg-black/70 text-white"
                            aria-label="Remove photo"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        )}
                        {photo?.rejected && (
                          <p className="mt-1 text-[10px] font-semibold leading-tight text-red-600">{photo.reject_reason || 'Please replace'}</p>
                        )}
                        {photo && !photo.rejected && photo.low_res && (
                          <p className="mt-1 text-[10px] leading-tight text-amber-600">May print blurry</p>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          ))}
        </>
      )}
    </section>
  );
}

function DesignPicker({ designs, editable, onChoose }: { designs: DesignCard[]; editable: boolean; onChoose: (id: string) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!designs.length) {
    return (
      <p className="mt-3 rounded-xl bg-amber-50 p-3 text-sm text-amber-800">
        We're preparing the designs for this book. Please check back soon or message us on WhatsApp.
      </p>
    );
  }
  return (
    <div className="mt-3">
      <p className="text-sm font-semibold">Choose a design</p>
      <div className="mt-2 grid grid-cols-2 gap-3">
        {designs.map((d) => (
          <div key={d.id} className="overflow-hidden rounded-xl border border-border">
            <button type="button" className="block w-full text-left" onClick={() => setOpen(open === d.id ? null : d.id)}>
              {d.cover_preview ? (
                <img src={d.cover_preview} alt={d.name} className="aspect-[3/4] w-full bg-muted object-cover" />
              ) : (
                <div className="grid aspect-[3/4] w-full place-items-center bg-muted text-xs text-muted-foreground">{d.name}</div>
              )}
              <div className="p-2">
                <p className="text-sm font-semibold">{d.name}</p>
                <p className="text-xs text-muted-foreground">{d.photos_needed} photos · tap to preview</p>
              </div>
            </button>
            {editable && (
              <button type="button" onClick={() => onChoose(d.id)} className="w-full bg-[#517b4b] py-2 text-sm font-semibold text-white">
                Use this design
              </button>
            )}
          </div>
        ))}
      </div>
      {open && (
        <div className="mt-3 rounded-xl border border-border p-3">
          {designs.filter((d) => d.id === open).map((d) => (
            <div key={d.id}>
              <p className="text-sm font-semibold">{d.name} — pages</p>
              <div className="mt-2 grid grid-cols-3 gap-2">
                {d.pages.map((p, i) => (
                  <div key={i} className="text-center">
                    {p.preview ? (
                      <img src={p.preview} alt={p.title} className="aspect-[3/4] w-full rounded-md border border-border object-cover" />
                    ) : (
                      <div className="grid aspect-[3/4] w-full place-items-center rounded-md bg-muted text-[10px] text-muted-foreground">{p.title}</div>
                    )}
                    <p className="mt-1 text-[10px] text-muted-foreground">{p.title} · {p.photo_count}</p>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
