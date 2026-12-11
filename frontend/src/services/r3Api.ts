import type {
  R3AcceptInvitationResult,
  R3ChannelKind,
  R3Customer,
  R3CustomerDetail,
  R3CustomerDirectory,
  R3DashboardSummary,
  R3DuplicateWarning,
  R3Invitation,
  R3ManualSmsCatchupResult,
  R3ManualSmsItem,
  R3ManualSmsList,
  R3ProviderReadiness,
  R3ReminderDispatchResult,
  R3ReminderLog,
  R3ReminderMonthlySummary,
  R3ReminderPreviewItem,
  R3ReminderSettings,
  R3ReportExportType,
  R3ReportGranularity,
  R3ReportPreset,
  R3ReportsBalanceDistribution,
  R3ReportsCustomers,
  R3ReportsOverview,
  R3ReportsReminders,
  R3ReportsTransactions,
  R3ReportsTrends,
  R3ReversalPreview,
  R3ShopSettings,
  R3SupportedLang,
  R3TeamActivity,
  R3TeamMember,
  R3TeamOverview,
  R3Transaction,
  R3TransactionDetail,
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

  listCustomerDirectory(
    accessToken: string,
    params: {
      q?: string;
      statusFilter?: 'active' | 'archived' | 'all';
      balanceFilter?: 'outstanding' | 'settled' | 'all';
      sortBy?: 'name_asc' | 'balance_desc' | 'latest_activity' | 'newest';
      page?: number;
      pageSize?: number;
    } = {},
    signal?: AbortSignal,
  ): Promise<R3CustomerDirectory> {
    const search = new URLSearchParams();
    if (params.q) search.set('q', params.q);
    if (params.statusFilter) search.set('status_filter', params.statusFilter);
    if (params.balanceFilter) search.set('balance_filter', params.balanceFilter);
    if (params.sortBy) search.set('sort_by', params.sortBy);
    if (params.page) search.set('page', String(params.page));
    if (params.pageSize) search.set('page_size', String(params.pageSize));
    const qs = search.toString();
    return r3Request<R3CustomerDirectory>(
      `/api/r3/customers/directory${qs ? `?${qs}` : ''}`,
      accessToken,
      { signal },
    );
  },

  checkDuplicateCustomer(
    accessToken: string,
    params: { name?: string; phone?: string; excludeCustomerId?: number },
    signal?: AbortSignal,
  ): Promise<R3DuplicateWarning[]> {
    const search = new URLSearchParams();
    if (params.name) search.set('name', params.name);
    if (params.phone) search.set('phone', params.phone);
    if (params.excludeCustomerId) search.set('exclude_customer_id', String(params.excludeCustomerId));
    return r3Request<R3DuplicateWarning[]>(
      `/api/r3/customers/check-duplicate?${search.toString()}`,
      accessToken,
      { signal },
    );
  },

  createCustomer(
    accessToken: string,
    body: {
      name: string;
      phone?: string;
      address?: string;
      preferred_language?: R3SupportedLang;
      whatsapp_opted_in?: boolean;
      sms_opted_in?: boolean;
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
    signalOrParams?:
      | AbortSignal
      | {
          txType?: string;
          dateFrom?: string;
          dateTo?: string;
          noteQ?: string;
          page?: number;
          pageSize?: number;
          signal?: AbortSignal;
        },
  ): Promise<R3CustomerDetail> {
    const isSignal = signalOrParams instanceof AbortSignal;
    const params = isSignal || !signalOrParams ? {} : signalOrParams;
    const signal = isSignal ? signalOrParams : params.signal;
    const search = new URLSearchParams();
    if (params.txType && params.txType !== 'all') search.set('tx_type', params.txType);
    if (params.dateFrom) search.set('date_from', params.dateFrom);
    if (params.dateTo) search.set('date_to', params.dateTo);
    if (params.noteQ) search.set('note_q', params.noteQ);
    if (params.page) search.set('page', String(params.page));
    if (params.pageSize) search.set('page_size', String(params.pageSize));
    const qs = search.toString();
    return r3Request<R3CustomerDetail>(
      `/api/r3/customers/${customerId}${qs ? `?${qs}` : ''}`,
      accessToken,
      { signal },
    );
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

  restoreCustomer(
    accessToken: string,
    customerId: number,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3Customer> {
    return r3Request<R3Customer>(
      `/api/r3/customers/${customerId}/restore`,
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
    body: { whatsapp_opted_in?: boolean; sms_opted_in?: boolean; expected_phone?: string },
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

  getTransactionDetail(
    accessToken: string,
    transactionId: number,
    signal?: AbortSignal,
  ): Promise<R3TransactionDetail> {
    return r3Request<R3TransactionDetail>(
      `/api/r3/transactions/${transactionId}`,
      accessToken,
      { signal },
    );
  },

  previewReversal(
    accessToken: string,
    transactionId: number,
    body: { reason: string; client_tx_id?: string },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReversalPreview> {
    return r3Request<R3ReversalPreview>(
      `/api/r3/transactions/${transactionId}/reverse/preview`,
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  commitReversal(
    accessToken: string,
    transactionId: number,
    body: { reason: string; client_tx_id: string; confirmation_token: string },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3Transaction> {
    return r3Request<R3Transaction>(
      `/api/r3/transactions/${transactionId}/reverse`,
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
    body: {
      transcript: string;
      language: string;
      selected_customer_id?: number;
      disambiguation_token?: string | null;
      context_token?: string | null;
      clear_context?: boolean;
    },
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

  commitVoiceCustomer(
    accessToken: string,
    body: {
      name: string;
      preferred_language: R3SupportedLang;
      client_tx_id: string;
      confirmation_token: string;
      raw_transcript?: string | null;
    },
    shopContext?: R3ShopContextHeader,
  ): Promise<{ customer: R3Customer; duplicate_prevented: boolean }> {
    return r3Request<{ customer: R3Customer; duplicate_prevented: boolean }>(
      '/api/r3/voice/create-customer',
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  getReminderSettings(
    accessToken: string,
    signal?: AbortSignal,
  ): Promise<R3ReminderSettings> {
    return r3Request<R3ReminderSettings>('/api/r3/reminders/settings', accessToken, { signal });
  },

  updateReminderSettings(
    accessToken: string,
    body: {
      auto_reminders_enabled?: boolean;
      reminder_time_local?: string;
      timezone?: string;
      reminder_sms_enabled?: boolean;
      reminder_whatsapp_enabled?: boolean;
      reminder_mode?: 'MANUAL_SMS' | 'SIMULATION';
    },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReminderSettings> {
    return r3Request<R3ReminderSettings>(
      '/api/r3/reminders/settings',
      accessToken,
      {
        method: 'PATCH',
        body: JSON.stringify(body),
      },
      shopContext,
    );
  },

  getReminderMonthlySummary(
    accessToken: string,
    billingPeriod?: string,
    signal?: AbortSignal,
  ): Promise<R3ReminderMonthlySummary> {
    const qs = billingPeriod ? `?billing_period=${encodeURIComponent(billingPeriod)}` : '';
    return r3Request<R3ReminderMonthlySummary>(`/api/r3/reminders/summary${qs}`, accessToken, {
      signal,
    });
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
    body: { channel: R3ChannelKind; billing_period?: string; customer_ids?: number[] },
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

  getReminderLogs(
    accessToken: string,
    signalOrFilters?:
      | AbortSignal
      | {
          signal?: AbortSignal;
          billing_period?: string;
          channel?: string;
          status?: string;
          limit?: number;
        },
  ): Promise<R3ReminderLog[]> {
    const isSignal = signalOrFilters && 'aborted' in signalOrFilters;
    const signal = isSignal ? (signalOrFilters as AbortSignal) : signalOrFilters?.signal;
    const params = new URLSearchParams();
    if (!isSignal && signalOrFilters) {
      if (signalOrFilters.billing_period) params.set('billing_period', signalOrFilters.billing_period);
      if (signalOrFilters.channel) params.set('channel', signalOrFilters.channel);
      if (signalOrFilters.status) params.set('status', signalOrFilters.status);
      if (signalOrFilters.limit) params.set('limit', String(signalOrFilters.limit));
    }
    const qs = params.toString();
    return r3Request<R3ReminderLog[]>(`/api/r3/reminders/logs${qs ? `?${qs}` : ''}`, accessToken, {
      signal,
    });
  },

  retryReminderLog(
    accessToken: string,
    logId: number,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReminderLog> {
    return r3Request<R3ReminderLog>(
      `/api/r3/reminders/logs/${logId}/retry`,
      accessToken,
      { method: 'POST' },
      shopContext,
    );
  },

  getReminderProviderReadiness(
    accessToken: string,
    signal?: AbortSignal,
  ): Promise<R3ProviderReadiness> {
    return r3Request<R3ProviderReadiness>('/api/r3/reminders/provider-readiness', accessToken, {
      signal,
    });
  },

  listManualReminders(
    accessToken: string,
    filters?: { billing_period?: string; status?: string; q?: string; signal?: AbortSignal },
  ): Promise<R3ManualSmsList> {
    const params = new URLSearchParams();
    if (filters?.billing_period) params.set('billing_period', filters.billing_period);
    if (filters?.status) params.set('status', filters.status);
    if (filters?.q) params.set('q', filters.q);
    const qs = params.toString();
    return r3Request<R3ManualSmsList>(`/api/r3/reminders/manual${qs ? `?${qs}` : ''}`, accessToken, {
      signal: filters?.signal,
    });
  },

  catchupManualReminders(
    accessToken: string,
    body?: { billing_period?: string },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ManualSmsCatchupResult> {
    return r3Request<R3ManualSmsCatchupResult>(
      '/api/r3/reminders/manual/catchup',
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body ?? {}),
      },
      shopContext,
    );
  },

  prepareManualReminder(
    accessToken: string,
    customerId: number,
    body?: { billing_period?: string; custom_message?: string },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ManualSmsItem> {
    return r3Request<R3ManualSmsItem>(
      `/api/r3/reminders/manual/customers/${customerId}/prepare`,
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body ?? {}),
      },
      shopContext,
    );
  },

  authorizeManualCopy(
    accessToken: string,
    logId: number,
    body?: { expected_balance_paise?: number; expected_message_text?: string },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ManualSmsItem> {
    return r3Request<R3ManualSmsItem>(
      `/api/r3/reminders/manual/${logId}/copy`,
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body ?? {}),
      },
      shopContext,
    );
  },

  requestManualHandoff(
    accessToken: string,
    logId: number,
    body?: { expected_balance_paise?: number; expected_message_text?: string },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ManualSmsItem> {
    return r3Request<R3ManualSmsItem>(
      `/api/r3/reminders/manual/${logId}/handoff`,
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body ?? {}),
      },
      shopContext,
    );
  },

  markManualSent(
    accessToken: string,
    logId: number,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ManualSmsItem> {
    return r3Request<R3ManualSmsItem>(
      `/api/r3/reminders/manual/${logId}/mark-sent`,
      accessToken,
      { method: 'POST' },
      shopContext,
    );
  },

  skipOrCancelManualReminder(
    accessToken: string,
    logId: number,
    body: { action: 'SKIP' | 'CANCEL'; reason?: string },
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ManualSmsItem> {
    return r3Request<R3ManualSmsItem>(
      `/api/r3/reminders/manual/${logId}/skip-cancel`,
      accessToken,
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
      shopContext,
    );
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
    invitationSecret?: string,
  ): Promise<R3AcceptInvitationResult> {
    return r3Request<R3AcceptInvitationResult>(
      `/api/r3/invitations/${invitationId}/accept`,
      accessToken,
      invitationSecret
        ? { method: 'POST', body: JSON.stringify({ invitation_secret: invitationSecret }) }
        : { method: 'POST' },
    );
  },

  getReportsOverview(
    accessToken: string,
    params: {
      preset?: R3ReportPreset;
      start_date?: string;
      end_date?: string;
      granularity?: R3ReportGranularity;
    } = {},
    signal?: AbortSignal,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReportsOverview> {
    const qs = new URLSearchParams();
    if (params.preset) qs.set('preset', params.preset);
    if (params.start_date) qs.set('start_date', params.start_date);
    if (params.end_date) qs.set('end_date', params.end_date);
    if (params.granularity) qs.set('granularity', params.granularity);
    const q = qs.toString();
    return r3Request<R3ReportsOverview>(
      `/api/r3/reports/overview${q ? `?${q}` : ''}`,
      accessToken,
      { signal },
      shopContext,
    );
  },

  getReportsTrends(
    accessToken: string,
    params: {
      preset?: R3ReportPreset;
      start_date?: string;
      end_date?: string;
      granularity?: R3ReportGranularity;
    } = {},
    signal?: AbortSignal,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReportsTrends> {
    const qs = new URLSearchParams();
    if (params.preset) qs.set('preset', params.preset);
    if (params.start_date) qs.set('start_date', params.start_date);
    if (params.end_date) qs.set('end_date', params.end_date);
    if (params.granularity) qs.set('granularity', params.granularity);
    const q = qs.toString();
    return r3Request<R3ReportsTrends>(
      `/api/r3/reports/trends${q ? `?${q}` : ''}`,
      accessToken,
      { signal },
      shopContext,
    );
  },

  getReportsCustomers(
    accessToken: string,
    params: {
      preset?: R3ReportPreset;
      start_date?: string;
      end_date?: string;
      search?: string;
      balance_status?: string;
      archived_filter?: string;
      sort_by?: string;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReportsCustomers> {
    const qs = new URLSearchParams();
    if (params.preset) qs.set('preset', params.preset);
    if (params.start_date) qs.set('start_date', params.start_date);
    if (params.end_date) qs.set('end_date', params.end_date);
    if (params.search) qs.set('search', params.search);
    if (params.balance_status) qs.set('balance_status', params.balance_status);
    if (params.archived_filter) qs.set('archived_filter', params.archived_filter);
    if (params.sort_by) qs.set('sort_by', params.sort_by);
    if (params.limit != null) qs.set('limit', String(params.limit));
    if (params.offset != null) qs.set('offset', String(params.offset));
    const q = qs.toString();
    return r3Request<R3ReportsCustomers>(
      `/api/r3/reports/customers${q ? `?${q}` : ''}`,
      accessToken,
      { signal },
      shopContext,
    );
  },

  getReportsBalanceDistribution(
    accessToken: string,
    params: {
      preset?: R3ReportPreset;
      start_date?: string;
      end_date?: string;
    } = {},
    signal?: AbortSignal,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReportsBalanceDistribution> {
    const qs = new URLSearchParams();
    if (params.preset) qs.set('preset', params.preset);
    if (params.start_date) qs.set('start_date', params.start_date);
    if (params.end_date) qs.set('end_date', params.end_date);
    const q = qs.toString();
    return r3Request<R3ReportsBalanceDistribution>(
      `/api/r3/reports/balance-distribution${q ? `?${q}` : ''}`,
      accessToken,
      { signal },
      shopContext,
    );
  },

  getReportsTransactions(
    accessToken: string,
    params: {
      preset?: R3ReportPreset;
      start_date?: string;
      end_date?: string;
      customer_id?: number;
      tx_type?: string;
      source?: string;
      search?: string;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReportsTransactions> {
    const qs = new URLSearchParams();
    if (params.preset) qs.set('preset', params.preset);
    if (params.start_date) qs.set('start_date', params.start_date);
    if (params.end_date) qs.set('end_date', params.end_date);
    if (params.customer_id != null) qs.set('customer_id', String(params.customer_id));
    if (params.tx_type) qs.set('tx_type', params.tx_type);
    if (params.source) qs.set('source', params.source);
    if (params.search) qs.set('search', params.search);
    if (params.limit != null) qs.set('limit', String(params.limit));
    if (params.offset != null) qs.set('offset', String(params.offset));
    const q = qs.toString();
    return r3Request<R3ReportsTransactions>(
      `/api/r3/reports/transactions${q ? `?${q}` : ''}`,
      accessToken,
      { signal },
      shopContext,
    );
  },

  getReportsReminders(
    accessToken: string,
    params: {
      preset?: R3ReportPreset;
      start_date?: string;
      end_date?: string;
      channel?: string;
      delivery_namespace?: string;
    } = {},
    signal?: AbortSignal,
    shopContext?: R3ShopContextHeader,
  ): Promise<R3ReportsReminders> {
    const qs = new URLSearchParams();
    if (params.preset) qs.set('preset', params.preset);
    if (params.start_date) qs.set('start_date', params.start_date);
    if (params.end_date) qs.set('end_date', params.end_date);
    if (params.channel) qs.set('channel', params.channel);
    if (params.delivery_namespace) qs.set('delivery_namespace', params.delivery_namespace);
    const q = qs.toString();
    return r3Request<R3ReportsReminders>(
      `/api/r3/reports/reminders${q ? `?${q}` : ''}`,
      accessToken,
      { signal },
      shopContext,
    );
  },

  async downloadReportCsv(
    accessToken: string,
    params: {
      report_type: R3ReportExportType;
      preset?: R3ReportPreset;
      start_date?: string;
      end_date?: string;
      granularity?: R3ReportGranularity;
      customer_id?: number;
      tx_type?: string;
      source?: string;
      search?: string;
      balance_status?: string;
      archived_filter?: string;
      channel?: string;
      delivery_namespace?: string;
    },
    shopContext?: R3ShopContextHeader,
    signal?: AbortSignal,
  ): Promise<{ blob: Blob; filename: string }> {
    const qs = new URLSearchParams();
    qs.set('report_type', params.report_type);
    if (params.preset) qs.set('preset', params.preset);
    if (params.start_date) qs.set('start_date', params.start_date);
    if (params.end_date) qs.set('end_date', params.end_date);
    if (params.granularity) qs.set('granularity', params.granularity);
    if (params.customer_id != null) qs.set('customer_id', String(params.customer_id));
    if (params.tx_type) qs.set('tx_type', params.tx_type);
    if (params.source) qs.set('source', params.source);
    if (params.search) qs.set('search', params.search);
    if (params.balance_status) qs.set('balance_status', params.balance_status);
    if (params.archived_filter) qs.set('archived_filter', params.archived_filter);
    if (params.channel) qs.set('channel', params.channel);
    if (params.delivery_namespace) qs.set('delivery_namespace', params.delivery_namespace);

    const headers = new Headers();
    headers.set('Authorization', `Bearer ${accessToken}`);
    if (shopContext) {
      headers.set('X-Shop-Id', String(shopContext.shopId));
      if (shopContext.shopContextVersion != null) {
        headers.set('X-Shop-Context-Version', String(shopContext.shopContextVersion));
      }
    }

    const res = await fetch(`/api/r3/reports/export?${qs.toString()}`, {
      method: 'GET',
      headers,
      credentials: 'include',
      signal,
    });
    if (!res.ok) {
      let detail = `Export failed (${res.status})`;
      try {
        const body = (await res.json()) as { detail?: string };
        if (body?.detail) detail = body.detail;
      } catch {
        // ignore JSON parse error on non-JSON error body
      }
      throw new R3ApiError(res.status, detail);
    }
    const disp = res.headers.get('Content-Disposition') || '';
    const match = disp.match(/filename="([^"]+)"/i);
    const filename = match?.[1] || `voicekhata_${params.report_type}.csv`;
    const blob = await res.blob();
    return { blob, filename };
  },
};
