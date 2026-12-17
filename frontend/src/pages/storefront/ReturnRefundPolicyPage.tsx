import React from 'react';
import { Link } from 'react-router-dom';
import { INSTAGRAM_HANDLE, INSTAGRAM_URL } from '@/lib/contact';

const sectionTitleClass = 'text-xl md:text-2xl font-semibold text-foreground';
const bodyTextClass = 'mt-3 text-sm md:text-base leading-7 text-muted-foreground';

export const ReturnRefundPolicyPage: React.FC = () => {
  return (
    <div className="pt-32 pb-24">
      <div className="container mx-auto px-4">
        <div className="mb-8">
          <div className="inline-flex items-center gap-2 rounded-full border border-border/70 bg-white/70 backdrop-blur-sm px-4 py-2">
            <Link to="/" className="text-[10px] uppercase tracking-[0.18em] font-semibold text-muted-foreground hover:text-primary transition-colors">
              Home
            </Link>
            <span className="h-1 w-1 rounded-full bg-border" />
            <span className="text-[10px] uppercase tracking-[0.16em] font-bold text-foreground">Return & Refund Policy</span>
          </div>
          <h1 className="mt-4 text-4xl md:text-5xl font-bold tracking-tight text-foreground">Return & Refund Policy</h1>
          <p className="mt-3 text-muted-foreground max-w-3xl">
            Thank you for shopping with Aurora Blings. Please read this policy before placing your order.
          </p>
        </div>

        <div className="rounded-3xl border border-border bg-white/85 backdrop-blur-sm p-6 md:p-10 space-y-9">
          <section>
            <h2 className={sectionTitleClass}>1. All Sales Are Final</h2>
            <p className={bodyTextClass}>
              All orders, including gift hampers, are prepaid. Cash on delivery is not available.
            </p>
            <p className={bodyTextClass}>
              We do not accept returns and do not give refunds if you don&apos;t like a product after it arrives. This includes,
              but is not limited to:
            </p>
            <ul className="mt-3 text-sm md:text-base leading-7 text-muted-foreground list-disc pl-5 space-y-2">
              <li>Change of mind</li>
              <li>Size or fit</li>
              <li>Minor colour or finish variations from the photos</li>
              <li>Delays caused by courier partners</li>
            </ul>
            <p className={bodyTextClass}>
              Please check the product images and description carefully before you order. If you&apos;d like a closer look, we
              can send you a video of each product you order, or arrange a video call so you can see the products live. Just
              message us on WhatsApp at 7847090866.
            </p>
          </section>

          <section>
            <h2 className={sectionTitleClass}>2. Items Damaged During Delivery</h2>
            <p className={bodyTextClass}>
              We check every item before it is shipped. If an item reaches you damaged during delivery, notify us within 48
              hours of delivery and share:
            </p>
            <ul className="mt-3 text-sm md:text-base leading-7 text-muted-foreground list-disc pl-5 space-y-2">
              <li>A clear unboxing video (mandatory)</li>
              <li>Photos of the damaged item</li>
            </ul>
            <p className={bodyTextClass}>
              The unboxing video must be a single continuous recording, starting from the sealed package. It must not be cut,
              edited, or created or altered using AI. Videos that do not meet these conditions will not be accepted.
            </p>
            <p className={bodyTextClass}>
              Once we have verified the damage, we will refund an amount decided by the owner of Aurora Blings at the time of
              the incident, based on the damage. Claims without an unboxing video may not be eligible.
            </p>
          </section>

          <section>
            <h2 className={sectionTitleClass}>3. Cancellations</h2>
            <p className={bodyTextClass}>Orders cannot be cancelled once they have been placed.</p>
          </section>

          <section>
            <h2 className={sectionTitleClass}>4. Orders We Cannot Fulfil</h2>
            <p className={bodyTextClass}>
              If we are unable to ship your order (for example, if an item is no longer available), we will cancel it and refund
              the full amount to your original payment method within 5-7 business days.
            </p>
            <p className={bodyTextClass}>
              If money is debited from your account but no order is created, the payment is automatically reversed by your bank
              or payment provider.
            </p>
          </section>

          <section>
            <h2 className={sectionTitleClass}>5. Shipping Issues</h2>
            <p className={bodyTextClass}>
              While we work with reliable courier partners, delays may occur due to unforeseen circumstances. Aurora Blings will assist
              customers in resolving delivery-related issues.
            </p>
          </section>

          <section>
            <h2 className={sectionTitleClass}>6. Contact Us</h2>
            <p className="mt-3 text-sm md:text-base leading-7 text-muted-foreground list-disc pl-5 space-y-2">
              Aurora Blings By Bimba Dhar Dash<br/>
              Puri, Odisha, India<br/>
              Email: connect@aurorablings.com<br/>
              Phone/WhatsApp: 7847090866<br/>
              Instagram:{' '}
              <a href={INSTAGRAM_URL} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2 hover:text-foreground">
                @{INSTAGRAM_HANDLE}
              </a>
            </p>
            <p className={bodyTextClass}>By placing an order, you agree to this policy.</p>
          </section>
        </div>
      </div>
    </div>
  );
};
