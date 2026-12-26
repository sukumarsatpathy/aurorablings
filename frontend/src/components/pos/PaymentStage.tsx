import { useEffect, useState } from 'react';

import { usePaymentPolling } from '@/hooks/usePaymentPolling';
import posService, { UPI_PROVIDER_NAMES, type PaymentState, type PosBooking, type PosOrder } from '@/services/api/pos';

import { AdvanceDialog } from './AdvanceDialog';
import { CashTenderDialog } from './CashTenderDialog';
import { HoldBillDialog } from './HoldBillDialog';
import { ManualUpiDialog } from './ManualUpiDialog';
import { ReceiptPanel } from './ReceiptPanel';
import { UpiQrScreen } from './UpiQrScreen';
import { money } from './money';

interface Props {
  order: PosOrder;
  shiftId: string;
  customerPhone?: string;
  onFinished: () => void;
  onVoided: () => void;
  /**
   * Back to the cart before any money has arrived.
   *
   * Not a plain navigation: the sale exists on the server with stock reserved
   * against it, so stepping back cancels it and releases that stock. The cart
   * lines are still on the tablet, so staff re-ring the corrected sale. Once a
   * tender has landed this is gone and Void is the only way out — that path
   * refunds cash from the drawer, which is a different decision.
   */
  onBack: (
    lines: Array<{ variant_id?: string; quick_item_id?: string; quantity: number }>,
    hampers?: NonNullable<PaymentState['hampers']>,
    /** The open advance that was on the sale, now free again. */
    advanceId?: string,
  ) => void;
  /** Name shown in the hold dialog when the sale has a customer. */
  customerName?: string;
  /**
   * Nothing paid yet: the order has just been cancelled (its stock is free) and
   * its lines should be put aside as a held bill. Resolves once that is done.
   */
  onHold: (
    label: string,
    lines: Array<{ variant_id?: string; quick_item_id?: string; quantity: number; price?: string; price_reason?: string }>,
    hampers: NonNullable<PaymentState['hampers']>,
    subtotal: number,
  ) => Promise<void>;
  /** The bill's discount is still in the cart, so holding keeps it. */
  keepsDiscount: boolean;
  /** Money already taken: leave the sale as it is and free the till. */
  onSetAside: () => void;
}

type Collection = Parameters<typeof UpiQrScreen>[0]['collection'];

/**
 * Taking the money.
 *
 * The sale exists on the server before any of this runs, which is what makes a
 * dead battery survivable: the webhook still lands, the order is still paid, and
 * it is on the part-paid list when staff come back to it.
 */
export function PaymentStage({
  order,
  shiftId,
  customerPhone,
  onFinished,
  onVoided,
  onBack,
  customerName,
  onHold,
  keepsDiscount,
  onSetAside,
}: Props) {
  const { state, refresh } = usePaymentPolling(order.order_id, true);
  const [dialog, setDialog] = useState<'none' | 'cash' | 'split' | 'paytm' | 'phonepe' | 'advance' | 'hold'>('none');
  // A QR raised for an advance: the sale is booked once that payment lands.
  const [pendingBooking, setPendingBooking] = useState<{ dueDate: string; note: string; paidBefore: number } | null>(null);
  // Booked in this visit: show the advance receipt and finish the sale on screen.
  const [justBooked, setJustBooked] = useState<PosBooking | null>(null);
  const [collection, setCollection] = useState<Collection | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const total = state?.grand_total ?? order.grand_total;
  const balance = state?.balance_due ?? total;
  const paid = state?.amount_paid ?? '0';
  const settled = Number(balance) <= 0;
  // An open advance is not money taken at this screen: until something else is
  // paid the sale can still go back to the cart, and the advance with it.
  const advance = state?.advance || null;
  const advanceUsed = Number(advance?.used_here ?? 0);
  const partPaid = Number(paid) - advanceUsed > 0.004 && !settled;
  const booking = justBooked || state?.booking || null;
  const isBooking = Boolean(booking && booking.state !== 'cancelled');

  useEffect(() => {
    if (!pendingBooking || !state) return;
    if (Number(state.amount_paid) <= pendingBooking.paidBefore) return;
    const pending = pendingBooking;
    setPendingBooking(null);
    setCollection(null);
    posService
      .bookOrder(order.order_id, { shift: shiftId, due_date: pending.dueDate, note: pending.note })
      .then((b) => {
        setJustBooked(b);
        void refresh();
      })
      .catch((err: unknown) => {
        const data = (err as { response?: { data?: { detail?: string; message?: string } } })?.response?.data;
        setError(data?.detail || data?.message || 'The advance arrived but the booking failed — tap Take advance again to book.');
      });
  }, [pendingBooking, state, order.order_id, shiftId, refresh]);

  const cancelBooking = async () => {
    if (!booking) return;
    const reason = window.prompt(
      `Cancel booking ${booking.order_number}? The advance of ${money(booking.amount_paid)} is kept (not refunded) and the pieces go back on sale. Reason:`,
    );
    if (!reason) return;
    setBusy(true);
    try {
      await posService.cancelBooking(booking.id, reason);
      onVoided();
    } catch (err) {
      const data = (err as { response?: { data?: { detail?: string; message?: string } } })?.response?.data;
      setError(data?.detail || data?.message || 'Could not cancel the booking.');
    } finally {
      setBusy(false);
    }
  };

  // Priced by the server; the tablet only renders. Before the first poll lands
  // we fall back to what order creation returned, so the card is never blank.
  const subtotal = Number(state?.subtotal ?? order.subtotal);
  const couponOff = Number(state?.discount_amount ?? order.discount_amount);
  const manualOff = Number(state?.manual_discount_amount ?? 0);
  const manualReason = (state?.manual_discount_reason ?? '').replace(/_/g, ' ');
  const grandTotal = Number(state?.grand_total ?? total);
  const tax = Number(state?.tax_amount ?? 0);
  const shipping = Number(state?.shipping_cost ?? 0);
  // Whatever is left once every named line is accounted for. It should be zero;
  // if it isn't, something is being charged that this screen cannot name, and
  // showing it is how that gets noticed instead of being absorbed silently.
  const unaccounted = Number(
    (grandTotal - (subtotal - couponOff - manualOff + tax + shipping)).toFixed(2),
  );
  const itemOff = Number(state?.item_savings ?? 0);
  const hasDiscount = couponOff > 0 || manualOff > 0 || itemOff > 0;

  const backOut = async () => {
    setBusy(true);
    setError('');
    try {
      // The order's own lines go back to the cart, so a sale survives being
      // stepped out of even if the tablet has been reloaded since it was rung up.
      await posService.voidSale(order.order_id, 'edited before payment');
      onBack([...(state?.items ?? []), ...(state?.quick_items ?? [])], state?.hampers ?? [], advance?.id);
    } catch (err: any) {
      setError((err?.response?.data?.detail || err?.response?.data?.message) || 'Could not return to the cart.');
    } finally {
      setBusy(false);
    }
  };

  /**
   * Hold before any money has arrived: cancel the order first — the server
   * refuses if a payment has just landed — then put its lines aside.
   */
  const holdSale = async (label: string) => {
    try {
      await posService.voidSale(order.order_id, 'held for later');
    } catch (err) {
      void refresh();
      throw err;
    }
    await onHold(label, [...(state?.items ?? []), ...(state?.quick_items ?? [])], state?.hampers ?? [], subtotal);
  };

  const raiseQr = async () => {
    setBusy(true);
    setError('');
    try {
      const next = await posService.upiCollection(order.order_id, shiftId);
      setCollection(next);
    } catch (err: any) {
      setError((err?.response?.data?.detail || err?.response?.data?.message) || 'Could not raise a UPI collection.');
    } finally {
      setBusy(false);
    }
  };

  const voidSale = async () => {
    const reason = window.prompt('Why is this sale being voided?');
    if (!reason) return;
    setBusy(true);
    try {
      const result = await posService.voidSale(order.order_id, reason);
      // The ledger is reversed, but UPI taken on the shop's own devices is
      // sitting in that merchant account and has to be refunded from its app.
      const refunds = [
        { amount: Number(result?.paytm_upi_to_refund || 0), app: 'Paytm', where: 'the Paytm for Business app' },
        { amount: Number(result?.phonepe_upi_to_refund || 0), app: 'PhonePe', where: 'the PhonePe Business app' },
      ].filter((r) => r.amount > 0);
      if (refunds.length > 0) {
        window.alert(
          `Sale voided. ${refunds
            .map((r) => `${money(r.amount)} was received by UPI on ${r.app} — refund it from ${r.where}.`)
            .join(' ')}`,
        );
      }
      onVoided();
    } catch (err: any) {
      setError((err?.response?.data?.detail || err?.response?.data?.message) || 'Could not void the sale.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto w-full max-w-lg p-6">
      <div className="rounded-xl border border-border bg-card p-5">
        <div className="flex items-center gap-3">
          {!settled && !partPaid && !isBooking && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void backOut()}
              title="Cancel this sale and go back to the cart"
              className="-ml-1 rounded-md border border-border px-2 py-1 text-xs font-semibold disabled:opacity-50"
            >
              ← Back to cart
            </button>
          )}
          <p className="truncate font-mono text-xs text-muted-foreground">
            {order.order_number}
          </p>
        </div>

        {(state?.fulfilment_type || order.fulfilment_type) === 'ship' && (
          <p className="mt-3 rounded-lg bg-sky-500/10 px-3 py-2 text-xs text-sky-900">
            <strong>Courier.</strong>{' '}
            {(() => {
              const a = (state?.shipping_address || {}) as Record<string, string>;
              return [a.full_name, a.line1, a.city, a.pincode || a.postal_code].filter(Boolean).join(' · ') ||
                'Ships to the address entered.';
            })()}{' '}
            — read it back to the customer before taking payment.
          </p>
        )}

        {/*
          What came off the price, itemised.

          A customer at a stall is watching this screen while a staff member tells
          them they've had something off. One number can't show that, and "trust
          me, it's discounted" is how a discount stops being worth giving. Coupon
          and manual are kept apart because they answer to different people: one
          is a campaign, the other is a staff member's judgement with a reason
          attached.
        */}
        <dl className="mt-4 space-y-1.5 text-sm">
          <div className="flex justify-between">
            <dt className="text-muted-foreground">Subtotal</dt>
            <dd className="tabular-nums">{money(subtotal)}</dd>
          </div>

          {itemOff > 0 && (
            <p className="text-xs text-emerald-700">Includes {money(itemOff)} off in item discounts</p>
          )}

          {couponOff > 0 && (
            <div className="flex justify-between text-emerald-700">
              <dt>Coupon discount</dt>
              <dd className="tabular-nums">− {money(couponOff)}</dd>
            </div>
          )}

          {manualOff > 0 && (
            <div className="flex justify-between text-emerald-700">
              <dt>
                Manual discount
                {manualReason && (
                  <span className="ml-1 text-xs capitalize opacity-80">({manualReason})</span>
                )}
              </dt>
              <dd className="tabular-nums">− {money(manualOff)}</dd>
            </div>
          )}

          {tax > 0 && (
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Tax</dt>
              <dd className="tabular-nums">{money(tax)}</dd>
            </div>
          )}

          {shipping > 0 && (
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Shipping</dt>
              <dd className="tabular-nums">{money(shipping)}</dd>
            </div>
          )}

          {unaccounted !== 0 && (
            <div className="flex justify-between text-amber-700">
              <dt>Unaccounted</dt>
              <dd className="tabular-nums">{money(unaccounted)}</dd>
            </div>
          )}

          <div className="flex justify-between border-t border-border pt-1.5 font-semibold">
            <dt>Total</dt>
            <dd className="tabular-nums">{money(grandTotal)}</dd>
          </div>

          {hasDiscount && (
            <p className="pt-0.5 text-right text-xs font-semibold text-emerald-700">
              {money(couponOff + manualOff + itemOff)} saved
            </p>
          )}
        </dl>

        <div className="mt-4 flex items-baseline justify-between border-t border-border pt-4">
          <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            {settled ? 'Paid' : partPaid ? 'Still to collect' : advance ? 'Balance to pay' : 'Amount due'}
          </span>
          <span className="text-4xl font-semibold tabular-nums">{money(balance)}</span>
        </div>

        {advance && (
          <p className="mt-3 rounded-lg bg-violet-500/10 px-3 py-2 text-sm text-violet-900">
            <strong>Advance used: {money(advanceUsed)}</strong> · {advance.contact_name}{' '}
            <span className="font-mono text-xs">{advance.number}</span>
            {Number(advance.remaining) > 0 && (
              <span className="block text-xs">{money(advance.remaining)} stays for the customer's next bill.</span>
            )}
          </p>
        )}

        {isBooking && booking && (
          <div className="mt-3 rounded-lg bg-violet-500/10 px-3 py-2 text-sm text-violet-900">
            <strong>Advance booking.</strong> Advance {money(booking.advance_amount)} · balance due on{' '}
            <strong>{new Date(`${booking.due_date}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}</strong>
            {booking.state === 'overdue' && <span className="ml-1 font-semibold text-red-700">(overdue)</span>}
            {booking.note && <span className="block text-xs opacity-80">{booking.note}</span>}
            <span className="block text-xs opacity-80">Hand over the pieces only once the balance is paid.</span>
          </div>
        )}

        {partPaid && !isBooking && (
          <p className="mt-3 rounded-lg bg-amber-500/10 px-3 py-2 text-sm text-amber-800">
            <strong>Part paid.</strong> {money(paid)} of {money(total)} collected. Finish the
            balance, or void the sale — voiding refunds the cash from the drawer
            {advance ? ' and puts the advance back' : ''}.
          </p>
        )}

        {state && state.tenders.length > 0 && (
          <ul className="mt-3 space-y-1 text-sm">
            {state.tenders.map((t, i) => (
              <li key={i} className="flex justify-between text-muted-foreground">
                <span className="uppercase">
                  {t.method}
                  {t.method === 'upi' && t.provider && (
                    <span className="normal-case"> · {UPI_PROVIDER_NAMES[t.provider] || t.provider}</span>
                  )}
                </span>
                <span className="tabular-nums">− {money(t.amount)}</span>
              </li>
            ))}
          </ul>
        )}

        {error && (
          <p className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">
            {error}
          </p>
        )}

        {justBooked && !settled && (
          <p className="mt-3 rounded-lg bg-emerald-500/10 px-3 py-2 text-sm text-emerald-800">
            Booked. Print the advance receipt for the customer, then tap Done — the sale is on the Bookings list
            to collect the balance.
          </p>
        )}

        {pendingBooking && (
          <p className="mt-3 rounded-lg bg-sky-500/10 px-3 py-2 text-sm text-sky-900">
            Waiting for the advance on the QR — the sale is booked as soon as it arrives.
          </p>
        )}

        {settled || justBooked ? null : (
          <>
            {/*
              Three actions, none of them pre-chosen.

              The QR used to carry the filled primary style while Cash and Split
              were outlined. Everywhere else in this UI filled-versus-outlined
              means *selected*, so the screen read as "UPI is already chosen,
              waiting for a QR" — and waiting is the reasonable response to
              that. The QR cannot be raised in advance: it is issued for the
              balance at the moment it is asked for, and on a split sale that
              balance is only known after the cash leg. Raising one on arrival
              would also start a 15-minute expiry and leave an unpaid QR
              against every sale that turns out to be cash.

              So the three carry equal weight, and the tender is whatever the
              staff member taps.
            */}
            <p className="mt-5 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              {partPaid
                ? `How is the customer paying the remaining ${money(balance)}?`
                : 'How is the customer paying?'}
            </p>

            <div className="mt-2 grid grid-cols-3 gap-2">
              <button
                type="button"
                disabled={busy}
                className="rounded-lg border border-border px-3 py-3.5 text-sm font-semibold disabled:opacity-50"
                onClick={() => void raiseQr()}
              >
                UPI QR
                <span className="block text-[10px] font-medium text-muted-foreground">
                  {busy ? 'please wait…' : 'Razorpay'}
                </span>
              </button>
              <button
                type="button"
                className="rounded-lg border border-border px-3 py-3.5 text-sm font-semibold"
                onClick={() => setDialog('cash')}
              >
                Cash
                <span className="block text-[10px] font-medium text-muted-foreground">
                  tap to enter
                </span>
              </button>
              <button
                type="button"
                disabled={partPaid}
                className="rounded-lg border border-border px-3 py-3.5 text-sm font-semibold disabled:opacity-40"
                onClick={() => setDialog('split')}
              >
                Split
                <span className="block text-[10px] font-medium text-muted-foreground">
                  cash + another way
                </span>
              </button>
            </div>

            {/*
              UPI taken on the shop's own devices. These don't report back to
              the system, so staff confirm each with the UPI reference — which
              then prints on the receipt. Usable for the balance of a split sale
              too: after the cash, staff choose any of these for the rest.
            */}
            <div className="mt-2 grid grid-cols-2 gap-2">
              <button
                type="button"
                disabled={busy}
                className="rounded-lg border border-border px-3 py-3 text-sm font-semibold disabled:opacity-50"
                onClick={() => setDialog('paytm')}
              >
                Paytm
                <span className="block text-[10px] font-medium text-muted-foreground">
                  device · enter UPI ref
                </span>
              </button>
              <button
                type="button"
                disabled={busy}
                className="rounded-lg border border-border px-3 py-3 text-sm font-semibold disabled:opacity-50"
                onClick={() => setDialog('phonepe')}
              >
                PhonePe
                <span className="block text-[10px] font-medium text-muted-foreground">
                  QR · enter UPI ref
                </span>
              </button>
            </div>

            {!isBooking && (
              <button
                type="button"
                disabled={busy}
                className="mt-2 w-full rounded-lg border border-violet-400/60 bg-violet-500/5 px-3 py-2.5 text-sm font-semibold text-violet-900 disabled:opacity-50"
                onClick={() => setDialog('advance')}
              >
                Take advance · book for later
                <span className="block text-[10px] font-medium text-violet-800/80">
                  part now, balance on a due date
                </span>
              </button>
            )}

            <button
              type="button"
              disabled={busy || !state}
              className="mt-2 w-full rounded-lg border border-border px-3 py-2.5 text-sm font-semibold disabled:opacity-50"
              onClick={() => (partPaid || isBooking ? onSetAside() : setDialog('hold'))}
            >
              {partPaid || isBooking ? 'Set aside · serve next customer' : 'Hold bill · serve next customer'}
              <span className="block text-[10px] font-medium text-muted-foreground">
                {isBooking
                  ? 'stays in Bookings'
                  : partPaid
                    ? 'collect the balance later from Held bills'
                    : 'add more pieces later from Held bills'}
              </span>
            </button>

            {!partPaid && !isBooking && (
              <p className="mt-3 text-center text-xs text-muted-foreground">
                To add or change a discount, tap Back to cart.
              </p>
            )}
            <div className="mt-2 flex gap-2">
              {isBooking ? (
                <button
                  type="button"
                  disabled={busy}
                  className="flex-1 rounded-lg border border-dashed border-border px-3 py-2 text-xs font-semibold text-muted-foreground"
                  onClick={() => void cancelBooking()}
                >
                  Cancel booking (advance kept)
                </button>
              ) : (
                <button
                  type="button"
                  className="flex-1 rounded-lg border border-dashed border-border px-3 py-2 text-xs font-semibold text-muted-foreground"
                  onClick={() => void voidSale()}
                >
                  {partPaid ? 'Void & refund cash' : 'Void sale'}
                </button>
              )}
            </div>
          </>
        )}
      </div>

      {(settled || justBooked) && (
        <ReceiptPanel
          orderId={order.order_id}
          orderNumber={order.order_number}
          state={state}
          customerPhone={customerPhone}
          onDone={onFinished}
        />
      )}

      {dialog === 'advance' && (
        <AdvanceDialog
          orderId={order.order_id}
          shiftId={shiftId}
          balanceDue={String(balance)}
          alreadyPaid={String(paid)}
          customerEmail={state?.contact_email}
          onClose={() => setDialog('none')}
          onBooked={(b) => {
            setDialog('none');
            setJustBooked(b);
            void refresh();
          }}
          onQrRaised={(next, pending) => {
            setDialog('none');
            setPendingBooking({ ...pending, paidBefore: Number(paid) });
            setCollection(next);
          }}
        />
      )}

      {dialog === 'hold' && (
        <HoldBillDialog
          defaultLabel={customerName}
          warning={
            manualOff > 0 && !keepsDiscount
              ? 'The manual discount on this sale is not kept. Enter it again when the bill is opened.'
              : advance
                ? `The advance goes back to Bookings → Advances. Choose it there again when you finish this bill.`
                : undefined
          }
          onClose={() => setDialog('none')}
          onHold={holdSale}
        />
      )}

      {(dialog === 'paytm' || dialog === 'phonepe') && (
        <ManualUpiDialog
          orderId={order.order_id}
          shiftId={shiftId}
          provider={dialog}
          balanceDue={balance}
          onClose={() => setDialog('none')}
          onTaken={() => {
            setDialog('none');
            void refresh();
          }}
        />
      )}

      {(dialog === 'cash' || dialog === 'split') && (
        <CashTenderDialog
          orderId={order.order_id}
          shiftId={shiftId}
          balanceDue={balance}
          split={dialog === 'split'}
          onClose={() => setDialog('none')}
          onTaken={async () => {
            setDialog('none');
            // Split: the cash is in. The screen now asks how the rest is paid —
            // nothing is chosen for the customer.
            await refresh();
          }}
        />
      )}

      {collection && (
        <UpiQrScreen
          orderId={order.order_id}
          orderNumber={order.order_number}
          shiftId={shiftId}
          collection={collection}
          paidSoFar={paid}
          orderTotal={total}
          onSettled={() => void refresh()}
          onClose={() => {
            setCollection(null);
            void refresh();
          }}
          onRegenerated={setCollection}
        />
      )}
    </div>
  );
}
