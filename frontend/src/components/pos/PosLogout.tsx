import { LogOut } from 'lucide-react';
import { useState } from 'react';

import { clearSession, currentUser } from '@/lib/session';
import { CART_STORAGE_KEY } from '@/hooks/usePosCart';
import profileService from '@/services/api/profile';

import { apiError } from './photo';

interface Props {
  /** Pieces in the cart, not yet a sale. */
  cartCount: number;
  shiftOpen: boolean;
  /** A sale is on the payment screen. */
  saleOnScreen: boolean;
  /** Put the cart in Held bills. Rejects if it could not be saved. */
  onSaveCart: () => Promise<void>;
}

/**
 * Log out of the till: what to do with the cart, then "are you sure?".
 *
 * Two steps on purpose. The next person on a shared phone needs a password to
 * come back in, and a slip of the thumb must not cost a customer's bill.
 */
export function PosLogout({ cartCount, shiftOpen, saleOnScreen, onSaveCart }: Props) {
  const [step, setStep] = useState<0 | 1 | 2>(0);
  const [clear, setClear] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const pieces = `${cartCount} ${cartCount === 1 ? 'piece' : 'pieces'}`;
  const close = () => {
    setStep(0);
    setError('');
  };
  const next = (clearCart: boolean) => {
    setClear(clearCart);
    setStep(2);
  };

  const logout = async () => {
    setBusy(true);
    setError('');
    if (cartCount > 0 && !clear) {
      try {
        await onSaveCart();
      } catch (err) {
        setError(apiError(err, 'The bill could not be saved, so you are still logged in. Check the connection and try again.'));
        setBusy(false);
        return;
      }
    }
    const refresh = localStorage.getItem('refresh_token');
    if (refresh) {
      // Cancels the sign-in on the server too. A slow connection must not keep
      // someone on the till, so it gets three seconds.
      await Promise.race([
        profileService.logout(refresh).catch(() => undefined),
        new Promise((resolve) => window.setTimeout(resolve, 3000)),
      ]);
    }
    sessionStorage.removeItem(CART_STORAGE_KEY);
    sessionStorage.removeItem('pos_active_order');
    clearSession();
    window.location.replace('/login?next=%2Fpos');
  };

  const user = currentUser();
  const button = 'min-h-12 w-full rounded-lg border px-4 py-2 text-sm font-semibold disabled:opacity-50';

  return (
    <>
      <span className="flex min-w-0 items-center gap-2">
        <span className="max-w-[90px] truncate text-xs font-semibold">{user?.first_name || user?.email?.split('@')[0]}</span>
        <button
          type="button"
          aria-label="Log out"
          title="Log out"
          onClick={() => setStep(1)}
          className="grid h-9 w-9 shrink-0 place-items-center rounded-md border border-border text-destructive hover:border-destructive"
        >
          <LogOut size={17} aria-hidden="true" />
        </button>
      </span>

      {step > 0 && (
        <div className="fixed inset-0 z-50 grid place-items-center overflow-y-auto bg-black/50 p-5">
          <div role="dialog" aria-label={`Log out, step ${step} of 2`} className="w-full max-w-sm rounded-xl border border-border bg-card p-5 text-foreground shadow-xl">
            {saleOnScreen ? (
              <>
                <h3 className="text-base font-semibold">A sale is still open</h3>
                <p className="mt-1 text-sm text-muted-foreground">
                  Finish the payment first, or put the sale aside with the button on the payment screen. Then log out.
                </p>
                <button type="button" onClick={close} className={`${button} mt-4 border-primary bg-primary text-primary-foreground`}>
                  Back to the sale
                </button>
              </>
            ) : step === 1 ? (
              <>
                <p className="text-xs font-semibold text-muted-foreground">Step 1 of 2</p>
                <h3 className="text-base font-semibold">Log out of the POS?</h3>
                <p className="mt-1 text-sm text-muted-foreground">
                  {cartCount > 0 && (
                    <>
                      <strong className="text-foreground">{pieces}</strong> in the cart. What should happen to the bill?{' '}
                    </>
                  )}
                  {shiftOpen ? 'The shift stays open. Close it first if the day is over.' : ''}
                </p>
                <div className="mt-4 space-y-2">
                  <button type="button" onClick={() => next(false)} className={`${button} border-primary bg-primary text-primary-foreground`}>
                    {cartCount > 0 ? 'Save and continue' : 'Continue'}
                    {cartCount > 0 && <span className="block text-xs font-normal">Keeps the bill in Held bills</span>}
                  </button>
                  {cartCount > 0 && (
                    <button type="button" onClick={() => next(true)} className={`${button} border-destructive/40 text-destructive`}>
                      Clear and continue
                      <span className="block text-xs font-normal">Empties the cart</span>
                    </button>
                  )}
                  <button type="button" onClick={close} className={`${button} border-border`}>
                    Stay logged in
                  </button>
                </div>
              </>
            ) : (
              <>
                <p className="text-xs font-semibold text-muted-foreground">Step 2 of 2</p>
                <h3 className="text-base font-semibold">Are you sure?</h3>
                <p className="mt-1 text-sm text-muted-foreground">
                  {cartCount > 0 &&
                    (clear
                      ? `${pieces} will be removed from the cart. This can't be undone. `
                      : `${pieces} will be saved in Held bills. `)}
                  You will need to sign in again to use the till.
                </p>
                {error && <p role="alert" className="mt-3 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
                <div className="mt-4 flex gap-2">
                  <button type="button" disabled={busy} onClick={close} className={`${button} border-border`}>
                    No, go back
                  </button>
                  <button type="button" disabled={busy} onClick={() => void logout()} className={`${button} border-destructive bg-destructive text-white`}>
                    {busy ? 'Logging out…' : cartCount > 0 ? (clear ? 'Clear and log out' : 'Save and log out') : 'Yes, log out'}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </>
  );
}
