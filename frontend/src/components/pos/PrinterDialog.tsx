import { useCallback, useEffect, useState } from 'react';

import { receiptEscPos } from '@/lib/receipt/escpos';
import { getPrinter, pairedDevices, printBytes, setPrinter, type PairedDevices } from '@/lib/receipt/nativePrinter';
import type { ReceiptData } from '@/services/api/pos';

/**
 * Choose this phone's receipt printer (Android app only).
 *
 * Bluetooth: pair the printer once in Android Settings → Bluetooth (PIN is
 * usually 0000 or 1234), then pick it here. Wi-Fi / LAN: type the printer's
 * IP address (printed on its self-test page). "Test print" checks it before
 * saving.
 */

const TEST_RECEIPT: ReceiptData = {
  order_id: 'test',
  title: 'TEST PRINT',
  channel: 'pos',
  number_label: 'Printer',
  number: 'Aurora POS - receipt printer check',
  date: new Date().toLocaleString('en-IN'),
  cashier: '',
  counter: '',
  customer: { name: '', phone: '' },
  lines: [
    { name: 'Sample earrings', quantity: 1, rate: '499.00', amount: '499.00' },
    { name: 'A longer item name that wraps onto a second line', quantity: 2, rate: '1250.00', amount: '2500.00' },
  ],
  item_count: 2,
  quantity_total: 3,
  subtotal: '2999.00',
  adjustments: [],
  total: '2999.00',
  payments: [],
  balance_due: '',
  booking: null,
  fulfilment: { kind: 'handed_over', at: new Date().toLocaleTimeString('en-IN') },
  photos: null,
  store: { name: 'AURORA BLINGS', tagline: 'Printer is working', address_lines: [], phone: '', email: '', website: '' },
  footer: { policy_lines: ['If you can read this, receipts will print.'], thanks_lines: ['Thank you'] },
  copy_number: null,
  is_duplicate: false,
};

const inputClass = 'mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground';

export function PrinterDialog({ onClose }: { onClose: () => void }) {
  const saved = getPrinter();
  const [mode, setMode] = useState<'bt' | 'tcp'>(saved?.target.startsWith('tcp:') ? 'tcp' : 'bt');
  const [paired, setPaired] = useState<PairedDevices | null>(null);
  const [choice, setChoice] = useState<{ target: string; name: string } | null>(saved);
  const [host, setHost] = useState(saved?.target.startsWith('tcp:') ? saved.target.slice(4).split(':')[0] : '');
  const [port, setPort] = useState(saved?.target.startsWith('tcp:') ? saved.target.split(':')[2] || '9100' : '9100');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const loadPaired = useCallback(() => setPaired(pairedDevices()), []);
  useEffect(() => {
    loadPaired();
  }, [loadPaired]);

  // Android asked for "Nearby devices": look again when the app is back in front.
  useEffect(() => {
    if (paired?.state !== 'permission') return;
    const again = () => window.setTimeout(loadPaired, 300);
    window.addEventListener('focus', again);
    document.addEventListener('visibilitychange', again);
    return () => {
      window.removeEventListener('focus', again);
      document.removeEventListener('visibilitychange', again);
    };
  }, [paired?.state, loadPaired]);

  const current = (): { target: string; name: string } | null => {
    if (mode === 'bt') return choice?.target.startsWith('bt:') ? choice : null;
    const h = host.trim();
    if (!h) return null;
    const p = Number(port) || 9100;
    return { target: `tcp:${h}:${p}`, name: `Wi-Fi printer ${h}` };
  };

  const test = async () => {
    const pick = current();
    if (!pick) return setMessage({ ok: false, text: mode === 'bt' ? 'Pick a printer from the list.' : 'Enter the printer IP address.' });
    setBusy(true);
    setMessage(null);
    try {
      await printBytes(receiptEscPos([TEST_RECEIPT]), pick.target);
      setMessage({ ok: true, text: 'Test page sent. If it printed, press Save.' });
    } catch (err) {
      setMessage({ ok: false, text: err instanceof Error ? err.message : 'The printer did not respond.' });
    } finally {
      setBusy(false);
    }
  };

  const save = () => {
    const pick = current();
    if (!pick) return setMessage({ ok: false, text: mode === 'bt' ? 'Pick a printer from the list.' : 'Enter the printer IP address.' });
    setPrinter(pick);
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 grid place-items-center overflow-y-auto bg-black/50 p-4">
      <div className="w-full max-w-md rounded-xl border border-border bg-card p-5 shadow-xl">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-base font-semibold">Receipt printer</h3>
            <p className="text-xs text-muted-foreground">For this phone. 80 mm thermal printer.</p>
          </div>
          <button type="button" onClick={onClose} className="rounded-md border border-border px-2 py-1 text-xs font-semibold">
            Close
          </button>
        </div>

        <div className="mt-3 flex gap-1 rounded-lg bg-muted p-1">
          {(['bt', 'tcp'] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => {
                setMode(m);
                setMessage(null);
              }}
              className={`flex-1 rounded-md px-2 py-1.5 text-xs font-semibold ${mode === m ? 'bg-card shadow-sm' : 'text-muted-foreground'}`}
            >
              {m === 'bt' ? 'Bluetooth' : 'Wi-Fi / network'}
            </button>
          ))}
        </div>

        {mode === 'bt' ? (
          <div className="mt-4 space-y-2">
            {paired?.state === 'permission' && (
              <p className="text-sm text-muted-foreground">
                Allow <strong>Nearby devices</strong> when Android asks, then press Refresh.
              </p>
            )}
            {paired?.state === 'off' && <p className="text-sm text-destructive">Bluetooth is off. Turn it on, then press Refresh.</p>}
            {paired?.state === 'none' && <p className="text-sm text-muted-foreground">This device has no Bluetooth.</p>}
            {paired?.state === 'ok' && paired.devices.length === 0 && (
              <p className="text-sm text-muted-foreground">
                No paired devices. Turn the printer on, pair it in Android Settings → Bluetooth (PIN is usually 0000 or
                1234), then press Refresh.
              </p>
            )}
            {paired?.devices.map((d) => {
              const target = `bt:${d.address}`;
              const selected = choice?.target === target;
              return (
                <button
                  key={d.address}
                  type="button"
                  onClick={() => setChoice({ target, name: d.name })}
                  className={`flex w-full items-center justify-between gap-3 rounded-lg border p-3 text-left ${selected ? 'border-primary bg-primary/5' : 'border-border'}`}
                >
                  <span className="min-w-0">
                    <span className="block truncate text-sm font-semibold">{d.name}</span>
                    <span className="block font-mono text-[11px] text-muted-foreground">{d.address}</span>
                  </span>
                  {selected && <span className="text-xs font-semibold text-primary">Selected</span>}
                </button>
              );
            })}
            <button type="button" onClick={loadPaired} className="text-xs font-semibold underline">
              Refresh
            </button>
          </div>
        ) : (
          <div className="mt-4 grid grid-cols-[minmax(0,1fr)_6rem] gap-3">
            <label className="block text-xs font-semibold text-muted-foreground">
              Printer IP address
              <input
                value={host}
                onChange={(e) => setHost(e.target.value)}
                inputMode="decimal"
                placeholder="192.168.1.100"
                className={inputClass}
              />
            </label>
            <label className="block text-xs font-semibold text-muted-foreground">
              Port
              <input value={port} onChange={(e) => setPort(e.target.value)} inputMode="numeric" className={inputClass} />
            </label>
            <p className="col-span-2 text-[11px] text-muted-foreground">
              The IP is on the printer's self-test page (hold the feed button while switching it on). The phone must be on
              the same Wi-Fi.
            </p>
          </div>
        )}

        {message && (
          <p className={`mt-3 rounded-lg px-3 py-2 text-sm ${message.ok ? 'bg-emerald-50 text-emerald-800' : 'bg-destructive/10 text-destructive'}`}>
            {message.text}
          </p>
        )}

        <div className="mt-4 flex gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => void test()}
            className="flex-1 rounded-lg border border-border px-3 py-2 text-sm font-semibold disabled:opacity-50"
          >
            {busy ? 'Printing…' : 'Test print'}
          </button>
          <button
            type="button"
            onClick={save}
            className="flex-1 rounded-lg bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground"
          >
            Save
          </button>
        </div>
        {saved && (
          <button
            type="button"
            onClick={() => {
              setPrinter(null);
              onClose();
            }}
            className="mt-3 text-xs text-muted-foreground underline"
          >
            Forget {saved.name}
          </button>
        )}
      </div>
    </div>
  );
}
