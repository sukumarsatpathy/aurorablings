import { toBase64 } from './escpos';

/**
 * Direct receipt printing inside the Android app (pos-app, v1.1.0+).
 *
 * A WebView can't print, so the app exposes window.AuroraPos: it lists paired
 * Bluetooth printers and sends ESC/POS bytes to one (or to a Wi-Fi printer).
 * Which printer this device uses is remembered here, per device. In a normal
 * browser none of this exists and receipts go through the print dialog.
 */

interface AuroraPosBridge {
  bluetoothPrinters?: () => string;
  printEscPos?: (jobId: string, target: string, base64: string) => void;
}

declare global {
  interface Window {
    AuroraPos?: AuroraPosBridge;
    __auroraPrintResult?: (jobId: string, ok: boolean, message: string) => void;
  }
}

export interface PrinterSetting {
  /** "bt:<MAC>" or "tcp:<host>:<port>" */
  target: string;
  name: string;
}

export interface PairedDevices {
  state: 'ok' | 'permission' | 'off' | 'none';
  devices: Array<{ name: string; address: string }>;
}

const KEY = 'pos_receipt_printer';
/** Fired when a print needs a printer chosen first; the till opens the picker. */
export const CHOOSE_PRINTER_EVENT = 'aurora:choose-printer';

export const nativePrintAvailable = (): boolean => typeof window.AuroraPos?.printEscPos === 'function';

export function getPrinter(): PrinterSetting | null {
  try {
    const raw = localStorage.getItem(KEY);
    const value = raw ? (JSON.parse(raw) as PrinterSetting) : null;
    return value?.target ? value : null;
  } catch {
    return null;
  }
}

export function setPrinter(value: PrinterSetting | null) {
  try {
    if (value) localStorage.setItem(KEY, JSON.stringify(value));
    else localStorage.removeItem(KEY);
  } catch {
    /* private mode: chosen again next time */
  }
}

export function pairedDevices(): PairedDevices {
  try {
    const raw = window.AuroraPos?.bluetoothPrinters?.();
    return raw ? (JSON.parse(raw) as PairedDevices) : { state: 'none', devices: [] };
  } catch {
    return { state: 'none', devices: [] };
  }
}

const pending = new Map<string, { resolve: () => void; reject: (e: Error) => void; timer: number }>();

function ensureCallback() {
  if (window.__auroraPrintResult) return;
  window.__auroraPrintResult = (jobId, ok, message) => {
    const job = pending.get(jobId);
    if (!job) return;
    pending.delete(jobId);
    window.clearTimeout(job.timer);
    if (ok) job.resolve();
    else job.reject(new Error(message || 'The printer did not respond.'));
  };
}

/** Send bytes to this device's printer (or to `target`, for a test print). */
export function printBytes(bytes: Uint8Array, target?: string): Promise<void> {
  const bridge = window.AuroraPos;
  const to = target || getPrinter()?.target;
  if (!bridge?.printEscPos) return Promise.reject(new Error('Printing needs the Aurora POS app.'));
  if (!to) {
    window.dispatchEvent(new Event(CHOOSE_PRINTER_EVENT));
    return Promise.reject(new Error('Choose the receipt printer for this phone first.'));
  }
  ensureCallback();
  const jobId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  return new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(() => {
      pending.delete(jobId);
      reject(new Error('The printer did not answer in time. Check it is on and try again.'));
    }, 30000);
    pending.set(jobId, { resolve, reject, timer });
    bridge.printEscPos!(jobId, to, toBase64(bytes));
  });
}
