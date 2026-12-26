import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { CartPanel } from '@/components/pos/CartPanel';
import {
  EMPTY_ADDRESS,
  FulfilmentPanel,
  missingCourierFields,
  type CourierAddress,
  type FulfilmentChoice,
} from '@/components/pos/FulfilmentPanel';
import { PaymentStage } from '@/components/pos/PaymentStage';
import { CatalogueGrid } from '@/components/pos/CatalogueGrid';
import { CameraScanner } from '@/components/pos/CameraScanner';
import { CloseShiftDialog } from '@/components/pos/CloseShiftDialog';
import { CustomersDialog } from '@/components/pos/CustomersDialog';
import { DiscountDialog } from '@/components/pos/DiscountDialog';
import { PosLogout } from '@/components/pos/PosLogout';
import { ExpenseDialog } from '@/components/pos/ExpenseDialog';
import { PosOrdersDialog } from '@/components/pos/PosOrdersDialog';
import { QuickAddDialog } from '@/components/pos/QuickAddDialog';
import { CustomerPanel, type CounterCustomer } from '@/components/pos/CustomerPanel';
import { ShiftGate } from '@/components/pos/ShiftGate';
import { HamperTill } from '@/components/pos/HamperTill';
import { BookingsDialog } from '@/components/pos/BookingsDialog';
import { HeldBillsDialog } from '@/components/pos/HeldBillsDialog';
import { HoldBillDialog } from '@/components/pos/HoldBillDialog';
import { LineEditDialog } from '@/components/pos/LineEditDialog';
import { PrinterDialog } from '@/components/pos/PrinterDialog';
import { useBranding } from '@/hooks/useBranding';
import { CHOOSE_PRINTER_EVENT, getPrinter, nativePrintAvailable } from '@/lib/receipt/nativePrinter';
import { scanBeep, useBarcodeScanner } from '@/hooks/useBarcodeScanner';
import { entrySaving, newKey, prepareCart, usePosCart } from '@/hooks/usePosCart';
import { usePosShift } from '@/hooks/usePosShift';
import posService, {
  STAFF_PRICE_CEILING_PCT,
  quickItemToRow,
  type CatalogueRow,
  type DiscountApproval,
  type HeldBill,
  type HeldBillData,
  type PosAdvance,
  type PosOrder,
} from '@/services/api/pos';
import hamperService, { type HamperTemplate } from '@/services/api/hampers';
import settingsService from '@/services/api/settings';

/** Codes we print on labels: 8 digits. Anything else in the box is a search. */
const LOOKS_LIKE_BARCODE = /^\d{6,}$/;

const customerFromAdvance = (a: PosAdvance): CounterCustomer => ({
  name: a.contact_name,
  phone: a.contact_phone,
  email: a.contact_email,
  createAccount: false,
  dateOfBirth: '',
  anniversaryDate: '',
});

type ScanNotice = { kind: 'ok' | 'error'; text: string; at: number };

/**
 * The counter.
 *
 * One screen with panels rather than pages: at a stall, every navigation is a
 * tap that isn't selling. The shift gate is the only thing that comes before it,
 * because a sale without a shift is cash nobody can reconcile.
 *
 * F1/F2 — catalogue, cart and sale creation. Taking payment (F4), the customer
 * panel (F5) and the receipt (F6) land next; the backend for all three is
 * already in place.
 */
export function PosPage() {
  const { terminals, terminalId, chooseTerminal, shift, loading, error, refresh, openShift } =
    usePosShift();
  const cart = usePosCart();
  // A photo piece is printed after the sale: it can't be handed over at the counter.
  const cartNeedsPhotos = cart.entries.some((e) => Boolean(e.row.needs_photos));
  // Same source as the storefront navbar: Settings → Branding → Brand Logo URL.
  // The name was hard-coded here, so renaming the shop or changing the logo left
  // the till showing the old one.
  const branding = useBranding();

  const [creating, setCreating] = useState(false);
  const [orderError, setOrderError] = useState('');
  const [order, setOrder] = useState<PosOrder | null>(null);
  const [customer, setCustomer] = useState<CounterCustomer | null>(null);
  const [resuming, setResuming] = useState(true);
  const [closingShift, setClosingShift] = useState(false);
  // Handed over at the counter (default) or sent by courier to an address.
  const [fulfilment, setFulfilment] = useState<FulfilmentChoice>('carry_away');
  useEffect(() => {
    // Adding a photo piece moves the sale off "Handed over" by itself.
    if (cartNeedsPhotos && fulfilment === 'carry_away') setFulfilment('pickup');
  }, [cartNeedsPhotos, fulfilment]);
  const [courierAddress, setCourierAddress] = useState<CourierAddress>(EMPTY_ADDRESS);
  const resetDelivery = () => {
    setFulfilment('carry_away');
    setCourierAddress(EMPTY_ADDRESS);
  };
  const [scanNotice, setScanNotice] = useState<ScanNotice | null>(null);
  const [cameraOpen, setCameraOpen] = useState(false);
  // Barcode-less pieces: the dialog (with the search text as a starting name),
  // and a counter that makes the grid re-read so the new item shows up.
  const [quickAddName, setQuickAddName] = useState<string | null>(null);
  const [catalogueRefresh, setCatalogueRefresh] = useState(0);
  const [expensesOpen, setExpensesOpen] = useState(false);
  const [ordersOpen, setOrdersOpen] = useState(false);
  const [bookingsOpen, setBookingsOpen] = useState(false);
  // An open advance to take off this bill (the customer is choosing now). Only
  // the id is kept across a reload; what is left on it is read from the server.
  const [advance, setAdvance] = useState<PosAdvance | null>(null);
  const attachAdvance = useCallback(async (id: string) => {
    const found = await posService.advance(id);
    setAdvance(Number(found.remaining) > 0 ? found : null);
    return found;
  }, []);
  useEffect(() => {
    const stored = sessionStorage.getItem('pos_active_advance');
    // A sale already on the payment screen brings its own advance back.
    if (!stored) return;
    if (sessionStorage.getItem('pos_active_order')) {
      sessionStorage.removeItem('pos_active_advance');
      return;
    }
    attachAdvance(stored)
      .then((a) => {
        if (Number(a.remaining) > 0) setCustomer((now) => now || customerFromAdvance(a));
      })
      .catch(() => {
        setScanNotice({ kind: 'error', text: "Could not reload the customer's advance. Choose it again in Bookings.", at: Date.now() });
      });
  }, [attachAdvance]);
  const advanceId = advance?.id;
  const advanceSeen = useRef(false);
  useEffect(() => {
    // Not on the first render: that would forget the id before it is read back.
    if (advanceId) sessionStorage.setItem('pos_active_advance', advanceId);
    else if (advanceSeen.current) sessionStorage.removeItem('pos_active_advance');
    advanceSeen.current = advanceSeen.current || Boolean(advanceId);
  }, [advanceId]);
  // Bills put aside while another customer is served; shared by every till.
  const [heldOpen, setHeldOpen] = useState(false);
  const [holding, setHolding] = useState(false);
  const [discounting, setDiscounting] = useState(false);
  // A manager's login for a discount past the staff limit. In memory only, and
  // dropped as soon as the sale is created, held or cleared.
  const [approval, setApproval] = useState<DiscountApproval | null>(null);
  // The customer search; a key opens straight on that person's purchases.
  const [customersKey, setCustomersKey] = useState<string | null>(null);
  const [heldCount, setHeldCount] = useState(0);
  // Android app: this phone's receipt printer (Bluetooth / Wi-Fi). Opened from
  // the header, or by a print that has no printer chosen yet.
  const canPrintDirect = nativePrintAvailable();
  const [printerOpen, setPrinterOpen] = useState(false);
  const [printerName, setPrinterName] = useState(() => getPrinter()?.name || '');
  useEffect(() => {
    const open = () => setPrinterOpen(true);
    window.addEventListener(CHOOSE_PRINTER_EVENT, open);
    return () => window.removeEventListener(CHOOSE_PRINTER_EVENT, open);
  }, []);
  // The cart line being edited (price for this sale / switch variant / edit product).
  const [editingVariantId, setEditingVariantId] = useState<string | null>(null);
  const editingEntry = editingVariantId ? cart.entries.find((e) => e.row.variant_id === editingVariantId) || null : null;
  // Admins may set a price past the staff limit; the server enforces it either way.
  const isAdmin = (() => {
    try {
      return JSON.parse(localStorage.getItem('auth_user') || '{}')?.role === 'admin';
    } catch {
      return false;
    }
  })();
  // Phones show one panel at a time — products or the cart — with tabs to
  // switch. Stacking both in one fixed-height screen left the product panel
  // with no height once the on-screen keyboard opened, so the search box
  // disappeared the moment it was tapped.
  const [mobileView, setMobileView] = useState<'products' | 'cart'>('products');

  // Hamper boxes the counter can sell — only while hampers are switched on in
  // Settings (staff accounts see every box through the API regardless).
  const [hamperTemplates, setHamperTemplates] = useState<HamperTemplate[]>([]);
  // The hamper that scans and taps currently go into; null = loose items.
  const [activeHamperKey, setActiveHamperKey] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const settings = await settingsService.getPublic();
        const on = settings?.data?.hampers_enabled;
        if (!(on === true || on === 'true')) return;
        const templates = await hamperService.list();
        if (active) setHamperTemplates(templates.filter((t) => t.is_active && t.box?.is_active !== false));
      } catch {
        // No hampers on the till is better than a till that won't load.
      }
    })();
    return () => {
      active = false;
    };
  }, []);
  useEffect(() => {
    if (activeHamperKey && !cart.hampers.some((h) => h.key === activeHamperKey)) setActiveHamperKey(null);
  }, [activeHamperKey, cart.hampers]);

  /**
   * An in-progress sale must survive a reload.
   *
   * This is the half that actually matters. A created order has stock reserved
   * against it and may already hold cash; if a refresh loses the reference, the
   * till shows an empty cart as though nothing happened while a real order sits
   * open in the database. Only the id is kept — every figure is re-read from the
   * server on resume.
   */
  useEffect(() => {
    let active = true;
    const stored = sessionStorage.getItem('pos_active_order');
    if (!stored) {
      setResuming(false);
      return;
    }

    (async () => {
      try {
        const state = await posService.paymentState(stored);
        if (!active) return;
        if (Number(state.balance_due) > 0) {
          setOrder({
            order_id: stored,
            order_number: state.order_number,
            // Re-read, not guessed: the payment screen shows this breakdown to
            // a customer, and a resumed sale that had a discount on it must not
            // come back looking like it never did.
            subtotal: state.subtotal,
            discount_amount: state.discount_amount,
            grand_total: state.grand_total,
            fulfilment_type: state.fulfilment_type || 'carry_away',
          });
          if (state.fulfilment_type === 'ship') {
            const a = (state.shipping_address || {}) as Record<string, string>;
            setFulfilment('ship');
            setCourierAddress({
              full_name: a.full_name || '',
              phone: a.phone || '',
              line1: a.line1 || a.address_line1 || '',
              line2: a.line2 || a.address_line2 || '',
              city: a.city || '',
              state: a.state || '',
              pincode: a.pincode || a.postal_code || '',
            });
          } else if (state.fulfilment_type === 'pickup') {
            setFulfilment('pickup');
          }
          // Who the sale is for comes back too. A resumed order that shows no
          // name reads as a different sale to the person holding the tablet.
          if (state.contact_phone || state.contact_name) {
            setCustomer({
              name: state.contact_name,
              phone: state.contact_phone,
              email: state.contact_email,
              createAccount: Boolean(state.contact_email),
              dateOfBirth: state.contact_date_of_birth || '',
              anniversaryDate: state.contact_anniversary_date || '',
            });
          }
        } else {
          // Settled while the tab was away — nothing left to collect.
          sessionStorage.removeItem('pos_active_order');
        }
      } catch {
        sessionStorage.removeItem('pos_active_order');
      } finally {
        if (active) setResuming(false);
      }
    })();

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (order) sessionStorage.setItem('pos_active_order', order.order_id);
    else sessionStorage.removeItem('pos_active_order');
  }, [order]);

  // Loose lines and hamper contents share stock, so both count here.
  const inCart = cart.unitsInCart;

  /**
   * A scan: look the code up, then add it exactly as a tap on its tile would.
   *
   * Same stock rule as the tiles — a piece the system shows as sold out can't
   * be added, because the server would refuse the sale anyway and it is
   * better to find out at the first beep than at the payment screen. Resolves
   * true when the code matched a product (so the search box can clear), false
   * when it matched nothing.
   */
  const addToCart = cart.add;
  const addToHamper = cart.addToHamper;

  /**
   * One piece onto the bill: into the open hamper if there is one, else loose.
   * Returns the notice to show (null = say nothing, as a tile tap normally does).
   */
  const placeRow = useCallback(
    (row: CatalogueRow, label: string): ScanNotice | null => {
      if (activeHamperKey) {
        const result = addToHamper(activeHamperKey, row);
        return result.ok
          ? { kind: 'ok', text: `Packed ${label} into the hamper`, at: Date.now() }
          : { kind: 'error', text: result.reason || `${label} does not fit this hamper.`, at: Date.now() };
      }
      addToCart(row);
      return null;
    },
    [activeHamperKey, addToCart, addToHamper],
  );

  const handleScan = useCallback(
    async (code: string): Promise<boolean> => {
      const notify = (kind: ScanNotice['kind'], text: string) => {
        scanBeep(kind);
        setScanNotice({ kind, text, at: Date.now() });
      };

      let row: CatalogueRow;
      try {
        row = await posService.scan(code);
      } catch (err) {
        const response = (err as { response?: { status?: number; data?: { detail?: string } } })?.response;
        const status = response?.status;
        const detail = response?.data?.detail;
        if (status === 404) {
          // Plain words + Enter in the search box are a search, not a scan:
          // the results are already on screen, so stay quiet.
          if (LOOKS_LIKE_BARCODE.test(code)) notify('error', detail || `No product has the code ${code}.`);
          return false;
        }
        notify('error', detail || 'Could not look up that code — check the connection and scan again.');
        return status === 409; // matched, but needs a choice from the grid
      }

      const label = [row.product_name, row.variant_name].filter(Boolean).join(' · ');
      const taken = inCart[row.variant_id] || 0;
      if (row.track_inventory && taken >= row.stock) {
        notify(
          'error',
          row.stock <= 0
            ? `${label} shows 0 in stock. Receive it in Inventory before selling.`
            : `Only ${row.stock} of ${label} in stock — all are already in the cart.`,
        );
        return true;
      }
      const placed = placeRow(row, label);
      if (placed) notify(placed.kind, placed.text);
      else notify('ok', `Added ${label} — ₹${Number(row.price).toLocaleString('en-IN')}`);
      return true;
    },
    [placeRow, inCart],
  );

  /** A tile tap: same routing as a scan, quiet unless a hamper refused it. */
  const handleTileAdd = useCallback(
    (row: CatalogueRow) => {
      const label = [row.product_name, row.variant_name].filter(Boolean).join(' · ');
      const placed = placeRow(row, label);
      if (placed) {
        scanBeep(placed.kind);
        setScanNotice(placed);
      }
    },
    [placeRow],
  );

  // Scans while nothing is focused (after tapping a tile, say). Off once a
  // sale exists: the counter is collecting money then, not adding pieces.
  useBarcodeScanner({ onScan: (code) => void handleScan(code), enabled: !order && Boolean(shift) });

  useEffect(() => {
    if (!scanNotice) return;
    const timer = window.setTimeout(() => setScanNotice(null), scanNotice.kind === 'ok' ? 2500 : 5000);
    return () => window.clearTimeout(timer);
  }, [scanNotice]);

  // Past the staff limit without a manager: the server would refuse the sale.
  const pastLimit = (off: number, from: number) => from > 0 && (off / from) * 100 > STAFF_PRICE_CEILING_PCT + 0.004;
  const needsApproval =
    !isAdmin &&
    !approval &&
    (cart.entries.some((e) => pastLimit(entrySaving(e), Number(e.row.price) * e.quantity)) ||
      pastLimit(cart.billOff, cart.billBase));
  /** What the cart comes to after every discount. */
  const cartTotal = cart.indicativeSubtotal - cart.billOff;

  const createSale = async () => {
    if (!shift) return;
    if (fulfilment === 'carry_away' && cartNeedsPhotos) {
      setOrderError('This sale has a photo item, which is printed later. Choose Collect later or Courier.');
      return;
    }
    if (fulfilment === 'pickup' && (!customer?.name || (customer?.phone || '').replace(/\D/g, '').length < 10)) {
      setOrderError("Collect later needs the customer's name and 10-digit phone — add them in Customer.");
      return;
    }
    if (fulfilment === 'ship') {
      const missing = missingCourierFields(courierAddress);
      if (missing.length) {
        setOrderError(`Courier needs a complete address: ${missing.join(', ')}.`);
        return;
      }
    }
    if (needsApproval) {
      setDiscounting(true);
      return;
    }
    setCreating(true);
    setOrderError('');
    try {
      if (cart.emptyHamper) {
        setOrderError(`The ${cart.emptyHamper.template.name} is empty — pack a piece into it or remove it.`);
        setCreating(false);
        return;
      }
      const created = await posService.createOrder({
        items: cart.lines,
        ...(cart.hamperLines.length ? { hampers: cart.hamperLines } : {}),
        shift: shift.id,
        fulfilment_type: fulfilment,
        shipping_address:
          fulfilment === 'ship' ? { ...courierAddress, country: 'India' } : undefined,
        contact_name: customer?.name || '',
        contact_phone: customer?.phone || '',
        // The email always goes on the order. A receipt is transactional and
        // needs somewhere to send it, and dropping the address because the
        // account box was unticked left the sale with no way to reach the
        // customer at all. Whether they wanted a login is a separate answer,
        // sent separately, and honoured after settlement.
        contact_email: customer?.email || '',
        // Optional. null rather than '' when unset — DRF reads an empty string
        // as a malformed date rather than as "no value given".
        date_of_birth: customer?.dateOfBirth || null,
        anniversary_date: customer?.anniversaryDate || null,
        create_account: Boolean(customer?.createAccount && customer?.email),
        ...(cart.billDiscount && cart.billOff > 0
          ? {
              bill_discount: cart.billDiscount.percent
                ? cart.billDiscount
                : { amount: cart.billOff.toFixed(2), reason: cart.billDiscount.reason },
            }
          : {}),
        ...(advance ? { advance: advance.id } : {}),
        ...(approval ?? {}),
      });
      setOrder(created);
      setApproval(null);
      setActiveHamperKey(null);
      // The cart is deliberately kept until the sale is settled or abandoned:
      // it is what "back to cart" restores, and re-typing a five-line sale
      // because a customer added one more pair is the kind of friction that
      // makes staff stop using the till.
      void refresh();
    } catch (err: any) {
      // Stock that sold online mid-sale surfaces here. Say so plainly rather
      // than leaving staff to guess why the button did nothing.
      setOrderError(
        err?.response?.data?.detail ||
          err?.response?.data?.message ||
          'Could not create the sale.',
      );
    } finally {
      setCreating(false);
    }
  };

  const shiftOpen = Boolean(shift);
  const refreshHeld = useCallback(async () => {
    try {
      setHeldCount((await posService.heldBills()).length);
    } catch {
      // The count is a convenience; the list itself reports errors.
    }
  }, []);
  useEffect(() => {
    if (!shiftOpen) return;
    // Another till may hold or open a bill, so look again now and then.
    const check = () => {
      if (document.visibilityState === 'visible') void refreshHeld();
    };
    check();
    const timer = window.setInterval(check, 30000);
    document.addEventListener('visibilitychange', check);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', check);
    };
  }, [shiftOpen, refreshHeld]);

  // The same bill keeps its id until it is saved, so tapping again after a
  // dropped connection can't hold it twice. A changed bill gets a new id: the
  // server ignores a repeat, and must never ignore the change. Same for opening.
  const pendingHold = useRef({ id: '', content: '' });
  const claimKeys = useRef<Record<string, string>>({});

  /** Empty the till for the next customer. */
  const resetTill = () => {
    setOrder(null);
    setCustomer(null);
    setAdvance(null);
    resetDelivery();
    cart.clear();
    setActiveHamperKey(null);
    setDiscounting(false);
    setApproval(null);
    setEditingVariantId(null);
    setOrderError('');
    setMobileView('products');
  };

  /** Save lines as a held bill, with this sale's customer and delivery choice. */
  const saveHeld = async (
    label: string,
    lines: HeldBillData['lines'],
    hampers: HeldBillData['hampers'],
    subtotal: number,
  ) => {
    const bill = {
      label: (label || customer?.name || customer?.phone || '').slice(0, 80),
      subtotal: subtotal.toFixed(2),
      terminal: terminalId || null,
      data: {
        lines,
        hampers,
        customer,
        fulfilment,
        address: fulfilment === 'ship' ? courierAddress : null,
        bill_discount: cart.billDiscount,
      },
    };
    const content = JSON.stringify(bill);
    if (pendingHold.current.content !== content) pendingHold.current = { id: newKey(), content };
    await posService.holdBill({ id: pendingHold.current.id, ...bill });
    pendingHold.current = { id: '', content: '' };
  };

  const holdCart = async (label: string) => {
    await saveHeld(label, cart.lines, cart.hamperLines, cartTotal);
    resetTill();
    setHolding(false);
    setScanNotice({ kind: 'ok', text: 'Bill held. Open it again from Held bills.', at: Date.now() });
    void refreshHeld();
  };

  const openHeld = async (bill: HeldBill) => {
    // Read everything first: if this fails, nothing has moved.
    const prepared = await prepareCart(bill.data.lines, bill.data.hampers);
    if (cart.itemCount) {
      await saveHeld('', cart.lines, cart.hamperLines, cartTotal);
      resetTill();
    }
    claimKeys.current[bill.id] = claimKeys.current[bill.id] || newKey();
    await posService.openHeldBill(bill.id, claimKeys.current[bill.id]);
    resetTill();
    cart.load(prepared, bill.data.bill_discount || null);
    setCustomer(bill.data.customer);
    setFulfilment(bill.data.fulfilment);
    setCourierAddress(bill.data.address || EMPTY_ADDRESS);
    setMobileView('cart');
    setHeldOpen(false);
  };

  /** Put an existing order back on the payment screen (a part-paid sale). */
  const openPartPaid = async (orderId: string) => {
    const state = await posService.paymentState(orderId);
    if (cart.itemCount) await saveHeld('', cart.lines, cart.hamperLines, cartTotal);
    resetTill();
    setOrder({
      order_id: orderId,
      order_number: state.order_number,
      subtotal: state.subtotal,
      discount_amount: state.discount_amount,
      grand_total: state.grand_total,
      fulfilment_type: state.fulfilment_type || 'carry_away',
    });
    if (state.contact_phone || state.contact_name) {
      setCustomer({
        name: state.contact_name,
        phone: state.contact_phone,
        email: state.contact_email,
        createAccount: Boolean(state.contact_email),
        dateOfBirth: state.contact_date_of_birth || '',
        anniversaryDate: state.contact_anniversary_date || '',
      });
    }
    setHeldOpen(false);
  };

  if (loading || resuming || cart.restoring) {
    return <p className="p-10 text-center text-sm text-muted-foreground">Loading counter…</p>;
  }

  if (!shift) {
    return (
      <div className="relative">
        <div className="absolute right-3 top-3 z-10">
          <PosLogout cartCount={cart.itemCount} shiftOpen={false} saleOnScreen={false} onSaveCart={() => holdCart('')} />
        </div>
        <ShiftGate
          terminals={terminals}
          terminalId={terminalId}
          onChooseTerminal={chooseTerminal}
          onOpenShift={openShift}
          error={error}
        />
      </div>
    );
  }

  return (
    // dvh, not vh: on phones 100vh is taller than the visible screen (it
    // ignores the browser's address bar), which pushed the bottom off screen.
    // overflow-x-hidden + min-w-0 children: nothing in the till may be wider
    // than the phone. One wide row makes the phone's browser widen the whole
    // page, and every screen (till, Orders, payment) then runs off the edge.
    <div className="flex h-dvh w-full flex-col overflow-x-hidden">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-border bg-card px-3 py-2 md:px-4 md:py-3 lg:flex-nowrap lg:gap-4">
        {/* The configured logo, falling back to the brand name as text. The
            fallback matters: a counter that renders a broken-image icon because
            the media file moved is worse than one that just says the name. */}
        {branding.logoUrl ? (
          <img
            src={branding.logoUrl}
            alt={branding.brandName}
            className="h-8 w-auto shrink-0 object-contain"
          />
        ) : (
          <span className="shrink-0 font-semibold">{branding.brandName}</span>
        )}
        <span className="hidden border-l border-border pl-4 font-mono text-[11px] text-muted-foreground sm:inline">
          {shift.terminal_code} · shift open
        </span>
        <Link
          to="/admin/dashboard"
          className="rounded-md border border-border px-2 py-1 text-[11px] font-semibold text-muted-foreground"
        >
          ← Admin
        </Link>
        <span className="ml-auto min-w-0 lg:order-last lg:ml-0">
          <PosLogout
            cartCount={cart.itemCount}
            shiftOpen
            saleOnScreen={Boolean(order)}
            onSaveCart={() => holdCart('')}
          />
        </span>
        {/* On a phone the buttons get their own row, which scrolls sideways if
            it still doesn't fit; on a wide screen (laptop) they sit on the right. */}
        <span className="order-last -mx-3 flex w-[calc(100%+1.5rem)] min-w-0 items-center gap-2 overflow-x-auto px-3 text-xs text-muted-foreground tabular-nums md:-mx-4 md:w-[calc(100%+2rem)] md:px-4 lg:order-none lg:mx-0 lg:ml-auto lg:w-auto lg:gap-4 lg:overflow-visible lg:px-0 [&>*]:shrink-0">
          <span className="hidden sm:inline">Drawer: ₹{Number(shift.expected_cash_now).toLocaleString('en-IN')}</span>
          {shift.part_paid_orders.length > 0 && (
            <span className="rounded-full bg-amber-500/10 px-3 py-1 font-semibold text-amber-600">
              {shift.part_paid_orders.length} part-paid
            </span>
          )}
          {/*
            Ending the day is a counter action, so it lives on the counter. The
            button is disabled mid-sale rather than hidden: an order with stock
            reserved and possibly cash against it must be finished or voided
            before the drawer is counted, and a hidden control just sends staff
            looking for it.
          */}
          <button
            type="button"
            onClick={() => setHeldOpen(true)}
            title="Bills put aside while you serve someone else"
            className={`rounded-md border px-2.5 py-1 text-[11px] font-semibold ${heldCount ? 'border-amber-400 bg-amber-50 text-amber-800' : 'border-border text-foreground'}`}
          >
            Held bills{heldCount ? ` (${heldCount})` : ''}
          </button>
          <button
            type="button"
            onClick={() => setCustomersKey('')}
            title="Find a customer and see what they bought"
            className="rounded-md border border-border px-2.5 py-1 text-[11px] font-semibold text-foreground"
          >
            Customers
          </button>
          <button
            type="button"
            onClick={() => setOrdersOpen(true)}
            title="Today's sales — reprint a receipt or open the invoice"
            className="rounded-md border border-border px-2.5 py-1 text-[11px] font-semibold text-foreground"
          >
            Orders
          </button>
          {canPrintDirect && (
            <button
              type="button"
              onClick={() => setPrinterOpen(true)}
              title={printerName ? `Receipt printer: ${printerName}` : 'Choose the receipt printer for this phone'}
              className={`rounded-md border px-2.5 py-1 text-[11px] font-semibold ${printerName ? 'border-border text-foreground' : 'border-amber-400 bg-amber-50 text-amber-800'}`}
            >
              {printerName ? 'Printer' : 'Set printer'}
            </button>
          )}
          <button
            type="button"
            onClick={() => setBookingsOpen(true)}
            title="Advance bookings — collect a balance or cancel"
            className="rounded-md border border-border px-2.5 py-1 text-[11px] font-semibold text-foreground"
          >
            Bookings
          </button>
          <button
            type="button"
            onClick={() => setExpensesOpen(true)}
            title="Record money spent — cash from the drawer, or UPI"
            className="rounded-md border border-border px-2.5 py-1 text-[11px] font-semibold text-foreground"
          >
            Expense
          </button>
          <button
            type="button"
            onClick={() => setClosingShift(true)}
            disabled={Boolean(order)}
            title={order ? 'Finish or void the open sale first' : 'Count the drawer and end the shift'}
            className="rounded-md border border-border px-2.5 py-1 text-[11px] font-semibold text-foreground disabled:opacity-40"
          >
            Close shift
          </button>
        </span>
      </header>

      {heldOpen && (
        <HeldBillsDialog
          onClose={() => setHeldOpen(false)}
          cartInUse={!order && cart.itemCount > 0}
          blockedReason={order ? 'Finish the sale on screen, or put it aside there, before opening another.' : ''}
          onOpenBill={openHeld}
          onOpenSale={(sale) => openPartPaid(sale.id)}
          onChanged={() => {
            void refreshHeld();
            void refresh();
          }}
        />
      )}

      {discounting && !order && cart.itemCount > 0 && (
        <DiscountDialog
          entries={cart.entries}
          billBase={cart.billBase}
          billDiscount={cart.billDiscount}
          billOff={cart.billOff}
          isAdmin={isAdmin}
          needsApproval={needsApproval}
          onClose={() => setDiscounting(false)}
          onItems={(overrides) => {
            cart.setLinePrices(overrides);
            setOrderError('');
          }}
          onBill={(discount) => {
            cart.setBillDiscount(discount);
            setOrderError('');
          }}
          onApproved={setApproval}
        />
      )}

      {customersKey !== null && (
        <CustomersDialog
          initialKey={customersKey}
          onClose={() => setCustomersKey(null)}
          onAttach={
            order
              ? undefined
              : (person) => {
                  setCustomer({
                    id: person.account_id || undefined,
                    name: person.name === 'No name' ? '' : person.name,
                    phone: person.phone.replace(/\D/g, '').slice(-10),
                    email: person.email,
                    // Finding someone is not them asking for an account.
                    createAccount: false,
                    existing: Boolean(person.account_id),
                    orders: person.orders,
                    dateOfBirth: person.date_of_birth || '',
                    anniversaryDate: person.anniversary_date || '',
                  });
                  setCustomersKey(null);
                }
          }
        />
      )}

      {holding && !order && (
        <HoldBillDialog
          defaultLabel={customer?.name}
          onClose={() => setHolding(false)}
          onHold={holdCart}
        />
      )}

      {ordersOpen && <PosOrdersDialog onClose={() => setOrdersOpen(false)} />}

      {printerOpen && (
        <PrinterDialog
          onClose={() => {
            setPrinterOpen(false);
            setPrinterName(getPrinter()?.name || '');
          }}
        />
      )}

      {editingEntry && !order && (
        <LineEditDialog
          entry={editingEntry}
          isAdmin={isAdmin}
          unitsInCart={inCart}
          onClose={() => setEditingVariantId(null)}
          onSetPrice={(override) => {
            cart.setLinePrice(editingEntry.row.variant_id, override);
            setOrderError('');
          }}
          onSwitch={(row) => {
            cart.switchVariant(editingEntry.row.variant_id, row);
            setScanNotice({ kind: 'ok', text: `Switched to ${[row.product_name, row.variant_name].filter(Boolean).join(' · ')}`, at: Date.now() });
          }}
          onProductSaved={(row) => {
            cart.refreshRow(row);
            setCatalogueRefresh((n) => n + 1);
            setScanNotice({ kind: 'ok', text: `Saved ${row.product_name}`, at: Date.now() });
          }}
        />
      )}

      {bookingsOpen && (
        <BookingsDialog
          onClose={() => setBookingsOpen(false)}
          collectDisabledReason={
            order
              ? 'Finish the sale on screen first.'
              : cart.entries.length || cart.hampers.length
                ? 'Clear or finish the cart first — collecting a balance uses the payment screen.'
                : ''
          }
          shiftId={shift.id}
          customer={customer}
          chooseDisabledReason={order ? 'Finish the sale on screen first.' : ''}
          onChooseProducts={(chosen) => {
            setAdvance(chosen);
            setCustomer((now) =>
              now && now.phone.endsWith(chosen.contact_phone) ? now : customerFromAdvance(chosen),
            );
            setBookingsOpen(false);
            setOrderError('');
            setMobileView('products');
            setScanNotice({
              kind: 'ok',
              text: `Choose products for ${chosen.contact_name}. The advance comes off the bill.`,
              at: Date.now(),
            });
          }}
          onChanged={() => {
            void refresh();
            // It may be the one on this bill that was just cancelled.
            if (advance) void attachAdvance(advance.id).catch(() => undefined);
          }}
          onCollect={(booking) => {
            setBookingsOpen(false);
            setAdvance(null);
            void (async () => {
              try {
                const state = await posService.paymentState(booking.order_id);
                setOrder({
                  order_id: booking.order_id,
                  order_number: state.order_number,
                  subtotal: state.subtotal,
                  discount_amount: state.discount_amount,
                  grand_total: state.grand_total,
                  fulfilment_type: state.fulfilment_type || 'carry_away',
                });
                if (state.contact_phone || state.contact_name) {
                  setCustomer({
                    name: state.contact_name,
                    phone: state.contact_phone,
                    email: state.contact_email,
                    createAccount: Boolean(state.contact_email),
                    dateOfBirth: state.contact_date_of_birth || '',
                    anniversaryDate: state.contact_anniversary_date || '',
                  });
                }
              } catch {
                setScanNotice({ kind: 'error', text: 'Could not open that booking — check the connection.', at: Date.now() });
              }
            })();
          }}
        />
      )}

      {expensesOpen && (
        <ExpenseDialog
          shiftId={shift.id}
          onClose={() => setExpensesOpen(false)}
          onChanged={() => void refresh()}
        />
      )}

      {quickAddName !== null && !order && (
        <QuickAddDialog
          initialName={quickAddName}
          onClose={() => setQuickAddName(null)}
          onSaved={(item) => {
            setQuickAddName(null);
            cart.add(quickItemToRow(item));
            setCatalogueRefresh((n) => n + 1);
            setScanNotice({
              kind: 'ok',
              text: `Added ${item.name} — ₹${Number(item.price).toLocaleString('en-IN')}`,
              at: Date.now(),
            });
          }}
        />
      )}

      {closingShift && (
        <CloseShiftDialog
          shiftId={shift.id}
          heldBills={heldCount}
          onCancel={() => setClosingShift(false)}
          onClosed={() => {
            setClosingShift(false);
            setOrder(null);
            setCustomer(null);
            setAdvance(null);
            resetDelivery();
            cart.clear();
            sessionStorage.removeItem('pos_active_order');
            // No shift means the gate takes over — the till is closed until
            // someone opens the next one with a counted float.
            void refresh();
          }}
        />
      )}

      {order ? (
        // Once a sale exists the counter has one job: collect the money. The
        // catalogue is deliberately out of the way — a half-finished sale sitting
        // behind a product grid is how part-paid orders get forgotten.
        <div className="flex-1 overflow-y-auto bg-muted/20">
          <PaymentStage
            order={order}
            shiftId={shift.id}
            customerPhone={customer?.phone}
            customerName={customer?.name}
            keepsDiscount={Boolean(cart.billDiscount)}
            onHold={async (label, lines, hampers, subtotal) => {
              const keep = hampers.flatMap((h) =>
                h.template_id ? [{ template_id: h.template_id, gift_message: h.gift_message, items: h.items }] : [],
              );
              try {
                await saveHeld(label, lines, keep, subtotal - cart.billOff);
              } catch {
                // The order is already cancelled: put its pieces back on the
                // till rather than lose them.
                setOrder(null);
                void cart.replaceFromLines(lines, hampers);
                setOrderError('The bill could not be held, so it is back in the cart. Tap Hold bill to try again.');
                setMobileView('cart');
                void refresh();
                return;
              }
              resetTill();
              setScanNotice({ kind: 'ok', text: 'Bill held. Open it again from Held bills.', at: Date.now() });
              void refreshHeld();
              void refresh();
            }}
            onSetAside={() => {
              resetTill();
              setScanNotice({ kind: 'ok', text: 'Sale set aside. The balance is still to be collected.', at: Date.now() });
              void refresh();
            }}
            onFinished={() => {
              setOrder(null);
              setCustomer(null);
              setAdvance(null);
              resetDelivery();
              cart.clear();
              void refresh();
            }}
            onVoided={() => {
              setOrder(null);
              setAdvance(null);
              resetDelivery();
              cart.clear();
              void refresh();
            }}
            // Back keeps the lines. Void throws them away — that is the whole
            // difference between the two, and why they are separate controls.
            onBack={(lines, hampers, usedAdvanceId) => {
              setOrder(null);
              // The advance came back with the cart; read what is on it now.
              if (usedAdvanceId) {
                void attachAdvance(usedAdvanceId).catch(() => {
                  setAdvance(null);
                  setOrderError("Could not reload the customer's advance. Choose it again in Bookings.");
                });
              }
              void cart.replaceFromLines(lines, hampers);
              void refresh();
            }}
          />
        </div>
      ) : (
      <div className="flex flex-1 flex-col overflow-hidden">
      {cart.restoreNote && (
        <div className="flex items-center gap-3 border-b border-border bg-amber-500/10 px-4 py-2.5 text-sm text-amber-800">
          <span>Cart restored, with changes: {cart.restoreNote}.</span>
          <button
            type="button"
            className="ml-auto text-xs font-semibold underline"
            onClick={cart.dismissRestoreNote}
          >
            Dismiss
          </button>
        </div>
      )}
      <CustomerPanel
        value={customer}
        onChange={setCustomer}
        onFind={() => setCustomersKey('')}
        onViewPurchases={setCustomersKey}
      />
      {scanNotice && (
        <div
          role="status"
          aria-live="polite"
          className={`border-b px-4 py-2 text-sm font-medium ${
            scanNotice.kind === 'ok'
              ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
              : 'border-red-200 bg-red-50 text-red-700'
          }`}
        >
          {scanNotice.text}
        </div>
      )}
      {/* Phone tabs. The cart tab carries the count and total so a scan that
          lands while on Products is still visible without switching. */}
      <div className="grid shrink-0 grid-cols-2 border-b border-border bg-card text-sm font-semibold md:hidden" role="tablist">
        {(['products', 'cart'] as const).map((view) => (
          <button
            key={view}
            type="button"
            role="tab"
            aria-selected={mobileView === view}
            onClick={() => setMobileView(view)}
            className={`py-2.5 ${mobileView === view ? 'border-b-2 border-primary text-foreground' : 'text-muted-foreground'}`}
          >
            {view === 'products'
              ? 'Products'
              : `Cart · ${cart.itemCount}${cart.itemCount ? ` · ₹${Math.round(cartTotal).toLocaleString('en-IN')}` : ''}`}
          </button>
        ))}
      </div>
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] grid-rows-1 overflow-hidden md:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
        <div
          className={`${mobileView === 'products' ? 'block' : 'hidden'} min-h-0 overflow-hidden border-r border-border md:block`}
        >
          <CatalogueGrid
            onAdd={handleTileAdd}
            inCart={inCart}
            onScanCode={handleScan}
            onOpenCamera={() => setCameraOpen(true)}
            onQuickAdd={(name) => setQuickAddName(name)}
            refreshKey={catalogueRefresh}
          />
        </div>
        <div className={`${mobileView === 'cart' ? 'block' : 'hidden'} min-h-0 overflow-hidden md:block`}>
        <CartPanel
          entries={cart.entries}
          itemCount={cart.itemCount}
          indicativeSubtotal={cartTotal}
          billOff={cart.billOff}
          busy={creating}
          onSetQuantity={cart.setQuantity}
          onRemove={cart.remove}
          onEdit={setEditingVariantId}
          onCreateOrder={() => void createSale()}
          onHold={() => setHolding(true)}
          onDiscount={() => setDiscounting(true)}
          error={orderError}
          advance={
            advance && {
              name: advance.contact_name,
              number: advance.number,
              remaining: Number(advance.remaining),
              onRemove: () => setAdvance(null),
            }
          }
          hasHampers={cart.hampers.length > 0}
          blockReason={
            cart.emptyHamper
              ? `The ${cart.emptyHamper.template.name} is empty — pack a piece into it or remove it.`
              : ''
          }
          hamperSection={
            <HamperTill
              templates={hamperTemplates}
              hampers={cart.hampers}
              activeKey={activeHamperKey}
              hasLoose={cart.entries.length > 0}
              onStart={(template) => {
                if (template.box.available_quantity - (inCart[template.box.variant_id] || 0) <= 0) {
                  scanBeep('error');
                  setScanNotice({ kind: 'error', text: `${template.name}: no boxes left in stock.`, at: Date.now() });
                  return;
                }
                setActiveHamperKey(cart.addHamper(template));
              }}
              onActivate={setActiveHamperKey}
              onRemove={cart.removeHamper}
              onMessage={cart.setHamperMessage}
              onSetQuantity={cart.setHamperQuantity}
              onPackLoose={(key) => {
                const moved = cart.packLoose(key);
                setScanNotice({
                  kind: moved ? 'ok' : 'error',
                  text: moved ? `Packed ${moved} piece${moved === 1 ? '' : 's'} into the hamper.` : 'None of the loose items fit this hamper.',
                  at: Date.now(),
                });
              }}
            />
          }
          createLabel={fulfilment === 'ship' ? 'Create courier sale' : fulfilment === 'pickup' ? 'Create collect-later sale' : undefined}
          beforeTotals={
            <FulfilmentPanel
              value={fulfilment}
              address={courierAddress}
              onChange={(next) => {
                setFulfilment(next);
                setOrderError('');
                // Start the label from the customer, if one is attached.
                if (next === 'ship' && !courierAddress.full_name && !courierAddress.phone) {
                  setCourierAddress((prev) => ({
                    ...prev,
                    full_name: customer?.name || '',
                    phone: customer?.phone || '',
                  }));
                }
              }}
              onAddressChange={setCourierAddress}
              needsPhotos={cartNeedsPhotos}
              customerName={customer?.name}
              customerPhone={customer?.phone}
            />
          }
        />
        </div>
      </div>
      </div>
      )}
      {cameraOpen && !order && (
        <CameraScanner
          onCode={(code) => void handleScan(code)}
          onClose={() => setCameraOpen(false)}
          notice={scanNotice}
        />
      )}
    </div>
  );
}

export default PosPage;
