/**
 * How long someone stays signed in on this device.
 *
 * An admin stays signed in until they log out, and so does anyone at the till:
 * the POS only signs out when the logout button is pressed. Everywhere else
 * people are signed out after ten minutes without touching the screen, and
 * never while they are active: the 30-minute access token is renewed behind
 * the scenes.
 */

const LAST_ACTIVE_KEY = 'aurora_last_active';
const DEFAULT_IDLE_MS = 10 * 60 * 1000;
/** Writing on every tap would be wasteful; this is close enough. */
const WRITE_EVERY_MS = 5000;

const configured = Number(import.meta.env.VITE_SESSION_TIMEOUT_MS);
export const IDLE_LIMIT_MS = Number.isFinite(configured) && configured > 0 ? configured : DEFAULT_IDLE_MS;

export function currentUser(): { role?: string; first_name?: string; email?: string } | null {
  try {
    return JSON.parse(localStorage.getItem('auth_user') || 'null');
  } catch {
    return null;
  }
}

export const isAdminSession = (): boolean => currentUser()?.role === 'admin';

const atTill = (): boolean => /^\/pos(\/|$)/.test(window.location.pathname);

/** True where nobody is signed out for being idle. */
export const staysSignedIn = (): boolean => isAdminSession() || atTill();

/** When someone last touched any tab of this site on this device. */
export const lastActiveAt = (): number => Number(localStorage.getItem(LAST_ACTIVE_KEY) || 0);

function accessExpired(): boolean {
  try {
    const part = (localStorage.getItem('auth_token') || '').split('.')[1];
    const { exp } = JSON.parse(atob(part.replace(/-/g, '+').replace(/_/g, '/')));
    return Date.now() / 1000 >= Number(exp);
  } catch {
    return true;
  }
}

let lastWrite = 0;

/** Someone touched the screen. */
export function markActive(): void {
  const now = Date.now();
  if (now - lastWrite < WRITE_EVERY_MS) return;
  // Coming back the next morning: a tap must not bring an old sign-in back.
  if (idledOut() && accessExpired()) return;
  lastWrite = now;
  try {
    localStorage.setItem(LAST_ACTIVE_KEY, String(now));
  } catch {
    // A full or blocked store must never get in the way of a sale.
  }
}

/** True when someone the idle limit applies to has been away longer than it. */
export function idledOut(): boolean {
  if (staysSignedIn()) return false;
  return Date.now() - lastActiveAt() > IDLE_LIMIT_MS;
}

/** Forget the sign-in on this device. */
export function clearSession(): void {
  localStorage.removeItem('auth_token');
  localStorage.removeItem('refresh_token');
  localStorage.removeItem('auth_user');
  window.dispatchEvent(new CustomEvent('aurora:auth-changed'));
}
