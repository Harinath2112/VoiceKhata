import type {
  CustomerCreate,
  CustomerDetailOut,
  CustomerOut,
  CustomerUpdate,
  DashboardSummary,
  DeleteCustomerOut,
  ReminderBatchOut,
  ReminderLogOut,
  ReminderPreviewRequest,
  ShopSettingsOut,
  SupportedLanguage,
  TransactionCreate,
  TransactionOut,
  VoiceParseResponse,
} from '../types/api';

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const data = (await response.json()) as { detail?: unknown };
      if (typeof data?.detail === 'string') {
        detail = data.detail;
      } else if (Array.isArray(data?.detail)) {
        detail = data.detail
          .map((item) =>
            typeof item === 'object' && item && 'msg' in item
              ? String((item as { msg: unknown }).msg)
              : JSON.stringify(item),
          )
          .join('; ');
      }
    } catch {
      // Ignore non-JSON error bodies
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

export const api = {
  getDashboard(): Promise<DashboardSummary> {
    return request<DashboardSummary>('/api/dashboard');
  },

  updateShopName(shopName: string): Promise<ShopSettingsOut> {
    return request<ShopSettingsOut>('/api/settings', {
      method: 'PATCH',
      body: JSON.stringify({ shop_name: shopName }),
    });
  },

  listCustomers(query?: string, dueOnly = false): Promise<CustomerOut[]> {
    const params = new URLSearchParams();
    if (query && query.trim()) {
      params.set('q', query.trim());
    }
    if (dueOnly) {
      params.set('due_only', 'true');
    }
    const qs = params.toString();
    return request<CustomerOut[]>(`/api/customers${qs ? `?${qs}` : ''}`);
  },

  createCustomer(payload: CustomerCreate): Promise<CustomerOut> {
    return request<CustomerOut>('/api/customers', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  getCustomerDetail(customerId: number): Promise<CustomerDetailOut> {
    return request<CustomerDetailOut>(`/api/customers/${customerId}`);
  },

  updateCustomer(customerId: number, payload: CustomerUpdate): Promise<CustomerOut> {
    return request<CustomerOut>(`/api/customers/${customerId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  deleteCustomer(customerId: number): Promise<DeleteCustomerOut> {
    return request<DeleteCustomerOut>(`/api/customers/${customerId}`, {
      method: 'DELETE',
    });
  },

  commitTransaction(payload: TransactionCreate): Promise<TransactionOut> {
    return request<TransactionOut>('/api/transactions', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  parseVoiceTranscript(
    transcript: string,
    language: SupportedLanguage,
  ): Promise<VoiceParseResponse> {
    return request<VoiceParseResponse>('/api/voice/parse', {
      method: 'POST',
      body: JSON.stringify({ transcript, language }),
    });
  },

  previewReminders(payload: ReminderPreviewRequest): Promise<ReminderBatchOut> {
    return request<ReminderBatchOut>('/api/reminders/preview', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  simulateSendReminders(payload: ReminderPreviewRequest): Promise<ReminderBatchOut> {
    return request<ReminderBatchOut>('/api/reminders/simulate-send', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  listReminderLogs(limit = 25): Promise<ReminderLogOut[]> {
    return request<ReminderLogOut[]>(`/api/reminders/logs?limit=${limit}`);
  },
};
