import { useCallback, useEffect, useState } from 'react';
import {
  BellRing,
  CalendarClock,
  CheckCircle2,
  Copy,
  ExternalLink,
  MessageSquare,
  RefreshCw,
  Save,
  Search,
  SkipForward,
  XCircle,
} from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import { R3ApiError, r3Api } from '../../services/r3Api';
import { copyTextToClipboard } from '../../utils/clipboard';
import type {
  R3ManualSmsItem,
  R3ManualSmsList,
  R3ReminderSettings,
} from '../../types/r3';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import {
  EmptyState,
  InlineBanner,
  PageHeader,
  SkeletonBlock,
} from '../ui/FeedbackStates';
import { StatusBadge } from '../ui/StatusBadge';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
}

function currentMonthPeriod(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  return `${y}-${m}`;
}

export function R3RemindersTab({ accessToken, shopId, shopContextVersion }: Props) {
  const { t, formatCurrency, formatDateTime, mapError } = useTranslation();
  const [billingPeriod, setBillingPeriod] = useState<string>(currentMonthPeriod);
  const [statusFilter, setStatusFilter] = useState<string>('');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [settings, setSettings] = useState<R3ReminderSettings | null>(null);
  const [autoEnabled, setAutoEnabled] = useState(false);
  const [timeLocal, setTimeLocal] = useState('09:00');
  const [smsEnabled, setSmsEnabled] = useState(true);
  const [waEnabled, setWaEnabled] = useState(false);
  const [reminderMode, setReminderMode] = useState<'MANUAL_SMS' | 'SIMULATION'>('MANUAL_SMS');
  const [manualData, setManualData] = useState<R3ManualSmsList | null>(null);
  const [preparedPreview, setPreparedPreview] = useState<R3ManualSmsItem | null>(null);
  const [settingsSaved, setSettingsSaved] = useState(false);
  const [loading, setLoading] = useState(true);
  const [savingSettings, setSavingSettings] = useState(false);
  const [catchingUp, setCatchingUp] = useState(false);
  const [busyCustomerId, setBusyCustomerId] = useState<number | null>(null);
  const [busyLogId, setBusyLogId] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [s, manual] = await Promise.all([
          r3Api.getReminderSettings(accessToken, signal),
          r3Api.listManualReminders(accessToken, {
            billing_period: billingPeriod || undefined,
            status: statusFilter || undefined,
            q: searchQuery.trim() || undefined,
            signal,
          }),
        ]);
        if (signal?.aborted || s.shop_id !== shopId) return;
        setSettings(s);
        setAutoEnabled(s.auto_reminders_enabled);
        setTimeLocal(s.reminder_time_local);
        setSmsEnabled(s.reminder_sms_enabled);
        setWaEnabled(s.reminder_whatsapp_enabled);
        setReminderMode(s.reminder_mode === 'SIMULATION' ? 'SIMULATION' : 'MANUAL_SMS');
        setManualData(manual);
        setPreparedPreview((prev) => {
          if (!prev) return null;
          const fresh = manual.items.find(
            (it) => it.customer_id === prev.customer_id && it.billing_period === prev.billing_period,
          );
          if (!fresh || (fresh.status !== 'PREPARED' && fresh.status !== 'HANDOFF_REQUESTED')) {
            return null;
          }
          return fresh;
        });
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [accessToken, shopId, billingPeriod, statusFilter, searchQuery],
  );

  useEffect(() => {
    const controller = new AbortController();
    setPreparedPreview(null);
    setSettingsSaved(false);
    setNotice(null);
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData, shopId, shopContextVersion]);

  const handleSaveSettings = async () => {
    setSavingSettings(true);
    setSettingsSaved(false);
    setError(null);
    try {
      const updated = await r3Api.updateReminderSettings(
        accessToken,
        {
          auto_reminders_enabled: autoEnabled,
          reminder_time_local: timeLocal,
          reminder_sms_enabled: smsEnabled,
          reminder_whatsapp_enabled: waEnabled,
          reminder_mode: reminderMode,
        },
        { shopId, shopContextVersion },
      );
      setSettings(updated);
      setSettingsSaved(true);
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setSavingSettings(false);
    }
  };

  const handleCatchup = async () => {
    setCatchingUp(true);
    setError(null);
    setNotice(null);
    try {
      const res = await r3Api.catchupManualReminders(
        accessToken,
        { billing_period: billingPeriod || undefined },
        { shopId, shopContextVersion },
      );
      setNotice(
        `${res.billing_period}: ${res.created_due_count} due, ${res.marked_ineligible_count} ineligible, ${res.expired_count} expired.`,
      );
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setCatchingUp(false);
    }
  };

  const handlePrepare = async (customerId: number) => {
    setBusyCustomerId(customerId);
    setError(null);
    setNotice(null);
    try {
      const item = await r3Api.prepareManualReminder(
        accessToken,
        customerId,
        { billing_period: billingPeriod || undefined },
        { shopId, shopContextVersion },
      );
      setPreparedPreview(item);
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setBusyCustomerId(null);
    }
  };

  const handleOpenSmsApp = async (item: R3ManualSmsItem) => {
    if (!item.log_id) return;
    setBusyLogId(item.log_id);
    setError(null);
    setNotice(null);
    try {
      const updated = await r3Api.requestManualHandoff(
        accessToken,
        item.log_id,
        {
          expected_balance_paise: item.current_balance_paise,
          expected_message_text: item.message_text,
        },
        { shopId, shopContextVersion },
      );
      setPreparedPreview(updated);
      setNotice(t('reminders.handoffNotice'));
      if (updated.sms_uri && typeof window !== 'undefined') {
        try {
          window.location.href = updated.sms_uri;
        } catch {
          // Desktop/unsupported environments keep Copy Message fallback available
        }
      }
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setBusyLogId(null);
    }
  };

  const handleCopyMessage = async (item: R3ManualSmsItem) => {
    if (!item.log_id) return;
    setBusyLogId(item.log_id);
    setError(null);
    setNotice(null);
    try {
      const authorized = await r3Api.authorizeManualCopy(
        accessToken,
        item.log_id,
        {
          expected_balance_paise: item.current_balance_paise,
          expected_message_text: item.message_text,
        },
        { shopId, shopContextVersion },
      );
      const copied = await copyTextToClipboard(authorized.message_text);
      if (copied) {
        setNotice(t('reminders.messageCopied'));
      } else {
        setError(t('auth.copyFailed'));
      }
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
      await loadData();
    } finally {
      setBusyLogId(null);
    }
  };

  const handleMarkSent = async (logId: number) => {
    setBusyLogId(logId);
    setError(null);
    setNotice(null);
    try {
      const updated = await r3Api.markManualSent(accessToken, logId, { shopId, shopContextVersion });
      if (preparedPreview?.log_id === logId) {
        setPreparedPreview(updated);
      }
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setBusyLogId(null);
    }
  };

  const handleSkipOrCancel = async (logId: number, action: 'SKIP' | 'CANCEL') => {
    setBusyLogId(logId);
    setError(null);
    setNotice(null);
    try {
      await r3Api.skipOrCancelManualReminder(
        accessToken,
        logId,
        { action },
        { shopId, shopContextVersion },
      );
      if (preparedPreview?.log_id === logId) {
        setPreparedPreview(null);
      }
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setBusyLogId(null);
    }
  };

  const statusTone = (status: string): 'emerald' | 'amber' | 'rose' | 'slate' => {
    if (status === 'USER_REPORTED_SENT') return 'emerald';
    if (status === 'PREPARED' || status === 'HANDOFF_REQUESTED' || status === 'DUE') return 'amber';
    if (status === 'INELIGIBLE' || status === 'EXPIRED' || status === 'CANCELLED') return 'rose';
    return 'slate';
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('reminders.manualSmsTitle')}
        subtitle={t('reminders.manualSmsExplain')}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button type="button" variant="outline" size="sm" loading={catchingUp} onClick={() => void handleCatchup()}>
              <CalendarClock className="h-4 w-4" />
              {t('reminders.catchupButton')}
            </Button>
            <Button type="button" variant="outline" size="sm" onClick={() => void loadData()}>
              <RefreshCw className="h-4 w-4" />
              {t('common.refresh')}
            </Button>
          </div>
        }
      />

      <InlineBanner tone="warning" message={`${t('reminders.manualSmsExplain')} ${t('reminders.carrierChargesNote')}`} />

      {error && <InlineBanner tone="error" message={error} />}
      {notice && <InlineBanner tone="success" message={notice} />}

      {manualData && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <Card className="p-4">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
              {t('reminders.eligibleCustomersCard')}
            </div>
            <div className="mt-1 text-2xl font-bold text-[#0F172A] tabular-nums">{manualData.eligible_count}</div>
          </Card>
          <Card className="p-4">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[#475569]">DUE</div>
            <div className="mt-1 text-2xl font-bold text-amber-700 tabular-nums">{manualData.due_count}</div>
          </Card>
          <Card className="p-4">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[#475569]">PREPARED / HANDOFF</div>
            <div className="mt-1 text-2xl font-bold text-[#0F172A] tabular-nums">
              {manualData.prepared_count + manualData.handoff_requested_count}
            </div>
          </Card>
          <Card className="p-4">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
              {t('reminders.userReportedSentBadge')}
            </div>
            <div className="mt-1 text-2xl font-bold text-[#059669] tabular-nums">
              {manualData.user_reported_sent_count}
            </div>
          </Card>
          <Card className="p-4 col-span-2 lg:col-span-1">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
              {t('reminders.eligibleBalanceCard')}
            </div>
            <div className="mt-1 text-xl font-bold text-[#059669] tabular-nums">
              {formatCurrency(manualData.total_eligible_amount_paise)}
            </div>
          </Card>
        </div>
      )}

      {preparedPreview && (
        <Card className="border-emerald-300 bg-[#ECFDF5] p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-[#064E3B]">
                {preparedPreview.customer_name} ({preparedPreview.masked_phone})
              </h3>
              <div className="text-xs text-[#047857]">
                {formatCurrency(preparedPreview.current_balance_paise)} • {preparedPreview.message_language}
              </div>
            </div>
            <StatusBadge tone={statusTone(preparedPreview.status)} label={preparedPreview.status} />
          </div>
          {preparedPreview.is_stale && (
            <InlineBanner
              tone="warning"
              message={`${t('reminders.staleWarning')} (${preparedPreview.stale_reason})`}
            />
          )}
          <div className="rounded-xl border border-emerald-200 bg-white p-3.5 text-sm text-[#0F172A]">
            {preparedPreview.message_text}
          </div>
          <div className="flex flex-wrap gap-2">
            {preparedPreview.log_id && preparedPreview.eligible && (
              <Button
                type="button"
                size="sm"
                disabled={
                  preparedPreview.is_stale ||
                  (preparedPreview.status !== 'PREPARED' &&
                    preparedPreview.status !== 'HANDOFF_REQUESTED')
                }
                loading={busyLogId === preparedPreview.log_id}
                onClick={() => void handleOpenSmsApp(preparedPreview)}
              >
                <ExternalLink className="h-4 w-4" />
                {t('reminders.openSmsApp')}
              </Button>
            )}
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={
                preparedPreview.is_stale ||
                !preparedPreview.log_id ||
                !preparedPreview.eligible ||
                (preparedPreview.status !== 'PREPARED' &&
                  preparedPreview.status !== 'HANDOFF_REQUESTED')
              }
              loading={busyLogId === preparedPreview.log_id}
              onClick={() => void handleCopyMessage(preparedPreview)}
            >
              <Copy className="h-4 w-4" />
              {t('reminders.copyMessage')}
            </Button>
            {preparedPreview.log_id &&
              (preparedPreview.status === 'PREPARED' || preparedPreview.status === 'HANDOFF_REQUESTED') && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  loading={busyLogId === preparedPreview.log_id}
                  onClick={() => void handleMarkSent(preparedPreview.log_id!)}
                >
                  <CheckCircle2 className="h-4 w-4 text-[#059669]" />
                  {t('reminders.markAsSent')}
                </Button>
              )}
          </div>
        </Card>
      )}

      <Card className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-[#0F172A]">
            <CalendarClock className="h-4 w-4 text-[#059669]" />
            {t('reminders.autoSettingsTitle')}
          </h2>
          {settings && (
            <span className="text-xs text-[#475569]">
              {t('reminders.nextScheduledLabel')}:{' '}
              <strong className="text-[#0F172A]">{settings.next_scheduled_period}</strong> (
              {settings.timezone})
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="flex items-center gap-2 rounded-xl border border-slate-200 bg-[#F8FAF9] px-3 py-2.5 text-xs font-semibold text-[#0F172A]">
            <input
              type="checkbox"
              checked={autoEnabled}
              onChange={(e) => setAutoEnabled(e.target.checked)}
              className="h-4 w-4 accent-[#059669]"
            />
            {t('reminders.autoEnabledLabel')}
          </label>
          <label className="flex items-center gap-2 rounded-xl border border-slate-200 bg-[#F8FAF9] px-3 py-2.5 text-xs font-semibold text-[#0F172A]">
            <input
              type="checkbox"
              checked={smsEnabled}
              onChange={(e) => setSmsEnabled(e.target.checked)}
              className="h-4 w-4 accent-[#059669]"
            />
            {t('reminders.smsEnabledLabel')}
          </label>
          {reminderMode !== 'MANUAL_SMS' && (
            <label className="flex items-center gap-2 rounded-xl border border-slate-200 bg-[#F8FAF9] px-3 py-2.5 text-xs font-semibold text-[#0F172A]">
              <input
                type="checkbox"
                checked={waEnabled}
                onChange={(e) => setWaEnabled(e.target.checked)}
                className="h-4 w-4 accent-[#059669]"
              />
              {t('reminders.whatsappEnabledLabel')}
            </label>
          )}
          <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-[#F8FAF9] px-3 py-1.5">
            <span className="text-xs font-semibold text-[#475569]">{t('reminders.scheduleTimeLabel')}</span>
            <input
              type="time"
              value={timeLocal}
              onChange={(e) => setTimeLocal(e.target.value)}
              className="ml-auto rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs font-semibold text-[#0F172A]"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-xs text-[#475569]">
            Mode: <strong className="text-[#0F172A]">{reminderMode}</strong>
          </div>
          <Button type="button" size="sm" loading={savingSettings} onClick={() => void handleSaveSettings()}>
            <Save className="h-4 w-4" />
            {t('reminders.saveSettings')}
          </Button>
        </div>
        {settingsSaved && <InlineBanner tone="success" message={t('reminders.settingsSaved')} />}
      </Card>

      <Card className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-[#0F172A]">{t('reminders.eligiblePreview')}</h2>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder={t('reminders.searchCustomersPlaceholder')}
                className="min-h-[34px] rounded-lg border border-slate-300 bg-white pl-8 pr-2.5 text-xs text-[#0F172A]"
              />
            </div>
            <input
              type="month"
              aria-label={t('reminders.periodLabel')}
              value={billingPeriod}
              onChange={(e) => setBillingPeriod(e.target.value)}
              className="min-h-[34px] rounded-lg border border-slate-300 bg-white px-2.5 text-xs text-[#0F172A]"
            />
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="min-h-[34px] rounded-lg border border-slate-300 bg-white px-2.5 text-xs font-medium text-[#0F172A]"
            >
              <option value="">All Statuses</option>
              <option value="DUE">DUE</option>
              <option value="PREPARED">PREPARED</option>
              <option value="HANDOFF_REQUESTED">HANDOFF_REQUESTED</option>
              <option value="USER_REPORTED_SENT">USER_REPORTED_SENT</option>
              <option value="SKIPPED">SKIPPED</option>
              <option value="CANCELLED">CANCELLED</option>
              <option value="INELIGIBLE">INELIGIBLE</option>
              <option value="EXPIRED">EXPIRED</option>
            </select>
          </div>
        </div>

        {loading ? (
          <div className="space-y-2">
            <SkeletonBlock className="h-20" />
            <SkeletonBlock className="h-20" />
          </div>
        ) : !manualData || manualData.items.length === 0 ? (
          <EmptyState
            icon={<BellRing className="h-5 w-5" />}
            title={t('reminders.noEligible')}
            description={t('reminders.manualSmsExplain')}
          />
        ) : (
          <div className="space-y-3">
            {manualData.items.map((item) => (
              <div
                key={`${item.customer_id}-${item.billing_period}`}
                className="rounded-xl border border-slate-200 bg-[#F8FAF9] p-4 space-y-2.5"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold text-[#0F172A]">{item.customer_name}</div>
                    <div className="text-xs text-[#475569]">
                      {item.masked_phone} •{' '}
                      <strong className="text-[#0F172A] tabular-nums">
                        {t('reminders.dueAmount', { amount: formatCurrency(item.current_balance_paise) })}
                      </strong>
                      {item.status === 'USER_REPORTED_SENT' &&
                        item.reported_amount_paise != null &&
                        item.reported_amount_paise !== item.current_balance_paise && (
                          <span className="ml-1 text-[#059669]">
                            ({t('reminders.userReportedSentBadge')}:{' '}
                            {item.reported_amount_display ?? formatCurrency(item.reported_amount_paise)})
                          </span>
                        )}{' '}
                      • {item.message_language}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <StatusBadge
                      tone={statusTone(item.status)}
                      label={
                        item.status === 'USER_REPORTED_SENT'
                          ? t('reminders.userReportedSentBadge')
                          : item.status
                      }
                    />
                  </div>
                </div>

                {!item.eligible && (
                  <div className="text-xs text-rose-700">
                    {t('reminders.notOptedIn')} ({item.eligibility_reason})
                  </div>
                )}

                {item.is_stale && (
                  <InlineBanner tone="warning" message={`${t('reminders.staleWarning')} (${item.stale_reason})`} />
                )}

                {item.message_text && (
                  <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-[#0F172A]">
                    <MessageSquare className="mr-1.5 inline h-3.5 w-3.5 text-[#059669]" />
                    {item.message_text}
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#475569]">
                  <span>
                    {item.user_reported_sent_at
                      ? `${t('reminders.userReportedSentBadge')}: ${formatDateTime(item.user_reported_sent_at)}`
                      : item.handoff_requested_at
                        ? `Handoff: ${formatDateTime(item.handoff_requested_at)}`
                        : item.prepared_at
                          ? `Prepared: ${formatDateTime(item.prepared_at)}`
                          : item.eligibility_reason}
                  </span>

                  <div className="flex flex-wrap gap-1.5">
                    {item.eligible &&
                      item.status !== 'USER_REPORTED_SENT' &&
                      item.status !== 'SKIPPED' &&
                      item.status !== 'CANCELLED' &&
                      item.status !== 'EXPIRED' && (
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          loading={busyCustomerId === item.customer_id}
                          onClick={() => void handlePrepare(item.customer_id)}
                        >
                          {t('reminders.prepareMessage')}
                        </Button>
                      )}
                    {item.log_id &&
                      item.eligible &&
                      (item.status === 'PREPARED' || item.status === 'HANDOFF_REQUESTED') && (
                        <>
                          <Button
                            type="button"
                            size="sm"
                            disabled={item.is_stale}
                            loading={busyLogId === item.log_id}
                            onClick={() => void handleOpenSmsApp(item)}
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                            {t('reminders.openSmsApp')}
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={item.is_stale}
                            loading={busyLogId === item.log_id}
                            onClick={() => void handleCopyMessage(item)}
                          >
                            <Copy className="h-3.5 w-3.5" />
                            {t('reminders.copyMessage')}
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            loading={busyLogId === item.log_id}
                            onClick={() => void handleMarkSent(item.log_id!)}
                          >
                            <CheckCircle2 className="h-3.5 w-3.5 text-[#059669]" />
                            {t('reminders.markAsSent')}
                          </Button>
                        </>
                      )}
                    {item.log_id &&
                      (item.status === 'DUE' ||
                        item.status === 'PREPARED' ||
                        item.status === 'HANDOFF_REQUESTED') && (
                        <>
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            disabled={busyLogId === item.log_id}
                            onClick={() => void handleSkipOrCancel(item.log_id!, 'SKIP')}
                          >
                            <SkipForward className="h-3.5 w-3.5" />
                            {t('reminders.skipReminder')}
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            disabled={busyLogId === item.log_id}
                            onClick={() => void handleSkipOrCancel(item.log_id!, 'CANCEL')}
                          >
                            <XCircle className="h-3.5 w-3.5" />
                            {t('reminders.cancelReminder')}
                          </Button>
                        </>
                      )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
