import { useEffect, useRef, useState } from 'react';

import { photoHandoffService, type PhotoHandoff } from '@/services/api/pos';

import { apiError } from './photo';

interface Props {
  onClose: () => void;
  /** Called with each photo the phone sends, newest last. */
  onPhoto: (photo: Blob) => void;
}

const POLL_MS = 1500;

/**
 * Take the product photo with a phone while the form stays on the laptop.
 *
 * Shows a QR code. The phone opens a no-login camera page from it and uploads;
 * this dialog polls and hands each new photo to the form. The code works for
 * ten minutes and can only upload photos — nothing can be read with it.
 */
export function PhoneCameraDialog({ onClose, onPhoto }: Props) {
  const [handoff, setHandoff] = useState<PhotoHandoff | null>(null);
  const [error, setError] = useState('');
  const [received, setReceived] = useState(0);
  const seen = useRef<Set<string>>(new Set());
  const started = useRef(false);
  const onPhotoRef = useRef(onPhoto);
  useEffect(() => {
    onPhotoRef.current = onPhoto;
  }, [onPhoto]);

  const create = () =>
    photoHandoffService
      .create('quick_item')
      .then(setHandoff)
      .catch((err) => setError(apiError(err, 'Could not create a QR code.')));

  /** "New code" after expiry or an error. */
  const restart = () => {
    setError('');
    setHandoff(null);
    seen.current = new Set();
    setReceived(0);
    void create();
  };

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void create();
  }, []);

  useEffect(() => {
    if (!handoff || handoff.expired) return;
    let stopped = false;
    const timer = window.setInterval(async () => {
      try {
        const state = await photoHandoffService.poll(handoff.id);
        if (stopped) return;
        for (const p of state.photos) {
          if (seen.current.has(p.id)) continue;
          seen.current.add(p.id);
          const blob = await photoHandoffService.photo(handoff.id, p.id);
          if (stopped) return;
          onPhotoRef.current(blob);
          setReceived((n) => n + 1);
        }
        if (state.expired) setHandoff((h) => (h ? { ...h, expired: true } : h));
      } catch {
        /* a missed poll is retried on the next tick */
      }
    }, POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [handoff]);

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/60 p-4">
      <div className="w-full max-w-sm rounded-xl border border-border bg-card p-5 text-center shadow-xl">
        <h3 className="text-base font-semibold">Take the photo with your phone</h3>
        <p className="mt-1 text-xs text-muted-foreground">
          Scan with the phone camera, take the picture, tap Upload. It appears here.
        </p>

        <div className="mx-auto mt-4 grid aspect-square w-60 place-items-center rounded-lg border border-border bg-white p-2">
          {handoff?.qr && !handoff.expired ? (
            <img src={handoff.qr} alt="QR code for the phone camera" className="h-full w-full" />
          ) : handoff?.expired ? (
            <span className="text-sm text-muted-foreground">This code has expired.</span>
          ) : error ? (
            <span className="text-sm text-destructive">{error}</span>
          ) : (
            <span className="text-sm text-muted-foreground">Making a code…</span>
          )}
        </div>

        {received > 0 ? (
          <p className="mt-3 text-sm font-semibold text-emerald-700">
            {received === 1 ? 'Photo received' : `${received} photos received — the latest is used`}
          </p>
        ) : (
          handoff && !handoff.expired && (
            <p className="mt-3 text-xs text-muted-foreground">Waiting for the phone… (code valid 10 minutes)</p>
          )
        )}

        <div className="mt-4 flex gap-2">
          {(handoff?.expired || error) && (
            <button
              type="button"
              className="flex-1 rounded-lg border border-border px-4 py-2.5 text-sm font-semibold"
              onClick={restart}
            >
              New code
            </button>
          )}
          <button
            type="button"
            className="flex-1 rounded-lg bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground"
            onClick={onClose}
          >
            {received > 0 ? 'Done' : 'Close'}
          </button>
        </div>
      </div>
    </div>
  );
}
