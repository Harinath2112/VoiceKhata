import { useCallback, useEffect, useRef, useState } from 'react';
import {
  BarChart3,
  Download,
  FileText,
  Printer,
  RotateCcw,
} from 'lucide-react';
import { useTranslation } from '../../hooks/useTranslation';
import { isMatchingShopContext, R3ApiError, r3Api } from '../../services/r3Api';
import type {
  R3ReportExportType,
  R3ReportGranularity,
  R3ReportPreset,
  R3ReportsBalanceDistribution,
  R3ReportsCustomers,
  R3ReportsOverview,
  R3ReportsReminders,
  R3ReportsTransactions,
  R3ReportsTrends,
} from '../../types/r3';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import {
  EmptyState,
  InlineBanner,
  PageHeader,
  SkeletonBlock,
} from '../ui/FeedbackStates';

type ReportSection = 'overview' | 'collections' | 'customers' | 'transactions' | 'reminders';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
}

export function R3ReportsTab({ accessToken, shopId, shopContextVersion }: Props) {
  const { t, formatCurrency, formatDateTime, mapError } = useTranslation();

  const [section, setSection] = useState<ReportSection>('overview');
  const [preset, setPreset] = useState<R3ReportPreset>('this_month');
  const [granularity, setGranularity] = useState<R3ReportGranularity | ''>('');
  const [customStart, setCustomStart] = useState('');
  const [customEnd, setCustomEnd] = useState('');
  const [appliedCustom, setAppliedCustom] = useState<{ start: string; end: string }>({
    start: '',
    end: '',
  });

  // Customer & Tx filters
  const [custSearch, setCustSearch] = useState('');
  const [custBalanceStatus, setCustBalanceStatus] = useState('');
  const [custArchived, setCustArchived] = useState('');
  const [txTypeFilter, setTxTypeFilter] = useState('');
  const [txSearch, setTxSearch] = useState('');
  const [remChannelFilter, setRemChannelFilter] = useState('');
  const [remNamespaceFilter, setRemNamespaceFilter] = useState('');

  // Data state
  const [overview, setOverview] = useState<R3ReportsOverview | null>(null);
  const [trends, setTrends] = useState<R3ReportsTrends | null>(null);
  const [dist, setDist] = useState<R3ReportsBalanceDistribution | null>(null);
  const [customers, setCustomers] = useState<R3ReportsCustomers | null>(null);
  const [transactions, setTransactions] = useState<R3ReportsTransactions | null>(null);
  const [reminders, setReminders] = useState<R3ReportsReminders | null>(null);

  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const epochRef = useRef(0);
  const activeShopRef = useRef(shopId);
  const activeCtxVerRef = useRef(shopContextVersion);
  const exportAbortRef = useRef<AbortController | null>(null);
  activeShopRef.current = shopId;
  activeCtxVerRef.current = shopContextVersion;

  const filterParams = {
    preset,
    start_date: preset === 'custom' ? appliedCustom.start : undefined,
    end_date: preset === 'custom' ? appliedCustom.end : undefined,
    granularity: granularity || undefined,
  };

  const loadSectionData = useCallback(
    async (signal?: AbortSignal) => {
      if (preset === 'custom' && (!appliedCustom.start || !appliedCustom.end)) {
        setLoading(false);
        return;
      }
      const reqEpoch = ++epochRef.current;
      const reqShop = shopId;
      const reqCtxVer = shopContextVersion;
      const shopCtx = { shopId: reqShop, shopContextVersion: reqCtxVer };
      setLoading(true);
      setError(null);
      try {
        if (section === 'overview') {
          const [ov, tr, bd] = await Promise.all([
            r3Api.getReportsOverview(accessToken, filterParams, signal, shopCtx),
            r3Api.getReportsTrends(accessToken, filterParams, signal, shopCtx),
            r3Api.getReportsBalanceDistribution(accessToken, filterParams, signal, shopCtx),
          ]);
          if (
            signal?.aborted ||
            reqEpoch !== epochRef.current ||
            activeShopRef.current !== reqShop ||
            activeCtxVerRef.current !== reqCtxVer ||
            !isMatchingShopContext(reqShop, ov.metadata.shop_id) ||
            !isMatchingShopContext(reqShop, tr.metadata.shop_id) ||
            !isMatchingShopContext(reqShop, bd.metadata.shop_id)
          ) {
            return;
          }
          setOverview(ov);
          setTrends(tr);
          setDist(bd);
        } else if (section === 'collections') {
          const [ov, tr] = await Promise.all([
            r3Api.getReportsOverview(accessToken, filterParams, signal, shopCtx),
            r3Api.getReportsTrends(accessToken, filterParams, signal, shopCtx),
          ]);
          if (
            signal?.aborted ||
            reqEpoch !== epochRef.current ||
            activeShopRef.current !== reqShop ||
            activeCtxVerRef.current !== reqCtxVer ||
            !isMatchingShopContext(reqShop, ov.metadata.shop_id) ||
            !isMatchingShopContext(reqShop, tr.metadata.shop_id)
          ) {
            return;
          }
          setOverview(ov);
          setTrends(tr);
        } else if (section === 'customers') {
          const [custRes, bd] = await Promise.all([
            r3Api.getReportsCustomers(
              accessToken,
              {
                ...filterParams,
                search: custSearch || undefined,
                balance_status: custBalanceStatus || undefined,
                archived_filter: custArchived || undefined,
                limit: 50,
              },
              signal,
              shopCtx,
            ),
            r3Api.getReportsBalanceDistribution(accessToken, filterParams, signal, shopCtx),
          ]);
          if (
            signal?.aborted ||
            reqEpoch !== epochRef.current ||
            activeShopRef.current !== reqShop ||
            activeCtxVerRef.current !== reqCtxVer ||
            !isMatchingShopContext(reqShop, custRes.metadata.shop_id) ||
            !isMatchingShopContext(reqShop, bd.metadata.shop_id)
          ) {
            return;
          }
          setCustomers(custRes);
          setDist(bd);
        } else if (section === 'transactions') {
          const txRes = await r3Api.getReportsTransactions(
            accessToken,
            {
              ...filterParams,
              tx_type: txTypeFilter || undefined,
              search: txSearch || undefined,
              limit: 50,
            },
            signal,
            shopCtx,
          );
          if (
            signal?.aborted ||
            reqEpoch !== epochRef.current ||
            activeShopRef.current !== reqShop ||
            activeCtxVerRef.current !== reqCtxVer ||
            !isMatchingShopContext(reqShop, txRes.metadata.shop_id)
          ) {
            return;
          }
          setTransactions(txRes);
        } else if (section === 'reminders') {
          const remRes = await r3Api.getReportsReminders(
            accessToken,
            {
              ...filterParams,
              channel: remChannelFilter || undefined,
              delivery_namespace: remNamespaceFilter || undefined,
            },
            signal,
            shopCtx,
          );
          if (
            signal?.aborted ||
            reqEpoch !== epochRef.current ||
            activeShopRef.current !== reqShop ||
            activeCtxVerRef.current !== reqCtxVer ||
            !isMatchingShopContext(reqShop, remRes.metadata.shop_id)
          ) {
            return;
          }
          setReminders(remRes);
        }
      } catch (err) {
        if (signal?.aborted || reqEpoch !== epochRef.current) return;
        setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
      } finally {
        if (!signal?.aborted && reqEpoch === epochRef.current) {
          setLoading(false);
        }
      }
    },
    [
      accessToken,
      shopId,
      shopContextVersion,
      section,
      preset,
      granularity,
      appliedCustom.start,
      appliedCustom.end,
      custSearch,
      custBalanceStatus,
      custArchived,
      txTypeFilter,
      txSearch,
      remChannelFilter,
      remNamespaceFilter,
    ],
  );

  // Clear stale shop data and abort any in-flight export immediately when shop changes
  useEffect(() => {
    exportAbortRef.current?.abort();
    exportAbortRef.current = null;
    setExporting(false);
    setOverview(null);
    setTrends(null);
    setDist(null);
    setCustomers(null);
    setTransactions(null);
    setReminders(null);
    setError(null);
    return () => {
      exportAbortRef.current?.abort();
    };
  }, [shopId, shopContextVersion]);

  useEffect(() => {
    const controller = new AbortController();
    void loadSectionData(controller.signal);
    return () => controller.abort();
  }, [loadSectionData, shopId, shopContextVersion]);

  const handleApplyCustomDates = () => {
    const tz = activeMeta?.timezone || 'Asia/Kolkata';
    const todayIso = new Intl.DateTimeFormat('en-CA', {
      timeZone: tz,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(new Date());
    if (!customStart || !customEnd || customStart > customEnd || customEnd > todayIso) {
      setAppliedCustom({ start: '', end: '' });
      setError(t('reports.invalidDateRange'));
      return;
    }
    setError(null);
    setAppliedCustom({ start: customStart, end: customEnd });
  };

  const handleResetFilters = () => {
    setPreset('this_month');
    setGranularity('');
    setCustomStart('');
    setCustomEnd('');
    setAppliedCustom({ start: '', end: '' });
    setCustSearch('');
    setCustBalanceStatus('');
    setCustArchived('');
    setTxTypeFilter('');
    setTxSearch('');
    setRemChannelFilter('');
    setRemNamespaceFilter('');
    setError(null);
  };

  const currentExportType = (): R3ReportExportType => {
    if (section === 'collections') return 'trends';
    if (section === 'customers') return 'balances';
    if (section === 'transactions') return 'transactions';
    if (section === 'reminders') return 'reminders';
    return 'overview';
  };

  const handleExportCsv = async () => {
    const reqShop = shopId;
    const reqCtxVer = shopContextVersion;
    exportAbortRef.current?.abort();
    const controller = new AbortController();
    exportAbortRef.current = controller;
    setExporting(true);
    setError(null);
    try {
      const { blob, filename } = await r3Api.downloadReportCsv(
        accessToken,
        {
          report_type: currentExportType(),
          ...filterParams,
          search: section === 'customers' ? custSearch || undefined : txSearch || undefined,
          balance_status: custBalanceStatus || undefined,
          archived_filter: custArchived || undefined,
          tx_type: txTypeFilter || undefined,
          channel: remChannelFilter || undefined,
          delivery_namespace: remNamespaceFilter || undefined,
        },
        { shopId: reqShop, shopContextVersion: reqCtxVer },
        controller.signal,
      );
      if (
        controller.signal.aborted ||
        activeShopRef.current !== reqShop ||
        activeCtxVerRef.current !== reqCtxVer
      ) {
        return;
      }
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch (err) {
      if (controller.signal.aborted || activeShopRef.current !== reqShop) return;
      setError(err instanceof R3ApiError ? err.detail || mapError(err.status) : mapError(undefined));
    } finally {
      if (
        exportAbortRef.current === controller &&
        activeShopRef.current === reqShop &&
        activeCtxVerRef.current === reqCtxVer
      ) {
        setExporting(false);
      }
    }
  };

  const activeMeta =
    section === 'overview' || section === 'collections'
      ? overview?.metadata || null
      : section === 'customers'
        ? customers?.metadata || null
        : section === 'transactions'
          ? transactions?.metadata || null
          : remOrNull(reminders);

  function remOrNull(rem: R3ReportsReminders | null) {
    return rem?.metadata || null;
  }

  const customRangePending = preset === 'custom' && (!appliedCustom.start || !appliedCustom.end);
  const actionsDisabled = exporting || loading || !!error || !activeMeta || customRangePending;

  const trendMaxPaise = Math.max(
    1,
    ...(trends?.buckets || []).map((b) => Math.max(b.gross_credit_paise, b.gross_repayments_paise)),
  );

  return (
    <div className="space-y-5">
      <PageHeader
        title={t('reports.title')}
        subtitle={t('reports.subtitle')}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              loading={exporting}
              disabled={actionsDisabled}
              onClick={() => void handleExportCsv()}
            >
              <Download className="h-3.5 w-3.5" />
              {t('reports.exportCsv')}
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={actionsDisabled}
              onClick={() => window.print()}
            >
              <Printer className="h-3.5 w-3.5" />
              {t('reports.printReport')}
            </Button>
          </div>
        }
      />

      {/* Section Sub-Navigation */}
      <div className="flex flex-wrap gap-1.5 rounded-2xl border border-slate-200 bg-white p-1.5">
        {(
          [
            ['overview', t('reports.tabOverview')],
            ['collections', t('reports.tabCollections')],
            ['customers', t('reports.tabCustomers')],
            ['transactions', t('reports.tabTransactions')],
            ['reminders', t('reports.tabReminders')],
          ] as Array<[ReportSection, string]>
        ).map(([id, lbl]) => (
          <button
            key={id}
            type="button"
            onClick={() => setSection(id)}
            className={`rounded-xl px-3 py-2 text-xs font-semibold transition ${
              section === id
                ? 'bg-[#059669] text-white shadow-sm'
                : 'text-[#475569] hover:bg-slate-100 hover:text-[#0F172A]'
            }`}
          >
            {lbl}
          </button>
        ))}
      </div>

      {/* Filter Bar */}
      <Card className="p-4">
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-xs font-medium text-[#475569]">
            <span className="mb-1 block">{t('reports.presetThisMonth').split(' ')[0]}</span>
            <select
              aria-label="Date preset"
              value={preset}
              onChange={(e) => setPreset(e.target.value as R3ReportPreset)}
              className="min-h-[38px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-semibold text-[#0F172A]"
            >
              <option value="today">{t('reports.presetToday')}</option>
              <option value="yesterday">{t('reports.presetYesterday')}</option>
              <option value="this_week">{t('reports.presetThisWeek')}</option>
              <option value="last_week">{t('reports.presetLastWeek')}</option>
              <option value="this_month">{t('reports.presetThisMonth')}</option>
              <option value="last_month">{t('reports.presetLastMonth')}</option>
              <option value="this_year">{t('reports.presetThisYear')}</option>
              <option value="last_year">{t('reports.presetLastYear')}</option>
              <option value="custom">{t('reports.presetCustom')}</option>
            </select>
          </label>

          {preset === 'custom' && (
            <>
              <label className="text-xs font-medium text-[#475569]">
                <span className="mb-1 block">{t('reports.startDate')}</span>
                <input
                  type="date"
                  value={customStart}
                  onChange={(e) => setCustomStart(e.target.value)}
                  className="min-h-[38px] rounded-xl border border-slate-300 px-2.5 text-xs text-[#0F172A]"
                />
              </label>
              <label className="text-xs font-medium text-[#475569]">
                <span className="mb-1 block">{t('reports.endDate')}</span>
                <input
                  type="date"
                  value={customEnd}
                  onChange={(e) => setCustomEnd(e.target.value)}
                  className="min-h-[38px] rounded-xl border border-slate-300 px-2.5 text-xs text-[#0F172A]"
                />
              </label>
              <Button type="button" size="sm" onClick={handleApplyCustomDates}>
                {t('reports.applyFilters')}
              </Button>
            </>
          )}

          {(section === 'overview' || section === 'collections') && (
            <label className="text-xs font-medium text-[#475569]">
              <span className="mb-1 block">Granularity</span>
              <select
                aria-label="Granularity"
                value={granularity}
                onChange={(e) => setGranularity(e.target.value as R3ReportGranularity | '')}
                className="min-h-[38px] rounded-xl border border-slate-300 bg-white px-3 text-xs font-semibold text-[#0F172A]"
              >
                <option value="">Auto</option>
                <option value="daily">{t('reports.granularityDaily')}</option>
                <option value="weekly">{t('reports.granularityWeekly')}</option>
                <option value="monthly">{t('reports.granularityMonthly')}</option>
              </select>
            </label>
          )}

          <Button type="button" variant="outline" size="sm" onClick={handleResetFilters}>
            <RotateCcw className="h-3.5 w-3.5" />
            {t('reports.resetFilters')}
          </Button>
        </div>

        {activeMeta && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2.5 text-[11px] text-[#475569]">
            <span>
              <strong>{activeMeta.start_date}</strong> → <strong>{activeMeta.end_date}</strong> ({activeMeta.timezone})
            </span>
            <span>
              {t('reports.asOfLabel')}: <strong>{formatDateTime(activeMeta.report_as_of_utc)}</strong>
            </span>
          </div>
        )}
      </Card>

      <InlineBanner tone="info" message={`${t('reports.grossNetNote')} ${t('reports.savePdfHint')}`} />

      {error && <InlineBanner tone="error" message={error} />}

      {loading ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <SkeletonBlock className="h-24" />
          <SkeletonBlock className="h-24" />
          <SkeletonBlock className="h-24" />
          <SkeletonBlock className="h-24" />
        </div>
      ) : (
        <div id="vk-printable-report" className="space-y-5">
          {/* Print Header (visible in print / PDF) */}
          <div className="hidden print:block border-b border-slate-300 pb-3 mb-4">
            <div className="flex items-center justify-between">
              <div>
                <h1 className="text-lg font-bold text-[#064E3B]">VoiceKhata — {activeMeta?.shop_name}</h1>
                <p className="text-xs text-slate-600">
                  {t('reports.title')} ({activeMeta?.start_date} – {activeMeta?.end_date}) • INR
                </p>
              </div>
              <div className="text-right text-[11px] text-slate-600">
                <div>{t('reports.asOfLabel')}: {activeMeta ? formatDateTime(activeMeta.report_as_of_utc) : ''}</div>
                <div>{t('reports.confidentialNotice')}</div>
              </div>
            </div>
          </div>

          {/* OVERVIEW & COLLECTIONS */}
          {(section === 'overview' || section === 'collections') && overview && (
            <>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <Card className="p-4 border-emerald-200 bg-emerald-50/40">
                  <div className="text-[11px] font-medium text-[#475569]">{t('reports.currentOutstanding')}</div>
                  <div className="mt-1 text-xl font-bold text-[#064E3B] tabular-nums">
                    {formatCurrency(overview.metrics.current_outstanding_paise)}
                  </div>
                </Card>
                <Card className="p-4">
                  <div className="text-[11px] font-medium text-[#475569]">{t('reports.grossCredit')}</div>
                  <div className="mt-1 text-xl font-bold text-[#0F172A] tabular-nums">
                    {formatCurrency(overview.metrics.gross_credit_paise)}
                  </div>
                  <div className="text-[11px] text-[#64748B]">
                    {t('reports.netCredit')}: {formatCurrency(overview.metrics.net_credit_paise)}
                  </div>
                </Card>
                <Card className="p-4">
                  <div className="text-[11px] font-medium text-[#475569]">{t('reports.grossRepayments')}</div>
                  <div className="mt-1 text-xl font-bold text-emerald-700 tabular-nums">
                    {formatCurrency(overview.metrics.gross_repayments_paise)}
                  </div>
                  <div className="text-[11px] text-[#64748B]">
                    {t('reports.netRepayments')}: {formatCurrency(overview.metrics.net_repayments_paise)}
                  </div>
                </Card>
                <Card className="p-4">
                  <div className="text-[11px] font-medium text-[#475569]">{t('reports.collectionRatio')}</div>
                  <div className="mt-1 text-xl font-bold text-[#0F172A] tabular-nums">
                    {overview.metrics.collection_to_credit_ratio_pct != null
                      ? `${overview.metrics.collection_to_credit_ratio_pct}%`
                      : '—'}
                  </div>
                </Card>
              </div>

              {/* Opening-to-Closing Reconciliation & Previous-Period Comparison */}
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <Card className="p-4 space-y-2.5">
                  <h2 className="text-sm font-semibold text-[#0F172A]">{t('reports.reconciliationTitle')}</h2>
                  <dl className="space-y-1.5 text-xs">
                    <div className="flex justify-between">
                      <dt className="text-[#475569]">{t('reports.openingBalance')}</dt>
                      <dd className="font-semibold tabular-nums">{formatCurrency(overview.metrics.opening_balance_paise)}</dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-[#475569]">+ {t('reports.grossCredit')}</dt>
                      <dd className="font-semibold tabular-nums">{formatCurrency(overview.metrics.gross_credit_paise)}</dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-[#475569]">− {t('reports.creditReversals')}</dt>
                      <dd className="font-semibold text-amber-700 tabular-nums">{formatCurrency(overview.metrics.credit_reversals_paise)}</dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-[#475569]">− {t('reports.grossRepayments')}</dt>
                      <dd className="font-semibold text-emerald-700 tabular-nums">{formatCurrency(overview.metrics.gross_repayments_paise)}</dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-[#475569]">+ {t('reports.paymentReversals')}</dt>
                      <dd className="font-semibold text-amber-700 tabular-nums">{formatCurrency(overview.metrics.payment_reversals_paise)}</dd>
                    </div>
                    <div className="flex justify-between border-t border-slate-200 pt-2 font-bold text-[#064E3B]">
                      <dt>{t('reports.closingBalance')}</dt>
                      <dd className="tabular-nums">{formatCurrency(overview.metrics.closing_balance_paise)}</dd>
                    </div>
                  </dl>
                </Card>

                <Card className="p-4 space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="text-sm font-semibold text-[#0F172A]">{t('reports.comparisonTitle')}</h2>
                    <span className="text-[11px] text-[#64748B]">
                      {overview.comparison.previous_start_date} – {overview.comparison.previous_end_date}
                    </span>
                  </div>
                  {(overview.comparison.unequal_duration || overview.comparison.comparison_note) && (
                    <p className="text-[11px] text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2.5 py-1.5">
                      {overview.comparison.comparison_note}
                    </p>
                  )}
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b border-slate-200 text-left text-[#64748B]">
                          <th className="py-1.5 font-medium">Metric</th>
                          <th className="py-1.5 text-right font-medium">Current</th>
                          <th className="py-1.5 text-right font-medium">{t('reports.previousPeriod')}</th>
                          <th className="py-1.5 text-right font-medium">Δ</th>
                        </tr>
                      </thead>
                      <tbody>
                        {overview.comparison.metrics.map((m) => (
                          <tr key={m.metric} className="border-b border-slate-100">
                            <td className="py-1.5 font-medium capitalize text-[#0F172A]">{m.metric.replace(/_/g, ' ')}</td>
                            <td className="py-1.5 text-right tabular-nums">{formatCurrency(m.current_paise)}</td>
                            <td className="py-1.5 text-right tabular-nums text-[#475569]">{formatCurrency(m.previous_paise)}</td>
                            <td className="py-1.5 text-right tabular-nums font-semibold">
                              {m.pct_change != null ? `${m.pct_change}%` : '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Card>
              </div>

              {/* Trend SVG Chart */}
              {trends && (
                <Card className="p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <h2 className="flex items-center gap-2 text-sm font-semibold text-[#0F172A]">
                      <BarChart3 className="h-4 w-4 text-[#059669]" />
                      {t('reports.trendChartTitle')}
                    </h2>
                    <div className="flex items-center gap-3 text-[11px] text-[#475569]">
                      <span className="inline-flex items-center gap-1">
                        <span className="h-2.5 w-2.5 rounded-sm bg-[#0F172A]" /> {t('reports.grossCredit')}
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <span className="h-2.5 w-2.5 rounded-sm bg-[#059669]" /> {t('reports.grossRepayments')}
                      </span>
                    </div>
                  </div>
                  {trends.buckets.length === 0 ? (
                    <EmptyState icon={<BarChart3 className="h-6 w-6 text-slate-400" />} title={t('reports.noData')} description="" />
                  ) : (
                    <div className="overflow-x-auto">
                      <svg
                        role="img"
                        aria-label={t('reports.trendChartTitle')}
                        viewBox={`0 0 ${Math.max(420, trends.buckets.slice(-14).length * 48)} 150`}
                        className="h-40 w-full min-w-[420px]"
                      >
                        {trends.buckets.slice(-14).map((b, idx) => {
                          const x = idx * 48 + 10;
                          const hC = Math.round((b.gross_credit_paise / trendMaxPaise) * 105);
                          const hP = Math.round((b.gross_repayments_paise / trendMaxPaise) * 105);
                          return (
                            <g key={b.bucket_key}>
                              <rect x={x} y={115 - hC} width={14} height={Math.max(1, hC)} rx={3} fill="#0F172A">
                                <title>{`${b.label} Credit: ${formatCurrency(b.gross_credit_paise)}`}</title>
                              </rect>
                              <rect x={x + 16} y={115 - hP} width={14} height={Math.max(1, hP)} rx={3} fill="#059669">
                                <title>{`${b.label} Repayments: ${formatCurrency(b.gross_repayments_paise)}`}</title>
                              </rect>
                              <text x={x + 15} y={134} textAnchor="middle" fontSize="9" fill="#475569">
                                {b.label.slice(0, 7)}
                              </text>
                            </g>
                          );
                        })}
                      </svg>
                    </div>
                  )}
                </Card>
              )}

              {/* Balance Distribution (Overview) */}
              {section === 'overview' && dist && (
                <Card className="p-4 space-y-3">
                  <h2 className="text-sm font-semibold text-[#0F172A]">{t('reports.balanceDistributionTitle')}</h2>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-5">
                    {dist.bands.map((band) => (
                      <div key={band.band_key} className="rounded-xl border border-slate-200 bg-slate-50/60 p-3 text-xs">
                        <div className="font-semibold text-[#0F172A]">{band.label}</div>
                        <div className="mt-1 text-base font-bold text-[#064E3B] tabular-nums">
                          {band.customer_count} ({band.pct_of_customers}%)
                        </div>
                        <div className="text-[11px] text-[#475569] tabular-nums">
                          {formatCurrency(band.total_outstanding_paise)}
                        </div>
                      </div>
                    ))}
                  </div>
                </Card>
              )}
            </>
          )}

          {/* CUSTOMER OUTSTANDING */}
          {section === 'customers' && customers && (
            <Card className="p-4 space-y-3">
              <div className="flex flex-wrap gap-2">
                <input
                  type="search"
                  value={custSearch}
                  onChange={(e) => setCustSearch(e.target.value)}
                  placeholder="Search customer..."
                  className="min-h-[36px] rounded-xl border border-slate-300 px-3 text-xs"
                />
                <select
                  aria-label="Balance status"
                  value={custBalanceStatus}
                  onChange={(e) => setCustBalanceStatus(e.target.value)}
                  className="min-h-[36px] rounded-xl border border-slate-300 bg-white px-2.5 text-xs"
                >
                  <option value="">All balances</option>
                  <option value="outstanding">Outstanding</option>
                  <option value="settled">Settled</option>
                </select>
                <select
                  aria-label="Customer status"
                  value={custArchived}
                  onChange={(e) => setCustArchived(e.target.value)}
                  className="min-h-[36px] rounded-xl border border-slate-300 bg-white px-2.5 text-xs"
                >
                  <option value="">Active + Archived</option>
                  <option value="active">Active only</option>
                  <option value="archived">Archived only</option>
                </select>
              </div>
              {customers.items.length === 0 ? (
                <EmptyState icon={<FileText className="h-6 w-6 text-slate-400" />} title={t('reports.noData')} description="" />
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-left text-[#64748B]">
                        <th className="py-2 pr-3 font-medium">Customer</th>
                        <th className="py-2 pr-3 text-right font-medium">{t('reports.openingBalance')}</th>
                        <th className="py-2 pr-3 text-right font-medium">{t('reports.grossCredit')}</th>
                        <th className="py-2 pr-3 text-right font-medium">{t('reports.grossRepayments')}</th>
                        <th className="py-2 pr-3 text-right font-medium">{t('reports.closingBalance')}</th>
                        <th className="py-2 text-right font-medium">{t('reports.currentOutstanding')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {customers.items.map((c) => (
                        <tr key={c.customer_id} className="border-b border-slate-100">
                          <td className="py-2 pr-3 font-medium text-[#0F172A]">
                            {c.customer_name} {c.is_archived ? '(Archived)' : ''}
                          </td>
                          <td className="py-2 pr-3 text-right tabular-nums">{formatCurrency(c.opening_balance_paise)}</td>
                          <td className="py-2 pr-3 text-right tabular-nums">{formatCurrency(c.gross_credit_paise)}</td>
                          <td className="py-2 pr-3 text-right tabular-nums text-emerald-700">{formatCurrency(c.gross_repayments_paise)}</td>
                          <td className="py-2 pr-3 text-right tabular-nums font-semibold">{formatCurrency(c.closing_balance_paise)}</td>
                          <td className="py-2 text-right tabular-nums font-bold text-[#064E3B]">{formatCurrency(c.current_outstanding_paise)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          )}

          {/* TRANSACTION ACTIVITY */}
          {section === 'transactions' && transactions && (
            <Card className="p-4 space-y-3">
              <div className="flex flex-wrap gap-2">
                <input
                  type="search"
                  value={txSearch}
                  onChange={(e) => setTxSearch(e.target.value)}
                  placeholder="Search note or customer..."
                  className="min-h-[36px] rounded-xl border border-slate-300 px-3 text-xs"
                />
                <select
                  aria-label="Transaction type"
                  value={txTypeFilter}
                  onChange={(e) => setTxTypeFilter(e.target.value)}
                  className="min-h-[36px] rounded-xl border border-slate-300 bg-white px-2.5 text-xs"
                >
                  <option value="">All types</option>
                  <option value="CREDIT">Credit</option>
                  <option value="PAYMENT">Repayment</option>
                  <option value="REVERSAL">Reversal</option>
                </select>
              </div>
              {transactions.items.length === 0 ? (
                <EmptyState icon={<FileText className="h-6 w-6 text-slate-400" />} title={t('reports.noData')} description="" />
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-left text-[#64748B]">
                        <th className="py-2 pr-3 font-medium">Ref</th>
                        <th className="py-2 pr-3 font-medium">Customer</th>
                        <th className="py-2 pr-3 font-medium">Type</th>
                        <th className="py-2 pr-3 text-right font-medium">Signed Effect</th>
                        <th className="py-2 pr-3 font-medium">Note</th>
                        <th className="py-2 font-medium">Time</th>
                      </tr>
                    </thead>
                    <tbody>
                      {transactions.items.map((tx) => (
                        <tr key={tx.tx_id} className="border-b border-slate-100">
                          <td className="py-2 pr-3 font-mono text-[11px] text-[#475569]">#{tx.tx_id}</td>
                          <td className="py-2 pr-3 font-medium text-[#0F172A]">{tx.customer_name}</td>
                          <td className="py-2 pr-3 font-semibold">{tx.tx_type}</td>
                          <td className="py-2 pr-3 text-right tabular-nums font-semibold">
                            {formatCurrency(tx.signed_effect_paise)}
                          </td>
                          <td className="py-2 pr-3 text-[#475569]">{tx.note || '—'}</td>
                          <td className="py-2 text-[#475569]">{formatDateTime(tx.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          )}

          {/* REMINDER ANALYTICS */}
          {section === 'reminders' && reminders && (
            <Card className="p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap gap-2">
                  <select
                    aria-label="Reminder channel"
                    value={remChannelFilter}
                    onChange={(e) => setRemChannelFilter(e.target.value)}
                    className="min-h-[36px] rounded-xl border border-slate-300 bg-white px-2.5 text-xs"
                  >
                    <option value="">All channels</option>
                    <option value="WHATSAPP">WhatsApp</option>
                    <option value="SMS">SMS</option>
                  </select>
                  <select
                    aria-label="Reminder namespace"
                    value={remNamespaceFilter}
                    onChange={(e) => setRemNamespaceFilter(e.target.value)}
                    className="min-h-[36px] rounded-xl border border-slate-300 bg-white px-2.5 text-xs"
                  >
                    <option value="">All namespaces</option>
                    <option value="SIMULATION">SIMULATION</option>
                    <option value="TEST">TEST</option>
                    <option value="LIVE">LIVE</option>
                  </select>
                </div>
                <div className="text-xs text-[#475569]">
                  {t('reports.logicalReminders')}: <strong>{reminders.total_logical_reminders}</strong> •{' '}
                  {t('reports.deliveryAttempts')}: <strong>{reminders.total_attempts}</strong>
                </div>
              </div>
              <p className="text-[11px] text-[#64748B]">{t('reports.namespaceNote')}</p>
              {reminders.breakdowns.length === 0 ? (
                <EmptyState icon={<FileText className="h-6 w-6 text-slate-400" />} title={t('reports.noData')} description="" />
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-left text-[#64748B]">
                        <th className="py-2 pr-3 font-medium">Channel</th>
                        <th className="py-2 pr-3 font-medium">Namespace</th>
                        <th className="py-2 pr-3 text-right font-medium">{t('reports.logicalReminders')}</th>
                        <th className="py-2 pr-3 text-right font-medium">{t('reports.deliveryAttempts')}</th>
                        <th className="py-2 pr-3 text-right font-medium">Simulated</th>
                        <th className="py-2 pr-3 text-right font-medium">Test OK</th>
                        <th className="py-2 pr-3 text-right font-medium">Skipped/Cancel</th>
                        <th className="py-2 text-right font-medium">Delivered</th>
                      </tr>
                    </thead>
                    <tbody>
                      {reminders.breakdowns.map((b) => (
                        <tr key={`${b.channel}-${b.delivery_namespace}`} className="border-b border-slate-100">
                          <td className="py-2 pr-3 font-semibold">{b.channel}</td>
                          <td className="py-2 pr-3">{b.delivery_namespace}</td>
                          <td className="py-2 pr-3 text-right tabular-nums">{b.logical_reminders_count}</td>
                          <td className="py-2 pr-3 text-right tabular-nums">{b.attempts_count}</td>
                          <td className="py-2 pr-3 text-right tabular-nums">{b.simulated_count}</td>
                          <td className="py-2 pr-3 text-right tabular-nums">{b.test_completed_count}</td>
                          <td className="py-2 pr-3 text-right tabular-nums">{b.skipped_count + b.cancelled_count}</td>
                          <td className="py-2 text-right tabular-nums font-semibold">{b.delivered_count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          )}

          {/* Print Footer */}
          <div className="hidden print:block border-t border-slate-300 pt-2 text-[10px] text-slate-600">
            <div>{t('reports.grossNetNote')}</div>
            <div>{t('reports.printDisclaimer')} (Paginated tables print the currently displayed page; use Export CSV for complete data.)</div>
          </div>
        </div>
      )}
    </div>
  );
}
