import posService, { receiptService, type AdvanceSlip, type ReceiptData } from '@/services/api/pos';

import { advanceSlipEscPos, receiptEscPos } from './escpos';
import { nativePrintAvailable, printBytes } from './nativePrinter';

/**
 * 80 mm thermal receipt (TVS MLP-360, 3-inch roll).
 *
 * Printed through the browser into a hidden iframe so the app's own styles never
 * leak onto the paper. With Chrome started with --kiosk-printing and the
 * MLP-360 as the default printer, it goes straight to the printer with no
 * dialog; otherwise the normal print dialog opens.
 *
 * Black only — thermal heads dither grey into speckle — and sized for the
 * 72 mm printable width of an 80 mm roll.
 */

const esc = (value: unknown): string =>
  String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

const row = (left: string, right: string, cls = '') =>
  `<div class="row ${cls}"><span>${esc(left)}</span><span class="r">${esc(right)}</span></div>`;

function fulfilmentHtml(r: ReceiptData): string {
  const f = r.fulfilment;
  switch (f.kind) {
    case 'handed_over':
      return `<div class="rule"></div>${row('Handed over at counter:', f.at, 'b')}`;
    case 'shipped': {
      const via = f.aggregator ? `${f.courier} (${f.aggregator})` : f.courier;
      return [
        '<div class="rule"></div>',
        f.ship_to ? row('Ship to:', f.ship_to) : '',
        `<div class="b">Shipped via ${esc(via)}</div>`,
        row('AWB:', f.awb, 'b'),
        f.tracking_url ? `<div class="small wrap">Track: ${esc(f.tracking_url)}</div>` : '',
      ].join('');
    }
    case 'local_delivery':
      return [
        '<div class="rule"></div>',
        f.ship_to ? row('Deliver to:', f.ship_to) : '',
        `<div class="b">Local delivery${f.rider ? ` by ${esc(f.rider)}` : ''}</div>`,
      ].join('');
    case 'pickup':
      return `<div class="rule"></div>${row('Delivery:', 'Collect from store', 'b')}`;
    case 'pickup_ready':
      return `<div class="rule"></div>${row('Ready for pickup since:', f.at, 'b')}`;
    case 'collected':
      return `<div class="rule"></div>${row('Collected:', f.at, 'b')}`;
    case 'to_be_shipped':
    default:
      return [
        '<div class="rule"></div>',
        'ship_to' in f && f.ship_to ? row('Ship to:', f.ship_to) : '',
        row('Status:', 'To be shipped', 'b'),
      ].join('');
  }
}

function bookingHtml(r: ReceiptData): string {
  const b = r.booking;
  if (!b) return '';
  if (b.cancelled) {
    return ['<div class="rule"></div>', '<div class="center b">BOOKING CANCELLED - ADVANCE NOT REFUNDABLE</div>'].join('');
  }
  return [
    '<div class="rule"></div>',
    '<div class="center b">ADVANCE BOOKING</div>',
    row('Advance paid', b.advance),
    b.balance ? row('Balance due on', b.due_date, 'b') : row('Due date', b.due_date),
    b.note ? `<div class="small wrap">Note: ${esc(b.note)}</div>` : '',
    `<div class="small wrap">${esc(b.terms)}</div>`,
  ].join('');
}

function photosHtml(r: ReceiptData): string {
  const p = r.photos;
  if (!p) return '';
  const when = p.ready_by
    ? `${esc(p.ready_label)}: ${esc(p.ready_by)}`
    : `Ready ${p.production_days} day${p.production_days === 1 ? '' : 's'} after photos are received`;
  return [
    '<div class="rule"></div>',
    '<div class="center b">PHOTO ITEMS</div>',
    `<div class="center b">${when}</div>`,
    p.submitted
      ? '<div class="center small">Photos received - thank you.</div>'
      : [
          `<div class="center small">Scan to upload your ${p.photos_needed ? `${p.photos_needed} ` : ''}photos</div>`,
          p.qr ? `<div class="center"><img class="qr" src="${esc(p.qr)}" alt="" /></div>` : '',
          `<div class="center small wrap">${esc(p.url)}</div>`,
          `<div class="center small">Link valid till ${esc(p.link_valid_until)}</div>`,
        ].join(''),
  ].join('');
}

function storeHtml(s: ReceiptData['store']): string {
  return `<div class="center">
      <div class="brand">${esc(s.name)}</div>
      ${s.tagline ? `<div>${esc(s.tagline)}</div>` : ''}
      ${s.address_lines.map((a) => `<div>${esc(a)}</div>`).join('')}
      ${s.phone ? `<div>Ph: ${esc(s.phone)}</div>` : ''}
      <div>${esc([s.email, s.website].filter(Boolean).join(' | '))}</div>
    </div>`;
}

/** The customer's proof of an open advance. */
function advanceSlipBody(a: AdvanceSlip): string {
  return `<section class="receipt">
    ${storeHtml(a.store)}
    <div class="rule2"></div>
    <div class="center title">ADVANCE SLIP</div>
    <div>Advance No: ${esc(a.number)}</div>
    <div>Date: ${esc(a.date)}</div>
    ${a.counter ? `<div>Counter: ${esc(a.counter)}</div>` : ''}
    <div class="wrap">Customer: ${esc(a.customer.name)}${a.customer.phone ? ` (${esc(a.customer.phone)})` : ''}</div>
    <div class="rule2"></div>
    ${row('ADVANCE', `Rs ${a.amount}`, 'total')}
    <div class="rule2"></div>
    ${row('Paid by', a.paid_by)}
    ${a.reference ? row('  Ref', a.reference, 'small') : ''}
    ${a.used ? row('Used so far', a.used) + row('Left', a.remaining, 'b') : ''}
    ${row('Choose products by', a.expected_date)}
    ${a.note ? `<div class="small wrap">Note: ${esc(a.note)}</div>` : ''}
    <div class="rule"></div>
    <div class="small wrap">${esc(a.terms)}</div>
    <div class="small wrap">Please bring this slip when you visit.</div>
    <div class="rule2"></div>
    <div class="feed"></div>
  </section>`;
}

function receiptBody(r: ReceiptData): string {
  const items = r.lines
    .map(
      (l, i) => `<tr>
        <td class="sl">${i + 1}</td>
        <td class="item">${esc(l.name)}${l.list_rate ? `<div class="small">Was ${esc(l.list_rate)}, now ${esc(l.rate)}</div>` : ''}</td>
        <td class="num">${l.quantity}</td>
        <td class="num">${esc(l.rate)}</td>
        <td class="num">${esc(l.amount)}</td>
      </tr>`,
    )
    .join('');

  const payments = r.payments
    .map((p) => {
      let html = row(p.label, p.amount);
      if (p.reference) html += row('  Ref', p.reference, 'small');
      if (p.cash_received !== undefined) {
        html += row('  Cash received / Change', `${p.cash_received} / ${p.change_given ?? '0.00'}`, 'small');
      }
      return html;
    })
    .join('');

  return `<section class="receipt">
    ${storeHtml(r.store)}
    <div class="rule2"></div>
    <div class="center title">${esc(r.title)}</div>
    <div class="small wrap">${esc(r.number_label)}: ${esc(r.number)}</div>
    <div>Date: ${esc(r.date)}</div>
    ${r.cashier || r.counter ? row(r.cashier ? `Cashier: ${r.cashier}` : '', r.counter ? `Counter: ${r.counter}` : '') : ''}
    ${r.customer.name || r.customer.phone
      ? `<div class="wrap">Customer: ${esc(r.customer.name)}${r.customer.phone ? ` (${esc(r.customer.phone)})` : ''}</div>`
      : ''}
    <div class="rule"></div>
    <table>
      <thead><tr><th class="sl">#</th><th class="item">Item</th><th class="num">Qty</th><th class="num">Rate</th><th class="num">Amount</th></tr></thead>
      <tbody>${items}</tbody>
    </table>
    <div class="rule"></div>
    <div>Items: ${r.item_count} &nbsp; Qty: ${r.quantity_total}</div>
    ${row('Subtotal', r.subtotal)}
    ${r.adjustments.map((a) => row(a.label, a.amount)).join('')}
    <div class="rule2"></div>
    ${row('TOTAL', `Rs ${r.total}`, 'total')}
    <div class="rule2"></div>
    ${r.savings ? `<div class="center b">You saved Rs ${esc(r.savings)}</div>` : ''}
    ${payments}
    ${r.balance_due ? row('Balance due', r.balance_due, 'b') : ''}
    ${r.advance_left ? row('Advance left for next bill', r.advance_left, 'b') : ''}
    ${bookingHtml(r)}
    ${fulfilmentHtml(r)}
    ${photosHtml(r)}
    <div class="rule"></div>
    <div class="center">${r.footer.policy_lines.map((l) => `<div>${esc(l)}</div>`).join('')}</div>
    <div class="center gap">${r.footer.thanks_lines.map((l) => `<div>${esc(l)}</div>`).join('')}</div>
    <div class="rule2"></div>
    <div class="feed"></div>
  </section>`;
}

const STYLES = `
  @page { size: 80mm auto; margin: 0; }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: #fff; color: #000; }
  body { width: 80mm; font-family: Arial, Helvetica, sans-serif; font-size: 11.5px; line-height: 1.3;
         -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .receipt { width: 72mm; margin: 0 auto; padding: 2mm 0 0; page-break-after: always; break-after: page; }
  .receipt:last-child { page-break-after: auto; break-after: auto; }
  .center { text-align: center; }
  .brand { font-size: 21px; font-weight: 900; letter-spacing: 1.5px; margin-bottom: 1mm; }
  .title { font-size: 14px; font-weight: 800; letter-spacing: 2px; margin: 1mm 0; }
  .row { display: flex; justify-content: space-between; gap: 2mm; }
  .row .r { text-align: right; white-space: nowrap; }
  .b { font-weight: 700; }
  .small { font-size: 10.5px; }
  .wrap { word-break: break-word; }
  .total { font-size: 15px; font-weight: 900; }
  .rule { border-top: 1px dashed #000; margin: 1.5mm 0; }
  .rule2 { border-top: 2px solid #000; margin: 1.5mm 0; }
  .gap { margin-top: 2mm; font-weight: 700; }
  .qr { width: 34mm; height: 34mm; margin: 1mm auto; image-rendering: pixelated; }
  table { width: 100%; border-collapse: collapse; }
  th { font-weight: 700; text-align: left; border-bottom: 1px dashed #000; padding: 0 0 1mm; }
  td { vertical-align: top; padding: 0.6mm 0; }
  .sl { width: 5mm; }
  .item { word-break: break-word; padding-right: 1mm; }
  .num { text-align: right; white-space: nowrap; padding-left: 1mm; }
  th.num { text-align: right; }
  .feed { height: 10mm; }
`;

const pageHtml = (body: string) => `<!DOCTYPE html><html><head><meta charset="utf-8"><title>Receipt</title>
    <style>${STYLES}</style></head><body>${body}</body></html>`;

export function receiptHtml(receipts: ReceiptData[]): string {
  return pageHtml(receipts.map(receiptBody).join(''));
}

/**
 * Send one or more receipts to the printer. Resolves once the print call returns.
 *
 * Inside the Android app the receipt goes straight to the chosen thermal
 * printer as ESC/POS (a WebView can't print). Everywhere else — the laptop's
 * Chrome, the iOS app's print sheet — through the browser's print.
 */
export function printReceipts(receipts: ReceiptData[]): Promise<void> {
  if (nativePrintAvailable()) return printBytes(receiptEscPos(receipts));
  return printHtml(receiptHtml(receipts));
}

/** The customer's proof of an open advance, by the same route as a receipt. */
export async function printAdvanceSlip(advanceId: string): Promise<void> {
  const slip = await posService.advanceSlip(advanceId);
  if (nativePrintAvailable()) return printBytes(advanceSlipEscPos(slip));
  return printHtml(pageHtml(advanceSlipBody(slip)));
}

function printHtml(html: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const frame = document.createElement('iframe');
    frame.setAttribute('aria-hidden', 'true');
    frame.style.cssText = 'position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden;';
    document.body.appendChild(frame);

    const cleanup = () => window.setTimeout(() => frame.remove(), 1000);
    const doc = frame.contentDocument;
    const win = frame.contentWindow;
    if (!doc || !win) {
      frame.remove();
      reject(new Error('Could not prepare the receipt for printing.'));
      return;
    }
    doc.open();
    doc.write(html);
    doc.close();

    // Give layout a moment; print() blocks until the dialog (or kiosk job) is done.
    window.setTimeout(() => {
      try {
        win.focus();
        win.print();
        resolve();
      } catch (err) {
        reject(err);
      } finally {
        cleanup();
      }
    }, 200);
  });
}

/**
 * Print one order's receipt: logs the print on the server (the print count is
 * kept for the record), then sends it to the printer. Reprints look exactly
 * like the first print — no "duplicate copy" mark.
 *
 * ``warnIfNotShipped``: for the admin order page. A shipped order's receipt goes
 * in the parcel with the courier and AWB on it — printing before a courier is
 * assigned is usually a mistake, so ask first.
 */
export async function printOrderReceipt(
  orderId: string,
  opts: { warnIfNotShipped?: boolean } = {},
): Promise<ReceiptData | null> {
  if (opts.warnIfNotShipped) {
    const preview = await receiptService.preview(orderId);
    if (
      preview.fulfilment.kind === 'to_be_shipped' &&
      !window.confirm('No courier assigned yet — the receipt will say "To be shipped". Print anyway?')
    ) {
      return null;
    }
  }
  const receipt = await receiptService.print(orderId);
  await printReceipts([receipt]);
  return receipt;
}
