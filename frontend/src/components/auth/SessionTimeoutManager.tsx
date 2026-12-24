import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Modal, ModalContent, ModalFooter, ModalHeader, ModalTitle } from '@/components/ui/Modal';
import { Button } from '@/components/ui/Button';
import { IDLE_LIMIT_MS, clearSession, lastActiveAt, markActive, staysSignedIn } from '@/lib/session';

const DEFAULT_WARNING_MS = 2 * 60 * 1000; // show modal 2 minutes before logout
const SESSION_TIMEOUT_EVENT = 'aurora:session-timeout-update';
const SESSION_TIMEOUT_EXTEND_EVENT = 'aurora:session-timeout-extend';
const SESSION_TIMEOUT_LOGOUT_EVENT = 'aurora:session-timeout-logout';

const readMs = (value: string | undefined, fallback: number) => {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : fallback;
};

const formatCountdown = (seconds: number) => {
  const mins = Math.floor(seconds / 60)
    .toString()
    .padStart(2, '0');
  const secs = (seconds % 60).toString().padStart(2, '0');
  return `${mins}:${secs}`;
};

interface SessionTimeoutManagerProps {
  preferredTitle?: string;
}

export const SessionTimeoutManager: React.FC<SessionTimeoutManagerProps> = ({ preferredTitle }) => {
  const navigate = useNavigate();
  const location = useLocation();

  const sessionTimeoutMs = IDLE_LIMIT_MS;
  const warningMs = useMemo(
    () => Math.min(readMs(import.meta.env.VITE_SESSION_WARNING_MS, DEFAULT_WARNING_MS), sessionTimeoutMs - 5000),
    [sessionTimeoutMs]
  );

  const [warningOpen, setWarningOpen] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(Math.ceil(warningMs / 1000));

  const titleBlinkRef = useRef<number | null>(null);
  // Set when a page opens and on every touch in this tab.
  const lastTouchRef = useRef<number>(0);
  const defaultTitleRef = useRef<string>('');

  const isAuthenticated = useCallback(() => {
    return Boolean(localStorage.getItem('auth_token'));
  }, []);

  const clearTimer = (id: number | null) => {
    if (id) {
      window.clearTimeout(id);
      window.clearInterval(id);
    }
  };

  const forceLogout = useCallback(() => {
    clearSession();
    setWarningOpen(false);

    const next = `${location.pathname}${location.search}`;
    navigate(`/login?next=${encodeURIComponent(next)}`, { replace: true });
  }, [location.pathname, location.search, navigate]);

  const handleStayLoggedIn = useCallback(() => {
    lastTouchRef.current = Date.now();
    markActive();
    setWarningOpen(false);
    setSecondsLeft(Math.ceil(sessionTimeoutMs / 1000));
  }, [sessionTimeoutMs]);

  useEffect(() => {
    defaultTitleRef.current = preferredTitle?.trim() || document.title;
  }, [preferredTitle]);

  useEffect(() => {
    // Opening a page counts as being here.
    lastTouchRef.current = Date.now();

    const tick = () => {
      if (!isAuthenticated() || location.pathname === '/login') {
        setWarningOpen(false);
        return;
      }
      if (staysSignedIn()) {
        // An open till counts as activity, so an idle Admin or website tab
        // beside it cannot sign the counter out.
        markActive();
        setWarningOpen(false);
        return;
      }
      // Activity in another tab keeps this one signed in too.
      const last = Math.max(lastTouchRef.current, lastActiveAt());
      const remainingMs = sessionTimeoutMs - (Date.now() - last);
      if (remainingMs <= 0) {
        forceLogout();
        return;
      }
      setSecondsLeft(Math.ceil(remainingMs / 1000));
      setWarningOpen(remainingMs <= warningMs);
    };

    const start = window.setTimeout(tick, 0);
    const timer = window.setInterval(tick, 1000);
    return () => {
      window.clearTimeout(start);
      window.clearInterval(timer);
    };
  }, [forceLogout, isAuthenticated, location.pathname, sessionTimeoutMs, warningMs]);

  useEffect(() => {
    if (warningOpen) return;

    const onActivity = () => {
      if (!isAuthenticated()) return;
      lastTouchRef.current = Date.now();
      markActive();
    };

    const events: Array<keyof WindowEventMap> = ['mousedown', 'keydown', 'scroll', 'touchstart'];
    events.forEach((evt) => window.addEventListener(evt, onActivity, { passive: true }));

    return () => {
      events.forEach((evt) => window.removeEventListener(evt, onActivity));
    };
  }, [isAuthenticated, warningOpen]);

  useEffect(() => {
    const emit = () => {
      window.dispatchEvent(
        new CustomEvent(SESSION_TIMEOUT_EVENT, {
          detail: {
            warningOpen,
            secondsLeft,
          },
        })
      );
    };

    emit();
  }, [warningOpen, secondsLeft]);

  useEffect(() => {
    const onExtend = () => handleStayLoggedIn();
    const onLogout = () => forceLogout();

    window.addEventListener(SESSION_TIMEOUT_EXTEND_EVENT, onExtend);
    window.addEventListener(SESSION_TIMEOUT_LOGOUT_EVENT, onLogout);

    return () => {
      window.removeEventListener(SESSION_TIMEOUT_EXTEND_EVENT, onExtend);
      window.removeEventListener(SESSION_TIMEOUT_LOGOUT_EVENT, onLogout);
    };
  }, [forceLogout, handleStayLoggedIn]);

  useEffect(() => {
    if (!warningOpen) {
      clearTimer(titleBlinkRef.current);
      titleBlinkRef.current = null;
      document.title = defaultTitleRef.current;
      return;
    }

    const updateTitle = () => {
      if (!document.hidden) {
        document.title = defaultTitleRef.current;
        clearTimer(titleBlinkRef.current);
        titleBlinkRef.current = null;
        return;
      }

      let showAlert = false;
      clearTimer(titleBlinkRef.current);
      titleBlinkRef.current = window.setInterval(() => {
        showAlert = !showAlert;
        document.title = showAlert
          ? `Session expiring in ${formatCountdown(secondsLeft)}`
          : defaultTitleRef.current;
      }, 900);
    };

    const onVisibilityChange = () => {
      updateTitle();
    };

    updateTitle();
    document.addEventListener('visibilitychange', onVisibilityChange);

    return () => {
      document.removeEventListener('visibilitychange', onVisibilityChange);
      clearTimer(titleBlinkRef.current);
      titleBlinkRef.current = null;
      document.title = defaultTitleRef.current;
    };
  }, [secondsLeft, warningOpen]);

  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key === 'auth_token' && !event.newValue) {
        setWarningOpen(false);
      }
    };

    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  if (!isAuthenticated() || location.pathname === '/login') {
    return null;
  }

  return (
    <Modal
      open={warningOpen}
      onOpenChange={(open) => {
        // Prevent dismissing the warning without action.
        if (!open) return;
        setWarningOpen(open);
      }}
    >
      <ModalContent className="max-w-md">
        <ModalHeader>
          <ModalTitle>Session Expiring Soon</ModalTitle>
        </ModalHeader>
        <div className="space-y-3 py-2">
          <p className="text-sm text-muted-foreground">
            You will be logged out in <span className="font-bold text-foreground">{formatCountdown(secondsLeft)}</span> due to inactivity.
          </p>
          <p className="text-xs text-muted-foreground">
            Click below to remain logged in.
          </p>
        </div>
        <ModalFooter className="gap-3 sm:gap-2">
          <Button
            variant="outline"
            onClick={forceLogout}
            className="rounded-xl border-red-300 bg-white text-red-600 transition-all duration-300 hover:-translate-y-0.5 hover:border-red-600 hover:bg-red-600 hover:text-white"
          >
            Logout Now
          </Button>
          <Button
            variant="outline"
            onClick={handleStayLoggedIn}
            className="rounded-xl border-primary/40 bg-white text-primary transition-all duration-300 hover:-translate-y-0.5 hover:border-primary hover:bg-primary hover:text-primary-foreground"
          >
            Remain Logged In
          </Button>
        </ModalFooter>
      </ModalContent>
    </Modal>
  );
};
