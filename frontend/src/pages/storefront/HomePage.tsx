import React, { Suspense, lazy, useRef } from 'react';
import { useScrollReveal } from '@/animations/useScrollReveal';
import { usePromoBanners } from '@/hooks/usePromoBanners';
import PromoBannerGrid from '@/components/promo/PromoBannerGrid/PromoBannerGrid';
import CategoryShowcase from '@/components/storefront/CategoryShowcase/CategoryShowcase';
import { OptimizedImage } from '@/components/ui/OptimizedImage';

const LazyDualPromoBanner = lazy(() => import('@/components/promo/DualPromoBanner/DualPromoBanner'));
const LazyDealSection = lazy(() =>
  import('@/components/storefront/Deals/DealSection').then((mod) => ({ default: mod.DealSection }))
);
const LazyNewArrivalsSection = lazy(() =>
  import('@/components/storefront/NewArrivals/NewArrivalsSection').then((mod) => ({ default: mod.NewArrivalsSection }))
);

export const HomePage: React.FC = () => {
  const { banners, loading } = usePromoBanners();
  const heroRef = useRef<HTMLElement>(null);
  const categoryRef = useRef<HTMLElement>(null);
  const dualBannerRef = useRef<HTMLElement>(null);
  const dealRef = useRef<HTMLElement>(null);
  const newArrivalsRef = useRef<HTMLElement>(null);

  // The hero is deliberately NOT scroll-revealed.
  //
  // useScrollReveal sets autoAlpha: 0 as its initial state inside a
  // useLayoutEffect, so the element it is applied to is invisible until GSAP
  // has loaded, initialised and run its tween. For an above-the-fold hero that
  // means the LCP element does not paint for ~1s longer than it needs to —
  // LCP is measured on actual paint, so this was directly inflating it.
  //
  // Below-the-fold sections keep their reveals: they cost nothing there.
  //
  // Categories, deals and the dual banners animate their own contents, so they
  // get no section-level reveal here: stacking two fades (section + contents)
  // is what left whole sections blank or ghosted while scrolling.
  useScrollReveal(newArrivalsRef, { type: 'fade-up', duration: 0.6, threshold: 0.1, once: true });

  return (
    <div className="w-full bg-transparent">
      {/* The banners carry their headline as artwork, so the page's one <h1> is
          for search engines and screen readers. */}
      <h1 className="sr-only">Aurora Blings — imitation jewellery and bangles, curated in Puri</h1>
      {/* New Hero Section: Promotional Banner Grid */}
      <section ref={heroRef} className="pt-10 md:pt-14 pb-12">
        <div className="container mx-auto">
          {!loading && <PromoBannerGrid banners={banners} />}
          {loading && (
            <div className="w-full h-[80vh] bg-muted animate-pulse rounded-3xl" />
          )}
        </div>
      </section>

      {/* Premium Category Showcase */}
      <section ref={categoryRef}>
        <CategoryShowcase />
      </section>

      {/* Deal of the Day Section */}
      <section ref={dealRef}>
        <Suspense fallback={<div className="h-80 bg-muted/20 rounded-2xl animate-pulse" />}>
          <LazyDealSection />
        </Suspense>
      </section>

      {/* NEW: Blueberry Style Dual Banners */}
      <section ref={dualBannerRef}>
        <Suspense fallback={<div className="h-64 bg-muted/20 rounded-2xl animate-pulse" />}>
          <LazyDualPromoBanner />
        </Suspense>
      </section>

      {/* New Arrivals (Blueberry style) */}
      <section ref={newArrivalsRef}>
        <Suspense fallback={<div className="h-96 bg-muted/20 rounded-2xl animate-pulse" />}>
          <LazyNewArrivalsSection />
        </Suspense>
      </section>

      {/* Feature Highlights (Template style, below New Arrivals) */}
      <section className="py-16">
        <div className="container mx-auto px-4 grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-5">
          <div className="rounded-3xl border border-border bg-white/80 backdrop-blur-sm px-6 py-8 text-center">
            <div className="mx-auto mb-4 h-14 w-14 flex items-center justify-center">
              <OptimizedImage
                src="/assets/img/services/1.png"
                alt="services-1"
                className="h-12 w-12 object-contain"
                width={48}
                height={48}
                loading="lazy"
                decoding="async"
              />
            </div>
            <h4 className="text-3xl font-semibold text-foreground">Free Shipping</h4>
            <p className="mt-2 text-base text-muted-foreground">
              Free delivery on orders above ₹799 because great style should come effortlessly.
            </p>
          </div>

          <div className="rounded-3xl border border-border bg-white/80 backdrop-blur-sm px-6 py-8 text-center">
            <div className="mx-auto mb-4 h-14 w-14 flex items-center justify-center">
              <OptimizedImage
                src="/assets/img/services/2.png"
                alt="services-2"
                className="h-12 w-12 object-contain"
                width={48}
                height={48}
                loading="lazy"
                decoding="async"
              />
            </div>
            <h4 className="text-3xl font-semibold text-foreground">Friendly Support</h4>
            <p className="mt-2 text-base text-muted-foreground">
              Questions about a piece or your order? Reach us on WhatsApp, phone or email.
            </p>
          </div>

          <div className="rounded-3xl border border-border bg-white/80 backdrop-blur-sm px-6 py-8 text-center">
            <div className="mx-auto mb-4 h-14 w-14 flex items-center justify-center">
              <OptimizedImage
                src="/assets/img/services/store.png"
                alt="Aurora Blings shop in Puri"
                className="h-12 w-12 object-contain"
                width={48}
                height={48}
                loading="lazy"
                decoding="async"
              />
            </div>
            <h4 className="text-3xl font-semibold text-foreground">Visit Our Store</h4>
            <p className="mt-2 text-base text-muted-foreground">
              See and try every piece in person at our shop on Old Sadar Thana Road, Puri.{' '}
              <a
                href="https://share.google/6uAuC49zFK2B5RRP7"
                target="_blank"
                rel="noopener noreferrer"
                className="text-primary hover:underline font-medium"
              >
                Get directions
              </a>
            </p>
          </div>

          <div className="rounded-3xl border border-border bg-white/80 backdrop-blur-sm px-6 py-8 text-center">
            <div className="mx-auto mb-4 h-14 w-14 flex items-center justify-center">
              <OptimizedImage
                src="/assets/img/services/4.png"
                alt="services-4"
                className="h-12 w-12 object-contain"
                width={48}
                height={48}
                loading="lazy"
                decoding="async"
              />
            </div>
            <h4 className="text-3xl font-semibold text-foreground">Payment Secure</h4>
            <p className="mt-2 text-base text-muted-foreground">
              Secure checkout with industry-grade encryption for complete peace of mind.
            </p>
          </div>
        </div>
      </section>
    </div>
  );
};
