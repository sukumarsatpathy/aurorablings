import React, { useEffect, useState } from 'react';
import { Clock } from 'lucide-react';

import { IDLE_LIMIT_MS, staysSignedIn } from '@/lib/session';
import { cn } from '@/lib/utils';

/** Minutes left before a signed-in shopper is signed out for being idle. */
export const LogoutCountdown: React.FC = () => {
  const [seconds, setSeconds] = useState(Math.ceil(IDLE_LIMIT_MS / 1000));
  const [ending, setEnding] = useState(false);

  useEffect(() => {
    const onUpdate = (event: Event) => {
      const detail = (event as CustomEvent<{ warningOpen: boolean; secondsLeft: number }>).detail;
      if (!detail) return;
      setSeconds(Number(detail.secondsLeft || 0));
      setEnding(Boolean(detail.warningOpen));
    };
    window.addEventListener('aurora:session-timeout-update', onUpdate);
    return () => window.removeEventListener('aurora:session-timeout-update', onUpdate);
  }, []);

  if (staysSignedIn()) return null;

  const label = `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
  return (
    <span
      role="timer"
      title="For your safety you are logged out after 10 minutes without activity"
      className={cn(
        'inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-1 text-xs font-semibold',
        ending ? 'border-red-300 bg-red-50 text-red-700' : 'border-[#517b4b]/30 bg-white/80 text-[#2f5f2a]'
      )}
    >
      <Clock size={13} aria-hidden="true" />
      <span className="sr-only lg:not-sr-only">Auto logout in</span>
      <span className="tabular-nums">{label}</span>
    </span>
  );
};
