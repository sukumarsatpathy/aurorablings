import { useEffect, useState } from 'react';

import { PhotoRequestPanel } from '@/components/photos/PhotoRequestPanel';
import { errorText, photoAdminService, type AdminPhotoRequest } from '@/services/api/personalisation';

/** Inside an order: its customer photos (or a button to create the link). */
export function OrderPhotoSection({ orderId, orderStatus }: { orderId: string; orderStatus: string }) {
  const [req, setReq] = useState<AdminPhotoRequest | null>(null);
  const [eligible, setEligible] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoaded(false);
    photoAdminService
      .forOrder(orderId)
      .then((r) => {
        if (cancelled) return;
        setReq(r.request);
        setEligible(r.eligible);
      })
      .catch(() => undefined)
      .finally(() => { if (!cancelled) setLoaded(true); });
    return () => { cancelled = true; };
  }, [orderId]);

  if (!loaded || (!req && !eligible)) return null;

  return (
    <div className="md:col-span-2 rounded-xl border border-border bg-white p-3">
      <p className="mb-2 text-xs font-bold uppercase text-muted-foreground">Customer photos</p>
      {req ? (
        <PhotoRequestPanel req={req} onChange={setReq} />
      ) : (
        <div className="space-y-2 text-sm">
          <p className="text-muted-foreground">
            This order has photo products. The upload link is created automatically when the order is paid
            {['placed', 'draft'].includes(orderStatus) ? ' — it is not paid yet.' : '.'}
          </p>
          <button
            type="button"
            disabled={busy || ['cancelled', 'refunded'].includes(orderStatus)}
            onClick={async () => {
              setBusy(true);
              setError('');
              try {
                setReq(await photoAdminService.createForOrder(orderId, true));
              } catch (err) {
                setError(errorText(err, 'Could not create the link.'));
              } finally {
                setBusy(false);
              }
            }}
            className="rounded-lg bg-[#517b4b] px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
          >
            Create photo upload link now
          </button>
          {error && <p className="text-xs text-red-600">{error}</p>}
        </div>
      )}
    </div>
  );
}
