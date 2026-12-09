import { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  ArrowDownLeft,
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  Edit3,
  FileText,
  Mic,
  Plus,
  Printer,
  RotateCcw,
  Search,
  UserPlus,
  Users,
} from 'lucide-react';
import { R3ApiError, r3Api } from '../../services/r3Api';
import { useTranslation } from '../../hooks/useTranslation';
import type {
  R3Customer,
  R3CustomerDetail,
  R3CustomerDirectorySummary,
  R3DuplicateWarning,
  R3ReversalPreview,
  R3SupportedLang,
  R3TransactionDetail,
  R3TransactionPreview,
  R3TxKind,
} from '../../types/r3';
import { Avatar } from '../ui/Avatar';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import {
  EmptyState,
  ErrorState,
  InlineBanner,
  PageHeader,
  SkeletonBlock,
} from '../ui/FeedbackStates';
import { ConfirmDialog, Modal } from '../ui/Modal';
import { AccountStatusBadge, TxTypeBadge } from '../ui/StatusBadge';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
  userRole: string;
  initialCustomerId?: number | null;
  onOpenVoiceForCustomer?: (customer: { id: number; name: string }) => void;
  onDataChanged: () => void;
}

const EMPTY_SUMMARY: R3CustomerDirectorySummary = {
  total_active_customers: 0,
  total_archived_customers: 0,
  outstanding_customers_count: 0,
  settled_customers_count: 0,
  total_outstanding_paise: 0,
  total_outstanding_display: '₹0.00',
  archived_outstanding_paise: 0,
  archived_outstanding_display: '₹0.00',
};

function isValidOptionalIndianPhone(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed) return true;
  const digits = trimmed.replace(/\D/g, '');
  const core =
    digits.length === 12 && digits.startsWith('91')
      ? digits.slice(2)
      : digits.length === 11 && digits.startsWith('0')
        ? digits.slice(1)
        : digits;
  return /^[6-9]\d{9}$/.test(core);
}

export function R3CustomersTab({
  accessToken,
  shopId,
  shopContextVersion,
  userRole,
  initialCustomerId = null,
  onOpenVoiceForCustomer,
  onDataChanged,
}: Props) {
  const { t, formatCurrency, formatDate, mapError } = useTranslation();
  const isOwner = userRole === 'OWNER';

  // Directory state
  const [customers, setCustomers] = useState<R3Customer[]>([]);
  const [summary, setSummary] = useState<R3CustomerDirectorySummary>(EMPTY_SUMMARY);
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<'active' | 'archived' | 'all'>('active');
  const [balanceFilter, setBalanceFilter] = useState<'all' | 'outstanding' | 'settled'>('all');
  const [sortBy, setSortBy] = useState<'name_asc' | 'balance_desc' | 'latest_activity' | 'newest'>(
    'name_asc',
  );
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);

  // Selected customer & passbook state
  const [selectedId, setSelectedId] = useState<number | null>(initialCustomerId);
  const [detail, setDetail] = useState<R3CustomerDetail | null>(null);
  const [txTypeFilter, setTxTypeFilter] = useState<'all' | 'CREDIT' | 'PAYMENT'>('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [noteQuery, setNoteQuery] = useState('');
  const [txPage, setTxPage] = useState(1);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Create customer modal + duplicate warning
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState('');
  const [newPhone, setNewPhone] = useState('');
  const [newAddress, setNewAddress] = useState('');
  const [newLang, setNewLang] = useState<R3SupportedLang>('en-IN');
  const [newWaConsent, setNewWaConsent] = useState(false);
  const [newSmsConsent, setNewSmsConsent] = useState(false);
  const [createDuplicates, setCreateDuplicates] = useState<R3DuplicateWarning[]>([]);
  const [creating, setCreating] = useState(false);

  // Edit customer modal + duplicate warning
  const [showEdit, setShowEdit] = useState(false);
  const [editName, setEditName] = useState('');
  const [editPhone, setEditPhone] = useState('');
  const [editAddress, setEditAddress] = useState('');
  const [editLang, setEditLang] = useState<R3SupportedLang>('en-IN');
  const [editDuplicates, setEditDuplicates] = useState<R3DuplicateWarning[]>([]);
  const [savingEdit, setSavingEdit] = useState(false);

  // Archive / restore confirm dialogs
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [confirmRestore, setConfirmRestore] = useState(false);
  const [archiving, setArchiving] = useState(false);

  // Manual transaction preview -> commit state
  const [txType, setTxType] = useState<R3TxKind>('CREDIT');
  const [amountRupees, setAmountRupees] = useState('');
  const [txNote, setTxNote] = useState('');
  const [preview, setPreview] = useState<R3TransactionPreview | null>(null);
  const [txBusy, setTxBusy] = useState(false);
  const [txMessage, setTxMessage] = useState<string | null>(null);

  // Transaction detail / receipt + owner-only reversal state
  const [txDetail, setTxDetail] = useState<R3TransactionDetail | null>(null);
  const [txDetailLoading, setTxDetailLoading] = useState(false);
  const [reversalReason, setReversalReason] = useState('');
  const [reversalPreview, setReversalPreview] = useState<R3ReversalPreview | null>(null);
  const [reversalBusy, setReversalBusy] = useState(false);

  const loadCustomers = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await r3Api.listCustomerDirectory(
          accessToken,
          {
            q: query.trim() || undefined,
            statusFilter,
            balanceFilter,
            sortBy,
            page,
            pageSize: 25,
          },
          signal,
        );
        if (signal?.aborted) return;
        setCustomers(res.items);
        setSummary(res.summary);
        setTotalPages(res.total_pages);
        setTotalCount(res.total_count);
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [accessToken, query, statusFilter, balanceFilter, sortBy, page, mapError],
  );

  const loadDetail = useCallback(
    async (customerId: number, signal?: AbortSignal) => {
      try {
        const res = await r3Api.getCustomerDetail(accessToken, customerId, {
          txType: txTypeFilter,
          dateFrom: dateFrom || undefined,
          dateTo: dateTo || undefined,
          noteQ: noteQuery.trim() || undefined,
          page: txPage,
          pageSize: 25,
          signal,
        });
        if (signal?.aborted || res.customer.shop_id !== shopId) return;
        setDetail(res);
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
      }
    },
    [accessToken, shopId, txTypeFilter, dateFrom, dateTo, noteQuery, txPage, mapError],
  );

  // Clear shop-specific state when shop switches
  useEffect(() => {
    setSelectedId(initialCustomerId);
    setDetail(null);
    setPreview(null);
    setTxMessage(null);
    setError(null);
    setShowCreate(false);
    setShowEdit(false);
    setConfirmArchive(false);
    setConfirmRestore(false);
    setTxDetail(null);
    setReversalPreview(null);
    setReversalReason('');
    setPage(1);
    setTxPage(1);
  }, [shopId, initialCustomerId]);

  useEffect(() => {
    const controller = new AbortController();
    void loadCustomers(controller.signal);
    return () => controller.abort();
  }, [loadCustomers, shopId]);

  useEffect(() => {
    if (selectedId == null) {
      setDetail(null);
      return;
    }
    const controller = new AbortController();
    void loadDetail(selectedId, controller.signal);
    return () => controller.abort();
  }, [selectedId, loadDetail]);

  // Debounced duplicate detection for Create modal
  useEffect(() => {
    if (!showCreate || (!newName.trim() && !newPhone.trim())) {
      setCreateDuplicates([]);
      return;
    }
    const controller = new AbortController();
    const timer = globalThis.setTimeout(() => {
      void r3Api
        .checkDuplicateCustomer(
          accessToken,
          { name: newName.trim(), phone: newPhone.trim() },
          controller.signal,
        )
        .then((res) => {
          if (!controller.signal.aborted) setCreateDuplicates(res);
        })
        .catch(() => {});
    }, 250);
    return () => {
      globalThis.clearTimeout(timer);
      controller.abort();
    };
  }, [showCreate, newName, newPhone, accessToken]);

  // Debounced duplicate detection for Edit modal
  useEffect(() => {
    if (!showEdit || selectedId == null || (!editName.trim() && !editPhone.trim())) {
      setEditDuplicates([]);
      return;
    }
    const controller = new AbortController();
    const timer = globalThis.setTimeout(() => {
      void r3Api
        .checkDuplicateCustomer(
          accessToken,
          { name: editName.trim(), phone: editPhone.trim(), excludeCustomerId: selectedId },
          controller.signal,
        )
        .then((res) => {
          if (!controller.signal.aborted) setEditDuplicates(res);
        })
        .catch(() => {});
    }, 250);
    return () => {
      globalThis.clearTimeout(timer);
      controller.abort();
    };
  }, [showEdit, selectedId, editName, editPhone, accessToken]);

  const handleResetFilters = () => {
    setQuery('');
    setStatusFilter('active');
    setBalanceFilter('all');
    setSortBy('name_asc');
    setPage(1);
  };

  const handleCreateCustomer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) {
      setError(t('customers.nameLabel'));
      return;
    }
    if (!isValidOptionalIndianPhone(newPhone)) {
      setError(t('customers.invalidPhone'));
      return;
    }
    setCreating(true);
    setError(null);
    try {
      const created = await r3Api.createCustomer(
        accessToken,
        {
          name: newName.trim(),
          phone: newPhone.trim(),
          address: newAddress.trim(),
          preferred_language: newLang,
          whatsapp_opted_in: isOwner && Boolean(newPhone.trim()) ? newWaConsent : false,
          sms_opted_in: isOwner && Boolean(newPhone.trim()) ? newSmsConsent : false,
        },
        { shopId, shopContextVersion },
      );
      setShowCreate(false);
      setNewName('');
      setNewPhone('');
      setNewAddress('');
      setNewWaConsent(false);
      setNewSmsConsent(false);
      setCreateDuplicates([]);
      setSelectedId(created.id);
      setTxPage(1);
      await loadCustomers();
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setCreating(false);
    }
  };

  const openEditModal = () => {
    if (!detail) return;
    setEditName(detail.customer.name);
    setEditPhone(detail.customer.phone);
    setEditAddress(detail.customer.address);
    setEditLang((detail.customer.preferred_language as R3SupportedLang) || 'en-IN');
    setEditDuplicates([]);
    setShowEdit(true);
  };

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail) return;
    if (!editName.trim()) {
      setError(t('customers.nameLabel'));
      return;
    }
    if (!isValidOptionalIndianPhone(editPhone)) {
      setError(t('customers.invalidPhone'));
      return;
    }
    setSavingEdit(true);
    setError(null);
    try {
      await r3Api.updateCustomer(
        accessToken,
        detail.customer.id,
        {
          name: editName.trim(),
          phone: editPhone.trim(),
          address: editAddress.trim(),
          preferred_language: editLang,
        },
        { shopId, shopContextVersion },
      );
      setShowEdit(false);
      await Promise.all([loadCustomers(), loadDetail(detail.customer.id)]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setSavingEdit(false);
    }
  };

  const handleArchiveConfirmed = async () => {
    if (!detail) return;
    setArchiving(true);
    setError(null);
    try {
      await r3Api.archiveCustomer(accessToken, detail.customer.id, {
        shopId,
        shopContextVersion,
      });
      setConfirmArchive(false);
      await Promise.all([loadCustomers(), loadDetail(detail.customer.id)]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setArchiving(false);
    }
  };

  const handleRestoreConfirmed = async () => {
    if (!detail) return;
    setArchiving(true);
    setError(null);
    try {
      await r3Api.restoreCustomer(accessToken, detail.customer.id, {
        shopId,
        shopContextVersion,
      });
      setConfirmRestore(false);
      await Promise.all([loadCustomers(), loadDetail(detail.customer.id)]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setArchiving(false);
    }
  };

  const handleToggleConsent = async (channel: 'WHATSAPP' | 'SMS', nextVal: boolean) => {
    if (!detail || !isOwner) return;
    setError(null);
    try {
      await r3Api.updateConsents(
        accessToken,
        detail.customer.id,
        channel === 'WHATSAPP'
          ? { whatsapp_opted_in: nextVal, expected_phone: detail.customer.phone }
          : { sms_opted_in: nextVal, expected_phone: detail.customer.phone },
        { shopId, shopContextVersion },
      );
      await Promise.all([loadCustomers(), loadDetail(detail.customer.id)]);
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    }
  };

  const handlePreviewTx = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail) return;
    const numeric = Number(amountRupees);
    if (!Number.isFinite(numeric) || numeric <= 0) {
      setError(t('customers.invalidAmount'));
      return;
    }
    setTxBusy(true);
    setError(null);
    setTxMessage(null);
    try {
      const res = await r3Api.previewTransaction(
        accessToken,
        {
          customer_id: detail.customer.id,
          tx_type: txType,
          amount_rupees: Number(amountRupees),
          note: txNote.trim(),
          source: 'MANUAL',
        },
        { shopId, shopContextVersion },
      );
      setPreview(res);
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setTxBusy(false);
    }
  };

  const handleCommitTx = async () => {
    if (!detail || !preview) return;
    setTxBusy(true);
    setError(null);
    try {
      const committed = await r3Api.commitTransaction(
        accessToken,
        {
          customer_id: preview.customer_id,
          tx_type: preview.tx_type,
          amount_paise: preview.amount_paise,
          note: txNote.trim(),
          source: 'MANUAL',
          client_tx_id: preview.client_tx_id,
          confirmation_token: preview.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      setPreview(null);
      setAmountRupees('');
      setTxNote('');
      setTxMessage(
        committed.duplicate_prevented
          ? t('customers.duplicatePrevented')
          : t('customers.txSaved', {
              type: committed.tx_type === 'PAYMENT' ? t('tx.payment') : t('tx.credit'),
              amount: formatCurrency(committed.amount_paise),
              name: committed.customer_name,
            }),
      );
      await Promise.all([loadCustomers(), loadDetail(detail.customer.id)]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setTxBusy(false);
    }
  };

  const handleCancelPreview = async () => {
    if (!preview) return;
    setTxBusy(true);
    setError(null);
    try {
      await r3Api.cancelTransaction(
        accessToken,
        {
          client_tx_id: preview.client_tx_id,
          confirmation_token: preview.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      setPreview(null);
      setTxMessage(t('customers.txCancelled'));
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setTxBusy(false);
    }
  };

  const openTxDetail = async (transactionId: number) => {
    setTxDetailLoading(true);
    setReversalPreview(null);
    setReversalReason('');
    setError(null);
    try {
      const res = await r3Api.getTransactionDetail(accessToken, transactionId);
      if (res.transaction.shop_id !== shopId) return;
      setTxDetail(res);
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setTxDetailLoading(false);
    }
  };

  const handlePreviewReversal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!txDetail || !isOwner) return;
    setReversalBusy(true);
    setError(null);
    try {
      const pv = await r3Api.previewReversal(
        accessToken,
        txDetail.transaction.id,
        { reason: reversalReason.trim() },
        { shopId, shopContextVersion },
      );
      setReversalPreview(pv);
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setReversalBusy(false);
    }
  };

  const handleCommitReversal = async () => {
    if (!txDetail || !reversalPreview || !isOwner) return;
    setReversalBusy(true);
    setError(null);
    try {
      await r3Api.commitReversal(
        accessToken,
        reversalPreview.original_tx_id,
        {
          reason: reversalPreview.reason,
          client_tx_id: reversalPreview.client_tx_id,
          confirmation_token: reversalPreview.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      setTxMessage(
        t('customers.reversalSaved', { name: reversalPreview.customer_name }),
      );
      setReversalPreview(null);
      setReversalReason('');
      setTxDetail(null);
      await Promise.all([loadCustomers(), loadDetail(reversalPreview.customer_id)]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setReversalBusy(false);
    }
  };

  const handleCancelReversalPreview = async () => {
    if (!reversalPreview) return;
    setReversalBusy(true);
    try {
      await r3Api.cancelTransaction(
        accessToken,
        {
          client_tx_id: reversalPreview.client_tx_id,
          confirmation_token: reversalPreview.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      setReversalPreview(null);
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setReversalBusy(false);
    }
  };

  const activeCustomer = detail?.customer;
  const finSummary = detail?.financial_summary;
  const txTotalPages = detail?.total_pages ?? 1;

  return (
    <div className="space-y-5">
      <PageHeader
        title={t('customers.title')}
        subtitle={t('customers.countLabel', { count: summary.total_active_customers })}
        actions={
          <Button type="button" size="sm" onClick={() => setShowCreate(true)}>
            <Plus className="h-4 w-4" />
            {t('customers.addCustomer')}
          </Button>
        }
      />

      {/* Directory Summary Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Card className="p-3.5">
          <div className="text-xs font-medium text-[#475569]">{t('dashboard.activeCustomers')}</div>
          <div className="mt-1 text-xl font-bold text-[#0F172A] tabular-nums">
            {summary.total_active_customers}
          </div>
          {summary.total_archived_customers > 0 && (
            <div className="mt-0.5 text-[11px] text-[#64748B]">
              {summary.total_archived_customers} {t('customers.archivedCount')}
            </div>
          )}
        </Card>
        <Card className="p-3.5">
          <div className="text-xs font-medium text-[#475569]">
            {t('dashboard.customersWithDues')}
          </div>
          <div className="mt-1 text-xl font-bold text-amber-700 tabular-nums">
            {summary.outstanding_customers_count}
          </div>
        </Card>
        <Card className="p-3.5">
          <div className="text-xs font-medium text-[#475569]">{t('customers.settledCount')}</div>
          <div className="mt-1 text-xl font-bold text-emerald-700 tabular-nums">
            {summary.settled_customers_count}
          </div>
        </Card>
        <Card className="p-3.5">
          <div className="text-xs font-medium text-[#475569]">
            {t('dashboard.totalOutstanding')}
          </div>
          <div className="mt-1 text-xl font-bold text-[#064E3B] tabular-nums">
            {formatCurrency(summary.total_outstanding_paise)}
          </div>
        </Card>
      </div>

      {error && <InlineBanner tone="error" message={error} />}

      {/* Search, Filter & Sort Controls */}
      <Card className="p-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
            <input
              type="search"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setPage(1);
              }}
              placeholder={t('customers.searchPlaceholder')}
              className="min-h-[40px] w-full rounded-xl border border-slate-200 bg-slate-50/70 pl-9 pr-3 text-sm text-[#0F172A] placeholder:text-[#64748B] focus:border-[#059669] focus:bg-white focus:outline-none focus:ring-2 focus:ring-emerald-500/20"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label={t('customers.statusAll')}
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as 'active' | 'archived' | 'all');
                setPage(1);
              }}
              className="min-h-[40px] rounded-xl border border-slate-200 bg-white px-2.5 text-xs font-medium text-[#0F172A]"
            >
              <option value="active">{t('customers.statusActive')}</option>
              <option value="archived">{t('customers.statusArchived')}</option>
              <option value="all">{t('customers.statusAll')}</option>
            </select>
            <select
              aria-label={t('customers.balanceAll')}
              value={balanceFilter}
              onChange={(e) => {
                setBalanceFilter(e.target.value as 'all' | 'outstanding' | 'settled');
                setPage(1);
              }}
              className="min-h-[40px] rounded-xl border border-slate-200 bg-white px-2.5 text-xs font-medium text-[#0F172A]"
            >
              <option value="all">{t('customers.balanceAll')}</option>
              <option value="outstanding">{t('customers.balanceOutstanding')}</option>
              <option value="settled">{t('customers.balanceSettled')}</option>
            </select>
            <select
              aria-label={t('customers.sortNameAsc')}
              value={sortBy}
              onChange={(e) => {
                setSortBy(
                  e.target.value as 'name_asc' | 'balance_desc' | 'latest_activity' | 'newest',
                );
                setPage(1);
              }}
              className="min-h-[40px] rounded-xl border border-slate-200 bg-white px-2.5 text-xs font-medium text-[#0F172A]"
            >
              <option value="name_asc">{t('customers.sortNameAsc')}</option>
              <option value="balance_desc">{t('customers.sortBalanceDesc')}</option>
              <option value="latest_activity">{t('customers.sortLatestActivity')}</option>
              <option value="newest">{t('customers.sortNewest')}</option>
            </select>
            {(query ||
              statusFilter !== 'active' ||
              balanceFilter !== 'all' ||
              sortBy !== 'name_asc') && (
              <Button type="button" variant="ghost" size="sm" onClick={handleResetFilters}>
                {t('customers.clearFilters')}
              </Button>
            )}
          </div>
        </div>
      </Card>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Customer Directory List */}
        <Card className="overflow-hidden lg:col-span-5">
          {loading ? (
            <div className="space-y-3 p-4">
              <SkeletonBlock className="h-14 w-full" />
              <SkeletonBlock className="h-14 w-full" />
              <SkeletonBlock className="h-14 w-full" />
            </div>
          ) : error && customers.length === 0 ? (
            <ErrorState message={error} onRetry={() => void loadCustomers()} />
          ) : customers.length === 0 ? (
            <EmptyState
              icon={<Users className="h-6 w-6" />}
              title={t('customers.noCustomersTitle')}
              description={t('customers.noCustomersDesc')}
              action={
                <div className="flex flex-wrap justify-center gap-2">
                  {(query || statusFilter !== 'active' || balanceFilter !== 'all') && (
                    <Button type="button" variant="outline" size="sm" onClick={handleResetFilters}>
                      {t('customers.clearFilters')}
                    </Button>
                  )}
                  <Button type="button" size="sm" onClick={() => setShowCreate(true)}>
                    <UserPlus className="h-4 w-4" />
                    {t('customers.addCustomer')}
                  </Button>
                </div>
              }
            />
          ) : (
            <>
              <div className="divide-y divide-slate-100">
                {customers.map((c) => {
                  const selected = selectedId === c.id;
                  return (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => {
                        setSelectedId(c.id);
                        setTxPage(1);
                        setPreview(null);
                        setTxMessage(null);
                      }}
                      className={`flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition ${
                        selected
                          ? 'bg-emerald-50/90 ring-1 ring-inset ring-emerald-200'
                          : 'hover:bg-slate-50'
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <Avatar name={c.name} size="sm" />
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="truncate text-sm font-semibold text-[#0F172A]">
                              {c.name}
                            </span>
                            {c.is_archived && (
                              <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700">
                                {t('common.archived')}
                              </span>
                            )}
                          </div>
                          <div className="truncate text-xs text-[#475569]">
                            {c.phone || t('common.noPhone')}
                          </div>
                        </div>
                      </div>
                      <div className="shrink-0 text-right">
                        <div
                          className={`text-sm font-bold tabular-nums ${
                            c.balance_paise > 0 ? 'text-amber-700' : 'text-emerald-700'
                          }`}
                        >
                          {formatCurrency(c.balance_paise)}
                        </div>
                        <AccountStatusBadge status={c.is_archived ? 'ARCHIVED' : 'ACTIVE'} />
                      </div>
                    </button>
                  );
                })}
              </div>
              {totalPages > 1 && (
                <div className="flex items-center justify-between border-t border-slate-100 px-4 py-2.5 text-xs text-[#475569]">
                  <span>
                    {t('customers.pageOf', { page, totalPages })} ({totalCount})
                  </span>
                  <div className="flex gap-1.5">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={page <= 1}
                      onClick={() => setPage((p) => Math.max(1, p - 1))}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      {t('customers.prevPage')}
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={page >= totalPages}
                      onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                    >
                      {t('customers.nextPage')}
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              )}
            </>
          )}
        </Card>

        {/* Customer Profile & Passbook Panel */}
        <div className="space-y-4 lg:col-span-7">
          {!activeCustomer ? (
            <Card className="p-8">
              <EmptyState
                icon={<Users className="h-6 w-6" />}
                title={t('customers.selectCustomer')}
                description={t('customers.noCustomersDesc')}
              />
            </Card>
          ) : (
            <>
              <Card className="p-5">
                <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
                  <div className="flex items-start gap-3">
                    <Avatar name={activeCustomer.name} size="md" />
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-lg font-semibold text-[#0F172A]">
                          {activeCustomer.name}
                        </h2>
                        <AccountStatusBadge status={activeCustomer.is_archived ? 'ARCHIVED' : 'ACTIVE'} />
                        {activeCustomer.is_archived && (
                          <span className="rounded-full bg-slate-200 px-2 py-0.5 text-[11px] font-semibold text-slate-700">
                            {t('common.archived')}
                          </span>
                        )}
                      </div>
                      <div className="mt-1 text-xs text-[#475569]">
                        {activeCustomer.phone || t('common.noPhone')} ·{' '}
                        {activeCustomer.preferred_language}
                      </div>
                      {activeCustomer.address && (
                        <div className="mt-0.5 text-xs text-[#475569]">
                          {activeCustomer.address}
                        </div>
                      )}
                      <div className="mt-1 text-[11px] text-[#64748B]">
                        {t('customers.txCount')}: {finSummary?.transaction_count ?? 0}
                        {finSummary?.last_credit_at &&
                          ` · ${t('customers.lastCredit')}: ${formatDate(finSummary.last_credit_at)}`}
                        {finSummary?.last_payment_at &&
                          ` · ${t('customers.lastRepayment')}: ${formatDate(finSummary.last_payment_at)}`}
                      </div>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {!activeCustomer.is_archived && onOpenVoiceForCustomer && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() =>
                          onOpenVoiceForCustomer({
                            id: activeCustomer.id,
                            name: activeCustomer.name,
                          })
                        }
                      >
                        <Mic className="h-3.5 w-3.5 text-[#059669]" />
                        {t('customers.openVoiceAssistant')}
                      </Button>
                    )}
                    <Button type="button" variant="outline" size="sm" onClick={openEditModal}>
                      <Edit3 className="h-3.5 w-3.5" />
                      {t('customers.editDetails')}
                    </Button>
                    {isOwner && !activeCustomer.is_archived && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => setConfirmArchive(true)}
                      >
                        <Archive className="h-3.5 w-3.5" />
                        {t('customers.archiveCustomer')}
                      </Button>
                    )}
                    {isOwner && activeCustomer.is_archived && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => setConfirmRestore(true)}
                      >
                        <RotateCcw className="h-3.5 w-3.5 text-[#059669]" />
                        {t('customers.restoreCustomer')}
                      </Button>
                    )}
                  </div>
                </div>

                {/* Financial Summary */}
                <div className="mt-4 grid grid-cols-3 gap-3 rounded-xl bg-slate-50 p-3.5">
                  <div>
                    <div className="text-[11px] font-medium text-[#475569]">
                      {t('customers.totalCredit')}
                    </div>
                    <div className="mt-0.5 text-sm font-bold text-[#0F172A] tabular-nums">
                      {formatCurrency(finSummary?.total_credit_paise ?? 0)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] font-medium text-[#475569]">
                      {t('customers.totalRepaid')}
                    </div>
                    <div className="mt-0.5 text-sm font-bold text-emerald-700 tabular-nums">
                      {formatCurrency(finSummary?.total_payment_paise ?? 0)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] font-medium text-[#475569]">
                      {t('customers.currentBalance')}
                    </div>
                    <div className="mt-0.5 text-base font-bold text-[#064E3B] tabular-nums">
                      {formatCurrency(activeCustomer.balance_paise)}
                    </div>
                  </div>
                </div>

                {/* Consent Preferences */}
                <div className="mt-4 rounded-xl border border-slate-200 p-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-[#0F172A]">
                      {t('customers.consentTitle')}
                    </span>
                    {activeCustomer.messaging_eligible && (
                      <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
                        {t('customers.messagingEligible')}
                      </span>
                    )}
                  </div>
                  {!activeCustomer.phone && (
                    <div className="mt-1.5 text-xs text-amber-700">
                      {t('customers.phoneRequiredForConsent')}
                    </div>
                  )}
                  <div className="mt-2.5 flex flex-wrap gap-4 text-xs">
                    <label className="inline-flex items-center gap-2 font-medium text-[#0F172A]">
                      <input
                        type="checkbox"
                        checked={activeCustomer.whatsapp_opted_in}
                        disabled={!isOwner || !activeCustomer.phone}
                        onChange={(e) => void handleToggleConsent('WHATSAPP', e.target.checked)}
                        className="h-4 w-4 rounded border-slate-300 text-[#059669]"
                      />
                      {t('customers.whatsappConsent')}
                    </label>
                    <label className="inline-flex items-center gap-2 font-medium text-[#0F172A]">
                      <input
                        type="checkbox"
                        checked={activeCustomer.sms_opted_in}
                        disabled={!isOwner || !activeCustomer.phone}
                        onChange={(e) => void handleToggleConsent('SMS', e.target.checked)}
                        className="h-4 w-4 rounded border-slate-300 text-[#059669]"
                      />
                      {t('customers.smsConsent')}
                    </label>
                  </div>
                  {!isOwner && (
                    <div className="mt-1.5 text-[11px] text-[#64748B]">
                      {t('customers.ownerOnlyConsent')}
                    </div>
                  )}
                </div>
              </Card>

              {/* Record Credit / Repayment Card */}
              {activeCustomer.is_archived ? (
                <InlineBanner tone="warning" message={t('customers.archivedReadOnlyNotice')} />
              ) : (
                <Card className="p-5">
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant={txType === 'CREDIT' ? 'primary' : 'outline'}
                      onClick={() => {
                        setTxType('CREDIT');
                        setPreview(null);
                      }}
                    >
                      <ArrowUpRight className="h-4 w-4" />
                      {t('customers.recordCredit')}
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant={txType === 'PAYMENT' ? 'primary' : 'outline'}
                      onClick={() => {
                        setTxType('PAYMENT');
                        setPreview(null);
                      }}
                    >
                      <ArrowDownLeft className="h-4 w-4" />
                      {t('customers.recordRepayment')}
                    </Button>
                  </div>

                  {txMessage && (
                    <div className="mt-3">
                      <InlineBanner tone="success" message={txMessage} />
                    </div>
                  )}

                  <form onSubmit={handlePreviewTx} className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <div>
                      <label className="block text-xs font-medium text-[#475569]">
                        {t('customers.amountLabel')}
                      </label>
                      <input
                        type="number"
                        step="0.01"
                        min="0.01"
                        required
                        value={amountRupees}
                        onChange={(e) => {
                          setAmountRupees(e.target.value);
                          setPreview(null);
                        }}
                        className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 px-3 text-sm"
                      />
                    </div>
                    <div className="sm:col-span-2">
                      <label className="block text-xs font-medium text-[#475569]">
                        {t('customers.noteLabel')}
                      </label>
                      <div className="mt-1 flex gap-2">
                        <input
                          type="text"
                          value={txNote}
                          onChange={(e) => {
                            setTxNote(e.target.value);
                            setPreview(null);
                          }}
                          className="min-h-[40px] flex-1 rounded-xl border border-slate-200 px-3 text-sm"
                        />
                        <Button type="submit" size="sm" loading={txBusy}>
                          {t('customers.previewEntry')}
                        </Button>
                      </div>
                    </div>
                  </form>

                  {preview && (
                    <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50/80 p-3.5 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-amber-950">
                          {preview.tx_type === 'PAYMENT' ? t('tx.payment') : t('tx.credit')} ·{' '}
                          {formatCurrency(preview.amount_paise)}
                        </span>
                        <span className="text-[#475569]">
                          {t('customers.previousBalance')}:{' '}
                          {formatCurrency(preview.current_balance_paise)} →{' '}
                          {t('customers.expectedBalance')}:{' '}
                          <strong>{formatCurrency(preview.projected_balance_paise)}</strong>
                        </span>
                      </div>
                      <div className="mt-2.5 flex gap-2">
                        <Button
                          type="button"
                          size="sm"
                          loading={txBusy}
                          onClick={() => void handleCommitTx()}
                        >
                          {t('customers.confirmAndSave')}
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={txBusy}
                          onClick={() => void handleCancelPreview()}
                        >
                          {t('customers.cancelEntry')}
                        </Button>
                      </div>
                    </div>
                  )}
                </Card>
              )}

              {/* Digital Passbook */}
              <Card className="p-5">
                <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                  <h3 className="text-sm font-semibold text-[#0F172A]">
                    {t('customers.passbookHistory')}
                  </h3>
                  <div className="flex flex-wrap gap-2 text-xs">
                    <select
                      aria-label={t('customers.filterAllTypes')}
                      value={txTypeFilter}
                      onChange={(e) => {
                        setTxTypeFilter(e.target.value as 'all' | 'CREDIT' | 'PAYMENT');
                        setTxPage(1);
                      }}
                      className="min-h-[34px] rounded-lg border border-slate-200 bg-white px-2"
                    >
                      <option value="all">{t('customers.filterAllTypes')}</option>
                      <option value="CREDIT">{t('customers.filterCredits')}</option>
                      <option value="PAYMENT">{t('customers.filterRepayments')}</option>
                    </select>
                    <input
                      type="date"
                      aria-label={t('customers.dateFrom')}
                      value={dateFrom}
                      onChange={(e) => {
                        setDateFrom(e.target.value);
                        setTxPage(1);
                      }}
                      className="min-h-[34px] rounded-lg border border-slate-200 px-2"
                    />
                    <input
                      type="date"
                      aria-label={t('customers.dateTo')}
                      value={dateTo}
                      onChange={(e) => {
                        setDateTo(e.target.value);
                        setTxPage(1);
                      }}
                      className="min-h-[34px] rounded-lg border border-slate-200 px-2"
                    />
                    <input
                      type="search"
                      value={noteQuery}
                      onChange={(e) => {
                        setNoteQuery(e.target.value);
                        setTxPage(1);
                      }}
                      placeholder={t('customers.searchNotePlaceholder')}
                      className="min-h-[34px] rounded-lg border border-slate-200 px-2.5"
                    />
                  </div>
                </div>

                {detail && detail.transactions.length === 0 ? (
                  <div className="py-6 text-center text-xs text-[#64748B]">
                    {t('customers.noTxYet')}
                  </div>
                ) : (
                  <div className="mt-3 divide-y divide-slate-100">
                    {detail?.transactions.map((tx) => (
                      <div key={tx.id} className="flex items-center justify-between gap-3 py-2.5">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <TxTypeBadge txType={tx.tx_type} />
                            {tx.is_reversed && (
                              <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700">
                                {t('customers.reversedBadge')}
                              </span>
                            )}
                            <span className="text-xs font-medium text-[#0F172A]">
                              {tx.note || tx.source}
                            </span>
                            {tx.created_by_name && (
                              <span className="text-[11px] text-[#64748B]">
                                · {tx.created_by_name}
                              </span>
                            )}
                          </div>
                          <div className="mt-0.5 text-[11px] text-[#64748B]">
                            {formatDate(tx.created_at)} · {tx.source}
                          </div>
                        </div>
                        <div className="flex shrink-0 items-center gap-2.5 text-right">
                          <div>
                            <div
                              className={`text-sm font-bold tabular-nums ${
                                tx.tx_type === 'REVERSAL'
                                  ? 'text-slate-700'
                                  : tx.tx_type === 'PAYMENT'
                                    ? 'text-emerald-700'
                                    : 'text-amber-700'
                              }`}
                            >
                              {tx.tx_type === 'PAYMENT' ? '−' : tx.tx_type === 'CREDIT' ? '+' : ''}
                              {formatCurrency(tx.amount_paise)}
                            </div>
                            {tx.running_balance_paise != null && (
                              <div className="text-[11px] text-[#64748B] tabular-nums">
                                {t('customers.runningBalance')}:{' '}
                                {formatCurrency(tx.running_balance_paise)}
                              </div>
                            )}
                          </div>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            loading={txDetailLoading}
                            onClick={() => void openTxDetail(tx.id)}
                          >
                            <FileText className="h-3.5 w-3.5" />
                            {t('customers.txDetails')}
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {txTotalPages > 1 && (
                  <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2.5 text-xs text-[#475569]">
                    <span>
                      {t('customers.pageOf', { page: txPage, totalPages: txTotalPages })}
                    </span>
                    <div className="flex gap-1.5">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={txPage <= 1}
                        onClick={() => setTxPage((p) => Math.max(1, p - 1))}
                      >
                        {t('customers.prevPage')}
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={txPage >= txTotalPages}
                        onClick={() => setTxPage((p) => Math.min(txTotalPages, p + 1))}
                      >
                        {t('customers.nextPage')}
                      </Button>
                    </div>
                  </div>
                )}
              </Card>
            </>
          )}
        </div>
      </div>

      {/* Add Customer Modal */}
      <Modal
        open={showCreate}
        onClose={() => setShowCreate(false)}
        title={t('customers.createModalTitle')}
      >
        <form onSubmit={handleCreateCustomer} className="space-y-3">
          {createDuplicates.length > 0 && (
            <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
              <div className="flex items-center gap-1.5 font-semibold">
                <AlertTriangle className="h-4 w-4 text-amber-600" />
                {t('customers.duplicateWarningTitle')}
              </div>
              <div className="mt-1 text-amber-800">{t('customers.duplicateWarningDesc')}</div>
              <ul className="mt-1.5 space-y-1">
                {createDuplicates.map((d) => (
                  <li key={d.customer_id} className="flex justify-between">
                    <span>
                      {d.name} ({d.phone || t('common.noPhone')})
                    </span>
                    <span className="font-semibold">{formatCurrency(d.balance_paise)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div>
            <label className="block text-xs font-medium text-[#475569]">
              {t('customers.nameLabel')}
            </label>
            <input
              type="text"
              required
              maxLength={120}
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 px-3 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-[#475569]">
              {t('customers.phoneLabel')}
            </label>
            <input
              type="tel"
              maxLength={20}
              value={newPhone}
              onChange={(e) => setNewPhone(e.target.value)}
              className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 px-3 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-[#475569]">
              {t('customers.addressLabel')}
            </label>
            <input
              type="text"
              maxLength={240}
              value={newAddress}
              onChange={(e) => setNewAddress(e.target.value)}
              className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 px-3 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-[#475569]">
              {t('customers.preferredLanguageLabel')}
            </label>
            <select
              value={newLang}
              onChange={(e) => setNewLang(e.target.value as R3SupportedLang)}
              className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 bg-white px-3 text-sm"
            >
              <option value="en-IN">English</option>
              <option value="hi-IN">हिन्दी</option>
              <option value="te-IN">తెలుగు</option>
              <option value="ta-IN">தமிழ்</option>
              <option value="kn-IN">ಕನ್ನಡ</option>
            </select>
          </div>
          {isOwner && (
            <div className="flex flex-wrap gap-4 pt-1 text-xs">
              <label className="inline-flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={newWaConsent}
                  disabled={!newPhone.trim()}
                  onChange={(e) => setNewWaConsent(e.target.checked)}
                />
                {t('customers.whatsappConsent')}
              </label>
              <label className="inline-flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={newSmsConsent}
                  disabled={!newPhone.trim()}
                  onChange={(e) => setNewSmsConsent(e.target.checked)}
                />
                {t('customers.smsConsent')}
              </label>
            </div>
          )}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={() => setShowCreate(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" loading={creating}>
              {t('customers.addCustomer')}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Edit Customer Modal */}
      <Modal
        open={showEdit}
        onClose={() => setShowEdit(false)}
        title={t('customers.editModalTitle')}
      >
        <form onSubmit={handleSaveEdit} className="space-y-3">
          {editDuplicates.length > 0 && (
            <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
              <div className="font-semibold">{t('customers.duplicateWarningTitle')}</div>
              <ul className="mt-1 space-y-0.5">
                {editDuplicates.map((d) => (
                  <li key={d.customer_id}>
                    {d.name} ({d.phone || t('common.noPhone')})
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div>
            <label className="block text-xs font-medium text-[#475569]">
              {t('customers.nameLabel')}
            </label>
            <input
              type="text"
              required
              maxLength={120}
              value={editName}
              onChange={(e) => setEditName(e.target.value)}
              className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 px-3 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-[#475569]">
              {t('customers.phoneLabel')}
            </label>
            <input
              type="tel"
              maxLength={20}
              value={editPhone}
              onChange={(e) => setEditPhone(e.target.value)}
              className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 px-3 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-[#475569]">
              {t('customers.addressLabel')}
            </label>
            <input
              type="text"
              maxLength={240}
              value={editAddress}
              onChange={(e) => setEditAddress(e.target.value)}
              className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 px-3 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-[#475569]">
              {t('customers.preferredLanguageLabel')}
            </label>
            <select
              value={editLang}
              onChange={(e) => setEditLang(e.target.value as R3SupportedLang)}
              className="mt-1 min-h-[40px] w-full rounded-xl border border-slate-200 bg-white px-3 text-sm"
            >
              <option value="en-IN">English</option>
              <option value="hi-IN">हिन्दी</option>
              <option value="te-IN">తెలుగు</option>
              <option value="ta-IN">தமிழ்</option>
              <option value="kn-IN">ಕನ್ನಡ</option>
            </select>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={() => setShowEdit(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" loading={savingEdit}>
              {t('customers.saveChanges')}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Transaction Detail & Printable Receipt Modal */}
      <Modal
        open={txDetail !== null}
        onClose={() => {
          setTxDetail(null);
          setReversalPreview(null);
        }}
        title={t('customers.txDetails')}
      >
        {txDetail && (
          <div className="space-y-3 text-xs">
            <div id="vk-printable-receipt" className="space-y-2.5">
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-[#475569]">{t('customers.receiptReference')}</span>
                <span className="font-mono font-semibold text-[#0F172A]">{txDetail.receipt_reference}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#475569]">{t('customers.nameLabel')}</span>
                <span className="font-semibold text-[#0F172A]">{txDetail.transaction.customer_name}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#475569]">{t('common.amount')}</span>
                <span className="text-sm font-bold text-[#0F172A] tabular-nums">
                  {formatCurrency(txDetail.transaction.amount_paise)}
                </span>
              </div>
              {txDetail.previous_balance_paise != null && (
                <div className="flex items-center justify-between">
                  <span className="text-[#475569]">{t('customers.previousBalance')}</span>
                  <span className="tabular-nums">{formatCurrency(txDetail.previous_balance_paise)}</span>
                </div>
              )}
              {txDetail.balance_after_paise != null && (
                <div className="flex items-center justify-between">
                  <span className="text-[#475569]">{t('customers.balanceAfter')}</span>
                  <span className="font-semibold tabular-nums">
                    {formatCurrency(txDetail.balance_after_paise)}
                  </span>
                </div>
              )}
              <div className="flex items-center justify-between">
                <span className="text-[#475569]">{t('customers.txSource')}</span>
                <span>{txDetail.transaction.source}</span>
              </div>
              {txDetail.transaction.created_by_name && (
                <div className="flex items-center justify-between">
                  <span className="text-[#475569]">{t('customers.createdBy')}</span>
                  <span>{txDetail.transaction.created_by_name}</span>
                </div>
              )}
              <div className="flex items-center justify-between">
                <span className="text-[#475569]">{t('common.date')}</span>
                <span>{formatDate(txDetail.transaction.created_at)}</span>
              </div>
              {txDetail.transaction.note && (
                <div className="pt-1 text-[#475569]">
                  {t('customers.noteLabel')}: <span className="text-[#0F172A]">{txDetail.transaction.note}</span>
                </div>
              )}
              {txDetail.original_tx_id != null && (
                <div className="text-slate-700">
                  {t('customers.originalTxRef')}: #{txDetail.original_tx_id}
                </div>
              )}
              {txDetail.reversed_by_tx_id != null && (
                <div className="font-semibold text-amber-800">
                  {t('customers.alreadyReversed')} ({t('customers.reversedByRef')}: #{txDetail.reversed_by_tx_id})
                </div>
              )}
            </div>

              <div className="rounded-lg bg-emerald-50/70 p-2.5 text-[11px] text-emerald-950">
                {txDetail.receipt_disclaimer}
              </div>
            </div>

            <div className="flex justify-end">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  if (typeof window !== 'undefined' && typeof window.print === 'function') {
                    window.print();
                  }
                }}
              >
                <Printer className="h-3.5 w-3.5" />
                {t('customers.printReceipt')}
              </Button>
            </div>

            {isOwner &&
              !txDetail.is_reversed &&
              txDetail.transaction.tx_type !== 'REVERSAL' &&
              !activeCustomer?.is_archived && (
                <div className="border-t border-slate-200 pt-3 space-y-2.5">
                  <div className="text-[11px] text-[#475569]">{t('customers.correctionGuidance')}</div>
                  {!reversalPreview ? (
                    <form onSubmit={handlePreviewReversal} className="space-y-2">
                      <label className="block font-medium text-[#0F172A]">
                        {t('customers.reversalReasonLabel')}
                      </label>
                      <input
                        type="text"
                        required
                        minLength={3}
                        maxLength={200}
                        value={reversalReason}
                        onChange={(e) => setReversalReason(e.target.value)}
                        placeholder={t('customers.reversalReasonPlaceholder')}
                        className="min-h-[38px] w-full rounded-xl border border-slate-200 px-3 text-xs"
                      />
                      <div className="flex justify-end">
                        <Button type="submit" size="sm" variant="outline" loading={reversalBusy}>
                          <RotateCcw className="h-3.5 w-3.5 text-rose-600" />
                          {t('customers.reverseTx')}
                        </Button>
                      </div>
                    </form>
                  ) : (
                    <div className="rounded-xl border border-rose-200 bg-rose-50/70 p-3 space-y-2">
                      <div className="font-semibold text-rose-950">
                        {t('customers.reversalPreviewTitle')}
                      </div>
                      <div className="text-[#475569]">
                        {t('customers.previousBalance')}:{' '}
                        {formatCurrency(reversalPreview.current_balance_paise)} →{' '}
                        {t('customers.expectedBalance')}:{' '}
                        <strong>{formatCurrency(reversalPreview.projected_balance_paise)}</strong>
                      </div>
                      <div className="flex gap-2">
                        <Button
                          type="button"
                          size="sm"
                          loading={reversalBusy}
                          onClick={() => void handleCommitReversal()}
                        >
                          {t('customers.reversalConfirmLabel')}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={reversalBusy}
                          onClick={() => void handleCancelReversalPreview()}
                        >
                          {t('common.cancel')}
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              )}
          </div>
        )}
      </Modal>

      <ConfirmDialog
        open={confirmArchive}
        onCancel={() => setConfirmArchive(false)}
        onConfirm={() => void handleArchiveConfirmed()}
        title={t('customers.archiveConfirmTitle', { name: activeCustomer?.name ?? '' })}
        description={t('customers.archiveConfirmDesc')}
        confirmLabel={archiving ? t('customers.archiving') : t('customers.archiveCustomer')}
        loading={archiving}
      />

      <ConfirmDialog
        open={confirmRestore}
        onCancel={() => setConfirmRestore(false)}
        onConfirm={() => void handleRestoreConfirmed()}
        title={t('customers.restoreConfirmTitle', { name: activeCustomer?.name ?? '' })}
        description={t('customers.restoreConfirmDesc')}
        confirmLabel={archiving ? t('customers.restoring') : t('customers.restoreCustomer')}
        loading={archiving}
      />
    </div>
  );
}
