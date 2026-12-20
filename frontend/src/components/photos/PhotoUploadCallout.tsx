import { Camera, CheckCircle2 } from 'lucide-react';

import { formatDateTime } from '@/services/api/personalisation';

export interface OrderPhotoUpload {
  url: string;
  status: string;
  submitted: boolean;
  ready_by: string | null;
  ready_label: string;
}

/** Thank-you page / My Orders: the way in to upload photos for personalised pieces. */
export function PhotoUploadCallout({ upload }: { upload?: OrderPhotoUpload | null }) {
  if (!upload) return null;
  const toPath = (url: string) => {
    try {
      const u = new URL(url);
      return u.origin === window.location.origin ? u.pathname : url;
    } catch {
      return url;
    }
  };
  if (upload.submitted) {
    return (
      <div className="flex items-start gap-3 rounded-2xl border border-[#517b4b]/30 bg-[#517b4b]/5 p-4 text-sm">
        <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-[#517b4b]" />
        <div>
          <p className="font-semibold">Photos received</p>
          {upload.ready_by && <p className="text-muted-foreground">{upload.ready_label}: {formatDateTime(upload.ready_by)}</p>}
        </div>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-2xl border-2 border-[#517b4b]/40 bg-[#517b4b]/5 p-4 text-sm">
      <Camera className="h-6 w-6 shrink-0 text-[#517b4b]" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold">{upload.status === 'changes_requested' ? 'Please replace a few photos' : 'Upload your photos'}</p>
        <p className="text-muted-foreground">We need your photos to make your personalised piece. We've also emailed you this link.</p>
      </div>
      <a href={toPath(upload.url)} className="rounded-xl bg-[#517b4b] px-4 py-2.5 font-semibold text-white">
        {upload.status === 'changes_requested' ? 'Replace photos' : 'Upload photos'}
      </a>
    </div>
  );
}
