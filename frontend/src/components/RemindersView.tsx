import { useCallback, useEffect, useState } from 'react';
import {
  BellRing,
  Check,
  Copy,
  Info,
  MessageSquare,
  Send,
  Smartphone,
} from 'lucide-react';
import { api, ApiError } from '../services/api';
import type { ReminderBatchOut, ReminderLogOut } from '../types/api';
import { LANGUAGE_OPTIONS, formatRelativeDateTime, getLanguageLabel } from '../utils/format';

export function RemindersView() {
  const [channel, setChannel] = useState<'whatsapp_preview' | 'sms_preview'>('whatsapp_preview');
  const [langOverride, setLangOverride] = useState<string>('');
  const [respectConsent, setRespectConsent] = useState<boolean>(true);
  const [batch, setBatch] = useState<ReminderBatchOut | null>(null);
  const [logs, setLogs] = useState<ReminderLogOut[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const [sending, setSending] = useState<boolean>(false);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);

  const loadPreviewsAndLogs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [previewRes, logsRes] = await Promise.all([
        api.previewReminders({
          channel,
          language_override: langOverride || null,
          min_balance_paise: 100,
          respect_consent: respectConsent,
        }),
        api.listReminderLogs(20),
      ]);
      setBatch(previewRes);
      setLogs(logsRes);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Could not load reminder previews.');
    } finally {
      setLoading(false);
    }
  }, [channel, langOverride, respectConsent]);

  useEffect(() => {
    void loadPreviewsAndLogs();
  }, [loadPreviewsAndLogs]);

  const handleCopy = async (customerId: number, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(customerId);
      setTimeout(() => setCopiedId((prev) => (prev === customerId ? null : prev)), 2000);
    } catch {
      setStatusBanner('Copy failed in this browser context. You can select and copy the text directly.');
    }
  };

  const handleSimulateSend = async (customerIds?: number[]) => {
    setSending(true);
    setStatusBanner(null);
    try {
      const res = await api.simulateSendReminders({
        customer_ids: customerIds ?? null,
        channel,
        language_override: langOverride || null,
        min_balance_paise: 100,
        respect_consent: respectConsent,
      });
      setStatusBanner(
        `Simulated ${res.total_recipients} reminder${res.total_recipients === 1 ? '' : 's'} logged locally (no external SMS/WhatsApp sent).`,
      );
      const updatedLogs = await api.listReminderLogs(20);
      setLogs(updatedLogs);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Failed to log simulated reminder.');
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* Honest Simulation Notice */}
      <section className="rounded-2xl border-2 border-amber-400 bg-amber-50 p-4 text-amber-950 shadow-sm">
        <div className="flex items-start gap-3">
          <Info className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" />
          <div className="flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-extrabold">Monthly Payment Reminders</h2>
              <span className="rounded-full border border-amber-500 bg-amber-200 px-2.5 py-0.5 text-[11px] font-extrabold uppercase tracking-wide text-amber-950">
                Simulated Delivery (No Real SMS/WhatsApp Sent)
              </span>
            </div>
            <p className="mt-1 text-xs font-medium text-amber-900">
              {batch?.simulation_notice ??
                'SIMULATION PREVIEW ONLY: No external SMS or WhatsApp messages are sent. Copy messages or log simulated previews locally.'}
            </p>
          </div>
        </div>
      </section>

      {/* Controls */}
      <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
        <div className="grid gap-3 sm:grid-cols-3">
          <div>
            <label className="block text-xs font-bold text-stone-700">Preview Channel</label>
            <div className="mt-1 grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setChannel('whatsapp_preview')}
                className={`inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-xl border text-xs font-bold ${
                  channel === 'whatsapp_preview'
                    ? 'border-emerald-700 bg-emerald-700 text-white'
                    : 'border-stone-300 bg-stone-50 text-stone-800'
                }`}
              >
                <MessageSquare className="h-4 w-4" />
                <span>WhatsApp</span>
              </button>
              <button
                type="button"
                onClick={() => setChannel('sms_preview')}
                className={`inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-xl border text-xs font-bold ${
                  channel === 'sms_preview'
                    ? 'border-stone-900 bg-stone-900 text-white'
                    : 'border-stone-300 bg-stone-50 text-stone-800'
                }`}
              >
                <Smartphone className="h-4 w-4" />
                <span>SMS</span>
              </button>
            </div>
          </div>

          <div>
            <label className="block text-xs font-bold text-stone-700">Message Language</label>
            <select
              value={langOverride}
              onChange={(e) => setLangOverride(e.target.value)}
              className="mt-1 min-h-[44px] w-full rounded-xl border border-stone-300 bg-white px-3 text-sm text-stone-900"
            >
              <option value="">Use Customer&apos;s Preferred Language</option>
              {LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.code} value={opt.code}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-end">
            <label className="flex min-h-[44px] w-full cursor-pointer items-center gap-2.5 rounded-xl border border-stone-200 bg-stone-50 px-3 text-xs font-semibold text-stone-800">
              <input
                type="checkbox"
                checked={respectConsent}
                onChange={(e) => setRespectConsent(e.target.checked)}
                className="h-4 w-4 rounded border-stone-300 text-emerald-700"
              />
              <span>Only consented customers</span>
            </label>
          </div>
        </div>

        {batch && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-stone-200 pt-3">
            <div className="text-xs text-stone-700">
              <span className="font-bold text-stone-900">{batch.total_recipients}</span>{' '}
              eligible customer{batch.total_recipients === 1 ? '' : 's'} • Total:{' '}
              <span className="font-extrabold text-rose-700">
                {batch.total_outstanding_display}
              </span>
              {batch.skipped_unconsented_count > 0 && (
                <span className="ml-2 text-stone-500">
                  ({batch.skipped_unconsented_count} paused by consent toggle)
                </span>
              )}
            </div>

            <button
              type="button"
              disabled={sending || batch.previews.length === 0}
              onClick={() => void handleSimulateSend()}
              className="inline-flex min-h-[48px] items-center gap-2 rounded-xl bg-emerald-700 px-4 text-sm font-bold text-white hover:bg-emerald-800 disabled:opacity-45"
            >
              <Send className="h-4 w-4" />
              <span>{sending ? 'Logging...' : 'Log All Simulated Reminders'}</span>
            </button>
          </div>
        )}

        {statusBanner && (
          <div className="mt-3 rounded-xl border border-emerald-300 bg-emerald-50 px-3.5 py-2.5 text-xs font-semibold text-emerald-900">
            {statusBanner}
          </div>
        )}
      </section>

      {error && (
        <div className="rounded-2xl border border-red-300 bg-red-50 p-4 text-sm font-medium text-red-900">
          {error}
        </div>
      )}

      {/* Previews List */}
      {loading && !batch ? (
        <div className="space-y-3">
          <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
          <div className="h-28 animate-pulse rounded-2xl bg-stone-200" />
        </div>
      ) : batch && batch.previews.length === 0 ? (
        <div className="rounded-2xl border border-stone-200 bg-white p-8 text-center text-sm text-stone-600">
          No eligible customers with pending dues above ₹1.00.
        </div>
      ) : (
        <div className="space-y-3">
          {batch?.previews.map((item) => (
            <article
              key={item.customer_id}
              className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-base font-bold text-stone-900">{item.customer_name}</h3>
                    <span className="rounded-full bg-stone-100 px-2.5 py-0.5 text-[11px] font-semibold text-stone-700">
                      {getLanguageLabel(item.language)}
                    </span>
                    <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold uppercase text-amber-900">
                      Simulated
                    </span>
                  </div>
                  <div className="text-xs text-stone-500">
                    {item.phone ?? 'No phone saved'} • Channel:{' '}
                    {item.channel === 'whatsapp_preview' ? 'WhatsApp' : 'SMS'}
                  </div>
                </div>

                <div className="text-lg font-extrabold text-rose-700">
                  {item.balance_display}
                </div>
              </div>

              <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/60 p-3 text-sm text-stone-900">
                {item.message_text}
              </div>

              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => void handleCopy(item.customer_id, item.message_text)}
                  className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-stone-300 bg-white px-3.5 text-xs font-bold text-stone-800 hover:bg-stone-100"
                >
                  {copiedId === item.customer_id ? (
                    <>
                      <Check className="h-4 w-4 text-emerald-700" />
                      <span>Copied!</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-4 w-4" />
                      <span>Copy Message</span>
                    </>
                  )}
                </button>

                <button
                  type="button"
                  disabled={sending}
                  onClick={() => void handleSimulateSend([item.customer_id])}
                  className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-emerald-700 bg-emerald-50 px-3.5 text-xs font-bold text-emerald-900 hover:bg-emerald-100"
                >
                  <BellRing className="h-4 w-4" />
                  <span>Log Simulated Send</span>
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      {/* Simulated Dispatch Audit Log */}
      <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
        <h3 className="text-sm font-bold uppercase tracking-wider text-stone-700">
          Simulated Dispatch Log ({logs.length})
        </h3>
        {logs.length === 0 ? (
          <p className="mt-3 text-xs text-stone-500">
            No simulated reminders logged yet. Use “Log Simulated Send” above to record previews.
          </p>
        ) : (
          <div className="mt-3 space-y-2">
            {logs.map((log) => (
              <div
                key={log.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-stone-200 bg-stone-50 px-3.5 py-2.5 text-xs"
              >
                <div>
                  <span className="font-bold text-stone-900">{log.customer_name}</span>{' '}
                  <span className="text-stone-600">({log.balance_display})</span>
                  <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-900">
                    SIMULATED {log.channel === 'whatsapp_preview' ? 'WHATSAPP' : 'SMS'}
                  </span>
                </div>
                <div className="text-stone-500">{formatRelativeDateTime(log.created_at)}</div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
