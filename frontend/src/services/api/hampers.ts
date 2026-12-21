import apiClient from './client';

export interface HamperSlot {
  id: string;
  category_id: string;
  category_name: string;
  category_slug: string;
  quantity: number;
  label: string;
  display_label: string;
  sort_order: number;
}

export interface HamperBox {
  variant_id: string;
  product_id: string;
  product_name: string;
  product_slug: string;
  sku: string;
  price: string;
  compare_at_price: string | null;
  available_quantity: number;
  is_active: boolean;
  image_url: string | null;
}

export interface HamperTemplate {
  id: string;
  name: string;
  slug: string;
  description: string;
  is_active: boolean;
  sort_order: number;
  capacity: number;
  holds_text: string;
  slots: HamperSlot[];
  box: HamperBox;
  created_at: string;
  updated_at: string;
}

export interface HamperSlotInput {
  category_id: string;
  quantity: number;
  label?: string;
  sort_order?: number;
}

export interface HamperTemplateInput {
  box_variant_id: string;
  name: string;
  slug?: string;
  description?: string;
  is_active?: boolean;
  sort_order?: number;
  slots: HamperSlotInput[];
}

export interface HamperBoxOption {
  variant_id: string;
  sku: string;
  product_name: string;
  variant_name: string;
  price: string;
  is_active: boolean;
  used_by: { id: string; name: string } | null;
}

const BASE = '/v1/catalog/hamper-templates/';

type Envelope = { data?: unknown; results?: unknown } | unknown[] | null | undefined;

const unwrap = <T,>(payload: Envelope): T =>
  (payload && !Array.isArray(payload) && typeof payload === 'object' && 'data' in payload
    ? payload.data
    : payload) as T;

const rows = <T,>(payload: Envelope): T[] => {
  const data = unwrap<Envelope>(payload);
  if (Array.isArray(data)) return data as T[];
  if (data && typeof data === 'object' && Array.isArray((data as { results?: unknown }).results)) {
    return (data as { results: T[] }).results;
  }
  if (payload && !Array.isArray(payload) && Array.isArray((payload as { results?: unknown }).results)) {
    return (payload as { results: T[] }).results;
  }
  return [];
};

const hamperService = {
  list: async (): Promise<HamperTemplate[]> => {
    const response = await apiClient.get(BASE, { params: { page_size: 100 } });
    return rows<HamperTemplate>(response.data);
  },

  get: async (idOrSlug: string): Promise<HamperTemplate> => {
    const response = await apiClient.get(`${BASE}${idOrSlug}/`);
    return unwrap<HamperTemplate>(response.data);
  },

  create: async (data: HamperTemplateInput): Promise<HamperTemplate> => {
    const response = await apiClient.post(BASE, data);
    return unwrap<HamperTemplate>(response.data);
  },

  update: async (id: string, data: Partial<HamperTemplateInput>): Promise<HamperTemplate> => {
    const response = await apiClient.patch(`${BASE}${id}/`, data);
    return unwrap<HamperTemplate>(response.data);
  },

  remove: async (id: string): Promise<void> => {
    await apiClient.delete(`${BASE}${id}/`);
  },

  boxOptions: async (categoryId: string): Promise<HamperBoxOption[]> => {
    const response = await apiClient.get(`${BASE}box-options/`, { params: { category: categoryId } });
    return rows<HamperBoxOption>(response.data);
  },
};

export default hamperService;
