import type { AdvanceSlip, ReceiptData } from '@/services/api/pos';

/**
 * The 80 mm receipt as ESC/POS bytes, for printers driven straight from the
 * Android app (Bluetooth or network) rather than through a print dialog.
 *
 * Same content and order as the HTML receipt in printReceipt.ts. Plain text in
 * the printer's own font: 48 characters a line on 80 mm paper (Font A). Printer
 * code pages have no ₹, so amounts say "Rs"; any other non-ASCII character is
 * reduced to its plain letter. The photo upload link prints as a real QR code
 * (GS ( k), which 80 mm ESC/POS printers support.
 */

export const LINE_WIDTH = 48;

const ESC = 0x1b;
const GS = 0x1d;

/** ASCII only: ₹ → Rs, accents dropped, dashes and quotes made plain. */
export function plain(text: unknown): string {
  return String(text ?? '')
    .replace(/₹\s?/g, 'Rs ')
    .replace(/[\u2013\u2014\u2212]/g, '-')
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201c\u201d]/g, '"')
    .replace(/\u2026/g, '...')
    .replace(/[\u00a0\u2009\u202f]/g, ' ')
    .replace(/\u00d7/g, 'x')
    .replace(/\u00b7/g, '-')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^\x20-\x7e\n]/g, '');
}

/** Word-wrap to the line width; long words (URLs, order numbers) are cut. */
export function wrap(text: string, width = LINE_WIDTH): string[] {
  const out: string[] = [];
  for (const para of plain(text).split('\n')) {
    let line = '';
    for (const word of para.split(/\s+/).filter(Boolean)) {
      let w = word;
      while (w.length > width) {
        if (line) {
          out.push(line);
          line = '';
        }
        out.push(w.slice(0, width));
        w = w.slice(width);
      }
      if (!line) line = w;
      else if (line.length + 1 + w.length <= width) line += ` ${w}`;
      else {
        out.push(line);
        line = w;
      }
    }
    out.push(line);
  }
  return out;
}

/** Left text and right text on one line; the left wraps if both don't fit. */
export function cols(left: string, right: string, width = LINE_WIDTH): string[] {
  const l = plain(left);
  const r = plain(right);
  if (l.length + 1 + r.length <= width) return [l + ' '.repeat(width - l.length - r.length) + r];
  const lines = wrap(l, width);
  const lastLine = lines[lines.length - 1];
  if (lastLine.length + 1 + r.length <= width) {
    lines[lines.length - 1] = lastLine + ' '.repeat(width - lastLine.length - r.length) + r;
  } else {
    lines.push(' '.repeat(Math.max(0, width - r.length)) + r);
  }
  return lines;
}

class Builder {
  private bytes: number[] = [];

  raw(...b: number[]) {
    this.bytes.push(...b);
    return this;
  }

  text(s: string) {
    for (const ch of plain(s)) this.bytes.push(ch.charCodeAt(0));
    return this;
  }

  line(s = '') {
    return this.text(s).raw(0x0a);
  }

  lines(list: string[]) {
    list.forEach((l) => this.line(l));
    return this;
  }

  align(where: 'left' | 'center') {
    return this.raw(ESC, 0x61, where === 'center' ? 1 : 0);
  }

  bold(on: boolean) {
    return this.raw(ESC, 0x45, on ? 1 : 0);
  }

  /** 1 = normal, 2 = double width and height. */
  size(n: 1 | 2) {
    return this.raw(GS, 0x21, n === 2 ? 0x11 : 0x00);
  }

  rule(char = '-') {
    return this.line(char.repeat(LINE_WIDTH));
  }

  qr(data: string) {
    const payload = Array.from(plain(data)).map((c) => c.charCodeAt(0));
    const len = payload.length + 3;
    return this.raw(GS, 0x28, 0x6b, 4, 0, 0x31, 0x41, 0x32, 0) // model 2
      .raw(GS, 0x28, 0x6b, 3, 0, 0x31, 0x43, 6) // module size
      .raw(GS, 0x28, 0x6b, 3, 0, 0x31, 0x45, 0x31) // error correction M
      .raw(GS, 0x28, 0x6b, len & 0xff, len >> 8, 0x31, 0x50, 0x30, ...payload)
      .raw(GS, 0x28, 0x6b, 3, 0, 0x31, 0x51, 0x30); // print
  }

  build(): Uint8Array {
    return Uint8Array.from(this.bytes);
  }
}

function fulfilment(b: Builder, r: ReceiptData) {
  const f = r.fulfilment;
  b.rule();
  switch (f.kind) {
    case 'handed_over':
      b.bold(true).lines(cols('Handed over at counter:', f.at)).bold(false);
      break;
    case 'shipped': {
      if (f.ship_to) b.lines(cols('Ship to:', f.ship_to));
      const via = f.aggregator ? `${f.courier} (${f.aggregator})` : f.courier;
      b.bold(true).lines(wrap(`Shipped via ${via}`)).lines(cols('AWB:', f.awb)).bold(false);
      if (f.tracking_url) b.lines(wrap(`Track: ${f.tracking_url}`));
      break;
    }
    case 'local_delivery':
      if (f.ship_to) b.lines(cols('Deliver to:', f.ship_to));
      b.bold(true).lines(wrap(`Local delivery${f.rider ? ` by ${f.rider}` : ''}`)).bold(false);
      break;
    case 'pickup':
      b.bold(true).lines(cols('Delivery:', 'Collect from store')).bold(false);
      break;
    case 'pickup_ready':
      b.bold(true).lines(cols('Ready for pickup since:', f.at)).bold(false);
      break;
    case 'collected':
      b.bold(true).lines(cols('Collected:', f.at)).bold(false);
      break;
    default:
      if ('ship_to' in f && f.ship_to) b.lines(cols('Ship to:', f.ship_to));
      b.bold(true).lines(cols('Status:', 'To be shipped')).bold(false);
  }
}

function storeHeader(b: Builder, s: ReceiptData['store'], title: string) {
  b.align('center').bold(true).size(2).lines(wrap(s.name, LINE_WIDTH / 2)).size(1).bold(false);
  if (s.tagline) b.lines(wrap(s.tagline));
  s.address_lines.forEach((a) => b.lines(wrap(a)));
  if (s.phone) b.line(`Ph: ${s.phone}`);
  const contact = [s.email, s.website].filter(Boolean).join(' | ');
  if (contact) b.lines(wrap(contact));
  b.rule('=').bold(true).lines(wrap(title)).bold(false).align('left');
}

function receipt(b: Builder, r: ReceiptData) {
  storeHeader(b, r.store, r.title);

  b.lines(wrap(`${r.number_label}: ${r.number}`)).line(`Date: ${r.date}`);
  if (r.cashier || r.counter) b.lines(cols(r.cashier ? `Cashier: ${r.cashier}` : '', r.counter ? `Counter: ${r.counter}` : ''));
  if (r.customer.name || r.customer.phone) {
    b.lines(wrap(`Customer: ${r.customer.name}${r.customer.phone ? ` (${r.customer.phone})` : ''}`));
  }

  b.rule().bold(true).lines(cols('#  Item', 'Qty x Rate'.padEnd(16) + 'Amount'.padStart(10))).bold(false).rule();
  r.lines.forEach((l, i) => {
    const num = `${i + 1}.`.padEnd(3);
    wrap(l.name, LINE_WIDTH - 3).forEach((part, j) => b.line((j === 0 ? num : '   ') + part));
    if (l.list_rate) b.lines(wrap(`Was ${l.list_rate}, now ${l.rate}`, LINE_WIDTH - 3).map((part) => `   ${part}`));
    b.line(cols('', `${l.quantity} x ${l.rate}`.padEnd(16) + l.amount.padStart(10))[0]);
  });
  b.rule().line(`Items: ${r.item_count}   Qty: ${r.quantity_total}`).lines(cols('Subtotal', r.subtotal));
  r.adjustments.forEach((a) => b.lines(cols(a.label, a.amount)));
  b.rule('=').bold(true).size(2).lines(cols('TOTAL', `Rs ${r.total}`, LINE_WIDTH / 2)).size(1).bold(false).rule('=');
  if (r.savings) b.align('center').bold(true).line(`You saved Rs ${r.savings}`).bold(false).align('left');

  r.payments.forEach((p) => {
    b.lines(cols(p.label, p.amount));
    if (p.reference) b.lines(cols('  Ref', p.reference));
    if (p.cash_received !== undefined) b.lines(cols('  Cash received / Change', `${p.cash_received} / ${p.change_given ?? '0.00'}`));
  });
  if (r.balance_due) b.bold(true).lines(cols('Balance due', r.balance_due)).bold(false);
  if (r.advance_left) b.bold(true).lines(cols('Advance left for next bill', r.advance_left)).bold(false);

  const k = r.booking;
  if (k) {
    b.rule().align('center').bold(true);
    if (k.cancelled) {
      b.lines(wrap('BOOKING CANCELLED - ADVANCE NOT REFUNDABLE')).bold(false).align('left');
    } else {
      b.line('ADVANCE BOOKING').bold(false).align('left').lines(cols('Advance paid', k.advance));
      if (k.balance) b.bold(true).lines(cols('Balance due on', k.due_date)).bold(false);
      else b.lines(cols('Due date', k.due_date));
      if (k.note) b.lines(wrap(`Note: ${k.note}`));
      b.lines(wrap(k.terms));
    }
  }

  fulfilment(b, r);

  const p = r.photos;
  if (p) {
    b.rule().align('center').bold(true).line('PHOTO ITEMS');
    b.lines(
      wrap(
        p.ready_by
          ? `${p.ready_label}: ${p.ready_by}`
          : `Ready ${p.production_days} day${p.production_days === 1 ? '' : 's'} after photos are received`,
      ),
    ).bold(false);
    if (p.submitted) b.line('Photos received - thank you.');
    else {
      b.lines(wrap(`Scan to upload your ${p.photos_needed ? `${p.photos_needed} ` : ''}photos`));
      if (p.url) b.qr(p.url).line().lines(wrap(p.url));
      b.line(`Link valid till ${p.link_valid_until}`);
    }
    b.align('left');
  }

  b.rule().align('center');
  r.footer.policy_lines.forEach((l) => b.lines(wrap(l)));
  b.line().bold(true);
  r.footer.thanks_lines.forEach((l) => b.lines(wrap(l)));
  b.bold(false).align('left').rule('=');
}

/** The customer's proof of an open advance. */
function advanceSlip(b: Builder, a: AdvanceSlip) {
  storeHeader(b, a.store, 'ADVANCE SLIP');
  b.line(`Advance No: ${a.number}`).line(`Date: ${a.date}`);
  if (a.counter) b.line(`Counter: ${a.counter}`);
  b.lines(wrap(`Customer: ${a.customer.name}${a.customer.phone ? ` (${a.customer.phone})` : ''}`));
  b.rule('=').bold(true).size(2).lines(cols('ADVANCE', `Rs ${a.amount}`, LINE_WIDTH / 2)).size(1).bold(false).rule('=');
  b.lines(cols('Paid by', a.paid_by));
  if (a.reference) b.lines(cols('  Ref', a.reference));
  if (a.used) b.lines(cols('Used so far', a.used)).bold(true).lines(cols('Left', a.remaining)).bold(false);
  b.lines(cols('Choose products by', a.expected_date));
  if (a.note) b.lines(wrap(`Note: ${a.note}`));
  b.rule().lines(wrap(a.terms)).lines(wrap('Please bring this slip when you visit.')).rule('=');
}

function toPaper(print: (b: Builder, endPage: () => void) => void): Uint8Array {
  const b = new Builder();
  b.raw(ESC, 0x40); // initialise
  b.raw(ESC, 0x74, 0); // code page PC437 (plain ASCII is all we send)
  print(b, () => {
    b.raw(ESC, 0x64, 4); // feed past the tear bar
    b.raw(GS, 0x56, 0x42, 0); // partial cut, if the printer has a cutter
  });
  return b.build();
}

/** One or more receipts, each followed by a feed and a cut. */
export function receiptEscPos(receipts: ReceiptData[]): Uint8Array {
  return toPaper((b, endPage) =>
    receipts.forEach((r) => {
      receipt(b, r);
      endPage();
    }),
  );
}

export function advanceSlipEscPos(slip: AdvanceSlip): Uint8Array {
  return toPaper((b, endPage) => {
    advanceSlip(b, slip);
    endPage();
  });
}

/** Base64 for handing the bytes to the Android app. */
export function toBase64(bytes: Uint8Array): string {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
