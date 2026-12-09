import type {
  R3AcceptInvitationResult,
  R3ChannelKind,
  R3Customer,
  R3CustomerDetail,
  R3DashboardSummary,
  R3Invitation,
  R3ReminderDispatchResult,
  R3ReminderLog,
  R3ReminderPreviewItem,
  R3ShopSettings,
  R3SupportedLang,
  R3TeamActivity,
  R3TeamMember,
  R3TeamOverview,
  R3Transaction,
  R3TransactionPreview,
  R3TxKind,
  R3UserInvitation,
  R3VoiceParseResult,
} from '../types/r3';

export class R3ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

export interface R3ShopContextHeader {
  shopId: number;
  shopContextVersion: number;
}

export function isMatchingShopContext(
  expectedShopId: number | null | undefined,
  responseShopId: number | null | undefined,
): boolean {
  return expectedShopId != null && responseShopId != null && expectedShopId === responseShopId;
}

async function r3Request<T>(
  path: string,
  accessToken: string,
  options: RequestInit = {},
  shopContext?: R3ShopContextHeader,
): Promise<T> {
  const headers = new Headers(options.headers ?? {});
  headers.set('Authorization', `Bearer ${accessToken}`);
  if (shopContext) {
    headers.set('X-Shop-Id', String(shopContext.shopId));
    if (shopContext.shopContextVersion != null) {
      headers.set('X-Shop-Context-Version', String(shopContext.shopContextVersion));
    }
  }
  if (options.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const res = await fetch(path, {
    ...options,
    headers,
    credentials: 'include',
  });
  let payload: unknown = null;
  try {
    payload = await res.json();
  } catch {
    payload = null;
  }
  if (!res.ok) {
    const detail =
      payload && typeof payload === 'object' && 'detail' in payload
        ? String((payload as { detail: unknown }).detail)
        : `Request failed (${res.status})`;
    throw new R3ApiError(res.status, detail);
  }
  return payload as T;
}

export const r3Api = {
  getDashboard(accessToken: string, signal?: AbortSignal): Promise<R3DashboardSummary> {
    return r3Request<R3DashboardSummary>('/api/r3/dashboard', accessToken, { signal });
  },

  listCustomers(
    accessToken: string,
    params: { q?: string; dueOnly?: boolean; includeArchived?: boolean } = {},
    signal?: AbortSignal,
  ): Promise<R3Customer[]> {
    const search = new URLSearchParams();
    if (params.q) search.set('q', params.q);
    if (params.dueOnly) search.set('due_only', 'true');
    if (params.includeArchived) search.set('include_archived', 'true');
    const qs = search.toString();
    return r3Request<R3Customer[]>(`/api/r3/customers${qs ? `?${qs}` : ''}`, accessToken, {
      signal,
    });
  },

  createCustomer(
    accessToken: string,
    body: {
      name: string;
      phone?: string;
      address?: string;
      preferred_language?: R3SupportedLang;
    },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3Customer> {
    return r3Request<R3Customer>(
      '/api/r3/customers',
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  getCustomerDetail(
    accessToken: string,
    customerId: number,
    signal?: AbortSignal,
  ): Promise<R3CustomerDetail> {
    return r3Request<R3CustomerDetail>(`/api/r3/customers/${customerId}`, accessToken, {
      signal,
    });
  },

  updateCustomer(
    accessToken: string,
    customerId: number,
    body: {
      name?: string;
      phone?: string;
      address?: string;
      preferred_language?: R3SupportedLang;
    },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3Customer> {
    return r3Request<R3Customer>(
      `/api/r3/customers/${customerId}`,
      accessToken,
      {
        method: 'PATCH',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  archiveCustomer(
    accessToken: string,
    customerId: number,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3Customer> {
    return r3Request<R3Customer>(
      `/api/r3/customers/${customerId}/archive`,
      accessToken,
      {
        method: 'POST',
      },
      shopContext,
    );
  },

  updateConsents(
    accessToken: string,
    customerId: number,
    body: { whatsapp_opted_in?: boolean; sms_opted_in?: boolean },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3Customer> {
    return r3Request<R3Customer>(
      `/api/r3/customers/${customerId}/consents`,
      accessToken,
      {
        method: 'PATCH',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  previewTransaction(
    accessToken: string,
    body: {
      customer_id: number;
      tx_type: R3TxKind;
      amount_rupees: number;
      note?: string;
      source?: string;
    },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3TransactionPreview> {
    return r3Request<R3TransactionPreview>(
      '/api/r3/transactions/preview',
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  commitTransaction(
    accessToken: string,
    body: {
      customer_id: number;
      tx_type: R3TxKind;
      amount_paise: number;
      note?: string;
      source?: string;
      raw_transcript?: string;
      client_tx_id: string;
      confirmation_token: string;
    },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3Transaction> {
    return r3Request<R3Transaction>(
      '/api/r3/transactions',
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  cancelTransaction(
    accessToken: string,
    body: { client_tx_id: string; confirmation_token: string },
    shopContext?: R3ShopContextHeader,
  ): Promise<{ cancelled: boolean; client_tx_id: string; message: string }> {
    return r3Request(
      '/api/r3/transactions/cancel',
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  parseVoice(
    accessToken: string,
    body: { transcript: string; language: string },
    signal?: AbortSignal,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3VoiceParseResult> {
    return r3Request<R3VoiceParseResult>(
      '/api/r3/voice/parse',
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body),
        signal,
      },
      shopContext,
    );
  },

  getReminderPreviews(
    accessToken: string,
    signal?: AbortSignal,
  ): Promise<R3ReminderPreviewItem[]> {
    return r3Request<R3ReminderPreviewItem[]>('/api/r3/reminders/preview', accessToken, {
      signal,
    });
  },

  dispatchReminders(
    accessToken: string,
    body: { channel: R3ChannelKind; customer_ids?: number[] },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReminderDispatchResult> {
    return r3Request<R3ReminderDispatchResult>(
      '/api/r3/reminders/dispatch',
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  getReminderLogs(accessToken: string, signal?: AbortSignal): Promise<R3ReminderLog[]> {
    return r3Request<R3ReminderLog[]>('/api/r3/reminders/logs', accessToken, { signal });
  },

  getSettings(accessToken: string, signal?: AbortSignal): Promise<R3ShopSettings> {
    return r3Request<R3ShopSettings>('/api/r3/settings', accessToken, { signal });
  },

  updateSettings(
    accessToken: string,
    body: {
      name?: string;
      location?: string;
      default_language?: R3SupportedLang;
      timezone?: string;
    },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ShopSettings> {
    return r3Request<R3ShopSettings>(
      '/api/r3/settings',
      accessToken,
      {
        method: 'PATCH',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  getTeamOverview(accessToken: string, signal?: AbortSignal): Promise<R3TeamOverview> {
    return r3Request<R3TeamOverview>('/api/r3/team', accessToken, { signal });
  },

  createInvitation(
    accessToken: string,
    body: { employee_name: string; phone: string; intended_role?: 'EMPLOYEE' },
    shopContext: R3ShopContextHeader,
  ): Promise<R3Invitation> {
    return r3Request<R3Invitation>(
      '/api/r3/team/invitations',
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify({ ...body, intended_role: 'EMPLOYEE' }),
      },
      shopContext,
    );
  },

  revokeInvitation(
    accessToken: string,
    invitationId: number,
    shopContext: R3ShopContextHeader,
  ): Promise<R3Invitation> {
    return r3Request<R3Invitation>(
      `/api/r3/team/invitations/${invitationId}/revoke`,
      accessToken,
      { method: 'POST' },
      shopContext,
    );
  },

  deactivateMember(
    accessToken: string,
    membershipId: number,
    shopContext: R3ShopContextHeader,
  ): Promise<R3TeamMember> {
    return r3Request<R3TeamMember>(
      `/api/r3/team/members/${membershipId}/deactivate`,
      accessToken,
      { method: 'POST' },
      shopContext,
    );
  },

  reactivateMember(
    accessToken: string,
    membershipId: number,
    shopContext: R3ShopContextHeader,
  ): Promise<R3TeamMember> {
    return r3Request<R3TeamMember>(
      `/api/r3/team/members/${membershipId}/reactivate`,
      accessToken,
      { method: 'POST' },
      shopContext,
    );
  },

  getTeamActivity(accessToken: string, signal?: AbortSignal): Promise<R3TeamActivity[]> {
    return r3Request<R3TeamActivity[]>('/api/r3/team/activity', accessToken, { signal });
  },

  getMyInvitations(accessToken: string, signal?: AbortSignal): Promise<R3UserInvitation[]> {
    return r3Request<R3UserInvitation[]>('/api/r3/invitations/mine', accessToken, { signal });
  },

  acceptInvitation(
    accessToken: string,
    invitationId: number,
  ): Promise<R3AcceptInvitationResult> {
    return r3Request<R3AcceptInvitationResult>(
      `/api/r3/invitations/${invitationId}/accept`,
      accessToken,
      { method: 'POST' },
    );
  },
};
