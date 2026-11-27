import { useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';

import { apiError, shrinkPhoto } from '@/components/pos/photo';
import { snapService } from '@/services/api/pos';

type Stage = 'checking' | 'ready' | 'uploading' | 'gone';

/**
 * The phone side of "Use phone camera".
 *
 * Opened from the QR on the POS laptop. No login: the token in the address is
 * the only credential, and it can only add photos to that one form for ten
 * minutes. Deliberately bare — no site header, no tracking — it is a camera.
 */
export function PhoneSnapPage() {
  const { token = '' } = useParams();
  const [stage, setStage] = useState<Stage>('checking');
  const [message, setMessage] = useState('');
  const [sent, setSent] = useState(0);
  const [max, setMax] = useState(6);
  const [preview, setPreview] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let cancelled = false;
    snapService
      .check(token)
      .then((r) => {
        if (cancelled) return;
        setSent(r.count);
        setMax(r.max_photos);
        setStage('ready');
      })
      .catch((err) => {
        if (cancelled) return;
        setMessage(apiError(err, 'This QR code is not valid.'));
        setStage('gone');
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  useEffect(() => () => {
    if (preview) URL.revokeObjectURL(preview);
  }, [preview]);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setStage('uploading');
    setMessage('');
    try {
      const small = await shrinkPhoto(file, 1600, 0.85);
      setPreview((old) => {
        if (old) URL.revokeObjectURL(old);
        return URL.createObjectURL(small);
      });
      const r = await snapService.upload(token, small);
      setSent(r.count);
      setStage('ready');
      setMessage('Sent! Check the laptop.');
    } catch (err) {
      setMessage(apiError(err, 'Upload failed. Try again.'));
      setStage('ready');
    }
  };

  const full = sent >= max;

  return (
    <div className="min-h-screen bg-background px-5 py-8 text-center text-foreground">
      <h1 className="text-lg font-bold tracking-wide">AURORA BLINGS</h1>
      <p className="text-xs text-muted-foreground">Product photo for the counter</p>

      {stage === 'checking' && <p className="mt-10 text-sm text-muted-foreground">Checking the code…</p>}

      {stage === 'gone' && (
        <div className="mt-10 rounded-xl border border-border p-5">
          <p className="text-sm font-semibold text-destructive">{message}</p>
          <p className="mt-2 text-xs text-muted-foreground">
            Press "New code" on the laptop and scan again.
          </p>
        </div>
      )}

      {(stage === 'ready' || stage === 'uploading') && (
        <>
          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            capture="environment"
            className="hidden"
            onChange={(e) => {
              void upload(e.target.files?.[0]);
              e.target.value = '';
            }}
          />
          <div className="mx-auto mt-6 aspect-[4/3] w-full max-w-sm overflow-hidden rounded-xl border-2 border-dashed border-border bg-muted/40">
            {preview ? (
              <img src={preview} alt="Last photo sent" className="h-full w-full object-cover" />
            ) : (
              <div className="grid h-full place-items-center text-sm text-muted-foreground">No photo yet</div>
            )}
          </div>

          <button
            type="button"
            disabled={stage === 'uploading' || full}
            onClick={() => fileRef.current?.click()}
            className="mt-6 w-full max-w-sm rounded-xl bg-primary px-4 py-4 text-base font-semibold text-primary-foreground disabled:opacity-50"
          >
            {stage === 'uploading' ? 'Uploading…' : sent > 0 ? 'Take another photo' : 'Open camera'}
          </button>

          {message && <p className="mt-4 text-sm font-semibold">{message}</p>}
          <p className="mt-2 text-xs text-muted-foreground">
            {full ? 'Photo limit reached for this code.' : `${sent} of ${max} sent. The laptop uses the latest one.`}
          </p>
        </>
      )}
    </div>
  );
}
