import { useEffect, useState } from 'react';

import { photoAdminService } from '@/services/api/personalisation';

/** An <img> for staff-only files: fetched with the login header, shown as a blob URL. */
export function AuthImage({ path, alt, className }: { path: string; alt: string; className?: string }) {
  const [src, setSrc] = useState('');
  useEffect(() => {
    let url = '';
    let cancelled = false;
    photoAdminService
      .blob(path)
      .then((blob) => {
        if (cancelled) return;
        url = URL.createObjectURL(blob);
        setSrc(url);
      })
      .catch(() => setSrc(''));
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [path]);
  if (!src) return <div className={`${className || ''} animate-pulse bg-muted`} aria-label={alt} />;
  return <img src={src} alt={alt} className={className} />;
}
