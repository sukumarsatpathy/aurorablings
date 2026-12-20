import apiClient from './client';

/* ── Shared shapes ─────────────────────────────────────────── */

export interface PhotoSlotPhoto {
  id: string;
  preview_url: string;
  width: number;
  height: number;
  low_res: boolean;
  rejected: boolean;
  reject_reason: string;
  by_staff: boolean;
}

export interface PhotoSlot {
  index: number;
  label: string;
  photo: PhotoSlotPhoto | null;
}

export interface PhotoPage {
  index: number;
  title: string;
  hint: string;
  preview: string;
  is_cover: boolean;
  photo_count: number;
  slots: PhotoSlot[];
}

export interface DesignCard {
  id: string;
  name: string;
  page_count: number;
  photos_needed: number;
  cover_preview: string;
  pages: { title: string; photo_count: number; preview: string; is_cover: boolean }[];
}

export interface PhotoItem {
  id: string;
  label: string;
  product_name: string;
  variant_name: string;
  unit_index: number;
  unit_count: number;
  kind: 'fixed' | 'book';
  book_size: string;
  page_count: number;
  design: { id: string; name: string } | null;
  needs_design: boolean;
  designs: DesignCard[];
  instructions: string;
  min_width: number;
  min_height: number;
  pages: PhotoPage[];
  progress: { needed: number; uploaded: number; complete: boolean };
  canva_url?: string;
}

export interface PublicPhotoRequest {
  order_number: string;
  order_short: string;
  customer_first_name: string;
  status: string;
  editable: boolean;
  expired: boolean;
  expires_at: string;
  submitted_at: string | null;
  ready_by: string | null;
  ready_label: string;
  changes_requested: boolean;
  items: PhotoItem[];
  missing: string[];
}

export interface AdminPhotoRequest {
  id: string;
  order_id: string | null;
  order_number: string;
  order_status: string;
  fulfilment_type: string;
  channel: string;
  customer_name: string;
  customer_phone: string;
  customer_email: string;
  status: string;
  status_label: string;
  upload_url: string;
  expires_at: string;
  expired: boolean;
  first_opened_at: string | null;
  submitted_at: string | null;
  approved_at: string | null;
  printed_at: string | null;
  ready_by: string | null;
  ready_by_manual: boolean;
  ready_label: string;
  link_emailed_at: string | null;
  photos_deleted_at: string | null;
  created_at: string;
  photos_needed: number;
  photos_uploaded: number;
  item_count: number;
  items?: PhotoItem[];
  missing?: string[];
  admin_notes?: string;
  events?: { kind: string; message: string; created_at: string; actor: string }[];
}

export interface PhotoTemplate {
  id: string;
  name: string;
  kind: 'fixed' | 'book';
  photo_count: number;
  slot_labels: string[];
  book_size: string;
  instructions: string;
  min_width: number;
  min_height: number;
  production_days: number;
  is_active: boolean;
  product_count: number;
  design_count: number;
}

export interface BookDesignPageInput {
  id?: string;
  title: string;
  is_cover: boolean;
  photo_count: number;
  hint: string;
  preview?: string;
}

export interface BookDesign {
  id: string;
  template_id: string;
  template_name: string;
  book_size: string;
  name: string;
  page_count: number;
  canva_url: string;
  sort_order: number;
  is_active: boolean;
  used_by_orders: number;
  photos_needed: number;
  pages: (BookDesignPageInput & { id: string; position: number; preview: string })[];
}

export interface ProductPhotoSummary {
  kind: 'fixed' | 'book';
  template: string;
  photo_count?: number;
  book_size?: string;
  variant_pages?: Record<string, number>;
}

const enc = encodeURIComponent;
const BASE = '/v1/personalise';

/** Absolute URL for an API path the server returns (e.g. a photo preview). */
export const apiUrl = (path: string): string => {
  if (!path || /^https?:\/\//.test(path)) return path;
  const base = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '');
  if (base === '/api') return path;
  return `${base}${path.replace(/^\/api/, '')}`;
};

export const errorText = (err: unknown, fallback: string): string => {
  const data = (err as { response?: { data?: Record<string, unknown> } })?.response?.data;
  if (!data) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  if (typeof data.message === 'string') return data.message;
  const first = Object.values(data).find((v) => Array.isArray(v) && typeof v[0] === 'string') as string[] | undefined;
  return first?.[0] || fallback;
};

/* ── Customer upload page (no login) ───────────────────────── */

export const photoUploadService = {
  get: async (token: string): Promise<PublicPhotoRequest> => (await apiClient.get(`${BASE}/${enc(token)}/`)).data,
  chooseDesign: async (token: string, itemId: string, designId: string): Promise<PublicPhotoRequest> =>
    (await apiClient.post(`${BASE}/${enc(token)}/items/${itemId}/design/`, { design_id: designId })).data,
  upload: async (
    token: string, itemId: string, page: number, slot: number, image: Blob,
    onProgress?: (pct: number) => void,
  ): Promise<{ ok: boolean; photo: PhotoSlotPhoto }> => {
    const form = new FormData();
    form.append('page', String(page));
    form.append('slot', String(slot));
    form.append('image', image, 'photo.jpg');
    const { data } = await apiClient.post(`${BASE}/${enc(token)}/items/${itemId}/photos/`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: (e) => {
        if (onProgress && e.total) onProgress(Math.round((e.loaded / e.total) * 100));
      },
    });
    return data;
  },
  remove: async (token: string, photoId: string) => (await apiClient.delete(`${BASE}/${enc(token)}/photos/${photoId}/`)).data,
  submit: async (token: string): Promise<PublicPhotoRequest> => (await apiClient.post(`${BASE}/${enc(token)}/submit/`)).data,
  productSummary: async (productId: string): Promise<ProductPhotoSummary | null> =>
    (await apiClient.get(`${BASE}/product/${productId}/`)).data?.photo ?? null,
};

/* ── Staff ─────────────────────────────────────────────────── */

export const photoAdminService = {
  // Templates
  templates: async (): Promise<PhotoTemplate[]> => (await apiClient.get(`${BASE}/admin/templates/`)).data,
  saveTemplate: async (t: Partial<PhotoTemplate> & { id?: string }): Promise<PhotoTemplate> =>
    t.id
      ? (await apiClient.patch(`${BASE}/admin/templates/${t.id}/`, t)).data
      : (await apiClient.post(`${BASE}/admin/templates/`, t)).data,
  deleteTemplate: async (id: string) => apiClient.delete(`${BASE}/admin/templates/${id}/`),

  // Book designs
  designs: async (templateId?: string): Promise<BookDesign[]> =>
    (await apiClient.get(`${BASE}/admin/designs/`, { params: templateId ? { template_id: templateId } : {} })).data,
  saveDesign: async (d: Partial<Omit<BookDesign, 'pages'>> & { id?: string; pages?: BookDesignPageInput[] }): Promise<BookDesign> =>
    d.id
      ? (await apiClient.patch(`${BASE}/admin/designs/${d.id}/`, d)).data
      : (await apiClient.post(`${BASE}/admin/designs/`, d)).data,
  deleteDesign: async (id: string) => apiClient.delete(`${BASE}/admin/designs/${id}/`),
  uploadPagePreview: async (designId: string, pageId: string, file: File): Promise<BookDesign> => {
    const form = new FormData();
    form.append('image', file);
    return (await apiClient.post(`${BASE}/admin/designs/${designId}/pages/${pageId}/preview/`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })).data;
  },
  removePagePreview: async (designId: string, pageId: string): Promise<BookDesign> =>
    (await apiClient.delete(`${BASE}/admin/designs/${designId}/pages/${pageId}/preview/`)).data,

  // Product link
  productTemplate: async (productId: string) =>
    (await apiClient.get(`${BASE}/admin/products/${productId}/`)).data as {
      template_id: string | null; template_name: string; kind: string; variant_pages: Record<string, number>;
    },
  setProductTemplate: async (productId: string, templateId: string | null, variantPages: Record<string, number> = {}) =>
    (await apiClient.put(`${BASE}/admin/products/${productId}/`, { template_id: templateId, variant_pages: variantPages })).data,

  // Requests
  list: async (params: Record<string, string | number>): Promise<{ count: number; counts: Record<string, number>; results: AdminPhotoRequest[] }> =>
    (await apiClient.get(`${BASE}/admin/requests/`, { params })).data,
  forOrders: async (orderIds: string[]): Promise<AdminPhotoRequest[]> => {
    if (!orderIds.length) return [];
    return (await apiClient.get(`${BASE}/admin/requests/`, { params: { order_ids: orderIds.join(',') } })).data?.results || [];
  },
  get: async (id: string): Promise<AdminPhotoRequest> => (await apiClient.get(`${BASE}/admin/requests/${id}/`)).data,
  forOrder: async (orderId: string): Promise<{ request: AdminPhotoRequest | null; eligible: boolean }> =>
    (await apiClient.get(`${BASE}/admin/orders/${orderId}/`)).data,
  createForOrder: async (orderId: string, sendEmail = true): Promise<AdminPhotoRequest> =>
    (await apiClient.post(`${BASE}/admin/orders/${orderId}/`, { send_email: sendEmail })).data,
  action: async (id: string, action: string, body: Record<string, unknown> = {}): Promise<AdminPhotoRequest> =>
    (await apiClient.post(`${BASE}/admin/requests/${id}/${action}/`, body)).data,
  saveNotes: async (id: string, notes: string): Promise<AdminPhotoRequest> =>
    (await apiClient.patch(`${BASE}/admin/requests/${id}/`, { admin_notes: notes })).data,
  upload: async (id: string, itemId: string, page: number, slot: number, image: Blob): Promise<AdminPhotoRequest> => {
    const form = new FormData();
    form.append('item_id', itemId);
    form.append('page', String(page));
    form.append('slot', String(slot));
    form.append('image', image, 'photo.jpg');
    return (await apiClient.post(`${BASE}/admin/requests/${id}/photos/`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })).data;
  },
  removePhoto: async (id: string, photoId: string): Promise<AdminPhotoRequest> =>
    (await apiClient.delete(`${BASE}/admin/requests/${id}/photos/${photoId}/`)).data,
  /** Staff-only files need the auth header, so they're fetched as blobs. */
  blob: async (path: string): Promise<Blob> => (await apiClient.get(path.replace(/^\/api/, ''), { responseType: 'blob' })).data,
  originalPath: (id: string, photoId: string) => `/v1/personalise/admin/requests/${id}/photos/${photoId}/original/`,
  zipPath: (id: string, itemId?: string) => `/v1/personalise/admin/requests/${id}/zip/${itemId ? `?item_id=${itemId}` : ''}`,
};

/** Save a blob as a download. */
export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export const formatDateTime = (iso?: string | null): string => {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString('en-IN', {
    weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', hour12: true,
  });
};

export const whatsappLink = (phone: string, text: string): string => {
  let digits = (phone || '').replace(/\D/g, '');
  if (digits.length === 10) digits = `91${digits}`;
  return `https://wa.me/${digits}?text=${encodeURIComponent(text)}`;
};
