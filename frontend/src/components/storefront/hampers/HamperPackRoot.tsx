import React, { Suspense, lazy, useEffect, useState } from 'react';

import { HAMPER_PACK_EVENT } from '@/services/api/cart';

const HamperPackDialog = lazy(() => import('./HamperPackDialog'));

/**
 * Always mounted (outside the page routes) so the popup survives the jump
 * from a product page to the cart. Loads the dialog code only when needed.
 */
export const HamperPackRoot: React.FC = () => {
  const [hamperId, setHamperId] = useState<string | null>(null);

  useEffect(() => {
    const onOpen = (event: Event) => {
      const id = (event as CustomEvent<{ hamperId?: string }>).detail?.hamperId;
      if (id) setHamperId(id);
    };
    window.addEventListener(HAMPER_PACK_EVENT, onOpen as EventListener);
    return () => window.removeEventListener(HAMPER_PACK_EVENT, onOpen as EventListener);
  }, []);

  if (!hamperId) return null;
  return (
    <Suspense fallback={null}>
      <HamperPackDialog key={hamperId} hamperId={hamperId} onClose={() => setHamperId(null)} />
    </Suspense>
  );
};
