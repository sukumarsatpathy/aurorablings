import React, { Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ChevronRight, Minus, Play, Plus, ShoppingCart, Star, Truck } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { Badge } from '@/components/ui/Badge';
import { Input } from '@/components/ui/Input';
import catalogService, { type CatalogProductDetail } from '@/services/api/catalog';
import notifyService, { type NotifySubscriptionPayload } from '@/services/api/notify';
import cartService, { findHamperTemplateByProduct } from '@/services/api/cart';
import type { HamperTemplate } from '@/services/api/hampers';
import { useCurrency } from '@/hooks/useCurrency';
import { useShippingSummary } from '@/hooks/useShippingSummary';
import { DeliveryCheck } from '@/components/storefront/DeliveryCheck';
import { ProductPhotoNote } from '@/components/photos/ProductPhotoNote';
import { WhatsAppIcon } from '@/components/storefront/WhatsAppButton';
import { whatsappLink } from '@/lib/contact';
import { OptimizedImage } from '@/components/ui/OptimizedImage';
import { useStagger } from '@/animations/useStagger';
import { applySeo, stripHtml, truncateText } from '@/lib/seo';
import { cleanDescriptionHtml } from '@/lib/cleanHtml';
import {
  buildOptionGroups,
  findVariant,
  mediaForOptions,
  mediaTagIds,
  optionState,
  pickOption,
  selectedValueIds,
  swatchColour,
  variantSelection,
  type Selection,
} from '@/lib/variantOptions';

const LazyProductReviewsSection = lazy(() =>
  import('@/components/storefront/reviews/ProductReviewsSection').then((mod) => ({
    default: mod.ProductReviewsSection,
  }))
);

const getBackendOrigin = (): string => {
  const baseURL = import.meta.env.VITE_API_BASE_URL as string | undefined;
  const explicitBackendOrigin = import.meta.env.VITE_BACKEND_ORIGIN as string | undefined;

  if (explicitBackendOrigin) {
    try {
      return new URL(explicitBackendOrigin).origin;
    } catch {
      // ignore invalid env and continue fallback
    }
  }

  try {
    if (baseURL) {
      const parsed = new URL(baseURL, window.location.origin);
      if (/^https?:$/i.test(parsed.protocol) && parsed.origin !== window.location.origin) {
        return parsed.origin;
      }
    }
  } catch {
    // ignore and fallback
  }

  // Same origin. Media is served by nginx at /media/ in every deployed stack, and
  // proxied to the backend by Vite in development, so a relative path resolves
  // correctly everywhere without guessing at a port.
  //
  // This used to hard-code :8000 on localhost, which is only right for the dev
  // stack. On local-prod the site is :8080 and the backend :8001, so every image
  // pointed at a port with nothing behind it — logos, favicons and product
  // pictures all silently failed to load.
  return window.location.origin;
};

const normalizeAssetUrl = (raw?: string | null): string => {
  const value = String(raw || '').trim();
  if (!value) return '';
  const backendOrigin = getBackendOrigin();

  if (value.startsWith('/')) {
    return `${backendOrigin}${value}`;
  }

  try {
    const parsed = new URL(value);
    if (['backend', 'backend-1', 'web', 'api'].includes(parsed.hostname)) {
      parsed.protocol = window.location.protocol;
      parsed.hostname = window.location.hostname;
      if (!parsed.port) parsed.port = '8000';
      return parsed.toString();
    }
    return value;
  } catch {
    return value;
  }
};

const extractProduct = (payload: any): CatalogProductDetail | null => {
  if (!payload) return null;
  if (payload?.data && typeof payload.data === 'object') return payload.data as CatalogProductDetail;
  if (typeof payload === 'object' && payload.id) return payload as CatalogProductDetail;
  return null;
};

export const ProductDetailPage: React.FC = () => {
  const bulletIconUrl = 'https://cdn-icons-png.flaticon.com/128/10186/10186826.png';
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { id } = useParams<{ id: string }>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>('');
  const [product, setProduct] = useState<CatalogProductDetail | null>(null);
  const [activeImage, setActiveImage] = useState(0);
  const [isGalleryHovered, setIsGalleryHovered] = useState(false);
  const [hoverImageIndex, setHoverImageIndex] = useState(0);
  const [quantity, setQuantity] = useState(1);
  const [selection, setSelection] = useState<Selection>({});
  const [notifyName, setNotifyName] = useState('');
  const [notifyEmail, setNotifyEmail] = useState('');
  const [notifyPhone, setNotifyPhone] = useState('');
  const [isLoggedIn, setIsLoggedIn] = useState(false);
  const [notifySubmitted, setNotifySubmitted] = useState(false);
  const [notifyLoading, setNotifyLoading] = useState(false);
  const [notifyError, setNotifyError] = useState('');
  const [cartMessage, setCartMessage] = useState('');
  // Set when this product is a hamper box: shows what the box holds.
  const [hamperTemplate, setHamperTemplate] = useState<HamperTemplate | null>(null);
  const detailsSectionRef = useRef<HTMLElement>(null);
  const { formatCurrency } = useCurrency();
  const openReviewComposer = searchParams.get('review') === '1';

  useStagger(detailsSectionRef, {
    itemSelector: '[data-stagger-item]',
    y: 22,
    stagger: 0.12,
    duration: 0.65,
    start: 'top 85%',
    once: true,
  });

  useEffect(() => {
    const productKey = String(id || '').trim();
    if (!productKey) {
      setLoading(false);
      setError('Invalid product identifier.');
      return;
    }

    const load = async () => {
      try {
        setLoading(true);
        setError('');

        let resolved: CatalogProductDetail | null = null;
        try {
          const bySlug = await catalogService.getProductBySlug(productKey);
          resolved = extractProduct(bySlug);
        } catch {
          const byId = await catalogService.getProduct(productKey);
          resolved = extractProduct(byId);
        }

        if (!resolved) {
          throw new Error('Product not found.');
        }
        setProduct(resolved);
        // Opened by an old address (the product was renamed): show the current
        // one in the address bar so it's what gets shared and bookmarked.
        if (resolved.slug && productKey !== resolved.slug && productKey !== resolved.id) {
          navigate(`/product/${resolved.slug}${window.location.search}`, { replace: true });
        }
      } catch (err: any) {
        // An unknown name comes back 404, or 400 when it is also tried as an id.
        const gone = [400, 404].includes(err?.response?.status);
        setError(gone ? 'This product is no longer available.' : err?.message || 'Failed to load product.');
      } finally {
        setLoading(false);
      }
    };

    load();
  }, [id, navigate]);

  const activeVariants = useMemo(() => {
    return (product?.variants || []).filter((variant) => variant.is_active !== false);
  }, [product?.variants]);

  const defaultVariant = useMemo(() => {
    if (!activeVariants.length) return null;
    return activeVariants.find((variant) => variant.is_default) || activeVariants[0];
  }, [activeVariants]);

  // One picker per attribute (e.g. Color, Size), only with options some variant has.
  const optionGroups = useMemo(
    () => buildOptionGroups(activeVariants, product?.attributes || []),
    [activeVariants, product?.attributes],
  );

  // Start from ?color=…&size=… when present (shared links), else the default variant.
  useEffect(() => {
    if (!defaultVariant) return;
    let next = variantSelection(defaultVariant, optionGroups);
    // Default sold out? Open on an in-stock size of the same colour instead.
    const lead = optionGroups[0];
    if (lead && next[lead.key]) next = pickOption(activeVariants, optionGroups, next, lead.key, next[lead.key]);
    for (const group of optionGroups) {
      const wanted = searchParams.get(group.key);
      if (!wanted) continue;
      const value = group.values.find((v) => v.key === wanted.trim().toLowerCase());
      if (value) next = pickOption(activeVariants, optionGroups, next, group.key, value.key);
    }
    // A shared link to an exact combination opens on it, even if sold out
    // (so the shopper can ask to be notified).
    const exact = { ...variantSelection(defaultVariant, optionGroups) };
    for (const group of optionGroups) {
      const wanted = searchParams.get(group.key)?.trim().toLowerCase();
      if (wanted && group.values.some((v) => v.key === wanted)) exact[group.key] = wanted;
    }
    if (optionGroups.some((g) => searchParams.get(g.key)) && findVariant(activeVariants, optionGroups, exact)) {
      next = exact;
    }
    setSelection(next);
    setActiveImage(0);
    // Only when the product changes; later picks are the shopper's.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [defaultVariant?.id, optionGroups]);

  const selectedVariant = useMemo(() => {
    if (!activeVariants.length) return null;
    return findVariant(activeVariants, optionGroups, selection) || defaultVariant;
  }, [activeVariants, optionGroups, selection, defaultVariant]);

  // Option ids behind every pick (colour, size, …); photos are tagged with these.
  const selectedOptionIds = useMemo(
    () => selectedValueIds(optionGroups, selection),
    [optionGroups, selection],
  );

  // Photos for the chosen options (e.g. the Violet photos, or Violet + 2-6). Main view uses the 480/768/1200px versions
  // made at upload (not the full-size original); thumbnails use the 480px one.
  const gallery = useMemo(() => {
    const media = mediaForOptions(product?.media || [], selectedOptionIds);
    const items = media
      .map((m) => {
        const full = normalizeAssetUrl(m.image);
        const small = normalizeAssetUrl(m.image_small);
        const medium = normalizeAssetUrl(m.image_medium);
        const large = normalizeAssetUrl(m.image_large);
        const srcSet = small && medium && large ? `${small} 480w, ${medium} 768w, ${large} 1200w` : undefined;
        return { main: large || full, thumb: small || full, srcSet, alt: m.alt_text };
      })
      .filter((item) => item.main);
    if (items.length > 0) return items;
    const placeholder = 'https://placehold.co/1000x1000/f3f4f6/517b4b?text=Product';
    return [{ main: placeholder, thumb: placeholder, srcSet: undefined, alt: '' }];
  }, [product?.media, selectedOptionIds]);
  const images = useMemo(() => gallery.map((item) => item.main), [gallery]);

  // The video, if any, sits after the photos as one more gallery slot.
  const videoUrl = product?.video ? normalizeAssetUrl(product.video) : '';
  const videoIndex = images.length;
  const showingVideo = Boolean(videoUrl) && activeImage === videoIndex;
  const displayedImageIndex = isGalleryHovered && !showingVideo ? hoverImageIndex : activeImage;

  // Keep the picks in the address bar so a shared link opens on the same colour.
  useEffect(() => {
    if (!optionGroups.length || optionGroups[0].key === '__variant') return;
    const url = new URL(window.location.href);
    for (const group of optionGroups) {
      if (selection[group.key]) url.searchParams.set(group.key, selection[group.key]);
    }
    if (url.href !== window.location.href) window.history.replaceState(window.history.state, '', url);
  }, [optionGroups, selection]);

  const choose = (groupKey: string, valueKey: string) => {
    const next = pickOption(activeVariants, optionGroups, selection, groupKey, valueKey);
    // Back to the first photo whenever the pick changes which photos show.
    const photoIds = (sel: Selection) =>
      mediaForOptions(product?.media || [], selectedValueIds(optionGroups, sel)).map((m) => m.id).join(',');
    if (photoIds(next) !== photoIds(selection)) {
      setActiveImage(0);
      setIsGalleryHovered(false);
    }
    setSelection(next);
  };

  // Pickers whose options have photos of their own (usually colour).
  const groupsWithPhotos = useMemo(() => {
    const tagged = new Set((product?.media || []).flatMap((m) => mediaTagIds(m)));
    return new Set(
      optionGroups
        .filter((g) => g.values.some((v) => v.valueIds.some((id) => tagged.has(String(id)))))
        .map((g) => g.key),
    );
  }, [product?.media, optionGroups]);

  // Warm the first photo of an option when the shopper hovers its chip, so the
  // switch is instant without downloading every option's photos up front.
  const preloadedRef = useRef(new Set<string>());
  const preloadOption = (groupKey: string, valueKey: string) => {
    const next = pickOption(activeVariants, optionGroups, selection, groupKey, valueKey);
    const first = mediaForOptions(product?.media || [], selectedValueIds(optionGroups, next))[0];
    const url = normalizeAssetUrl(first?.image_large || first?.image);
    if (!url || preloadedRef.current.has(url)) return;
    preloadedRef.current.add(url);
    const img = new Image();
    img.decoding = 'async';
    img.src = url;
  };

  useEffect(() => {
    setHoverImageIndex(activeImage);
  }, [activeImage]);

  useEffect(() => {
    if (!isGalleryHovered || images.length <= 1) {
      setHoverImageIndex(activeImage);
      return;
    }

    const intervalId = window.setInterval(() => {
      setHoverImageIndex((current) => (current + 1) % images.length);
    }, 900);

    return () => {
      window.clearInterval(intervalId);
    };
  }, [activeImage, images.length, isGalleryHovered]);

  const isInStock = Boolean((selectedVariant as any)?.is_in_stock || (selectedVariant?.stock_quantity || 0) > 0);

  const selectedPrice = Number((selectedVariant as any)?.effective_price || selectedVariant?.price || 0);
  const originalPrice = Number((selectedVariant as any)?.display_compare_at_price || (selectedVariant as any)?.compare_at_price || 0);
  const shippingSummary = useShippingSummary(selectedPrice * quantity);
  const discountPercent = originalPrice > selectedPrice ? Math.round(((originalPrice - selectedPrice) / originalPrice) * 100) : 0;
  const ratingValue = Number((product as any)?.avg_rating || product?.rating || 0);
  const ratingCount = Number((product as any)?.review_count || 0);

  const featureRows = useMemo(() => {
    const rows = (product?.info_items || [])
      .filter((item) => String(item?.title || '').trim() || String(item?.value || '').trim())
      .map((item) => {
        const title = String(item?.title || '').trim();
        const value = String(item?.value || '').trim();
        if (title && value) return `${title} : ${value}`;
        return title || value;
      });
    return rows;
  }, [product?.info_items]);

  // Older descriptions may carry styles pasted from other sites; show them clean.
  const descriptionHtml = useMemo(() => cleanDescriptionHtml(product?.description || ''), [product?.description]);

  const notifyStorageKey = useMemo(
    () => (product?.id ? `notify_success:${product.id}` : ''),
    [product?.id]
  );

  useEffect(() => {
    setIsLoggedIn(Boolean(localStorage.getItem('auth_token')));
  }, []);

  useEffect(() => {
    if (!notifyStorageKey) return;
    const persisted = localStorage.getItem(notifyStorageKey) === '1';
    setNotifySubmitted(persisted);
    setNotifyError('');
  }, [notifyStorageKey]);

  useEffect(() => {
    try {
      const raw = localStorage.getItem('auth_user');
      if (!raw) return;
      const parsed = JSON.parse(raw || '{}');
      if (parsed?.first_name || parsed?.last_name) {
        const full = `${parsed.first_name || ''} ${parsed.last_name || ''}`.trim();
        setNotifyName(full);
      }
      if (parsed?.email) setNotifyEmail(String(parsed.email));
      if (parsed?.phone) setNotifyPhone(String(parsed.phone));
    } catch {
      // ignore malformed local user cache
    }
  }, []);

  useEffect(() => {
    if (!product) return;

    const title = product.name ? `${product.name} | Aurora Blings` : 'Aurora Blings';
    const descriptionSource =
      stripHtml(product.short_description || '') ||
      stripHtml(product.description || '') ||
      `${product.name || 'Imitation jewellery'} from Aurora Blings.`;
    const primaryMedia = (product.media || []).find((item) => item.is_primary) || product.media?.[0];
    const primaryImage = normalizeAssetUrl(primaryMedia?.image) || images[0];
    const shareUrl = `${window.location.origin}/product/${product.slug || product.id}`;

    applySeo({
      title,
      description: truncateText(descriptionSource, 180),
      image: primaryImage,
      imageAlt: primaryMedia?.alt_text || product.name,
      url: shareUrl,
      type: 'product',
      siteName: 'Aurora Blings',
    });
  }, [images, product]);

  const successMessage = 'You’ll be notified when this product is back in stock';

  const markNotifySuccess = () => {
    setNotifySubmitted(true);
    setNotifyError('');
    if (notifyStorageKey) {
      localStorage.setItem(notifyStorageKey, '1');
    }
  };

  const handleNotifyMe = async () => {
    if (!product?.id) return;
    try {
      setNotifyLoading(true);
      setNotifyError('');
      const payload: NotifySubscriptionPayload = { product_id: product.id };
      if (!isLoggedIn) {
        payload.name = notifyName;
        payload.email = notifyEmail;
        payload.phone = notifyPhone;
      }
      await notifyService.subscribe(payload);
      markNotifySuccess();
    } catch (err: any) {
      if (err?.response?.status === 409) {
        markNotifySuccess();
        return;
      }
      setNotifyError(err?.response?.data?.message || 'Failed to submit notify request. Please try again.');
    } finally {
      setNotifyLoading(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    const productId = product?.id ? String(product.id) : '';
    if (!productId) {
      setHamperTemplate(null);
      return;
    }
    void findHamperTemplateByProduct(productId).then((t) => {
      if (!cancelled) setHamperTemplate(t);
    });
    return () => {
      cancelled = true;
    };
  }, [product?.id]);

  const handleAddToCart = async () => {
    if (!product || !selectedVariant || !isInStock) return;
    try {
      await cartService.addItem(selectedVariant.id, quantity);
      cartService.emitCartUpdated();
      setCartMessage('Added to cart');
      navigate('/cart');
    } catch (err: any) {
      setCartMessage(err?.response?.data?.message || 'Unable to add item to cart right now.');
    }
  };

  if (loading) {
    return (
      <div className="pt-28 pb-24">
        <div className="container mx-auto px-4">
          <div className="h-[560px] rounded-3xl bg-gray-50 animate-pulse" />
        </div>
      </div>
    );
  }

  if (error || !product) {
    return (
      <div className="pt-28 pb-24">
        <div className="container mx-auto px-4">
          <div className="rounded-2xl border border-border bg-white/75 backdrop-blur-sm p-8 text-center text-muted-foreground">
            <p>{error || 'Product not available.'}</p>
            <Link to="/products/" className="mt-3 inline-block font-semibold text-primary underline underline-offset-4">
              See all products
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="bg-transparent pb-32 pt-24 md:pb-24 md:pt-28">
      <div className="container mx-auto px-4">
        <div className="mb-10">
          <div className="inline-flex max-w-full items-center gap-2 rounded-full border border-border/70 bg-white/70 backdrop-blur-sm px-4 py-2">
            <Link to="/" className="text-[10px] uppercase tracking-[0.18em] font-semibold text-muted-foreground hover:text-primary transition-colors">
              Home
            </Link>
            <span className="h-1 w-1 rounded-full bg-border" />
            <Link
              to={`/products/${product.category?.slug || product.category?.name ? `?category=${encodeURIComponent(String(product.category?.slug || product.category?.name || '').trim())}` : ''}`}
              className="text-[10px] uppercase tracking-[0.18em] font-semibold text-muted-foreground hover:text-primary transition-colors"
            >
              {product.category?.name || 'Shop'}
            </Link>
            <ChevronRight size={11} className="text-muted-foreground/70" />
            <span className="max-w-[38vw] truncate rounded-full bg-primary/10 px-2.5 py-1 text-[10px] uppercase tracking-[0.16em] font-bold text-foreground">
              {product.name}
            </span>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-10">
          <div className="lg:col-span-7 flex flex-col md:flex-row-reverse gap-4">
            <div
              className="flex-1 rounded-2xl overflow-hidden border border-border bg-muted/20 aspect-square"
              onMouseEnter={() => setIsGalleryHovered(!showingVideo)}
              onMouseLeave={() => setIsGalleryHovered(false)}
            >
              {showingVideo ? (
                <video
                  key={videoUrl}
                  src={videoUrl}
                  poster={images[0]}
                  className="h-full w-full bg-black object-contain"
                  autoPlay
                  muted
                  loop
                  playsInline
                  controls
                  preload="metadata"
                  aria-label={`${product.name} video`}
                />
              ) : (
                <OptimizedImage
                  src={images[displayedImageIndex] || images[0]}
                  srcSet={(gallery[displayedImageIndex] || gallery[0])?.srcSet}
                  sizes="(min-width: 1024px) 50vw, 100vw"
                  alt={(gallery[displayedImageIndex] || gallery[0])?.alt || product.name}
                  className="w-full h-full object-contain transition-opacity duration-300"
                  width={1000}
                  height={1000}
                  priority
                  loading="eager"
                  decoding="sync"
                />
              )}
            </div>
            <div className="flex md:flex-col gap-3">
              {gallery.map((item, idx) => (
                <button
                  key={`${item.main}-${idx}`}
                  type="button"
                  onClick={() => setActiveImage(idx)}
                  aria-label={`Show photo ${idx + 1}`}
                  className={`w-20 h-20 md:w-24 md:h-24 rounded-xl overflow-hidden border-2 ${displayedImageIndex === idx ? 'border-primary' : 'border-transparent opacity-60 hover:opacity-100'}`}
                >
                  <OptimizedImage
                    src={item.thumb}
                    alt=""
                    className="w-full h-full object-cover"
                    width={120}
                    height={120}
                    loading="lazy"
                    decoding="async"
                  />
                </button>
              ))}
              {videoUrl ? (
                <button
                  type="button"
                  onClick={() => {
                    setIsGalleryHovered(false);
                    setActiveImage(videoIndex);
                  }}
                  aria-label="Play video"
                  className={`relative w-20 h-20 md:w-24 md:h-24 rounded-xl overflow-hidden border-2 ${showingVideo ? 'border-primary' : 'border-transparent opacity-80 hover:opacity-100'}`}
                >
                  <OptimizedImage
                    src={gallery[0]?.thumb || images[0]}
                    alt=""
                    className="w-full h-full object-cover"
                    width={120}
                    height={120}
                    loading="lazy"
                    decoding="async"
                  />
                  <span className="absolute inset-0 flex items-center justify-center bg-black/35">
                    <span className="flex h-9 w-9 items-center justify-center rounded-full bg-white/90 text-primary shadow">
                      <Play size={16} fill="currentColor" aria-hidden="true" />
                    </span>
                  </span>
                </button>
              ) : null}
            </div>
          </div>

          <div className="lg:col-span-5 space-y-6">
            <div className="space-y-3">
              <div className="flex items-center gap-3">
                <Badge variant="surface" className="rounded-full">{product.category?.name || 'Category'}</Badge>
              </div>
              <h1 className="text-3xl md:text-4xl font-bold tracking-tight text-black">{product.name}</h1>
              {ratingCount > 0 ? (
              <div className="flex items-center gap-2">
                {Array.from({ length: 5 }).map((_, idx) => {
                  const filled = idx < Math.round(ratingValue);
                  return (
                    <Star
                      key={idx}
                      size={14}
                      className={filled ? 'text-[#ff7f7f]' : 'text-muted-foreground/40'}
                      fill={filled ? 'currentColor' : 'none'}
                    />
                  );
                })}
                <span className="text-black/50">|</span>
                <span className="text-sm text-primary">{ratingCount} {ratingCount === 1 ? 'Rating' : 'Ratings'}</span>
              </div>
              ) : null}
              {product.short_description ? (
                <p className="text-black leading-relaxed">{product.short_description}</p>
              ) : null}
              <div className="space-y-1">
                <div className="flex items-end gap-2">
                  <span className="text-4xl font-bold text-black">{formatCurrency(selectedPrice)}</span>
                  {discountPercent > 0 ? <span className="text-3xl font-bold text-primary">-{discountPercent}%</span> : null}
                </div>
                {originalPrice > selectedPrice ? (
                  <p className="text-xl text-black">
                    M.R.P. : <span className="line-through text-black">{formatCurrency(originalPrice)}</span>
                  </p>
                ) : null}
                <div className="pt-1">
                  <span className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-semibold border ${
                    isInStock
                      ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                      : 'bg-red-50 text-red-700 border-red-200'
                  }`}>
                    <span className={`h-2.5 w-2.5 rounded-full ${
                      isInStock
                        ? 'bg-emerald-500 animate-pulse'
                        : 'bg-red-500'
                    }`} />
                    {isInStock ? 'In Stock' : 'Out of Stock'}
                  </span>
                </div>
                {shippingSummary ? (
                  <p className="flex items-center gap-2 pt-2 text-sm text-muted-foreground">
                    <Truck size={16} className="shrink-0 text-primary" aria-hidden="true" />
                    {shippingSummary.shippingTotal <= 0 ? (
                      <span><strong className="text-primary">Free delivery</strong> on this order</span>
                    ) : shippingSummary.freeShippingThreshold > 0 ? (
                      <span>
                        {formatCurrency(shippingSummary.shippingTotal)} delivery · <strong className="text-primary">Free above {formatCurrency(shippingSummary.freeShippingThreshold)}</strong>
                      </span>
                    ) : (
                      <span>{formatCurrency(shippingSummary.shippingTotal)} delivery</span>
                    )}
                  </p>
                ) : null}
                <ProductPhotoNote productId={product?.id} variantId={selectedVariant?.id} />
              </div>
              <ul className="space-y-2 text-sm text-black pt-2">
                {featureRows.map((line, idx) => (
                  <li key={`${line}-${idx}`} className="flex items-start gap-2">
                    <OptimizedImage
                      src={bulletIconUrl}
                      alt=""
                      className="h-4 w-4 mt-0.5 shrink-0"
                      width={16}
                      height={16}
                      loading="lazy"
                      decoding="async"
                    />
                    <span>{line}</span>
                  </li>
                ))}
              </ul>
            </div>

            {optionGroups.map((group) => {
              const chosen = group.values.find((v) => v.key === selection[group.key]);
              return (
                <div key={group.key} className="space-y-3" role="radiogroup" aria-label={group.name}>
                  <h4 className="text-xl font-bold uppercase tracking-wider text-black">
                    {group.name}
                    {chosen ? (
                      <span className="ml-2 text-base font-semibold normal-case tracking-normal text-[#4e5d78]">: {chosen.label}</span>
                    ) : null}
                  </h4>
                  <div className="flex flex-wrap gap-2">
                    {group.values.map((value) => {
                      const state = optionState(activeVariants, optionGroups, selection, group.key, value.key);
                      const isSelected = selection[group.key] === value.key;
                      const swatch = group.showSwatches ? swatchColour(value.label, value.hex) : null;
                      const unavailable = !state.exists || !state.inStock;
                      return (
                        <button
                          key={value.key}
                          type="button"
                          role="radio"
                          aria-checked={isSelected}
                          title={!state.exists ? `${value.label} isn't made in this combination` : !state.inStock ? `${value.label} is out of stock` : value.label}
                          onClick={() => choose(group.key, value.key)}
                          onMouseEnter={groupsWithPhotos.has(group.key) ? () => preloadOption(group.key, value.key) : undefined}
                          onFocus={groupsWithPhotos.has(group.key) ? () => preloadOption(group.key, value.key) : undefined}
                          className={`relative inline-flex h-11 items-center gap-2 rounded-xl border px-4 text-base transition-colors ${
                            isSelected
                              ? 'bg-[#517b4b] text-white border-[#517b4b]'
                              : 'bg-white/70 backdrop-blur-sm text-[#4e5d78] border-border hover:border-[#517b4b]/50'
                          } ${unavailable && !isSelected ? 'opacity-50' : ''}`}
                        >
                          {swatch ? (
                            <span
                              aria-hidden="true"
                              className="h-5 w-5 shrink-0 rounded-full border border-black/15 shadow-inner"
                              style={{ background: swatch }}
                            />
                          ) : null}
                          <span className={unavailable ? 'line-through decoration-1' : ''}>{value.label}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            })}

            <div className="space-y-3 pt-2">
              <div className="flex items-center gap-3">
                <div className="flex items-center border border-border rounded-xl h-11 bg-white/70 backdrop-blur-sm">
                  <button type="button" onClick={() => setQuantity((q) => Math.max(1, q - 1))} className="px-3 h-full border-r hover:text-primary">
                    <Minus size={16} />
                  </button>
                  <span className="w-10 text-center font-bold">{quantity}</span>
                  <button type="button" onClick={() => setQuantity((q) => q + 1)} className="px-3 h-full border-l hover:text-primary">
                    <Plus size={16} />
                  </button>
                </div>
                <Button
                  type="button"
                  onClick={() => void handleAddToCart()}
                  disabled={!isInStock}
                  className="h-11 flex-1 rounded-xl px-6 bg-primary text-primary-foreground hover:bg-primary/90 disabled:bg-muted disabled:text-muted-foreground md:flex-none"
                >
                  <span className="inline-flex items-center gap-2">
                    <ShoppingCart size={18} />
                    <span>{isInStock ? 'Add to Cart' : 'Out of Stock'}</span>
                  </span>
                </Button>
              </div>
              {hamperTemplate ? (
                <div className="rounded-2xl border border-primary/30 bg-primary/5 p-4 text-sm">
                  <p className="font-semibold text-foreground">🎁 Build your own hamper</p>
                  <p className="mt-1 text-muted-foreground">
                    This box holds up to{' '}
                    {hamperTemplate.slots.map((slot) => `${slot.quantity} ${slot.display_label.toLowerCase()}`).join(', ')}.
                    Add it to your cart and we'll offer to pack your cart items into it — box price plus the pieces you choose.
                    A partly filled box is fine. Hampers are non-returnable.
                  </p>
                </div>
              ) : null}
              {cartMessage ? <p className="text-xs font-medium text-emerald-700">{cartMessage}</p> : null}
              <a
                href={whatsappLink(`Hi Aurora Blings! I have a question about "${product.name}": ${window.location.origin}/product/${product.slug || product.id}`)}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-2 text-sm font-semibold text-[#128C7E] hover:underline"
              >
                <WhatsAppIcon className="h-4 w-4" />
                Ask about this piece on WhatsApp
              </a>
              <DeliveryCheck />
              {!isInStock ? (
                <div className="rounded-2xl border border-border bg-muted/20 p-4 space-y-3">
                  <h5 className="text-sm font-semibold text-black">Notify Me When Available</h5>
                  {notifySubmitted ? (
                    <Badge variant="surface" className="w-full rounded-xl px-3 py-2 text-xs text-emerald-800 whitespace-normal">
                      {successMessage}
                    </Badge>
                  ) : !isLoggedIn ? (
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                      <Input
                        type="text"
                        placeholder="Name"
                        value={notifyName}
                        onChange={(e) => setNotifyName(e.target.value)}
                      />
                      <Input
                        type="email"
                        placeholder="Email"
                        value={notifyEmail}
                        onChange={(e) => setNotifyEmail(e.target.value)}
                      />
                      <Input
                        type="tel"
                        placeholder="Phone"
                        value={notifyPhone}
                        onChange={(e) => setNotifyPhone(e.target.value)}
                      />
                    </div>
                  ) : null}
                  {notifyError ? <p className="text-xs text-red-600">{notifyError}</p> : null}
                  {!notifySubmitted ? (
                    <Button
                      type="button"
                      onClick={handleNotifyMe}
                      disabled={notifyLoading}
                      className="h-10 rounded-xl border border-amber-300 bg-amber-50 text-amber-700 hover:bg-amber-100"
                    >
                      {notifyLoading ? 'Submitting...' : 'Notify Me'}
                    </Button>
                  ) : null}
                  <Badge variant="surface" className="w-full rounded-xl px-3 py-2 text-[11px] leading-relaxed text-left whitespace-normal">
                    <span>
                      🔒 We respect your privacy. Your information is securely stored and used only for stock notifications — never shared with third parties.{' '}
                      <Link to="/privacy" className="font-semibold text-primary hover:underline">
                        [Privacy Policy]
                      </Link>
                    </span>
                  </Badge>
                </div>
              ) : null}
            </div>
          </div>
        </div>

        <section ref={detailsSectionRef} className="mt-14 space-y-4">
          <div className="grid grid-cols-1 gap-4">
            <div data-stagger-item className="border border-border rounded-2xl bg-white/75 backdrop-blur-sm p-6 md:p-8">
              <div className="space-y-3">
                <h4 className="text-base font-bold">Description</h4>
                <div
                  className="rich-text max-w-none text-sm leading-relaxed text-foreground"
                  dangerouslySetInnerHTML={{ __html: descriptionHtml || '<p>No description available.</p>' }}
                />
              </div>
            </div>
          </div>

          <div data-stagger-item className="border border-border rounded-2xl bg-white/75 backdrop-blur-sm p-6 md:p-8">
            <Suspense fallback={<div className="h-40 rounded-xl bg-muted/30 animate-pulse" />}>
              <LazyProductReviewsSection
                productId={product.id}
                showWriteReviewAction={false}
                autoOpenComposer={openReviewComposer}
              />
            </Suspense>
          </div>
        </section>
      </div>

      <div className="fixed inset-x-0 bottom-0 z-40 border-t border-border/70 bg-white/95 px-4 py-3 shadow-[0_-8px_24px_rgba(15,23,42,0.08)] backdrop-blur-sm md:hidden">
        <div className="mx-auto flex max-w-6xl items-center gap-3">
          <div className="min-w-0 flex-1">
            <p className="text-[10px] font-bold uppercase tracking-[0.24em] text-muted-foreground">Price</p>
            <p className="truncate text-lg font-bold text-foreground">{formatCurrency(selectedPrice)}</p>
          </div>
          <Button
            type="button"
            onClick={() => void handleAddToCart()}
            disabled={!isInStock}
            className="h-11 min-w-[170px] rounded-xl bg-primary px-6 text-primary-foreground hover:bg-primary/90 disabled:bg-muted disabled:text-muted-foreground"
          >
            <span className="inline-flex items-center gap-2">
              <ShoppingCart size={18} />
              <span>{isInStock ? 'Add to Bag' : 'Out of Stock'}</span>
            </span>
          </Button>
        </div>
      </div>
    </div>
  );
};
