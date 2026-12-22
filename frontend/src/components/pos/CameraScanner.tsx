import { useEffect, useRef, useState } from 'react';

/**
 * Scan barcodes with the phone's camera, for when the handheld scanner isn't
 * with you (a stall, a phone order, a dead battery).
 *
 * Two engines read the frames:
 *  - the browser's BarcodeDetector, but only when it says it can read Code 128
 *    (what our labels print). Android WebViews often have the API with no
 *    formats behind it — then it never finds anything, which is what made the
 *    camera "not scan" in the Android app;
 *  - ZXing otherwise (Safari / iPhone home-screen app), loaded only when the
 *    camera opens, told which formats to look for and to try hard.
 *
 * Jewellery tags carry small, thin barcodes. A 640×480 preview (the browser
 * default) is too coarse for them, so the camera is asked for 1080p with
 * continuous focus, and each attempt reads the area inside the aim box at full
 * resolution rather than the whole, scaled-down frame. Every few attempts the
 * whole frame is tried too, for a label held off-centre.
 *
 * The camera stays open so a whole basket can be scanned in one go. The same
 * code is ignored for a moment after it's read, otherwise one label held in
 * front of the lens adds five pieces.
 *
 * Needs HTTPS (the live site) and camera permission; both failures are shown
 * in plain words rather than a black box.
 */

interface Props {
  onCode: (code: string) => void;
  onClose: () => void;
  /** Last result, shown under the camera so the cashier needn't look away. */
  notice?: { kind: 'ok' | 'error'; text: string } | null;
}

const REPEAT_MS = 2000;
const NATIVE_FORMATS = ['code_128', 'ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_39', 'qr_code'];

type Detector = { detect: (source: CanvasImageSource) => Promise<Array<{ rawValue: string }>> };
type DetectorCtor = {
  new (o: { formats: string[] }): Detector;
  getSupportedFormats?: () => Promise<string[]>;
};
type Decode = (canvas: HTMLCanvasElement) => Promise<string | null>;

/** The browser's own detector, if it really can read our labels. */
async function nativeDecoder(): Promise<Decode | null> {
  const Native = (window as unknown as { BarcodeDetector?: DetectorCtor }).BarcodeDetector;
  if (!Native) return null;
  try {
    const supported = (await Native.getSupportedFormats?.()) || [];
    if (!supported.includes('code_128')) return null;
    const detector = new Native({ formats: NATIVE_FORMATS.filter((f) => supported.includes(f)) });
    return async (canvas) => {
      const found = await detector.detect(canvas);
      return found[0]?.rawValue || null;
    };
  } catch {
    return null;
  }
}

async function zxingDecoder(): Promise<Decode> {
  const [{ BrowserMultiFormatReader }, { BarcodeFormat, DecodeHintType }] = await Promise.all([
    import('@zxing/browser'),
    import('@zxing/library'),
  ]);
  const hints = new Map<unknown, unknown>([
    [
      DecodeHintType.POSSIBLE_FORMATS,
      [
        BarcodeFormat.CODE_128,
        BarcodeFormat.EAN_13,
        BarcodeFormat.EAN_8,
        BarcodeFormat.UPC_A,
        BarcodeFormat.UPC_E,
        BarcodeFormat.CODE_39,
        BarcodeFormat.QR_CODE,
      ],
    ],
    [DecodeHintType.TRY_HARDER, true],
  ]);
  const reader = new BrowserMultiFormatReader(hints as Map<never, never>);
  return async (canvas) => {
    try {
      return reader.decodeFromCanvas(canvas).getText();
    } catch {
      return null; // nothing in this frame
    }
  };
}

/** Copy part of the current frame (fractions of its size) onto the canvas. */
function grab(video: HTMLVideoElement, canvas: HTMLCanvasElement, crop: [number, number, number, number]): boolean {
  const vw = video.videoWidth;
  const vh = video.videoHeight;
  if (!vw || !vh) return false;
  const [fx, fy, fw, fh] = crop;
  const sx = Math.round(vw * fx);
  const sy = Math.round(vh * fy);
  const sw = Math.round(vw * fw);
  const sh = Math.round(vh * fh);
  // Full resolution for the crop, but never a huge canvas for the whole frame.
  const scale = Math.min(1, 1600 / sw);
  canvas.width = Math.round(sw * scale);
  canvas.height = Math.round(sh * scale);
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) return false;
  ctx.drawImage(video, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
  return true;
}

// The aim box sits in the middle of the screen; on a portrait phone the
// visible part of a landscape frame is its centre, so the box is roughly the
// middle 80 % across and a band through the middle.
const AIM_CROP: [number, number, number, number] = [0.1, 0.3, 0.8, 0.4];
const FULL_FRAME: [number, number, number, number] = [0, 0, 1, 1];

export function CameraScanner({ onCode, onClose, notice }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [error, setError] = useState('');
  const [starting, setStarting] = useState(true);
  const [torch, setTorch] = useState<{ on: boolean; track: MediaStreamTrack } | null>(null);
  const onCodeRef = useRef(onCode);
  useEffect(() => {
    onCodeRef.current = onCode;
  }, [onCode]);

  useEffect(() => {
    let stopped = false;
    let stream: MediaStream | null = null;
    let timer = 0;
    let last = { code: '', at: 0 };

    const emit = (raw: string) => {
      const code = (raw || '').trim();
      if (!code) return;
      const now = Date.now();
      if (code === last.code && now - last.at < REPEAT_MS) return;
      last = { code, at: now };
      navigator.vibrate?.(60);
      onCodeRef.current(code);
    };

    const start = async () => {
      if (!navigator.mediaDevices?.getUserMedia) {
        setError('This browser cannot use the camera. Open the counter in Chrome or Safari over https.');
        setStarting(false);
        return;
      }
      const video = videoRef.current;
      if (!video) return;

      try {
        try {
          stream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } },
            audio: false,
          });
        } catch (err) {
          // Some cameras refuse the size hint outright; any back camera will do.
          if ((err as { name?: string })?.name !== 'OverconstrainedError') throw err;
          stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' }, audio: false });
        }
        if (stopped) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        const track = stream.getVideoTracks()[0];
        const caps = (track?.getCapabilities?.() || {}) as { focusMode?: string[]; torch?: boolean };
        if (caps.focusMode?.includes('continuous')) {
          track
            .applyConstraints({ advanced: [{ focusMode: 'continuous' } as MediaTrackConstraintSet] })
            .catch(() => undefined);
        }
        if (caps.torch && track) setTorch({ on: false, track });

        let attempt = 0;
        video.setAttribute('playsinline', 'true');
        video.muted = true;
        video.srcObject = stream;
        await video.play();

        // Native first where it is real; ZXing as well every third attempt, in
        // case a phone's detector claims Code 128 but misses small labels.
        const [native, zxing] = await Promise.all([nativeDecoder(), zxingDecoder()]);
        const decode: Decode = native
          ? async (canvas) => (await native(canvas)) || (attempt % 3 === 0 ? zxing(canvas) : null)
          : zxing;
        if (stopped) return;
        setStarting(false);

        const canvas = document.createElement('canvas');
        const tick = async () => {
          if (stopped) return;
          try {
            if (video.readyState >= 2) {
              attempt += 1;
              const crop = attempt % 4 === 0 ? FULL_FRAME : AIM_CROP;
              if (grab(video, canvas, crop)) {
                const code = await decode(canvas);
                if (code) emit(code);
              }
            }
          } catch {
            /* a dropped frame is not an error */
          }
          timer = window.setTimeout(tick, 120);
        };
        void tick();
      } catch (err) {
        const name = (err as { name?: string })?.name;
        setError(
          name === 'NotAllowedError'
            ? 'Camera permission was refused. Allow the camera for this app in the phone settings, then try again.'
            : name === 'NotFoundError'
              ? 'No camera found on this device.'
              : 'Could not start the camera. Close other apps using it and try again.',
        );
        setStarting(false);
      }
    };

    void start();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  const toggleTorch = () => {
    if (!torch) return;
    const on = !torch.on;
    torch.track
      .applyConstraints({ advanced: [{ torch: on } as MediaTrackConstraintSet] })
      .then(() => setTorch({ ...torch, on }))
      .catch(() => setTorch(null));
  };

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-black" role="dialog" aria-label="Scan with camera">
      <div className="relative flex-1 overflow-hidden">
        <video ref={videoRef} className="h-full w-full object-cover" playsInline muted />
        {/* Aim box: a wide, short window, the shape of a barcode. */}
        {!error && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <div className="h-28 w-[80%] max-w-md rounded-xl border-2 border-white/90 shadow-[0_0_0_9999px_rgba(0,0,0,0.45)]" />
          </div>
        )}
        <p className="absolute inset-x-0 top-4 px-16 text-center text-sm font-medium text-white drop-shadow">
          {starting && !error ? 'Starting camera…' : 'Hold the barcode inside the box, about a hand away'}
        </p>
        {torch && (
          <button
            type="button"
            onClick={toggleTorch}
            className={`absolute right-3 top-3 rounded-full px-3 py-1.5 text-xs font-semibold ${torch.on ? 'bg-amber-300 text-black' : 'bg-white/20 text-white'}`}
          >
            {torch.on ? 'Light on' : 'Light'}
          </button>
        )}
        {error && (
          <div className="absolute inset-0 flex items-center justify-center p-6">
            <p className="rounded-xl bg-white p-4 text-center text-sm text-red-700">{error}</p>
          </div>
        )}
      </div>
      <div className="space-y-3 bg-black p-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <div
          aria-live="polite"
          className={`min-h-[2.75rem] rounded-lg px-3 py-2.5 text-sm font-medium ${
            !notice
              ? 'bg-white/10 text-white/70'
              : notice.kind === 'ok'
                ? 'bg-emerald-500 text-white'
                : 'bg-red-500 text-white'
          }`}
        >
          {notice ? notice.text : 'Scanned pieces go straight into the cart.'}
        </div>
        <button
          type="button"
          onClick={onClose}
          className="w-full rounded-lg bg-white py-3 text-sm font-semibold text-black"
        >
          Done
        </button>
      </div>
    </div>
  );
}

export default CameraScanner;
