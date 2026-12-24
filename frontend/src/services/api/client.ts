import axios, { type InternalAxiosRequestConfig } from 'axios';

import { clearSession, idledOut } from '@/lib/session';

const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  headers: {
    'Content-Type': 'application/json',
  },
});

let isHandlingAuthExpiry = false;

type RetriableConfig = InternalAxiosRequestConfig & { _renewed?: boolean };

/**
 * A new access token, or '' when the sign-in is really over.
 *
 * One tab renews at a time: the others wait, then find the new token already
 * saved and use it. Throws on a network or server fault, so that a weak
 * connection never signs anyone out.
 */
const renewToken = async (rejected: string): Promise<string> => {
  const renew = async (): Promise<string> => {
    const saved = localStorage.getItem('auth_token') || '';
    if (saved && saved !== rejected) return saved;
    const refresh = localStorage.getItem('refresh_token');
    if (!refresh || idledOut()) return '';
    try {
      const { data } = await axios.post(`${apiClient.defaults.baseURL}/v1/auth/token/refresh/`, { refresh });
      if (!data?.access) return '';
      // Logged out while this was on its way: stay logged out.
      if (localStorage.getItem('refresh_token') !== refresh) return localStorage.getItem('auth_token') || '';
      localStorage.setItem('auth_token', data.access);
      if (data.refresh) localStorage.setItem('refresh_token', data.refresh);
      return data.access;
    } catch (err) {
      const status = axios.isAxiosError(err) ? err.response?.status : undefined;
      if (status === 401 || status === 400) return '';
      throw err;
    }
  };
  return navigator.locks ? navigator.locks.request('aurora-token', renew) : renew();
};

let renewing: Promise<string> | null = null;

const redirectToLogin = () => {
  const currentPath = `${window.location.pathname}${window.location.search}`;
  const isAuthRoute = window.location.pathname === '/login' || window.location.pathname === '/register';

  if (isAuthRoute) return;

  window.location.replace(`/login?next=${encodeURIComponent(currentPath)}`);
};

/**
 * Session key for a guest's order token (issued when a guest places an order).
 * Lets a shopper with no login pay for, view and cancel that one order.
 */
export const GUEST_ORDER_TOKEN_KEY = 'aurora_guest_order_token';

apiClient.interceptors.request.use((config) => {
  const token = localStorage.getItem('auth_token');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  } else {
    // Only when nobody is logged in: a signed-in customer never needs it, and
    // the server ignores it for them anyway.
    let guestToken: string | null = null;
    try {
      guestToken = sessionStorage.getItem(GUEST_ORDER_TOKEN_KEY);
    } catch {
      guestToken = null;
    }
    if (guestToken) config.headers['X-Guest-Order-Token'] = guestToken;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const status = error.response?.status;
    const config = error.config as RetriableConfig | undefined;
    const sent = String(config?.headers?.Authorization || '').replace(/^Bearer /, '');

    // 401 = not signed in. A 403 is "signed in, but not allowed to do this"
    // (a wrong manager password, an admin-only setting): the screen says so,
    // and nobody is signed out for it.
    if (status !== 401 || !sent) return Promise.reject(error);

    if (config && !config._renewed) {
      let token: string;
      try {
        renewing = renewing ?? renewToken(sent).finally(() => {
          renewing = null;
        });
        token = await renewing;
      } catch {
        return Promise.reject(error); // offline or a server fault: still signed in
      }
      if (token) {
        config._renewed = true;
        return apiClient(config);
      }
    }

    if (localStorage.getItem('auth_token') && !isHandlingAuthExpiry) {
      isHandlingAuthExpiry = true;
      clearSession();
      redirectToLogin();
      window.setTimeout(() => {
        isHandlingAuthExpiry = false;
      }, 300);
    }
    return Promise.reject(error);
  }
);

export default apiClient;
