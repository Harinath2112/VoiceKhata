import { useCallback, useEffect, useState } from 'react';
import { BellRing, Send } from 'lucide-react';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type {
  R3ChannelKind,
  R3ReminderDispatchResult,
  R3ReminderLog,
  R3ReminderPreviewItem,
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
      <PageHeader
        title="Payment Reminders"
        subtitle={`${eligibleCount} opted-in customer(s) eligible for ${channel}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Reminder channel"
              value={channel}
              onChange={(e) => setChannel(e.target.value as R3ChannelKind)}
              className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-bold text-[#0F172A]"
            >
              <option value="WHATSAPP">WhatsApp (Simulated)</option>
              <option value="SMS">SMS (Simulated)</option>
            </select>
            <Button
              type="button"
              loading={sending}
              disabled={sending || loading || eligibleCount === 0}
              onClick={() => void handleDispatch()}
            >
              <Send className="h-3.5 w-3.5" />
              {sending ? 'Simulating...' : `Simulate ${channel} Batch`}
            </Button>
          </div>
        }
      />

      <InlineBanner
        tone="info"
        title="Simulated Reminder Mode"
        message="Reminders are currently simulated locally and recorded in your shop's reminder log. No real WhatsApp or SMS messages are sent yet."
      />

      {error && <InlineBanner tone="error" message={error} />}

      {dispatchResult && (
        <InlineBanner
          tone="success"
          title={`Simulated Batch #${dispatchResult.job_id} (${dispatchResult.billing_period})`}
          message={`${dispatchResult.sent_count} simulated, ${dispatchResult.skipped_count} skipped.`}
        />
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
              Reminder Previews ({previews.length})
            </h2>
            {previews.length === 0 ? (
              <EmptyState
                icon={<BellRing className="h-6 w-6" />}
                title="No pending dues"
                description="Customers with outstanding balances will appear here for reminder previews."
              />
            ) : (
              <ul className="space-y-3">
                {previews.map((item) => {
                  const isEligible =
                    channel === 'WHATSAPP' ? item.eligible_whatsapp : item.eligible_sms;
                  return (
                    <li
                      key={item.customer_id}
                      className="rounded-2xl border border-slate-200 bg-[#F8FAF9] p-3.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[#0F172A]">{item.customer_name}</span>
                        <span className="font-bold text-amber-700 tabular-nums">
                          {item.balance_display}
                        </span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-[#64748B]">
                        <span>{item.phone || 'No phone'}</span>
                        <span>• WA: {item.whatsapp_opted_in ? 'On' : 'Off'}</span>
                        <span>• SMS: {item.sms_opted_in ? 'On' : 'Off'}</span>
                        <StatusBadge
                          label={isEligible ? `Eligible (${channel})` : 'Not eligible'}
                          tone={isEligible ? 'emerald' : 'slate'}
                        />
                      </div>
                      <p className="mt-2 rounded-xl border border-slate-200/80 bg-white p-2.5 text-[11px] text-[#0F172A]">
                        {item.message_text}
                      </p>
                    </li>
                  );
                })}
              </ul>
            )}
          </Card>

          <Card className="p-5">
            <h2 className="mb-3 text-sm font-semibold text-[#0F172A]">
              Reminder Logs ({logs.length})
            </h2>
            {logs.length === 0 ? (
              <p className="py-8 text-center text-xs text-[#64748B]">
                No simulated reminder logs recorded yet.
              </p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {logs.map((log) => (
                  <li key={log.id} className="py-3 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-[#0F172A]">{log.customer_name}</span>
                      <div className="flex items-center gap-1.5">
                        <StatusBadge label={log.channel} tone="slate" />
                        <AccountStatusBadge status={log.status} />
                      </div>
                    </div>
                    <div className="mt-1 text-[11px] text-[#64748B]">
                      Period {log.billing_period} • {new Date(log.created_at).toLocaleString()}
                    </div>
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
