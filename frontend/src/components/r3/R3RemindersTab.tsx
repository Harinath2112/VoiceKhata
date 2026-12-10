import { useCallback, useEffect, useState } from 'react';
import { BellRing, CalendarClock, RefreshCw, Save, Send, ShieldCheck } from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type {
  R3ChannelKind,
  R3ProviderReadiness,
  R3ReminderDispatchResult,
  R3ReminderLog,
  R3ReminderMonthlySummary,
  R3ReminderPreviewItem,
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
import { AccountStatusBadge, StatusBadge } from '../ui/StatusBadge';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
}

export function R3RemindersTab({ accessToken, shopId, shopContextVersion }: Props) {
  const { t, formatCurrency, formatDateTime, mapError } = useTranslation();
  const [channel, setChannel] = useState<R3ChannelKind>('WHATSAPP');
  const [statusFilter, setStatusFilter] = useState<string>('');
  const [settings, setSettings] = useState<R3ReminderSettings | null>(null);
  const [autoEnabled, setAutoEnabled] = useState(false);
  const [timeLocal, setTimeLocal] = useState('09:00');
  const [smsEnabled, setSmsEnabled] = useState(true);
  const [waEnabled, setWaEnabled] = useState(true);
  const [summary, setSummary] = useState<R3ReminderMonthlySummary | null>(null);
  const [previews, setPreviews] = useState<R3ReminderPreviewItem[]>([]);
  const [logs, setLogs] = useState<R3ReminderLog[]>([]);
  const [readiness, setReadiness] = useState<R3ProviderReadiness | null>(null);
  const [dispatchResult, setDispatchResult] = useState<R3ReminderDispatchResult | null>(null);
  const [settingsSaved, setSettingsSaved] = useState(false);
  const [loading, setLoading] = useState(true);
  const [savingSettings, setSavingSettings] = useState(false);
  const [sending, setSending] = useState(false);
  const [retryingId, setRetryingId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [s, sum, p, l, rd] = await Promise.all([
          r3Api.getReminderSettings(accessToken, signal),
          r3Api.getReminderMonthlySummary(accessToken, undefined, signal),
          r3Api.getReminderPreviews(accessToken, signal),
          r3Api.getReminderLogs(accessToken, {
            signal,
            status: statusFilter || undefined,
            limit: 50,
          }),
          r3Api.getReminderProviderReadiness(accessToken, signal),
        ]);
        if (signal?.aborted || s.shop_id !== shopId) return;
        setSettings(s);
        setAutoEnabled(s.auto_reminders_enabled);
        setTimeLocal(s.reminder_time_local);
        setSmsEnabled(s.reminder_sms_enabled);
        setWaEnabled(s.reminder_whatsapp_enabled);
        setSummary(sum);
        setPreviews(p);
        setLogs(l);
        setReadiness(rd);
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [accessToken, shopId, statusFilter],
  );

  useEffect(() => {
    const controller = new AbortController();
    setDispatchResult(null);
    setSettingsSaved(false);
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData, shopId, shopContextVersion]);

  const handleSaveSettings = async () => {
    setSavingSettings(true);
    setError(null);
    setSettingsSaved(false);
    try {
      const updated = await r3Api.updateReminderSettings(
        accessToken,
        {
          auto_reminders_enabled: autoEnabled,
          reminder_time_local: timeLocal,
          reminder_sms_enabled: smsEnabled,
          reminder_whatsapp_enabled: waEnabled,
        },
        { shopId, shopContextVersion },
      );
      if (updated.shop_id === shopId) {
        setSettings(updated);
        setSettingsSaved(true);
        await loadData();
      }
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setSavingSettings(false);
    }
  };

  const handleDispatch = async () => {
    setSending(true);
    setError(null);
    try {
      const res = await r3Api.dispatchReminders(
        accessToken,
        { channel },
        { shopId, shopContextVersion },
      );
      if (res.shop_id === shopId) {
        setDispatchResult(res);
        await loadData();
      }
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setSending(false);
    }
  };

  const handleRetryLog = async (logId: number) => {
    setRetryingId(logId);
    setError(null);
    try {
      await r3Api.retryReminderLog(accessToken, logId, { shopId, shopContextVersion });
      await loadData();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setRetryingId(null);
    }
  };

  const eligibleCount = previews.filter((p) =>
    channel === 'WHATSAPP' ? p.eligible_whatsapp : p.eligible_sms,
  ).length;

  return (
    <div className="space-y-5">
      <PageHeader
        title={t('reminders.title')}
        subtitle={t('reminders.subtitle', { count: eligibleCount, channel })}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label={t('reminders.channelLabel')}
              value={channel}
              onChange={(e) => setChannel(e.target.value as R3ChannelKind)}
              className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-bold text-[#0F172A]"
            >
              <option value="WHATSAPP">{t('reminders.whatsappSimulated')}</option>
              <option value="SMS">{t('reminders.smsSimulated')}</option>
            </select>
            <Button
              type="button"
              loading={sending}
              disabled={sending || loading || eligibleCount === 0}
              onClick={() => void handleDispatch()}
            >
              <Send className="h-3.5 w-3.5" />
              {sending
                ? t('reminders.simulating')
                : t('reminders.simulateBatch', { channel })}
            </Button>
          </div>
        }
      />

      <InlineBanner
        tone="info"
        title={t('reminders.simModeTitle')}
        message={`${t('reminders.simModeDesc')} ${t('reminders.recipientLangNote')}`}
      />

      {error && <InlineBanner tone="error" message={error} />}
      {settingsSaved && <InlineBanner tone="success" message={t('reminders.settingsSaved')} />}

      {dispatchResult && (
        <InlineBanner
          tone="success"
          title={`#${dispatchResult.job_id} (${dispatchResult.billing_period})`}
          message={t('reminders.dispatchDone', {
            sent: dispatchResult.sent_count,
            skipped: dispatchResult.skipped_count,
          })}
        />
      )}

      {/* Monthly Summary Cards (unique customer count vs channel job counts) */}
      {summary && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <Card className="p-3.5">
            <div className="text-[11px] font-medium text-[#475569]">{t('reminders.eligibleCustomersCard')}</div>
            <div className="mt-1 text-lg font-bold text-[#064E3B] tabular-nums">{summary.eligible_customers_count}</div>
          </Card>
          <Card className="p-3.5">
            <div className="text-[11px] font-medium text-[#475569]">{t('reminders.eligibleWaCard')}</div>
            <div className="mt-1 text-lg font-bold text-[#0F172A] tabular-nums">{summary.eligible_whatsapp_jobs_count}</div>
          </Card>
          <Card className="p-3.5">
            <div className="text-[11px] font-medium text-[#475569]">{t('reminders.eligibleSmsCard')}</div>
            <div className="mt-1 text-lg font-bold text-[#0F172A] tabular-nums">{summary.eligible_sms_jobs_count}</div>
          </Card>
          <Card className="p-3.5">
            <div className="text-[11px] font-medium text-[#475569]">{t('reminders.eligibleBalanceCard')}</div>
            <div className="mt-1 text-lg font-bold text-amber-700 tabular-nums">
              {formatCurrency(summary.total_eligible_outstanding_paise)}
            </div>
          </Card>
          <Card className="p-3.5">
            <div className="text-[11px] font-medium text-[#475569]">{t('reminders.simulatedJobsCard')}</div>
            <div className="mt-1 text-lg font-bold text-emerald-700 tabular-nums">{summary.simulated_count}</div>
          </Card>
          <Card className="p-3.5">
            <div className="text-[11px] font-medium text-[#475569]">{t('reminders.pendingFailedCard')}</div>
            <div className="mt-1 text-lg font-bold text-slate-700 tabular-nums">
              {summary.pending_count + summary.retry_pending_count + summary.failed_count}
            </div>
          </Card>
        </div>
      )}

      {/* Automatic Monthly Schedule Settings */}
      {settings && (
        <Card className="p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold text-[#0F172A]">
              <CalendarClock className="h-4 w-4 text-[#059669]" />
              <span>{t('reminders.autoSettingsTitle')}</span>
            </div>
            <span className="text-xs text-[#475569]">
              {t('reminders.nextScheduledLabel')}: <strong>{settings.next_scheduled_period}</strong> ({formatDateTime(settings.next_scheduled_at_utc)})
            </span>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-4 items-center text-xs">
            <label className="flex items-center gap-2 font-medium text-[#0F172A]">
              <input
                type="checkbox"
                checked={autoEnabled}
                onChange={(e) => setAutoEnabled(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-[#059669]"
              />
              {t('reminders.autoEnabledLabel')}
            </label>
            <label className="flex items-center gap-2 font-medium text-[#0F172A]">
              <input
                type="checkbox"
                checked={waEnabled}
                onChange={(e) => setWaEnabled(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-[#059669]"
              />
              {t('reminders.whatsappEnabledLabel')}
            </label>
            <label className="flex items-center gap-2 font-medium text-[#0F172A]">
              <input
                type="checkbox"
                checked={smsEnabled}
                onChange={(e) => setSmsEnabled(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-[#059669]"
              />
              {t('reminders.smsEnabledLabel')}
            </label>
            <div className="flex items-center justify-between gap-2">
              <label className="flex items-center gap-1.5 text-[#475569]">
                <span>{t('reminders.scheduleTimeLabel')}</span>
                <input
                  type="time"
                  value={timeLocal}
                  onChange={(e) => setTimeLocal(e.target.value)}
                  className="rounded-lg border border-slate-300 px-2 py-1 text-xs text-[#0F172A]"
                />
              </label>
              <Button
                type="button"
                variant="outline"
                size="sm"
                loading={savingSettings}
                onClick={() => void handleSaveSettings()}
              >
                <Save className="h-3.5 w-3.5" />
                {t('reminders.saveSettings')}
              </Button>
            </div>
          </div>
        </Card>
      )}

      {readiness && (
        <Card className="p-4 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold text-[#0F172A]">
              <ShieldCheck className="h-4 w-4 text-[#059669]" />
              <span>{t('reminders.providerReadinessTitle')}</span>
            </div>
            <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800 border border-amber-200">
              {readiness.live_enabled ? readiness.execution_mode : t('reminders.liveDisabledBadge')}
            </span>
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 text-xs">
            <div className="rounded-lg border border-emerald-200 bg-emerald-50/50 p-2.5">
              <div className="font-semibold text-[#064E3B]">{t('reminders.simulationReadyBadge')}</div>
              <div className="mt-0.5 text-[11px] text-[#475569]">{readiness.simulation.provider}</div>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-2.5">
              <div className="flex items-center justify-between font-semibold text-[#0F172A]">
                <span>WhatsApp (Meta Cloud)</span>
                <span className={readiness.whatsapp.configured ? 'text-emerald-700' : 'text-slate-500'}>
                  {readiness.whatsapp.configured ? t('reminders.providerConfigured') : t('reminders.providerNotConfigured')}
                </span>
              </div>
              <div className="mt-0.5 text-[11px] text-[#475569]">
                {readiness.whatsapp.sender_ref || '—'}
              </div>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-2.5">
              <div className="flex items-center justify-between font-semibold text-[#0F172A]">
                <span>SMS (Twilio DLT)</span>
                <span className={readiness.sms.configured ? 'text-emerald-700' : 'text-slate-500'}>
                  {readiness.sms.configured ? t('reminders.providerConfigured') : t('reminders.providerNotConfigured')}
                </span>
              </div>
              <div className="mt-0.5 text-[11px] text-[#475569]">
                {readiness.sms.sender_ref || '—'}
              </div>
            </div>
          </div>
        </Card>
      )}

      {loading ? (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <SkeletonBlock className="h-56" />
          <SkeletonBlock className="h-56" />
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Card className="p-5">
            <h2 className="mb-3 text-sm font-semibold text-[#0F172A]">
              {t('reminders.eligiblePreview')} ({previews.length})
            </h2>
            {previews.length === 0 ? (
              <EmptyState
                icon={<BellRing className="h-6 w-6" />}
                title={t('reminders.noEligible')}
                description={t('reminders.recipientLangNote')}
              />
            ) : (
              <ul className="space-y-3">
                {previews.map((item) => {
                  const isEligible =
                    channel === 'WHATSAPP' ? item.eligible_whatsapp : item.eligible_sms;
                  const reason =
                    channel === 'WHATSAPP' ? item.whatsapp_reason : item.sms_reason;
                  const previewText =
                    channel === 'SMS' && item.sms_message_text
                      ? item.sms_message_text
                      : item.message_text;
                  return (
                    <li
                      key={item.customer_id}
                      className="rounded-2xl border border-slate-200 bg-[#F8FAF9] p-3.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[#0F172A]">{item.customer_name}</span>
                        <span className="font-bold text-amber-700 tabular-nums">
                          {formatCurrency(item.balance_paise)}
                        </span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-[#475569]">
                        <span>{item.masked_phone || item.phone || '—'}</span>
                        <span>• {item.preferred_language}</span>
                        <span>• WA: {item.whatsapp_opted_in ? t('reminders.optedIn') : t('reminders.notOptedIn')}</span>
                        <span>• SMS: {item.sms_opted_in ? t('reminders.optedIn') : t('reminders.notOptedIn')}</span>
                        <StatusBadge
                          label={isEligible ? channel : (reason || t('reminders.notOptedIn'))}
                          tone={isEligible ? 'emerald' : 'slate'}
                        />
                      </div>
                      <p className="mt-2 whitespace-pre-line rounded-xl border border-slate-200/80 bg-white p-2.5 text-[11px] text-[#0F172A]">
                        {previewText}
                      </p>
                    </li>
                  );
                })}
              </ul>
            )}
          </Card>

          <Card className="p-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-[#0F172A]">
                {t('reminders.deliveryLogs')} ({logs.length})
              </h2>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs text-[#0F172A]"
              >
                <option value="">{t('reminders.filterAllStatuses')}</option>
                <option value="SIMULATED">SIMULATED</option>
                <option value="RETRY_PENDING">RETRY_PENDING</option>
                <option value="SKIPPED">SKIPPED</option>
                <option value="CANCELLED">CANCELLED</option>
                <option value="FAILED_PERMANENT">FAILED_PERMANENT</option>
              </select>
            </div>
            {logs.length === 0 ? (
              <p className="py-8 text-center text-xs text-[#475569]">
                {t('reminders.noLogs')}
              </p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {logs.map((log) => (
                  <li key={log.id} className="py-3 text-xs space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-[#0F172A]">
                        {log.customer_name} {log.masked_phone ? `(${log.masked_phone})` : ''}
                      </span>
                      <div className="flex items-center gap-1.5">
                        <StatusBadge label={log.channel} tone="slate" />
                        <AccountStatusBadge status={log.status} />
                        {(log.status === 'RETRY_PENDING' || log.status === 'FAILED') && (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            loading={retryingId === log.id}
                            onClick={() => void handleRetryLog(log.id)}
                          >
                            <RefreshCw className="h-3 w-3" />
                            {t('reminders.retryAction')}
                          </Button>
                        )}
                      </div>
                    </div>
                    <div className="text-[11px] text-[#475569]">
                      {log.billing_period} • {formatDateTime(log.created_at)}
                      {log.attempt_count != null && ` • #${log.attempt_count}`}
                      {log.eligibility_reason && ` • ${log.eligibility_reason}`}
                    </div>
                    {log.error_message && (
                      <div className="text-[11px] text-rose-700">{log.error_message}</div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </div>
  );
}
