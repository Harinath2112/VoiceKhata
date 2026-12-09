import { useCallback, useEffect, useState } from 'react';
import { BellRing, Info, Send } from 'lucide-react';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type {
  R3ChannelKind,
  R3ReminderDispatchResult,
  R3ReminderLog,
  R3ReminderPreviewItem,
} from '../../types/r3';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
}

export function R3RemindersTab({ accessToken, shopId, shopContextVersion }: Props) {
  const [channel, setChannel] = useState<R3ChannelKind>('WHATSAPP');
  const [previews, setPreviews] = useState<R3ReminderPreviewItem[]>([]);
  const [logs, setLogs] = useState<R3ReminderLog[]>([]);
  const [dispatchResult, setDispatchResult] = useState<R3ReminderDispatchResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [p, l] = await Promise.all([
          r3Api.getReminderPreviews(accessToken, signal),
          r3Api.getReminderLogs(accessToken, signal),
        ]);
        if (signal?.aborted) return;
        setPreviews(p);
        setLogs(l);
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof R3ApiError ? err.detail : 'Failed to load reminders.');
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [accessToken],
  );

  useEffect(() => {
    const controller = new AbortController();
    setDispatchResult(null);
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData, shopId]);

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
      setError(err instanceof R3ApiError ? err.detail : 'Failed to simulate reminders.');
    } finally {
      setSending(false);
    }
  };

  const eligibleCount = previews.filter((p) =>
    channel === 'WHATSAPP' ? p.eligible_whatsapp : p.eligible_sms,
  ).length;

  return (
    <div className="space-y-5">
      <div className="flex items-start gap-3 rounded-2xl border border-sky-200 bg-sky-50 p-4 text-xs text-sky-900">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-700" />
        <div>
          <div className="font-bold">Simulated Reminder Mode</div>
          <p className="mt-0.5">
            Reminders are currently simulated locally and recorded in your shop&apos;s reminder
            history. No real WhatsApp or SMS messages are sent yet.
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
        <div className="flex items-center gap-2">
          <BellRing className="h-5 w-5 text-emerald-700" />
          <div>
            <h1 className="text-base font-extrabold text-stone-900">Payment Reminders</h1>
            <p className="text-xs text-stone-500">
              {eligibleCount} opted-in customer(s) eligible for {channel}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={channel}
            onChange={(e) => setChannel(e.target.value as R3ChannelKind)}
            className="rounded-xl border border-stone-300 px-3 py-2 text-xs font-bold"
          >
            <option value="WHATSAPP">WhatsApp (Simulated)</option>
            <option value="SMS">SMS (Simulated)</option>
          </select>
          <button
            type="button"
            disabled={sending || loading || eligibleCount === 0}
            onClick={handleDispatch}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-emerald-800 px-4 text-xs font-bold text-white hover:bg-emerald-900 disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
            {sending ? 'Simulating...' : `Send ${channel} Batch`}
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-800">
          {error}
        </div>
      )}

      {dispatchResult && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-900">
          <span className="font-bold">
            Batch #{dispatchResult.job_id} ({dispatchResult.billing_period}):
          </span>{' '}
          {dispatchResult.sent_count} simulated, {dispatchResult.skipped_count} skipped.
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
          <h2 className="mb-3 text-sm font-extrabold text-stone-900">
            Customers with Pending Dues
          </h2>
          {previews.length === 0 ? (
            <p className="py-6 text-center text-xs text-stone-500">No customers with dues.</p>
          ) : (
            <ul className="space-y-3">
              {previews.map((item) => {
                const isEligible =
                  channel === 'WHATSAPP' ? item.eligible_whatsapp : item.eligible_sms;
                return (
                  <li
                    key={item.customer_id}
                    className="rounded-xl border border-stone-100 bg-stone-50 p-3 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-stone-900">{item.customer_name}</span>
                      <span className="font-black text-amber-700">{item.balance_display}</span>
                    </div>
                    <div className="mt-1 flex flex-wrap gap-2 text-[11px] text-stone-600">
                      <span>Phone: {item.phone || 'Missing'}</span>
                      <span>• WA: {item.whatsapp_opted_in ? 'Opted in' : 'Off'}</span>
                      <span>• SMS: {item.sms_opted_in ? 'Opted in' : 'Off'}</span>
                      <span
                        className={`font-bold ${isEligible ? 'text-emerald-700' : 'text-stone-400'}`}
                      >
                        {isEligible ? `Eligible (${channel})` : `Not eligible (${channel})`}
                      </span>
                    </div>
                    <p className="mt-2 rounded-lg bg-white p-2 text-[11px] text-stone-700">
                      {item.message_text}
                    </p>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
          <h2 className="mb-3 text-sm font-extrabold text-stone-900">Reminder History</h2>
          {logs.length === 0 ? (
            <p className="py-6 text-center text-xs text-stone-500">No reminder logs yet.</p>
          ) : (
            <ul className="divide-y divide-stone-100">
              {logs.map((log) => (
                <li key={log.id} className="py-2.5 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-stone-900">{log.customer_name}</span>
                    <span className="rounded-full bg-stone-100 px-2 py-0.5 text-[10px] font-bold text-stone-700">
                      {log.channel} • {log.status}
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] text-stone-500">
                    Period {log.billing_period} • {new Date(log.created_at).toLocaleString()}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
