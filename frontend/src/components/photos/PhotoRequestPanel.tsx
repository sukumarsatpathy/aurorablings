import { useRef, useState } from 'react';
import { Copy, Download, ExternalLink, Loader2, MessageCircle, Upload } from 'lucide-react';

import { AuthImage } from '@/components/photos/AuthImage';
import { prepareForPrint } from '@/components/photos/imagePrep';
import {
  errorText,
  formatDateTime,
  photoAdminService,
  saveBlob,
  whatsappLink,
  type AdminPhotoRequest,
} from '@/services/api/personalisation';

const STATUS_STYLE: Record<string, string> = {
  sent: 'bg-slate-100 text-slate-700',
  in_progress: 'bg-blue-100 text-blue-700',
  submitted: 'bg-amber-100 text-amber-800',
  changes_requested: 'bg-red-100 text-red-700',
  approved: 'bg-emerald-100 text-emerald-700',
  printed: 'bg-violet-100 text-violet-700',
  done: 'bg-muted text-muted-foreground',
  revoked: 'bg-muted text-muted-foreground',
};

export function PhotoStatusChip({ req }: { req: Pick<AdminPhotoRequest, 'status' | 'status_label' | 'photos_needed' | 'photos_uploaded'> }) {
  const label = req.status === 'sent' || req.status === 'in_progress'
    ? `Photos ${req.photos_uploaded}/${req.photos_needed || '?'}`
    : req.status_label;
  return (
    <span className={`inline-block whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${STATUS_STYLE[req.status] || 'bg-muted'}`}>
      {label}
    </span>
  );
}

const toLocalInput = (iso?: string | null) => {
  if (!iso) return '';
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

/**
 * Everything staff do with one order's photos: share the link, see/upload
 * photos by box, download ZIPs (named by page/box), approve, ask for
 * replacements, set the ready time, mark printed.
 */
export function PhotoRequestPanel({
  req, onChange,
}: { req: AdminPhotoRequest; onChange: (next: AdminPhotoRequest) => void }) {
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [reason, setReason] = useState('');
  const [readyBy, setReadyBy] = useState(toLocalInput(req.ready_by));
  const [copied, setCopied] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const target = useRef<{ itemId: string; page: number; slot: number } | null>(null);

  const closed = Boolean(req.photos_deleted_at) || req.status === 'revoked' || req.status === 'done';
  const canReview = req.status === 'submitted' || req.status === 'approved';

  const run = async (label: string, fn: () => Promise<AdminPhotoRequest | void>) => {
    setBusy(label);
    setError('');
    try {
      const next = await fn();
      if (next) {
        onChange(next);
        setReadyBy(toLocalInput(next.ready_by));
      }
    } catch (err) {
      setError(errorText(err, 'That did not work.'));
    } finally {
      setBusy('');
    }
  };

  const shareText = `Hi ${req.customer_name || ''}, please upload the photos for your Aurora Blings order here: ${req.upload_url}`.replace('Hi ,', 'Hi,');

  const download = (itemId?: string) =>
    run('zip', async () => {
      const blob = await photoAdminService.blob(photoAdminService.zipPath(req.id, itemId));
      saveBlob(blob, `photos-${req.order_number.slice(0, 8).toUpperCase()}.zip`);
    });

  const toggle = (id: string) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));

  return (
    <div className="space-y-4 text-sm">
      <input
        ref={fileRef}
        type="file"
        accept="image/*,.heic,.heif"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = '';
          const t = target.current;
          if (!file || !t) return;
          void run('upload', async () => photoAdminService.upload(req.id, t.itemId, t.page, t.slot, await prepareForPrint(file)));
        }}
      />

      {/* Summary */}
      <div className="flex flex-wrap items-center gap-2">
        <PhotoStatusChip req={req} />
        {req.ready_by && (
          <span className="rounded-full bg-[#517b4b]/10 px-2.5 py-0.5 text-xs font-semibold text-[#517b4b]">
            {req.ready_label}: {formatDateTime(req.ready_by)}
          </span>
        )}
        {req.expired && !closed && <span className="text-xs font-semibold text-red-600">Link expired</span>}
        {req.photos_deleted_at && (
          <span className="text-xs text-muted-foreground">Photos deleted {formatDateTime(req.photos_deleted_at)}</span>
        )}
      </div>

      {/* Link */}
      {!closed && (
        <div className="rounded-xl border border-border p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Customer upload link</p>
          <div className="mt-1 flex items-center gap-2">
            <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 text-xs">{req.upload_url}</code>
            <button
              type="button"
              className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs font-semibold"
              onClick={() => {
                void navigator.clipboard?.writeText(req.upload_url);
                setCopied(true);
                window.setTimeout(() => setCopied(false), 1500);
              }}
            >
              <Copy className="h-3.5 w-3.5" /> {copied ? 'Copied' : 'Copy'}
            </button>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            {req.customer_phone && (
              <a href={whatsappLink(req.customer_phone, shareText)} target="_blank" rel="noreferrer"
                className="inline-flex items-center gap-1 rounded-lg bg-[#25D366] px-3 py-1.5 text-xs font-semibold text-white">
                <MessageCircle className="h-3.5 w-3.5" /> Send on WhatsApp
              </a>
            )}
            {req.customer_email && (
              <button type="button" disabled={!!busy} onClick={() => void run('email', () => photoAdminService.action(req.id, 'resend-email'))}
                className="rounded-lg border border-border px-3 py-1.5 text-xs font-semibold">
                {req.link_emailed_at ? 'Email again' : 'Email link'}
              </button>
            )}
            <button type="button" disabled={!!busy} onClick={() => void run('extend', () => photoAdminService.action(req.id, 'extend', { days: 7 }))}
              className="rounded-lg border border-border px-3 py-1.5 text-xs font-semibold">+7 days</button>
            <button type="button" disabled={!!busy}
              onClick={() => { if (window.confirm('Make a new link? The old link will stop working.')) void run('regen', () => photoAdminService.action(req.id, 'regenerate-link')); }}
              className="rounded-lg border border-border px-3 py-1.5 text-xs font-semibold">New link</button>
          </div>
          <p className="mt-1 text-[11px] text-muted-foreground">
            Valid until {formatDateTime(req.expires_at)}
            {req.first_opened_at ? ` · opened ${formatDateTime(req.first_opened_at)}` : ' · not opened yet'}
            {req.link_emailed_at ? ` · emailed ${formatDateTime(req.link_emailed_at)}` : ''}
          </p>
        </div>
      )}

      {error && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}

      {/* Items */}
      {(req.items || []).map((item) => (
        <div key={item.id} className="rounded-xl border border-border p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="font-semibold">{item.label}</p>
              <p className="text-xs text-muted-foreground">
                {item.design ? `Design: ${item.design.name} · ` : ''}
                {item.needs_design ? 'Customer has not chosen a design' : `${item.progress.uploaded}/${item.progress.needed} photos`}
              </p>
            </div>
            <div className="flex gap-2">
              {item.canva_url && (
                <a href={item.canva_url} target="_blank" rel="noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-xs font-semibold">
                  <ExternalLink className="h-3.5 w-3.5" /> Open in Canva
                </a>
              )}
              {item.progress.uploaded > 0 && !req.photos_deleted_at && (
                <button type="button" disabled={!!busy} onClick={() => void download(item.id)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-xs font-semibold">
                  <Download className="h-3.5 w-3.5" /> ZIP
                </button>
              )}
            </div>
          </div>

          {item.needs_design && !closed && item.designs.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-2">
              {item.designs.map((d) => (
                <button key={d.id} type="button" disabled={!!busy}
                  onClick={() => void run('design', () => photoAdminService.action(req.id, 'choose-design', { item_id: item.id, design_id: d.id }))}
                  className="rounded-lg border border-border px-2.5 py-1 text-xs">
                  Choose “{d.name}” for them
                </button>
              ))}
            </div>
          )}

          {item.pages.map((page) => (
            <div key={page.index} className="mt-3">
              {(item.kind === 'book' || item.pages.length > 1) && (
                <p className="mb-1 text-xs font-semibold text-muted-foreground">{page.title} · {page.photo_count}</p>
              )}
              <div className="grid grid-cols-4 gap-2 sm:grid-cols-6">
                {page.slots.map((slot) => {
                  const photo = slot.photo;
                  const isSel = photo ? selected.includes(photo.id) : false;
                  return (
                    <div key={slot.index} className="relative">
                      {photo ? (
                        <button type="button" onClick={() => canReview && toggle(photo.id)}
                          className={`block aspect-square w-full overflow-hidden rounded-lg border-2 ${
                            isSel ? 'border-red-500' : photo.rejected ? 'border-red-300' : 'border-transparent'
                          }`}
                          title={canReview ? 'Select to ask for a replacement' : ''}>
                          <AuthImage path={photo.preview_url} alt="" className="h-full w-full object-cover" />
                        </button>
                      ) : (
                        <button type="button" disabled={closed || !!busy}
                          onClick={() => { target.current = { itemId: item.id, page: page.index, slot: slot.index }; fileRef.current?.click(); }}
                          className="grid aspect-square w-full place-items-center rounded-lg border-2 border-dashed border-border text-muted-foreground"
                          title="Upload for the customer">
                          <Upload className="h-4 w-4" />
                        </button>
                      )}
                      <div className="mt-0.5 flex items-center justify-between text-[10px] text-muted-foreground">
                        <span>{slot.index + 1}</span>
                        {photo && (
                          <span className="flex gap-1">
                            {photo.low_res && <span className="font-semibold text-amber-600">low-res</span>}
                            {photo.by_staff && <span>staff</span>}
                            <button type="button" className="underline"
                              onClick={() => void run('orig', async () => {
                                const blob = await photoAdminService.blob(photoAdminService.originalPath(req.id, photo.id));
                                saveBlob(blob, `photo-${slot.index + 1}.jpg`);
                              })}>
                              full
                            </button>
                          </span>
                        )}
                      </div>
                      {photo?.rejected && <p className="text-[10px] leading-tight text-red-600">{photo.reject_reason}</p>}
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      ))}

      {/* Review */}
      {canReview && (
        <div className="rounded-xl border border-border p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Review</p>
          {selected.length > 0 ? (
            <div className="mt-2 space-y-2">
              <p className="text-xs">{selected.length} photo{selected.length === 1 ? '' : 's'} selected — the customer will be asked to replace only these.</p>
              <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason, e.g. Too dark / blurry"
                className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm" />
              <div className="flex gap-2">
                <button type="button" disabled={!!busy || !reason.trim()}
                  onClick={() => void run('changes', async () => {
                    const next = await photoAdminService.action(req.id, 'request-changes', { photo_ids: selected, reason });
                    setSelected([]);
                    setReason('');
                    return next;
                  })}
                  className="rounded-lg bg-red-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">Ask customer to replace</button>
                <button type="button" onClick={() => setSelected([])} className="rounded-lg border border-border px-3 py-2 text-xs">Clear selection</button>
              </div>
            </div>
          ) : (
            <p className="mt-1 text-xs text-muted-foreground">Tap photos to select any that won't print well.</p>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            {req.status === 'submitted' && (
              <button type="button" disabled={!!busy} onClick={() => void run('approve', () => photoAdminService.action(req.id, 'approve'))}
                className="rounded-lg bg-[#517b4b] px-3 py-2 text-xs font-semibold text-white">Approve photos</button>
            )}
            <button type="button" disabled={!!busy} onClick={() => void run('printed', () => photoAdminService.action(req.id, 'printed'))}
              className="rounded-lg border border-border px-3 py-2 text-xs font-semibold">Mark printed</button>
            <button type="button" disabled={!!busy}
              onClick={() => { if (window.confirm('Let the customer change their photos again?')) void run('reopen', () => photoAdminService.action(req.id, 'reopen')); }}
              className="rounded-lg border border-border px-3 py-2 text-xs">Let customer edit again</button>
          </div>
        </div>
      )}

      {(req.status === 'sent' || req.status === 'in_progress' || req.status === 'changes_requested') && !closed && (req.missing || []).length === 0 && (
        <button type="button" disabled={!!busy} onClick={() => void run('submit', () => photoAdminService.action(req.id, 'submit'))}
          className="rounded-lg bg-[#517b4b] px-3 py-2 text-xs font-semibold text-white">Submit on customer's behalf</button>
      )}

      {/* Ready time */}
      {!closed && (
        <div className="rounded-xl border border-border p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{req.ready_label} (printed on the invoice)</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <input type="datetime-local" value={readyBy} onChange={(e) => setReadyBy(e.target.value)}
              className="rounded-lg border border-border bg-background px-3 py-2 text-sm" />
            <button type="button" disabled={!!busy || !readyBy}
              onClick={() => void run('ready', () => photoAdminService.action(req.id, 'ready-by', { ready_by: readyBy }))}
              className="rounded-lg border border-border px-3 py-2 text-xs font-semibold">Save time</button>
            {req.ready_by_manual && (
              <button type="button" disabled={!!busy}
                onClick={() => void run('ready', () => photoAdminService.action(req.id, 'ready-by', { ready_by: null }))}
                className="text-xs underline">Back to automatic</button>
            )}
          </div>
          <p className="mt-1 text-[11px] text-muted-foreground">
            {req.ready_by ? (req.ready_by_manual ? 'Set by staff.' : 'Worked out from when the photos arrived.') : 'Set automatically when the customer submits.'}
          </p>
        </div>
      )}

      {!closed && (
        <button type="button" disabled={!!busy}
          onClick={() => { if (window.confirm('Cancel this link? The customer will no longer be able to upload.')) void run('revoke', () => photoAdminService.action(req.id, 'revoke')); }}
          className="text-xs text-muted-foreground underline">Cancel link</button>
      )}

      {busy && <p className="inline-flex items-center gap-1 text-xs text-muted-foreground"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Working…</p>}

      {(req.events || []).length > 0 && (
        <details className="rounded-xl border border-border p-3">
          <summary className="cursor-pointer text-xs font-semibold text-muted-foreground">History</summary>
          <ul className="mt-2 space-y-1 text-xs">
            {(req.events || []).map((e, i) => (
              <li key={i}>
                <span className="text-muted-foreground">{formatDateTime(e.created_at)}</span> — {e.kind.replace(/_/g, ' ')}
                {e.message ? `: ${e.message}` : ''}{e.actor ? ` (${e.actor})` : ''}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
