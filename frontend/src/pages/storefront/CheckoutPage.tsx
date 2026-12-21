import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ShieldCheck, ArrowLeft, CreditCard, Truck, ClipboardList, ChevronDown, ChevronUp } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';
import { Card } from '@/components/ui/Card';
import { useCurrency } from '@/hooks/useCurrency';
import cartService, { type CartCouponSummary, type CartLine } from '@/services/api/cart';
import ordersService from '@/services/api/orders';
import apiClient from '@/services/api/client';
import paymentsService from '@/services/api/payments';
import settingsService from '@/services/api/settings';
import { GUEST_ORDER_TOKEN_KEY } from '@/services/api/client';
import profileService, { type AddressData as ProfileAddressData } from '@/services/api/profile';
import { useAddressAutoFill } from '@/hooks/useAddressAutoFill';
import { useTurnstileConfig } from '@/hooks/useTurnstileConfig';
import { TurnstileWidget } from '@/components/security/TurnstileWidget';
import { AvailableCouponsPanel } from '@/components/storefront/coupons/AvailableCouponsPanel';
import { FreeShippingProgress } from '@/components/storefront/FreeShippingProgress';

interface CheckoutCartItem {
  id: string;
  variantId: string;
  productName: string;
  variantName: string;
  quantity: number;
  unitPrice: number;
  lineTotal: number;
  thumbnail: string;
}

/** The `{ message, errors }` body of a failed API call, if there is one. */
const readApiErrorBody = (error: unknown) =>
  (error as { response?: { data?: { message?: string; errors?: { retry_after?: number | string } } } } | null)
    ?.response?.data;

interface AuthUserCache {
  first_name?: string;
  last_name?: string;
  email?: string;
  phone?: string;
}

type CheckoutPaymentMethod = 'cashfree' | 'razorpay' | 'phonepe' | 'stripe' | 'upi' | 'bank_transfer';

interface ProviderRow {
  name: string;
  display_name?: string;
}

interface PaymentOption {
  value: CheckoutPaymentMethod;
  label: string;
}

declare global {
  interface Window {
    Cashfree?: (config: { mode: 'sandbox' | 'production' }) => {
      checkout: (options: { paymentSessionId: string; redirectTarget?: '_self' | '_blank' }) => Promise<unknown> | unknown;
    };
    Razorpay?: new (options: Record<string, unknown>) => {
      open: () => void;
      on: (event: 'payment.failed', handler: (response: any) => void) => void;
    };
  }
}

const FALLBACK_PAYMENT_OPTIONS: PaymentOption[] = [
  { value: 'cashfree', label: 'Online Payment' },
];

const FALLBACK_IMAGE = 'https://placehold.co/600x600/f3f4f6/517b4b?text=Product';

const loadCashfreeSdk = async (): Promise<void> => {
  if (typeof window === 'undefined') return;
  if (window.Cashfree) return;

  await new Promise<void>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>('script[data-cashfree-sdk="true"]');
    if (existing) {
      existing.addEventListener('load', () => resolve(), { once: true });
      existing.addEventListener('error', () => reject(new Error('Failed to load Cashfree SDK.')), { once: true });
      return;
    }

    const script = document.createElement('script');
    script.src = 'https://sdk.cashfree.com/js/v3/cashfree.js';
    script.async = true;
    script.dataset.cashfreeSdk = 'true';
    script.onload = () => resolve();
    script.onerror = () => reject(new Error('Failed to load Cashfree SDK.'));
    document.head.appendChild(script);
  });
};

const openCashfreeCheckout = async (paymentSessionId: string): Promise<void> => {
  await loadCashfreeSdk();
  if (!window.Cashfree) {
    throw new Error('Cashfree SDK is unavailable.');
  }

  const envRaw = String(import.meta.env.VITE_CASHFREE_ENV || '').trim().toLowerCase();
  const mode: 'sandbox' | 'production' =
    envRaw === 'production'
      ? 'production'
      : 'sandbox';

  const cashfree = window.Cashfree({ mode });
  await cashfree.checkout({
    paymentSessionId,
    redirectTarget: '_self',
  });
};

const loadRazorpaySdk = async (): Promise<void> => {
  if (typeof window === 'undefined') return;
  if (window.Razorpay) return;

  await new Promise<void>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>('script[data-razorpay-sdk="true"]');
    if (existing) {
      existing.addEventListener('load', () => resolve(), { once: true });
      existing.addEventListener('error', () => reject(new Error('Failed to load Razorpay SDK.')), { once: true });
      return;
    }

    const script = document.createElement('script');
    script.src = 'https://checkout.razorpay.com/v1/checkout.js';
    script.async = true;
    script.dataset.razorpaySdk = 'true';
    script.onload = () => resolve();
    script.onerror = () => reject(new Error('Failed to load Razorpay SDK.'));
    document.head.appendChild(script);
  });
};

const mapCheckoutRow = (row: Partial<CartLine> | null | undefined, labels: { name?: string; variant?: string } = {}): CheckoutCartItem => ({
  id: String(row?.id || ''),
  variantId: String(row?.variant_id || ''),
  productName: labels.name ?? String(row?.product_name || 'Product'),
  variantName: labels.variant ?? String(row?.variant_name || 'Standard'),
  quantity: Math.max(1, Number(row?.quantity || 1)),
  unitPrice: Number(row?.unit_price || 0),
  lineTotal: Number(row?.line_total || 0),
  thumbnail: String(row?.thumbnail || FALLBACK_IMAGE),
});

/**
 * Loose items, then each hamper's box and packed items. The cart API keeps
 * hamper lines out of `items`; they are flattened back in here so the summary
 * lists everything being paid for and the subtotal adds up.
 */
const mapCheckoutItems = (payload: any): CheckoutCartItem[] => {
  const rows = payload?.data?.items;
  const loose = Array.isArray(rows) ? rows.map((row: any) => mapCheckoutRow(row)) : [];
  const hampers = Array.isArray(payload?.data?.hampers) ? payload.data.hampers : [];
  const packed: CheckoutCartItem[] = [];
  for (const hamper of hampers) {
    const name = String(hamper?.template?.name || 'Hamper');
    const message = String(hamper?.gift_message || '').trim();
    if (hamper?.box) {
      packed.push(mapCheckoutRow(hamper.box, {
        name: `🎁 ${name}`,
        variant: message ? `Gift message: “${message}”` : 'Hamper box',
      }));
    }
    for (const item of Array.isArray(hamper?.items) ? hamper.items : []) {
      packed.push(mapCheckoutRow(item, {
        variant: `In ${name} · ${String(item?.variant_name || item?.hamper_slot_label || '')}`,
      }));
    }
  }
  return [...loose, ...packed];
};

const mapProfileAddressToCheckout = (address: ProfileAddressData | null | undefined) => {
  if (!address) return null;
  return {
    full_name: String(address.full_name || ''),
    line1: String(address.line1 || ''),
    line2: String(address.line2 || ''),
    city: String(address.city || ''),
    state: String(address.state || ''),
    pincode: String(address.postal_code || ''),
    country: String(address.country || 'India'),
    phone: String(address.phone || ''),
    area: '',
  };
};

const toOrderAddressPayload = (address: {
  full_name: string;
  line1: string;
  line2: string;
  city: string;
  state: string;
  pincode: string;
  country: string;
  phone: string;
  area?: string;
}) => ({
  full_name: address.full_name,
  line1: address.line1,
  line2: address.line2,
  city: address.city,
  state: address.state,
  pincode: address.pincode,
  country: address.country,
  phone: address.phone,
});

const pickAddress = (addresses: ProfileAddressData[], type: 'shipping' | 'billing') => {
  const sameType = addresses.filter((row) => row.address_type === type);
  const preferred =
    sameType.find((row) => row.is_default) ||
    sameType[0] ||
    addresses.find((row) => row.is_default) ||
    addresses[0];
  return preferred || null;
};

export const CheckoutPage: React.FC = () => {
  const { formatCurrency } = useCurrency();
  const [cartLoading, setCartLoading] = useState(true);
  const [cartError, setCartError] = useState('');
  const [items, setItems] = useState<CheckoutCartItem[]>([]);
  const [couponInput, setCouponInput] = useState('');
  const [appliedCouponCode, setAppliedCouponCode] = useState('');
  const [discountAmount, setDiscountAmount] = useState(0);
  const [couponError, setCouponError] = useState('');
  const [couponLoading, setCouponLoading] = useState(false);
  const [couponPanelOpen, setCouponPanelOpen] = useState(false);
  const [couponListOpen, setCouponListOpen] = useState(false);
  const [couponListLoading, setCouponListLoading] = useState(false);
  const [couponListError, setCouponListError] = useState('');
  const [availableCoupons, setAvailableCoupons] = useState<CartCouponSummary[]>([]);
  const [applyingCouponCode, setApplyingCouponCode] = useState('');
  const [mobileOrderSummaryOpen, setMobileOrderSummaryOpen] = useState(false);

  const [shippingAddress, setShippingAddress] = useState({
    full_name: '',
    line1: '',
    line2: '',
    city: '',
    state: '',
    pincode: '',
    country: 'India',
    phone: '',
    area: '',
  });

  const [billingSameAsShipping, setBillingSameAsShipping] = useState(true);
  const [billingAddress, setBillingAddress] = useState({
    full_name: '',
    line1: '',
    line2: '',
    city: '',
    state: '',
    pincode: '',
    country: 'India',
    phone: '',
    area: '',
  });
  const [shippingFieldsLocked, setShippingFieldsLocked] = useState(false);
  const [billingFieldsLocked, setBillingFieldsLocked] = useState(false);

  const [paymentMethod, setPaymentMethod] = useState<CheckoutPaymentMethod>(FALLBACK_PAYMENT_OPTIONS[0].value);
  const [paymentOptions, setPaymentOptions] = useState<PaymentOption[]>(FALLBACK_PAYMENT_OPTIONS);
  const [shippingCharge, setShippingCharge] = useState(0);
  // "ship" or "pickup" (collect from the Puri store: no address, no shipping).
  const [deliveryMode, setDeliveryMode] = useState<'ship' | 'pickup'>('ship');
  const [pickupAllowed, setPickupAllowed] = useState(true);
  const [freeShippingThreshold, setFreeShippingThreshold] = useState(0);
  const [taxAmount, setTaxAmount] = useState(0);
  const [shippingLoading, setShippingLoading] = useState(false);
  const [shippingError, setShippingError] = useState('');

  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState('');
  // 'otp' = passwordless: confirm email with a 6-digit code (account is created
  // on the fly for new shoppers). 'login' = existing customers with a password.
  const [authMode, setAuthMode] = useState<'otp' | 'login'>('otp');
  const [loginForm, setLoginForm] = useState({ email: '', password: '' });
  const [otpStep, setOtpStep] = useState<'email' | 'code'>('email');
  const [otpEmail, setOtpEmail] = useState('');
  const [otpCode, setOtpCode] = useState('');
  const [otpInfo, setOtpInfo] = useState('');
  const [resendIn, setResendIn] = useState(0);
  const [loginTurnstileToken, setLoginTurnstileToken] = useState('');
  const [loginTurnstileResetKey, setLoginTurnstileResetKey] = useState(0);
  const { turnstileEnabled, turnstileSiteKey } = useTurnstileConfig();

  const [placingOrder, setPlacingOrder] = useState(false);
  const [orderError, setOrderError] = useState('');
  const [orderNotes, setOrderNotes] = useState('');
  // Hamper orders ask for a preferred delivery (or pickup) date; the exact
  // time is confirmed with the customer by call / WhatsApp before dispatch.
  const [cartHasHamper, setCartHasHamper] = useState(false);
  const [deliveryDate, setDeliveryDate] = useState('');
  const [hamperLeadDays, setHamperLeadDays] = useState(2);
  const earliestHamperDate = useMemo(() => {
    const d = new Date();
    d.setDate(d.getDate() + hamperLeadDays);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }, [hamperLeadDays]);
  const [contactEmail, setContactEmail] = useState('');
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const navigate = useNavigate();

  const isAuthenticated = Boolean(localStorage.getItem('auth_token'));
  // Guest checkout: no email code, no account. Name, phone and address are still
  // needed for the courier; email is optional. The admin can switch it off
  // (checkout_guest_enabled), which puts this page back to email-code-only.
  const [guestCheckoutAllowed, setGuestCheckoutAllowed] = useState(true);
  const [guestMode, setGuestMode] = useState(false);
  const isGuest = !isAuthenticated && guestMode && guestCheckoutAllowed;
  const canCheckout = isAuthenticated || isGuest;

  const syncCartPricing = (payload: any) => {
    const data = payload?.data || {};
    setCartHasHamper(Array.isArray(data?.hampers) && data.hampers.length > 0);
    const couponCode = String(data?.coupon_code || '').trim();
    setAppliedCouponCode(couponCode);
    setCouponInput((prev) => prev || couponCode);
    setDiscountAmount(Number(data?.discount || 0));
  };

  const inputErrorClass = (key: string) =>
    fieldErrors[key] ? 'border-red-500 focus-visible:ring-red-200 focus-visible:ring-2' : '';

  const focusFieldByKey = (key: string) => {
    const target = document.querySelector<HTMLElement>(`[data-field-key="${key}"]`);
    if (!target) return;
    target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    if ('focus' in target) {
      window.setTimeout(() => target.focus(), 120);
    }
  };

  const applyValidationErrors = (errors: Record<string, string>, fallbackMessage: string) => {
    setFieldErrors(errors);
    setOrderError(fallbackMessage);
    const firstKey = Object.keys(errors)[0];
    if (firstKey) focusFieldByKey(firstKey);
  };

  const clearFieldError = (key: string) => {
    setFieldErrors((prev) => {
      if (!prev[key]) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  const resetTurnstile = useCallback(() => {
    setLoginTurnstileToken('');
    setLoginTurnstileResetKey((prev) => prev + 1);
  }, []);

  useEffect(() => {
    resetTurnstile();
    setAuthError('');
  }, [authMode, otpStep, resetTurnstile]);

  useEffect(() => {
    if (resendIn <= 0) return undefined;
    const timer = window.setTimeout(() => setResendIn((prev) => Math.max(0, prev - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [resendIn]);

  const loadCart = async () => {
    try {
      setCartLoading(true);
      setCartError('');
      const response = await cartService.getCart();
      setItems(mapCheckoutItems(response));
      syncCartPricing(response);
    } catch {
      setItems([]);
      setAppliedCouponCode('');
      setDiscountAmount(0);
      setCartError('Unable to load cart for checkout.');
    } finally {
      setCartLoading(false);
    }
  };

  const fetchLatestCartItems = async (): Promise<CheckoutCartItem[]> => {
    const response = await cartService.getCart();
    syncCartPricing(response);
    return mapCheckoutItems(response);
  };

  const loadCoupons = async () => {
    try {
      setCouponListLoading(true);
      setCouponListError('');
      const response = await cartService.listCoupons();
      setAvailableCoupons(Array.isArray(response?.data?.coupons) ? response.data.coupons : []);
    } catch (error: any) {
      setAvailableCoupons([]);
      setCouponListError(error?.response?.data?.message || 'Unable to load coupons right now.');
    } finally {
      setCouponListLoading(false);
    }
  };

  const loadPaymentMethods = async () => {
    const providerToMethod: Record<string, CheckoutPaymentMethod> = {
      cashfree: 'cashfree',
      razorpay: 'razorpay',
      phonepe: 'phonepe',
    };

    try {
      const response = await apiClient.get('/v1/payments/providers/');
      const rows = Array.isArray(response?.data?.data) ? (response.data.data as ProviderRow[]) : [];
      const dynamic: PaymentOption[] = [];

      for (const row of rows) {
        const provider = String(row?.name || '').toLowerCase().trim();
        const method = providerToMethod[provider];
        if (!method) continue;
        if (dynamic.some((item) => item.value === method)) continue;
        dynamic.push({
          value: method,
          label: String(row?.display_name || provider).trim() || provider,
        });
      }

      const finalOptions = (dynamic.length ? dynamic : FALLBACK_PAYMENT_OPTIONS)
        .filter((item, index, arr) => arr.findIndex((x) => x.value === item.value) === index);
      setPaymentOptions(finalOptions);
      if (!finalOptions.some((option) => option.value === paymentMethod)) {
        setPaymentMethod(finalOptions[0].value);
      }
    } catch {
      setPaymentOptions(FALLBACK_PAYMENT_OPTIONS);
      if (!FALLBACK_PAYMENT_OPTIONS.some((option) => option.value === paymentMethod)) {
        setPaymentMethod(FALLBACK_PAYMENT_OPTIONS[0].value);
      }
    }
  };

  const hydrateProfile = async () => {
    try {
      const raw = localStorage.getItem('auth_user');
      if (raw) {
        const cached = JSON.parse(raw) as AuthUserCache;
        const full = `${cached.first_name || ''} ${cached.last_name || ''}`.trim();
        setShippingAddress((prev) => ({
          ...prev,
          full_name: prev.full_name || full,
          phone: prev.phone || String(cached.phone || ''),
        }));
        setContactEmail((prev) => prev || String(cached.email || ''));
        setLoginForm((prev) => ({ ...prev, email: prev.email || String(cached.email || '') }));
      }
    } catch {
      // ignore malformed local cache
    }

    // Read current auth state at call-time to avoid stale closure values
    // right after login/create-account on this same page.
    if (!localStorage.getItem('auth_token')) return;

    try {
      const response = await apiClient.get('/v1/auth/profile/');
      const data = response?.data?.data || {};
      const full = `${data.first_name || ''} ${data.last_name || ''}`.trim();
      setShippingAddress((prev) => ({
        ...prev,
        full_name: prev.full_name || full,
        phone: prev.phone || String(data.phone || ''),
      }));
      setContactEmail((prev) => prev || String(data.email || ''));
      localStorage.setItem('auth_user', JSON.stringify(data));
    } catch {
      // ignore profile fetch issues
    }

    try {
      const response = await profileService.getAddresses();
      const addresses = Array.isArray(response?.data) ? (response.data as ProfileAddressData[]) : [];
      if (addresses.length === 0) return;

      const shipping = mapProfileAddressToCheckout(pickAddress(addresses, 'shipping'));
      const billing = mapProfileAddressToCheckout(pickAddress(addresses, 'billing'));

      if (shipping) {
        setShippingAddress((prev) => ({
          ...prev,
          full_name: prev.full_name || shipping.full_name,
          line1: prev.line1 || shipping.line1,
          line2: prev.line2 || shipping.line2,
          city: prev.city || shipping.city,
          state: prev.state || shipping.state,
          pincode: prev.pincode || shipping.pincode,
          country: prev.country || shipping.country,
          phone: prev.phone || shipping.phone,
        }));
      }

      if (billing) {
        const hasDifferentBilling =
          !!shipping &&
          (
            billing.line1 !== shipping.line1 ||
            billing.pincode !== shipping.pincode ||
            billing.city !== shipping.city ||
            billing.state !== shipping.state
          );
        if (hasDifferentBilling) setBillingSameAsShipping(false);

        setBillingAddress((prev) => ({
          ...prev,
          full_name: prev.full_name || billing.full_name,
          line1: prev.line1 || billing.line1,
          line2: prev.line2 || billing.line2,
          city: prev.city || billing.city,
          state: prev.state || billing.state,
          pincode: prev.pincode || billing.pincode,
          country: prev.country || billing.country,
          phone: prev.phone || billing.phone,
        }));
      } else if (shipping) {
        setBillingAddress((prev) => ({
          ...prev,
          full_name: prev.full_name || shipping.full_name,
          line1: prev.line1 || shipping.line1,
          line2: prev.line2 || shipping.line2,
          city: prev.city || shipping.city,
          state: prev.state || shipping.state,
          pincode: prev.pincode || shipping.pincode,
          country: prev.country || shipping.country,
          phone: prev.phone || shipping.phone,
        }));
      }
    } catch {
      // ignore saved address fetch issues
    }
  };

  useEffect(() => {
    void loadCart();
    void hydrateProfile();
    void loadPaymentMethods();
  }, []);

  useEffect(() => {
    settingsService
      .getPublic()
      .then((response: any) => {
        const value = response?.data?.checkout_guest_enabled;
        if (value === false || value === 'false') setGuestCheckoutAllowed(false);
        const lead = Number(response?.data?.hamper_min_delivery_days);
        if (Number.isFinite(lead) && lead >= 0) setHamperLeadDays(lead);
        const pickup = response?.data?.checkout_store_pickup_enabled;
        if (pickup === false || pickup === 'false') {
          setPickupAllowed(false);
          setDeliveryMode('ship');
        }
      })
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    const onCartUpdated = () => {
      void loadCart();
    };

    window.addEventListener('aurora:cart-updated', onCartUpdated as EventListener);
    return () => {
      window.removeEventListener('aurora:cart-updated', onCartUpdated as EventListener);
    };
  }, []);

  const handleShippingAutoResolved = useCallback((payload: { city: string; state: string; area: string; areas: string[]; pincode: string }, source: 'pincode' | 'gps') => {
    setShippingAddress((prev) => ({
      ...prev,
      city: payload.city || prev.city,
      state: payload.state || prev.state,
      area: payload.area || prev.area,
      pincode: source === 'gps' && prev.pincode ? prev.pincode : (payload.pincode || prev.pincode),
      line2: prev.line2 || payload.area || prev.line2,
    }));
    if (payload.city || payload.state) {
      setShippingFieldsLocked(true);
    }
  }, []);

  const handleBillingAutoResolved = useCallback((payload: { city: string; state: string; area: string; areas: string[]; pincode: string }, source: 'pincode' | 'gps') => {
    setBillingAddress((prev) => ({
      ...prev,
      city: payload.city || prev.city,
      state: payload.state || prev.state,
      area: payload.area || prev.area,
      pincode: source === 'gps' && prev.pincode ? prev.pincode : (payload.pincode || prev.pincode),
      line2: prev.line2 || payload.area || prev.line2,
    }));
    if (payload.city || payload.state) {
      setBillingFieldsLocked(true);
    }
  }, []);

  const shippingAutoFill = useAddressAutoFill({
    pincode: shippingAddress.pincode,
    onResolved: handleShippingAutoResolved,
  });

  const billingAutoFill = useAddressAutoFill({
    pincode: billingAddress.pincode,
    onResolved: handleBillingAutoResolved,
    enabled: !billingSameAsShipping,
  });

  const subtotal = useMemo(() => items.reduce((sum, item) => sum + item.lineTotal, 0), [items]);
  const total = useMemo(
    () => Math.max(0, subtotal - discountAmount + shippingCharge + taxAmount),
    [subtotal, discountAmount, shippingCharge, taxAmount]
  );
  const showPaymentMethodSelection = paymentOptions.length > 1;
  const orderActionLabel = 'Proceed to Payment';

  const handleApplyCoupon = async (codeOverride?: string) => {
    const code = (codeOverride || couponInput).trim();
    if (!code) {
      setCouponError('Enter a coupon code.');
      return;
    }

    try {
      setCouponLoading(true);
      setApplyingCouponCode(code.toUpperCase());
      setCouponError('');
      const response = await cartService.applyCoupon(code);
      setItems(mapCheckoutItems(response));
      syncCartPricing(response);
      setCouponInput(code.toUpperCase());
      if (couponListOpen) {
        void loadCoupons();
      }
    } catch (error: any) {
      setCouponError(error?.response?.data?.message || 'Unable to apply coupon.');
    } finally {
      setCouponLoading(false);
      setApplyingCouponCode('');
    }
  };

  useEffect(() => {
    if (!couponListOpen) return;
    void loadCoupons();
  }, [couponListOpen, items.length, subtotal, appliedCouponCode]);

  useEffect(() => {
    let cancelled = false;

    const timer = window.setTimeout(async () => {
      if (!items.length) {
        setShippingCharge(0);
        setTaxAmount(0);
        setShippingError('');
        return;
      }

      try {
        setShippingLoading(true);
        setShippingError('');
        const response = await cartService.calculateSurcharge({
          shipping_address: {
            country: shippingAddress.country || 'India',
            state: shippingAddress.state,
            pincode: shippingAddress.pincode,
          },
          payment_method: paymentMethod,
        });
        if (cancelled) return;
        const data = response?.data || {};
        // Collected from the store: nothing to ship, nothing to charge.
        setShippingCharge(deliveryMode === 'pickup' ? 0 : Number(data.shipping_total || 0));
        setTaxAmount(Number(data.tax_total || 0));
        setFreeShippingThreshold(Number(data.free_shipping_threshold || 0));
      } catch {
        if (cancelled) return;
        setFreeShippingThreshold(0);
        setShippingCharge(0);
        setTaxAmount(0);
        setShippingError('Unable to fetch live shipping/tax for current address.');
      } finally {
        if (!cancelled) setShippingLoading(false);
      }
    }, 350);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [items, paymentMethod, shippingAddress.country, shippingAddress.state, shippingAddress.pincode, deliveryMode]);

  /** Store tokens, merge the guest cart into the account, and reload checkout data. */
  const completeAuth = async (payload: { access?: unknown; refresh?: unknown; user?: unknown }) => {
    const access = String(payload.access || '');
    const refresh = String(payload.refresh || '');
    if (!access) {
      setAuthError('Sign-in failed. Please try again.');
      return false;
    }

    const existingGuestSession = cartService.getGuestCartToken();

    localStorage.setItem('auth_token', access);
    if (refresh) localStorage.setItem('refresh_token', refresh);
    if (payload.user) localStorage.setItem('auth_user', JSON.stringify(payload.user));
    window.dispatchEvent(new CustomEvent('aurora:auth-changed'));

    try {
      await cartService.mergeGuestCart(existingGuestSession);
    } catch {
      // do not block checkout auth on merge issue
    }

    window.dispatchEvent(new CustomEvent('aurora:cart-updated'));
    await hydrateProfile();
    await loadCart();
    return true;
  };

  const handleLogin = async () => {
    try {
      setAuthLoading(true);
      setAuthError('');
      const validationErrors: Record<string, string> = {};
      if (!loginForm.email.trim()) validationErrors['login.email'] = 'Email is required.';
      if (!loginForm.password.trim()) validationErrors['login.password'] = 'Password is required.';
      if (loginForm.email.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(loginForm.email.trim())) {
        validationErrors['login.email'] = 'Please enter a valid email address.';
      }
      if (Object.keys(validationErrors).length) {
        setFieldErrors((prev) => ({ ...prev, ...validationErrors }));
        setAuthError('Please correct highlighted fields.');
        focusFieldByKey(Object.keys(validationErrors)[0]);
        return;
      }
      if (turnstileEnabled && !loginTurnstileToken) {
        setAuthError('Please complete CAPTCHA verification.');
        return;
      }

      const response = await apiClient.post('/v1/auth/login/', {
        email: loginForm.email,
        password: loginForm.password,
        turnstile_token: loginTurnstileToken,
      });
      const ok = await completeAuth(response?.data?.data || {});
      if (ok) setLoginForm((prev) => ({ ...prev, password: '' }));
      resetTurnstile();
    } catch (error: any) {
      setAuthError(error?.response?.data?.message || 'Unable to login. Please try again.');
      resetTurnstile();
    } finally {
      setAuthLoading(false);
    }
  };

  const sendCheckoutCode = async () => {
    const email = otpEmail.trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      setFieldErrors((prev) => ({ ...prev, 'otp.email': 'Please enter a valid email address.' }));
      focusFieldByKey('otp.email');
      return;
    }
    if (turnstileEnabled && !loginTurnstileToken) {
      setAuthError('Please complete CAPTCHA verification.');
      return;
    }
    try {
      setAuthLoading(true);
      setAuthError('');
      const response = await apiClient.post('/v1/auth/checkout/otp/request/', {
        email,
        turnstile_token: loginTurnstileToken,
      });
      const resendAfter = Number(response?.data?.data?.resend_after || 60);
      setOtpInfo(`We've sent a 6-digit code to ${email}. It may take a minute to arrive — check spam too.`);
      setOtpCode('');
      setResendIn(resendAfter);
      setOtpStep('code');
    } catch (error: unknown) {
      const body = readApiErrorBody(error);
      const retryAfter = Number(body?.errors?.retry_after || 0);
      if (retryAfter > 0) setResendIn(retryAfter);
      setAuthError(body?.message || 'Could not send the code. Please try again.');
      resetTurnstile();
    } finally {
      setAuthLoading(false);
    }
  };

  const verifyCheckoutCode = async () => {
    if (!/^\d{6}$/.test(otpCode)) {
      setAuthError('Enter the 6-digit code from your email.');
      return;
    }
    if (turnstileEnabled && !loginTurnstileToken) {
      setAuthError('Please complete CAPTCHA verification.');
      return;
    }
    try {
      setAuthLoading(true);
      setAuthError('');
      const response = await apiClient.post('/v1/auth/login/otp/verify/', {
        email: otpEmail.trim(),
        code: otpCode,
        turnstile_token: loginTurnstileToken,
      });
      const ok = await completeAuth(response?.data?.data || {});
      if (ok) {
        setContactEmail((prev) => prev || otpEmail.trim());
        setOtpCode('');
      }
    } catch (error: unknown) {
      setAuthError(readApiErrorBody(error)?.message || 'That code did not work. Please try again.');
      resetTurnstile();
    } finally {
      setAuthLoading(false);
    }
  };

  const placeOrder = async () => {
    if (!canCheckout) {
      setOrderError(
        guestCheckoutAllowed
          ? 'Please confirm your email above, or continue as a guest.'
          : 'Please confirm your email above to continue.',
      );
      return;
    }

    // Guests pay through Razorpay only — the other gateways' session endpoints
    // still need an account.
    if (isGuest && paymentMethod !== 'razorpay') {
      setOrderError('Guest checkout supports Razorpay payments. Please choose Razorpay or sign in.');
      return;
    }

    if (!items.length) {
      setOrderError('Your cart is empty.');
      return;
    }

    const normalizedEmail = contactEmail.trim();
    const normalizedPhone = String(shippingAddress.phone || '').replace(/\D/g, '');
    const normalizedPincode = String(shippingAddress.pincode || '').replace(/\D/g, '');

    const validationErrors: Record<string, string> = {};
    if (!shippingAddress.full_name.trim()) validationErrors['shipping.full_name'] = 'Full Name is required.';
    if (!normalizedEmail && !isGuest) validationErrors['contact_email'] = 'Email is required.';
    if (normalizedEmail && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(normalizedEmail)) {
      validationErrors['contact_email'] = 'Please enter a valid email address.';
    }
    if (!normalizedPhone) validationErrors['shipping.phone'] = 'Phone number is required.';
    if (normalizedPhone && normalizedPhone.length < 10) validationErrors['shipping.phone'] = 'Enter a valid phone number.';
    const isPickup = deliveryMode === 'pickup';
    if (!isPickup) {
      if (!shippingAddress.line1.trim()) validationErrors['shipping.line1'] = 'Address Line 1 is required.';
      if (!shippingAddress.city.trim()) validationErrors['shipping.city'] = 'City is required.';
      if (!shippingAddress.state.trim()) validationErrors['shipping.state'] = 'State is required.';
      if (!normalizedPincode) validationErrors['shipping.pincode'] = 'ZIP / Pincode is required.';
      if (normalizedPincode && normalizedPincode.length !== 6) validationErrors['shipping.pincode'] = 'Enter a valid 6-digit pincode.';
    }

    if (!billingSameAsShipping && !isPickup) {
      const billingPhone = String(billingAddress.phone || '').replace(/\D/g, '');
      const billingPincode = String(billingAddress.pincode || '').replace(/\D/g, '');
      if (!billingAddress.full_name.trim()) validationErrors['billing.full_name'] = 'Full Name is required.';
      if (!billingPhone) validationErrors['billing.phone'] = 'Phone number is required.';
      if (billingPhone && billingPhone.length < 10) validationErrors['billing.phone'] = 'Enter a valid phone number.';
      if (!billingAddress.line1.trim()) validationErrors['billing.line1'] = 'Address Line 1 is required.';
      if (!billingAddress.city.trim()) validationErrors['billing.city'] = 'City is required.';
      if (!billingAddress.state.trim()) validationErrors['billing.state'] = 'State is required.';
      if (!billingPincode) validationErrors['billing.pincode'] = 'ZIP / Pincode is required.';
      if (billingPincode && billingPincode.length !== 6) validationErrors['billing.pincode'] = 'Enter a valid 6-digit pincode.';
    }

    if (cartHasHamper) {
      if (!deliveryDate) validationErrors['delivery_date'] = `Choose a preferred ${isPickup ? 'pickup' : 'delivery'} date for your hamper.`;
      else if (deliveryDate < earliestHamperDate) validationErrors['delivery_date'] = 'Please choose a later date.';
    }

    if (Object.keys(validationErrors).length > 0) {
      applyValidationErrors(validationErrors, 'Please correct highlighted fields before proceeding.');
      return;
    }
    setFieldErrors({});

    try {
      setPlacingOrder(true);
      setOrderError('');

      const latestItems = await fetchLatestCartItems();
      setItems(latestItems);
      if (!latestItems.length) {
        setOrderError('Your cart is empty on the server. Please refresh your cart and add the item again before checkout.');
        return;
      }

      const pickupContact = { full_name: shippingAddress.full_name.trim(), phone: shippingAddress.phone.trim(), country: 'India' };
      const response = await ordersService.placeOrder({
        shipping_address: isPickup ? pickupContact : toOrderAddressPayload(shippingAddress),
        billing_address: isPickup
          ? pickupContact
          : toOrderAddressPayload(billingSameAsShipping ? shippingAddress : billingAddress),
        fulfilment_type: deliveryMode,
        payment_method: paymentMethod,
        shipping_cost: shippingCharge,
        coupon_code: appliedCouponCode || couponInput.trim(),
        notes: orderNotes.trim(),
        guest_email: normalizedEmail,
        create_account: false,
        save_address: !isGuest && !isPickup,
        guest_checkout: isGuest,
        ...(cartHasHamper ? { delivery_date: deliveryDate } : {}),
      });

      const placedOrder = response?.data || null;
      const authPayload = placedOrder?.auth;
      if (authPayload?.access) {
        localStorage.setItem('auth_token', String(authPayload.access));
        if (authPayload.refresh) localStorage.setItem('refresh_token', String(authPayload.refresh));
        if (authPayload.user) localStorage.setItem('auth_user', JSON.stringify(authPayload.user));
        window.dispatchEvent(new CustomEvent('aurora:auth-changed'));
        await hydrateProfile();
      }
      if (placedOrder) {
        const { auth: _auth, guest_token: guestToken, ...orderSnapshot } = placedOrder;
        sessionStorage.setItem('aurora_last_order', JSON.stringify(orderSnapshot));
        // A guest's proof that this order is theirs, for paying, the thank-you
        // page and cancelling a dismissed checkout. Session-only by design.
        if (guestToken) sessionStorage.setItem(GUEST_ORDER_TOKEN_KEY, String(guestToken));
        else sessionStorage.removeItem(GUEST_ORDER_TOKEN_KEY);
      } else {
        sessionStorage.removeItem('aurora_last_order');
      }
      if (placedOrder?.id) {
        const providerByMethod: Partial<Record<CheckoutPaymentMethod, string>> = {
          cashfree: 'cashfree',
          razorpay: 'razorpay',
          phonepe: 'phonepe',
        };
        const provider = providerByMethod[paymentMethod];

        if (!provider) {
          setOrderError('Order placed, but selected payment provider is unavailable.');
          return;
        }

        try {
          const returnUrl = `${window.location.origin}/order/thank-you?order_id=${encodeURIComponent(String(placedOrder.id))}`;

          if (provider === 'razorpay') {
            try {
              const createOrderResponse = await paymentsService.createRazorpayOrder({
                order_id: String(placedOrder.id),
                amount: Number(placedOrder.grand_total || total),
                currency: String(placedOrder.currency || 'INR'),
              });
              const razorpayOrder = createOrderResponse?.data as {
                razorpay_order_id?: string;
                amount?: string | number;
                currency?: string;
                key_id?: string;
              } | undefined;

              const razorpayOrderId = String(razorpayOrder?.razorpay_order_id || '').trim();
              const razorpayKeyId = String(razorpayOrder?.key_id || '').trim();
              const razorpayAmount = Number(razorpayOrder?.amount || placedOrder.grand_total || total);
              const razorpayCurrency = String(razorpayOrder?.currency || placedOrder.currency || 'INR').trim() || 'INR';

              if (!razorpayOrderId || !razorpayKeyId || !Number.isFinite(razorpayAmount) || razorpayAmount <= 0) {
                throw new Error('Razorpay order could not be created.');
              }

              await loadRazorpaySdk();
              const RazorpayCtor = window.Razorpay;
              if (!RazorpayCtor) {
                throw new Error('Razorpay SDK is unavailable.');
              }

              await new Promise<void>((resolve, reject) => {
                let paymentCompleted = false;
                let cancellationQueued = false;
                const queueOrderCancellation = (reason: string) => {
                  if (paymentCompleted || cancellationQueued) return;
                  cancellationQueued = true;
                  void ordersService.cancelMyOrder(String(placedOrder.id), reason).catch(() => {
                    // Best-effort cleanup: order cancellation can fail if state already changed.
                  });
                };

                const razorpay = new RazorpayCtor({
                  key: razorpayKeyId,
                  amount: Math.round(razorpayAmount * 100),
                  currency: razorpayCurrency,
                  order_id: razorpayOrderId,
                  name: 'Aurora Blings',
                  description: 'Order Payment',
                  prefill: {
                    name: String(shippingAddress.full_name || '').trim(),
                    email: normalizedEmail,
                    contact: normalizedPhone,
                  },
                  theme: {
                    color: '#517b4b',
                  },
                  handler: async (response: any) => {
                    try {
                      paymentCompleted = true;
                      await paymentsService.verifyRazorpayPayment({
                        razorpay_order_id: String(response?.razorpay_order_id || '').trim(),
                        razorpay_payment_id: String(response?.razorpay_payment_id || '').trim(),
                        razorpay_signature: String(response?.razorpay_signature || '').trim(),
                      });
                      window.dispatchEvent(new CustomEvent('aurora:cart-updated'));
                      await loadCart();
                      navigate(`/order/thank-you?order_id=${encodeURIComponent(String(placedOrder.id))}`);
                      resolve();
                    } catch (verificationError: any) {
                      const verificationMessage = verificationError?.response?.data?.message || 'Payment verification failed. Please contact support if the amount was debited.';
                      const error = new Error(verificationMessage);
                      error.name = 'RazorpayVerificationFailed';
                      reject(error);
                    }
                  },
                  modal: {
                    ondismiss: () => {
                      queueOrderCancellation('Razorpay checkout cancelled by customer.');
                      const error = new Error('Payment cancelled. The order was cancelled and reserved stock has been released.');
                      error.name = 'RazorpayCheckoutCancelled';
                      reject(error);
                    },
                  },
                });

                razorpay.on('payment.failed', (response: any) => {
                  queueOrderCancellation('Razorpay payment failed during checkout.');
                  const message =
                    String(response?.error?.description || '').trim() ||
                    'Payment failed. The order was cancelled and reserved stock has been released.';
                  const error = new Error(message);
                  error.name = 'RazorpayPaymentFailed';
                  reject(error);
                });

                razorpay.open();
              });
              return;
            } catch (razorpayError: any) {
              const fallbackMessage = String(razorpayError?.message || razorpayError?.response?.data?.message || '').trim();
              setOrderError(
                fallbackMessage ||
                'Order placed, but Standard Razorpay Checkout could not be started. Please retry payment from your order details.'
              );
              return;
            }
          }

          const paymentResponse = await paymentsService.initiatePayment({
            order_id: String(placedOrder.id),
            provider,
            return_url: returnUrl,
          });
          const txn = paymentResponse?.data || null;
          const paymentTarget = String(txn?.payment_url || '').trim();

          if (provider === 'cashfree') {
            if (!paymentTarget) {
              throw new Error('Payment session could not be created.');
            }

            // Cashfree returns a payment_session_id, not a hosted URL.
            if (/^https?:\/\//i.test(paymentTarget)) {
              window.location.href = paymentTarget;
              return;
            }
            await openCashfreeCheckout(paymentTarget);
            return;
          }

          if (/^https?:\/\//i.test(paymentTarget)) {
            window.location.href = paymentTarget;
            return;
          }

          setOrderError('Order placed, but payment session could not be started. Please retry payment from your order details.');
          return;
        } catch (paymentError: any) {
          const serverMessage = paymentError?.response?.data?.message || paymentError?.message;
          setOrderError(serverMessage || 'Order placed, but payment session could not be started.');
          return;
        }
      }

      window.dispatchEvent(new CustomEvent('aurora:cart-updated'));
      await loadCart();
      navigate('/order/thank-you', { state: { order: placedOrder } });
    } catch (error: any) {
      const serverMessage = String(error?.response?.data?.message || '').trim();
      if (serverMessage.toLowerCase() === 'cannot place an order from an empty cart.') {
        await loadCart();
        setOrderError('Your cart is empty on the server. Please refresh your cart and add the item again before checkout.');
        return;
      }
      setOrderError(serverMessage || 'Unable to place order right now.');
    } finally {
      setPlacingOrder(false);
    }
  };

  return (
    <div className="bg-transparent pb-32 pt-24 md:pb-24 md:pt-32">
      <div className="container mx-auto px-4 max-w-6xl">
        <div className="mb-6 flex items-center gap-3 md:mb-10 md:gap-4">
          <Link to="/cart" className="text-muted-foreground hover:text-primary transition-colors">
            <ArrowLeft size={20} />
          </Link>
          <div>
            <p className="text-[10px] font-bold uppercase tracking-[0.24em] text-muted-foreground">Aurora Blings</p>
            <h1 className="text-2xl font-bold tracking-tight italic md:text-4xl">Secure Checkout</h1>
          </div>
        </div>

        {cartError ? <p className="mb-4 text-sm text-red-600">{cartError}</p> : null}

        <div className="mb-5 rounded-2xl border border-border/70 bg-white/90 p-4 shadow-sm lg:hidden">
          <button
            type="button"
            onClick={() => setMobileOrderSummaryOpen((prev) => !prev)}
            className="flex w-full items-center justify-between gap-3 text-left"
          >
            <div>
              <p className="text-[10px] font-bold uppercase tracking-[0.24em] text-muted-foreground">Order Summary</p>
              <p className="text-sm font-semibold text-foreground">{items.length} item{items.length === 1 ? '' : 's'}</p>
            </div>
            <div className="flex items-center gap-3">
              <span className="text-lg font-bold text-primary">{formatCurrency(total)}</span>
              {mobileOrderSummaryOpen ? <ChevronUp size={18} /> : <ChevronDown size={18} />}
            </div>
          </button>

          {mobileOrderSummaryOpen ? (
            <div className="mt-4 space-y-4 border-t border-border/60 pt-4">
              {cartLoading ? (
                <p className="text-sm text-muted-foreground">Loading cart...</p>
              ) : items.length === 0 ? (
                <p className="text-sm text-muted-foreground">Your cart is empty. Add products to continue checkout.</p>
              ) : (
                <div className="space-y-3">
                  {items.map((item) => (
                    <div key={item.id} className="flex gap-3">
                      <div className="h-16 w-14 overflow-hidden rounded-lg border bg-muted">
                        <img src={item.thumbnail || FALLBACK_IMAGE} alt={item.productName} className="h-full w-full object-cover" />
                      </div>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-semibold">{item.productName}</p>
                        <p className="truncate text-xs text-muted-foreground">{item.variantName}</p>
                        <p className="text-xs text-muted-foreground">Qty {item.quantity} • {formatCurrency(item.lineTotal)}</p>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              <div className="space-y-3 border-t border-border/60 pt-4 text-sm">
                <FreeShippingProgress subtotal={subtotal} threshold={freeShippingThreshold} />
                <div className="flex justify-between">
                  <span className="text-muted-foreground">Subtotal</span>
                  <span className="font-medium">{formatCurrency(subtotal)}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-muted-foreground">Shipping</span>
                  <span className="font-medium">
                    {deliveryMode === 'pickup' ? 'Store pickup (free)' : shippingLoading ? 'Calculating...' : shippingCharge === 0 ? 'Free' : formatCurrency(shippingCharge)}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-muted-foreground">Tax</span>
                  <span className="font-medium">{formatCurrency(taxAmount)}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setCouponPanelOpen((prev) => !prev)}
                  className="flex w-full items-center justify-between rounded-xl border border-dashed border-border px-3 py-2 text-left"
                >
                  <span className="font-semibold text-foreground">
                    {appliedCouponCode ? `Coupon: ${appliedCouponCode}` : 'Apply Coupon'}
                  </span>
                  {couponPanelOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
                </button>
                {couponPanelOpen ? (
                  <div className="space-y-2">
                    <div className="flex gap-2">
                      <Input
                        placeholder="Enter coupon"
                        value={couponInput}
                        onChange={(e) => setCouponInput(e.target.value.toUpperCase())}
                        className={`rounded-xl ${couponError ? 'border-red-500 focus-visible:ring-red-200 focus-visible:ring-2' : ''}`}
                      />
                      <Button type="button" variant="outline" onClick={() => void handleApplyCoupon()} disabled={couponLoading}>
                        {couponLoading ? 'Applying...' : 'Apply'}
                      </Button>
                    </div>
                    {couponListOpen ? (
                      <button
                        type="button"
                        onClick={() => setCouponListOpen(false)}
                        className="text-xs font-semibold text-primary hover:underline"
                      >
                        Hide available coupons
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => {
                          setCouponListOpen(true);
                          void loadCoupons();
                        }}
                        className="text-xs font-semibold text-primary hover:underline"
                      >
                        View all available coupons
                      </button>
                    )}
                    {couponListOpen ? (
                      <>
                        <AvailableCouponsPanel
                          coupons={availableCoupons}
                          loading={couponListLoading}
                          applyingCode={applyingCouponCode}
                          onApply={(code) => {
                            setCouponInput(code);
                            void handleApplyCoupon(code);
                          }}
                        />
                        {couponListError ? <p className="text-xs text-red-600">{couponListError}</p> : null}
                      </>
                    ) : null}
                    {couponError ? <p className="text-xs text-red-600">{couponError}</p> : null}
                  </div>
                ) : null}
                <div className="flex justify-between">
                  <span className="text-muted-foreground">Discount</span>
                  <span className="font-medium text-emerald-700">- {formatCurrency(discountAmount)}</span>
                </div>
                <div className="flex justify-between border-t border-border/60 pt-3 text-base font-bold">
                  <span>Total</span>
                  <span className="text-primary">{formatCurrency(total)}</span>
                </div>
              </div>
            </div>
          ) : null}
        </div>

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12 lg:gap-12">
          <div className="lg:col-span-7 space-y-8">
            {isGuest ? (
              <section className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border bg-white p-5">
                <div>
                  <h2 className="text-base font-bold">Checking out as a guest</h2>
                  <p className="mt-0.5 text-sm text-muted-foreground">
                    No account needed. We only ask for what the courier needs to deliver.
                  </p>
                </div>
                <button
                  type="button"
                  className="text-sm font-semibold text-primary underline-offset-4 hover:underline"
                  onClick={() => setGuestMode(false)}
                >
                  Sign in instead
                </button>
              </section>
            ) : null}

            {!isAuthenticated && !isGuest ? (
              <section className="space-y-5 rounded-2xl border bg-white p-6">
                {authMode === 'otp' ? (
                  <>
                    <div>
                      <h2 className="text-xl font-bold">Confirm your email</h2>
                      <p className="mt-1 text-sm text-muted-foreground">
                        {otpStep === 'email'
                          ? "We'll email you a 6-digit code — no password needed. New here? Your account is set up automatically."
                          : otpInfo}
                      </p>
                    </div>

                    {otpStep === 'email' ? (
                      <form
                        className="grid grid-cols-1 gap-3"
                        onSubmit={(e) => {
                          e.preventDefault();
                          void sendCheckoutCode();
                        }}
                      >
                        <Input
                          data-field-key="otp.email"
                          type="email"
                          inputMode="email"
                          autoComplete="email"
                          placeholder="you@example.com"
                          className={inputErrorClass('otp.email')}
                          value={otpEmail}
                          onChange={(e) => {
                            setOtpEmail(e.target.value);
                            clearFieldError('otp.email');
                          }}
                        />
                        {fieldErrors['otp.email'] ? <p className="text-xs text-red-600">{fieldErrors['otp.email']}</p> : null}
                        <TurnstileWidget
                          enabled={turnstileEnabled}
                          siteKey={turnstileSiteKey}
                          resetKey={loginTurnstileResetKey}
                          onTokenChange={setLoginTurnstileToken}
                        />
                        <Button type="submit" disabled={authLoading || resendIn > 0} className="rounded-xl">
                          {authLoading ? 'Sending code...' : resendIn > 0 ? `Send code (${resendIn}s)` : 'Send code'}
                        </Button>
                      </form>
                    ) : (
                      <form
                        className="grid grid-cols-1 gap-3"
                        onSubmit={(e) => {
                          e.preventDefault();
                          void verifyCheckoutCode();
                        }}
                      >
                        <Input
                          data-field-key="otp.code"
                          type="text"
                          inputMode="numeric"
                          autoComplete="one-time-code"
                          maxLength={6}
                          placeholder="6-digit code"
                          className="text-center text-lg tracking-[0.5em] placeholder:text-base placeholder:tracking-normal"
                          value={otpCode}
                          onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                          autoFocus
                        />
                        <TurnstileWidget
                          enabled={turnstileEnabled}
                          siteKey={turnstileSiteKey}
                          resetKey={loginTurnstileResetKey}
                          onTokenChange={setLoginTurnstileToken}
                        />
                        <Button type="submit" disabled={authLoading || otpCode.length !== 6} className="rounded-xl">
                          {authLoading ? 'Checking...' : 'Continue to delivery'}
                        </Button>
                        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                          <button
                            type="button"
                            className="text-primary underline-offset-4 hover:underline"
                            onClick={() => {
                              setOtpStep('email');
                              setOtpCode('');
                            }}
                          >
                            Use a different email
                          </button>
                          <button
                            type="button"
                            disabled={resendIn > 0}
                            className="text-primary underline-offset-4 hover:underline disabled:text-muted-foreground disabled:no-underline"
                            onClick={() => setOtpStep('email')}
                          >
                            {resendIn > 0 ? `Resend code in ${resendIn}s` : 'Resend code'}
                          </button>
                        </div>
                      </form>
                    )}

                    <p className="text-xs text-muted-foreground">
                      Have a password?{' '}
                      <button type="button" className="font-semibold text-primary underline-offset-4 hover:underline" onClick={() => setAuthMode('login')}>
                        Log in instead
                      </button>
                    </p>
                  </>
                ) : (
                  <>
                    <h2 className="text-xl font-bold">Log in</h2>
                    <div className="grid grid-cols-1 gap-3">
                      <Input
                        data-field-key="login.email"
                        type="email"
                        autoComplete="email"
                        placeholder="Email"
                        className={inputErrorClass('login.email')}
                        value={loginForm.email}
                        onChange={(e) => {
                          setLoginForm((prev) => ({ ...prev, email: e.target.value }));
                          clearFieldError('login.email');
                        }}
                      />
                      {fieldErrors['login.email'] ? <p className="text-xs text-red-600">{fieldErrors['login.email']}</p> : null}
                      <Input
                        data-field-key="login.password"
                        type="password"
                        autoComplete="current-password"
                        placeholder="Password"
                        className={inputErrorClass('login.password')}
                        value={loginForm.password}
                        onChange={(e) => {
                          setLoginForm((prev) => ({ ...prev, password: e.target.value }));
                          clearFieldError('login.password');
                        }}
                      />
                      {fieldErrors['login.password'] ? <p className="text-xs text-red-600">{fieldErrors['login.password']}</p> : null}
                      <TurnstileWidget
                        enabled={turnstileEnabled}
                        siteKey={turnstileSiteKey}
                        resetKey={loginTurnstileResetKey}
                        onTokenChange={setLoginTurnstileToken}
                      />
                      <Button type="button" disabled={authLoading} onClick={() => void handleLogin()} className="rounded-xl">
                        {authLoading ? 'Signing in...' : 'Login to Continue'}
                      </Button>
                    </div>
                    <p className="text-xs text-muted-foreground">
                      No password?{' '}
                      <button type="button" className="font-semibold text-primary underline-offset-4 hover:underline" onClick={() => setAuthMode('otp')}>
                        Get a code by email
                      </button>
                    </p>
                  </>
                )}

                {authError ? <p className="text-sm text-red-600">{authError}</p> : null}

                {guestCheckoutAllowed ? (
                  <div className="border-t border-border/60 pt-4">
                    <Button
                      type="button"
                      variant="outline"
                      className="w-full rounded-xl"
                      onClick={() => {
                        setGuestMode(true);
                        setAuthError('');
                        setOrderError('');
                      }}
                    >
                      Continue as guest
                    </Button>
                    <p className="mt-2 text-center text-xs text-muted-foreground">
                      No account or email code. You&apos;ll still need a name, phone and address for delivery.
                    </p>
                  </div>
                ) : null}
              </section>
            ) : null}

            {canCheckout ? (
              <>
            <section className="space-y-6 rounded-2xl border border-border/70 bg-white p-5 shadow-sm md:p-6">
              <div className="flex items-center gap-3 text-primary">
                <h2 className="text-xl font-bold flex items-center gap-2">
                  <Truck size={20} /> {deliveryMode === 'pickup' ? 'Pick up details' : 'Shipping Information'}
                </h2>
              </div>

              {pickupAllowed ? (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Delivery">
                  {([
                    { id: 'ship', title: 'Ship to my address', hint: 'Delivered by courier' },
                    { id: 'pickup', title: 'Pick up from store', hint: 'Free · Clark Road, Puri' },
                  ] as const).map((option) => (
                    <button
                      key={option.id}
                      type="button"
                      role="radio"
                      aria-checked={deliveryMode === option.id}
                      onClick={() => setDeliveryMode(option.id)}
                      className={`rounded-xl border px-4 py-3 text-left text-sm ${
                        deliveryMode === option.id ? 'border-2 border-primary bg-primary/5 font-semibold' : 'border-border'
                      }`}
                    >
                      {option.title}
                      <span className="block text-xs font-normal text-muted-foreground">{option.hint}</span>
                    </button>
                  ))}
                </div>
              ) : null}
              {deliveryMode === 'pickup' ? (
                <p className="rounded-xl bg-muted/50 px-4 py-3 text-xs text-muted-foreground">
                  Collect from Aurora Blings, Shop Room, Ground Floor, Plot No. 368/1353, Khata No. 626/28, Kundheibenta Sahi, Clark Road, Puri - 752001.
                  We'll email you when your order is ready. Bring your order number or the phone number below.
                </p>
              ) : null}

              {cartHasHamper ? (
                <div className="space-y-2 rounded-xl border border-primary/30 bg-primary/5 p-4">
                  <label htmlFor="hamper-delivery-date" className="text-xs font-bold uppercase tracking-widest text-muted-foreground">
                    🎁 Preferred {deliveryMode === 'pickup' ? 'pickup' : 'delivery'} date for your hamper
                  </label>
                  <input
                    id="hamper-delivery-date"
                    type="date"
                    min={earliestHamperDate}
                    value={deliveryDate}
                    onChange={(e) => {
                      setDeliveryDate(e.target.value);
                      setFieldErrors((prev) => {
                        const next = { ...prev };
                        delete next['delivery_date'];
                        return next;
                      });
                    }}
                    className={`h-11 w-full rounded-xl border bg-white px-3 text-sm sm:w-64 ${fieldErrors['delivery_date'] ? 'border-red-500' : 'border-border'}`}
                  />
                  {fieldErrors['delivery_date'] ? <p className="text-xs text-red-600">{fieldErrors['delivery_date']}</p> : null}
                  <p className="text-xs text-muted-foreground">
                    Delivery time varies by location — we'll call or WhatsApp you to confirm before your hamper is dispatched.
                    Hampers are paid in full now and are non-returnable.
                  </p>
                </div>
              ) : null}

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="md:col-span-2 space-y-2">
                  <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">Full Name</label>
                  <Input
                    data-field-key="shipping.full_name"
                    placeholder="Your name"
                    className={`rounded-xl shadow-none ${inputErrorClass('shipping.full_name')}`}
                    value={shippingAddress.full_name}
                    onChange={(e) => {
                      setShippingAddress((prev) => ({ ...prev, full_name: e.target.value }));
                      clearFieldError('shipping.full_name');
                    }}
                  />
                  {fieldErrors['shipping.full_name'] ? <p className="text-xs text-red-600">{fieldErrors['shipping.full_name']}</p> : null}
                </div>
                <div className="space-y-2">
                  <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">
                    Email{isGuest ? <span className="ml-1 normal-case tracking-normal font-medium">— optional, for your invoice</span> : null}
                  </label>
                  <Input
                    data-field-key="contact_email"
                    type="email"
                    placeholder="you@example.com"
                    className={`rounded-xl shadow-none ${inputErrorClass('contact_email')}`}
                    value={contactEmail}
                    onChange={(e) => {
                      setContactEmail(e.target.value);
                      clearFieldError('contact_email');
                    }}
                  />
                  {fieldErrors.contact_email ? <p className="text-xs text-red-600">{fieldErrors.contact_email}</p> : null}
                </div>
                <div className="space-y-2">
                  <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">Phone</label>
                  <Input
                    data-field-key="shipping.phone"
                    placeholder="9876543210"
                    className={`rounded-xl shadow-none ${inputErrorClass('shipping.phone')}`}
                    value={shippingAddress.phone}
                    onChange={(e) => {
                      setShippingAddress((prev) => ({ ...prev, phone: e.target.value }));
                      clearFieldError('shipping.phone');
                    }}
                  />
                  {fieldErrors['shipping.phone'] ? <p className="text-xs text-red-600">{fieldErrors['shipping.phone']}</p> : null}
                </div>
                {deliveryMode === 'ship' ? (<>
                <div className="md:col-span-2 space-y-2">
                  <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">Address Line 1</label>
                  <Input
                    data-field-key="shipping.line1"
                    placeholder="123 Aurora St."
                    className={`rounded-xl shadow-none ${inputErrorClass('shipping.line1')}`}
                    value={shippingAddress.line1}
                    onChange={(e) => {
                      setShippingAddress((prev) => ({ ...prev, line1: e.target.value }));
                      clearFieldError('shipping.line1');
                    }}
                  />
                  {fieldErrors['shipping.line1'] ? <p className="text-xs text-red-600">{fieldErrors['shipping.line1']}</p> : null}
                </div>
                <div className="md:col-span-2 space-y-2">
                  <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">Address Line 2 (Optional)</label>
                  <Input
                    placeholder="Apartment, suite, landmark (optional)"
                    className="rounded-xl shadow-none"
                    value={shippingAddress.line2}
                    onChange={(e) => setShippingAddress((prev) => ({ ...prev, line2: e.target.value }))}
                  />
                </div>
                <div className="space-y-2">
                  <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">ZIP / Pincode</label>
                  <Input
                    data-field-key="shipping.pincode"
                    placeholder="560001"
                    className={`rounded-xl shadow-none ${inputErrorClass('shipping.pincode')}`}
                    value={shippingAddress.pincode}
                    onChange={(e) =>
                      {
                        setShippingAddress((prev) => ({ ...prev, pincode: e.target.value.replace(/\D/g, '').slice(0, 6) }));
                        clearFieldError('shipping.pincode');
                      }
                    }
                  />
                  {fieldErrors['shipping.pincode'] ? <p className="text-xs text-red-600">{fieldErrors['shipping.pincode']}</p> : null}
                  {shippingAutoFill.isLoading ? <p className="text-xs text-muted-foreground">Detecting location...</p> : null}
                  {shippingAutoFill.locationLabel ? <p className="text-xs text-emerald-700">{shippingAutoFill.locationLabel}</p> : null}
                  {shippingAutoFill.error ? <p className="text-xs text-amber-700">{shippingAutoFill.error}</p> : null}
                  <button
                    type="button"
                    onClick={() => void shippingAutoFill.detectFromGps()}
                    className="text-xs text-primary underline underline-offset-4 disabled:text-muted-foreground"
                    disabled={shippingAutoFill.isGpsLoading}
                  >
                    {shippingAutoFill.isGpsLoading ? 'Detecting from GPS...' : 'Use current location'}
                  </button>
                </div>
                {shippingAutoFill.result.areas.length > 1 ? (
                  <div className="space-y-2">
                    <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">Area / Post Office</label>
                    <select
                      value={shippingAddress.area}
                      onChange={(e) =>
                        setShippingAddress((prev) => ({
                          ...prev,
                          area: e.target.value,
                          line2: prev.line2 || e.target.value,
                        }))
                      }
                      className="flex h-11 w-full rounded-xl border border-input bg-transparent px-4 py-2 text-sm"
                    >
                      <option value="">Select area</option>
                      {shippingAutoFill.result.areas.map((area) => (
                        <option key={area} value={area}>{area}</option>
                      ))}
                    </select>
                  </div>
                ) : null}
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">City</label>
                    {shippingFieldsLocked ? (
                      <button type="button" className="text-[11px] text-primary underline" onClick={() => setShippingFieldsLocked(false)}>
                        Edit manually
                      </button>
                    ) : null}
                  </div>
                  <Input
                    data-field-key="shipping.city"
                    placeholder="City"
                    className={`rounded-xl shadow-none ${inputErrorClass('shipping.city')}`}
                    value={shippingAddress.city}
                    disabled={shippingFieldsLocked}
                    onChange={(e) => {
                      setShippingAddress((prev) => ({ ...prev, city: e.target.value }));
                      clearFieldError('shipping.city');
                    }}
                  />
                  {fieldErrors['shipping.city'] ? <p className="text-xs text-red-600">{fieldErrors['shipping.city']}</p> : null}
                </div>
                <div className="space-y-2">
                  <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">State</label>
                  <Input
                    data-field-key="shipping.state"
                    placeholder="State / Province"
                    className={`rounded-xl shadow-none ${inputErrorClass('shipping.state')}`}
                    value={shippingAddress.state}
                    disabled={shippingFieldsLocked}
                    onChange={(e) => {
                      setShippingAddress((prev) => ({ ...prev, state: e.target.value }));
                      clearFieldError('shipping.state');
                    }}
                  />
                  {fieldErrors['shipping.state'] ? <p className="text-xs text-red-600">{fieldErrors['shipping.state']}</p> : null}
                </div>
                <div className="space-y-2">
                  <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground ml-1">Country</label>
                  <Input
                    placeholder="India"
                    className="rounded-xl shadow-none"
                    value={shippingAddress.country}
                    onChange={(e) => setShippingAddress((prev) => ({ ...prev, country: e.target.value }))}
                  />
                </div>
                </>) : null}
              </div>
            </section>

            <section className={`space-y-4 rounded-2xl border border-border/70 bg-white p-5 shadow-sm md:p-6 ${deliveryMode === 'pickup' ? 'hidden' : ''}`}>
              <div className="flex items-center justify-between">
                <h3 className="text-lg font-bold">Billing Address</h3>
                <label className="inline-flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={billingSameAsShipping}
                    onChange={(e) => setBillingSameAsShipping(e.target.checked)}
                  />
                  Same as shipping
                </label>
              </div>

              {!billingSameAsShipping ? (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <Input data-field-key="billing.full_name" placeholder="Full Name" className={inputErrorClass('billing.full_name')} value={billingAddress.full_name} onChange={(e) => { setBillingAddress((p) => ({ ...p, full_name: e.target.value })); clearFieldError('billing.full_name'); }} />
                    {fieldErrors['billing.full_name'] ? <p className="text-xs text-red-600">{fieldErrors['billing.full_name']}</p> : null}
                  </div>
                  <div className="space-y-1">
                    <Input data-field-key="billing.phone" placeholder="Phone" className={inputErrorClass('billing.phone')} value={billingAddress.phone} onChange={(e) => { setBillingAddress((p) => ({ ...p, phone: e.target.value })); clearFieldError('billing.phone'); }} />
                    {fieldErrors['billing.phone'] ? <p className="text-xs text-red-600">{fieldErrors['billing.phone']}</p> : null}
                  </div>
                  <div className="md:col-span-2 space-y-1">
                    <Input data-field-key="billing.line1" placeholder="Address Line 1" className={inputErrorClass('billing.line1')} value={billingAddress.line1} onChange={(e) => { setBillingAddress((p) => ({ ...p, line1: e.target.value })); clearFieldError('billing.line1'); }} />
                    {fieldErrors['billing.line1'] ? <p className="text-xs text-red-600">{fieldErrors['billing.line1']}</p> : null}
                  </div>
                  <div className="md:col-span-2"><Input placeholder="Address Line 2 (Optional)" value={billingAddress.line2} onChange={(e) => setBillingAddress((p) => ({ ...p, line2: e.target.value }))} /></div>
                  <div className="md:col-span-2 space-y-2">
                    <Input
                      data-field-key="billing.pincode"
                      placeholder="Pincode"
                      className={inputErrorClass('billing.pincode')}
                      value={billingAddress.pincode}
                      onChange={(e) => {
                        setBillingAddress((p) => ({ ...p, pincode: e.target.value.replace(/\D/g, '').slice(0, 6) }));
                        clearFieldError('billing.pincode');
                      }}
                    />
                    {fieldErrors['billing.pincode'] ? <p className="text-xs text-red-600">{fieldErrors['billing.pincode']}</p> : null}
                    {billingAutoFill.isLoading ? <p className="text-xs text-muted-foreground">Detecting location...</p> : null}
                    {billingAutoFill.locationLabel ? <p className="text-xs text-emerald-700">{billingAutoFill.locationLabel}</p> : null}
                    {billingAutoFill.error ? <p className="text-xs text-amber-700">{billingAutoFill.error}</p> : null}
                  </div>
                  {billingAutoFill.result.areas.length > 1 ? (
                    <select
                      value={billingAddress.area}
                      onChange={(e) =>
                        setBillingAddress((p) => ({
                          ...p,
                          area: e.target.value,
                          line2: p.line2 || e.target.value,
                        }))
                      }
                      className="md:col-span-2 flex h-11 w-full rounded-xl border border-input bg-transparent px-4 py-2 text-sm"
                    >
                      <option value="">Select area</option>
                      {billingAutoFill.result.areas.map((area) => (
                        <option key={area} value={area}>{area}</option>
                      ))}
                    </select>
                  ) : null}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs text-muted-foreground">City</span>
                      {billingFieldsLocked ? (
                        <button type="button" className="text-[11px] text-primary underline" onClick={() => setBillingFieldsLocked(false)}>
                          Edit manually
                        </button>
                      ) : null}
                    </div>
                    <Input
                      data-field-key="billing.city"
                      placeholder="City"
                      className={inputErrorClass('billing.city')}
                      value={billingAddress.city}
                      disabled={billingFieldsLocked}
                      onChange={(e) => {
                        setBillingAddress((p) => ({ ...p, city: e.target.value }));
                        clearFieldError('billing.city');
                      }}
                    />
                    {fieldErrors['billing.city'] ? <p className="text-xs text-red-600">{fieldErrors['billing.city']}</p> : null}
                  </div>
                  <div className="space-y-1">
                    <Input
                      data-field-key="billing.state"
                      placeholder="State"
                      className={inputErrorClass('billing.state')}
                      value={billingAddress.state}
                      disabled={billingFieldsLocked}
                      onChange={(e) => {
                        setBillingAddress((p) => ({ ...p, state: e.target.value }));
                        clearFieldError('billing.state');
                      }}
                    />
                    {fieldErrors['billing.state'] ? <p className="text-xs text-red-600">{fieldErrors['billing.state']}</p> : null}
                  </div>
                </div>
              ) : null}
            </section>

            {showPaymentMethodSelection ? (
              <section className="space-y-5 rounded-2xl border border-border/70 bg-white p-5 shadow-sm md:p-6">
                <div className="flex items-center gap-3 text-muted-foreground">
                  <div className="w-8 h-8 rounded-full bg-muted flex items-center justify-center font-bold text-sm">2</div>
                  <h2 className="text-xl font-bold flex items-center gap-2">
                    <CreditCard size={20} /> Payment Method
                  </h2>
                </div>

                <div className="grid gap-3">
                  {paymentOptions.map((option) => (
                    <label key={option.value} className="inline-flex items-center justify-between rounded-xl border p-3">
                      <span className="font-medium">{option.label}</span>
                      <input
                        type="radio"
                        checked={paymentMethod === option.value}
                        onChange={() => setPaymentMethod(option.value)}
                      />
                    </label>
                  ))}
                </div>

                <div className="p-4 border rounded-xl bg-muted/30 text-sm text-muted-foreground flex gap-2">
                  <ShieldCheck size={18} className="shrink-0 mt-0.5" />
                  <p>Payment integration remains secure and will follow selected gateway flow after order placement.</p>
                </div>
              </section>
            ) : null}

            <section className="space-y-3 rounded-2xl border border-border/70 bg-white p-5 shadow-sm md:p-6">
              <h3 className="text-lg font-bold">Order Notes (Optional)</h3>
              <textarea
                value={orderNotes}
                onChange={(e) => setOrderNotes(e.target.value)}
                placeholder="Any delivery instruction or note for this order"
                rows={3}
                maxLength={500}
                className="w-full rounded-xl border border-input bg-transparent px-4 py-3 text-sm outline-none focus:ring-2 focus:ring-primary/25"
              />
              <p className="text-xs text-muted-foreground">{orderNotes.length}/500</p>
            </section>
              </>
            ) : null}
          </div>

          <div className="hidden lg:col-span-5 lg:block">
            <Card className="sticky top-32 space-y-6 border-none bg-muted/30 p-8 shadow-none">
              <h2 className="text-xl font-bold tracking-tight italic flex items-center gap-2 border-b pb-4">
                <ClipboardList size={20} /> Review Order
              </h2>

              {cartLoading ? (
                <p className="text-sm text-muted-foreground">Loading cart...</p>
              ) : items.length === 0 ? (
                <p className="text-sm text-muted-foreground">Your cart is empty. Add products to continue checkout.</p>
              ) : (
                <div className="space-y-4 max-h-[320px] overflow-auto pr-1">
                  {items.map((item) => (
                    <div key={item.id} className="flex gap-4">
                      <div className="w-16 h-20 rounded-lg overflow-hidden bg-muted border">
                        <img src={item.thumbnail || FALLBACK_IMAGE} alt={item.productName} className="w-full h-full object-cover" />
                      </div>
                      <div className="flex-1 space-y-1">
                        <p className="text-sm font-bold truncate">{item.productName}</p>
                        <p className="text-xs text-muted-foreground truncate">{item.variantName}</p>
                        <p className="text-xs text-muted-foreground">Qty: {item.quantity} • {formatCurrency(item.lineTotal)}</p>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              <div className="pt-4 border-t space-y-4">
                <FreeShippingProgress subtotal={subtotal} threshold={freeShippingThreshold} />
                <div className="flex justify-between text-sm">
                  <span className="text-muted-foreground">Subtotal</span>
                  <span className="font-medium">{formatCurrency(subtotal)}</span>
                </div>
                <div className="flex justify-between text-sm">
                  <span className="text-muted-foreground">Shipping (Live)</span>
                  <span className="font-medium">
                    {deliveryMode === 'pickup' ? 'Store pickup (free)' : shippingLoading ? 'Calculating...' : shippingCharge === 0 ? 'Free' : formatCurrency(shippingCharge)}
                  </span>
                </div>
                <div className="flex justify-between text-sm">
                  <span className="text-muted-foreground">Estimated Tax (Live)</span>
                  <span className="font-medium">{formatCurrency(taxAmount)}</span>
                </div>
                <div className="space-y-2 rounded-xl border border-dashed border-border p-3">
                  <button
                    type="button"
                    onClick={() => setCouponPanelOpen((prev) => !prev)}
                    className="flex w-full items-center justify-between text-left"
                  >
                    <label className="text-xs font-bold uppercase tracking-widest text-muted-foreground">Coupon Code</label>
                    {couponPanelOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
                  </button>
                  {couponPanelOpen ? (
                    <>
                      <div className="flex gap-2">
                        <Input
                          placeholder="Enter coupon"
                          value={couponInput}
                          onChange={(e) => setCouponInput(e.target.value.toUpperCase())}
                          className={`rounded-xl ${couponError ? 'border-red-500 focus-visible:ring-red-200 focus-visible:ring-2' : ''}`}
                        />
                        <Button type="button" variant="outline" onClick={() => void handleApplyCoupon()} disabled={couponLoading}>
                          {couponLoading ? 'Applying...' : 'Apply'}
                        </Button>
                      </div>
                      {couponListOpen ? (
                        <button
                          type="button"
                          onClick={() => setCouponListOpen(false)}
                          className="text-xs font-semibold text-primary hover:underline"
                        >
                          Hide available coupons
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => {
                            setCouponListOpen(true);
                            void loadCoupons();
                          }}
                          className="text-xs font-semibold text-primary hover:underline"
                        >
                          View all available coupons
                        </button>
                      )}
                      {couponListOpen ? (
                        <>
                          <AvailableCouponsPanel
                            coupons={availableCoupons}
                            loading={couponListLoading}
                            applyingCode={applyingCouponCode}
                            onApply={(code) => {
                              setCouponInput(code);
                              void handleApplyCoupon(code);
                            }}
                          />
                          {couponListError ? <p className="text-xs text-red-600">{couponListError}</p> : null}
                        </>
                      ) : null}
                      {appliedCouponCode ? <p className="text-xs text-emerald-700">Applied coupon: {appliedCouponCode}</p> : null}
                      {couponError ? <p className="text-xs text-red-600">{couponError}</p> : null}
                    </>
                  ) : appliedCouponCode ? (
                    <p className="text-xs text-emerald-700">Applied coupon: {appliedCouponCode}</p>
                  ) : (
                    <p className="text-xs text-muted-foreground">Tap to add a coupon code.</p>
                  )}
                </div>
                <div className="flex justify-between text-sm">
                  <span className="text-muted-foreground">Discount</span>
                  <span className="font-medium text-emerald-700">- {formatCurrency(discountAmount)}</span>
                </div>
                {shippingError ? <p className="text-xs text-amber-700">{shippingError}</p> : null}
                <div className="pt-4 border-t flex justify-between items-center text-lg font-bold">
                  <span>Total Amount</span>
                  <span className="text-2xl text-primary">{formatCurrency(total)}</span>
                </div>
              </div>

              {orderError ? <p className="text-sm text-red-600">{orderError}</p> : null}

              <Button
                size="lg"
                className="w-full rounded-xl h-14 text-lg"
                disabled={!canCheckout || placingOrder || cartLoading || items.length === 0}
                onClick={() => void placeOrder()}
              >
                {placingOrder ? 'Placing Order...' : orderActionLabel}
              </Button>

              <p className="text-[10px] text-center text-muted-foreground leading-relaxed">
                All sales are final: no returns, cancellations or change-of-mind refunds. By completing your purchase you agree to our Terms of Service and Return &amp; Refund Policy.
              </p>
            </Card>
          </div>
        </div>
      </div>

      <div className="fixed inset-x-0 bottom-0 z-40 border-t border-border/70 bg-white/95 px-4 py-3 shadow-[0_-8px_24px_rgba(15,23,42,0.08)] backdrop-blur-sm lg:hidden">
        <div className="mx-auto flex max-w-6xl items-center gap-3">
          <div className="min-w-0 flex-1">
            <p className="text-[10px] font-bold uppercase tracking-[0.24em] text-muted-foreground">Total Amount</p>
            <p className="truncate text-lg font-bold text-primary">{formatCurrency(total)}</p>
          </div>
          <Button
            size="lg"
            className="h-11 min-w-[188px] rounded-xl px-5 text-sm"
            disabled={!canCheckout || placingOrder || cartLoading || items.length === 0}
            onClick={() => void placeOrder()}
          >
            {placingOrder ? 'Placing Order...' : orderActionLabel}
          </Button>
        </div>
      </div>
    </div>
  );
};
