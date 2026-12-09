import { useCallback, useEffect, useState } from 'react';
import {
  Archive,
  ArrowDownLeft,
  ArrowUpRight,
  Edit3,
  Plus,
  Search,
  UserPlus,
  Users,
} from 'lucide-react';
import { R3ApiError, r3Api } from '../../services/r3Api';
import { useTranslation } from '../../hooks/useTranslation';
import type {
  R3Customer,
  R3CustomerDetail,
  R3SupportedLang,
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
import { TransactionItem } from '../ui/TransactionItem';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
  userRole: string;
  initialCustomerId?: number | null;
  onDataChanged: () => void;
}

export function R3CustomersTab({
  accessToken,
  shopId,
  shopContextVersion,
  userRole,
  initialCustomerId = null,
  onDataChanged,
}: Props) {
  const { t, formatCurrency, mapError } = useTranslation();
  const isOwner = userRole === 'OWNER';
  const [customers, setCustomers] = useState<R3Customer[]>([]);
  const [query, setQuery] = useState('');
  const [dueOnly, setDueOnly] = useState(false);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(initialCustomerId);
  const [detail, setDetail] = useState<R3CustomerDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Create customer modal
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState('');
  const [newPhone, setNewPhone] = useState('');
  const [newAddress, setNewAddress] = useState('');
  const [newLang, setNewLang] = useState<R3SupportedLang>('en-IN');
  const [creating, setCreating] = useState(false);

  // Edit customer modal
  const [showEdit, setShowEdit] = useState(false);
  const [editName, setEditName] = useState('');
  const [editPhone, setEditPhone] = useState('');
  const [editAddress, setEditAddress] = useState('');
  const [editLang, setEditLang] = useState<R3SupportedLang>('en-IN');
  const [savingEdit, setSavingEdit] = useState(false);

  // Archive confirm dialog
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [archiving, setArchiving] = useState(false);

  // Manual transaction preview -> commit state
  const [txType, setTxType] = useState<R3TxKind>('CREDIT');
  const [amountRupees, setAmountRupees] = useState('');
  const [txNote, setTxNote] = useState('');
  const [preview, setPreview] = useState<R3TransactionPreview | null>(null);
  const [txBusy, setTxBusy] = useState(false);
  const [txMessage, setTxMessage] = useState<string | null>(null);

  const loadCustomers = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const list = await r3Api.listCustomers(
          accessToken,
          { q: query.trim() || undefined, dueOnly, includeArchived },
          signal,
        );
        if (signal?.aborted) return;
        setCustomers(list);
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof R3ApiError ? err.detail : 'Failed to load customers.');
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [accessToken, query, dueOnly, includeArchived],
  );

  const loadDetail = useCallback(
    async (customerId: number, signal?: AbortSignal) => {
      try {
        const res = await r3Api.getCustomerDetail(accessToken, customerId, signal);
        if (signal?.aborted || res.customer.shop_id !== shopId) return;
        setDetail(res);
      } catch (err) {
        if (signal?.aborted) return;
        setError(err instanceof R3ApiError ? err.detail : 'Failed to load customer passbook.');
      }
    },
    [accessToken, shopId],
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

  const handleCreateCustomer = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    setError(null);
    try {
      const created = await r3Api.createCustomer(
        accessToken,
        {
          name: newName,
          phone: newPhone,
          address: newAddress,
          preferred_language: newLang,
        },
        { shopId, shopContextVersion },
      );
      setNewName('');
      setNewPhone('');
      setNewAddress('');
      setShowCreate(false);
      setSelectedId(created.id);
      await loadCustomers();
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to create customer.');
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
    setShowEdit(true);
  };

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail) return;
    setSavingEdit(true);
    setError(null);
    try {
      await r3Api.updateCustomer(
        accessToken,
        detail.customer.id,
        {
          name: editName,
          phone: editPhone,
          address: editAddress,
          preferred_language: editLang,
        },
        { shopId, shopContextVersion },
      );
      setShowEdit(false);
      await Promise.all([loadDetail(detail.customer.id), loadCustomers()]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to update customer.');
    } finally {
      setSavingEdit(false);
    }
  };

  const handlePreviewTx = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail || txBusy) return;
    const amt = Number(amountRupees);
    if (!Number.isFinite(amt) || amt <= 0) {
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
          amount_rupees: amt,
          note: txNote,
          source: 'MANUAL',
        },
        { shopId, shopContextVersion },
      );
      if (res.shop_id === shopId) {
        setPreview(res);
      }
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setTxBusy(false);
    }
  };

  const handleCommitTx = async () => {
    if (!preview || !detail || txBusy) return;
    setTxBusy(true);
    setError(null);
    try {
      const saved = await r3Api.commitTransaction(
        accessToken,
        {
          customer_id: preview.customer_id,
          tx_type: preview.tx_type,
          amount_paise: preview.amount_paise,
          note: txNote,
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
        t('customers.txSaved', {
          type: saved.tx_type === 'PAYMENT' ? t('tx.payment') : t('tx.credit'),
          amount: formatCurrency(saved.amount_paise),
          name: saved.customer_name,
        }),
      );
      await Promise.all([loadDetail(detail.customer.id), loadCustomers()]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setTxBusy(false);
    }
  };

  const handleCancelPreview = async () => {
    if (!preview || txBusy) return;
    setTxBusy(true);
    setError(null);
    try {
      const res = await r3Api.cancelTransaction(
        accessToken,
        {
          client_tx_id: preview.client_tx_id,
          confirmation_token: preview.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      if (res.cancelled) {
        setPreview(null);
        setTxMessage(t('customers.txCancelled'));
      }
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setTxBusy(false);
    }
  };

  const handleConsentToggle = async (
    channel: 'whatsapp_opted_in' | 'sms_opted_in',
    nextValue: boolean,
  ) => {
    if (!detail) return;
    setError(null);
    try {
      await r3Api.updateConsents(
        accessToken,
        detail.customer.id,
        { [channel]: nextValue },
        { shopId, shopContextVersion },
      );
      await Promise.all([loadDetail(detail.customer.id), loadCustomers()]);
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to update consent.');
    }
  };

  const handleArchive = async () => {
    if (!detail) return;
    setArchiving(true);
    setError(null);
    try {
      await r3Api.archiveCustomer(accessToken, detail.customer.id, {
        shopId,
        shopContextVersion,
      });
      setConfirmArchive(false);
      setPreview(null);
      await Promise.all([loadDetail(detail.customer.id), loadCustomers()]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to archive customer.');
    } finally {
      setArchiving(false);
    }
  };

  // Derivable passbook totals from actual loaded transactions
  const totalCreditPaise = detail
    ? detail.transactions
        .filter((t) => t.tx_type === 'CREDIT')
        .reduce((sum, t) => sum + t.amount_paise, 0)
    : 0;
  const totalPaidPaise = detail
    ? detail.transactions
        .filter((t) => t.tx_type === 'PAYMENT')
        .reduce((sum, t) => sum + t.amount_paise, 0)
    : 0;

  return (
    <div className="space-y-5">
      <PageHeader
        title={t('customers.title')}
        subtitle={t('customers.countLabel', { count: customers.length })}
        actions={
          <Button type="button" onClick={() => setShowCreate(true)}>
            <UserPlus className="h-4 w-4" />
            {t('customers.addCustomer')}
          </Button>
        }
      />

      {error && <InlineBanner tone="error" message={error} />}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Directory Column */}
        <div className="space-y-3 lg:col-span-5">
          <Card className="p-3.5">
            <div className="relative">
              <Search className="absolute left-3 top-3 h-4 w-4 text-[#475569]" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t('customers.searchPlaceholder')}
                className="min-h-[40px] w-full rounded-xl border border-slate-200 bg-[#F8FAF9] py-2 pl-9 pr-3 text-xs text-[#0F172A]"
              />
            </div>
            <div className="mt-2.5 flex flex-wrap gap-4 text-xs">
              <label className="inline-flex items-center gap-1.5 font-semibold text-[#0F172A]">
                <input
                  type="checkbox"
                  checked={dueOnly}
                  onChange={(e) => setDueOnly(e.target.checked)}
                />
                {t('customers.dueOnly')}
              </label>
              <label className="inline-flex items-center gap-1.5 font-semibold text-[#0F172A]">
                <input
                  type="checkbox"
                  checked={includeArchived}
                  onChange={(e) => setIncludeArchived(e.target.checked)}
                />
                {t('customers.includeArchived')}
              </label>
            </div>
          </Card>

          {loading ? (
            <div className="space-y-2.5">
              <SkeletonBlock className="h-16" />
              <SkeletonBlock className="h-16" />
              <SkeletonBlock className="h-16" />
            </div>
          ) : error && customers.length === 0 ? (
            <ErrorState message={error} onRetry={() => void loadCustomers()} />
          ) : customers.length === 0 ? (
            <EmptyState
              icon={<Users className="h-6 w-6" />}
              title={t('customers.noCustomersTitle')}
              description={t('customers.noCustomersDesc')}
              action={
                <Button type="button" size="sm" onClick={() => setShowCreate(true)}>
                  <Plus className="h-3.5 w-3.5" />
                  {t('customers.addCustomer')}
                </Button>
              }
            />
          ) : (
            <Card className="overflow-hidden">
              {/* Desktop Table */}
              <div className="hidden md:block">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-100 bg-[#F8FAF9] text-[10px] font-bold uppercase tracking-wider text-[#475569]">
                    <tr>
                      <th className="px-4 py-2.5">{t('nav.customers')}</th>
                      <th className="px-3 py-2.5">{t('common.status')}</th>
                      <th className="px-4 py-2.5 text-right">{t('customers.currentBalance')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {customers.map((c) => {
                      const active = selectedId === c.id;
                      return (
                        <tr
                          key={c.id}
                          onClick={() => {
                            setSelectedId(c.id);
                            setPreview(null);
                            setTxMessage(null);
                          }}
                          className={`cursor-pointer transition ${
                            active ? 'bg-[#D1FAE5]/45' : 'hover:bg-slate-50'
                          }`}
                        >
                          <td className="px-4 py-3">
                            <div className="flex items-center gap-2.5">
                              <Avatar name={c.name} size="sm" />
                              <div className="min-w-0">
                                <div className="truncate font-bold text-[#0F172A]">{c.name}</div>
                                <div className="text-[11px] text-[#475569]">
                                  {c.phone || '—'}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="px-3 py-3">
                            <AccountStatusBadge status={c.is_archived ? 'ARCHIVED' : 'ACTIVE'} />
                          </td>
                          <td
                            className={`px-4 py-3 text-right text-sm font-bold tabular-nums ${
                              c.balance_paise > 0 ? 'text-amber-700' : 'text-[#059669]'
                            }`}
                          >
                            {formatCurrency(c.balance_paise)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Mobile Cards */}
              <ul className="divide-y divide-slate-100 md:hidden">
                {customers.map((c) => (
                  <li key={c.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedId(c.id);
                        setPreview(null);
                        setTxMessage(null);
                      }}
                      className={`flex w-full items-center justify-between gap-3 px-4 py-3.5 text-left ${
                        selectedId === c.id ? 'bg-[#D1FAE5]/45' : 'hover:bg-slate-50'
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <Avatar name={c.name} size="sm" />
                        <div className="min-w-0">
                          <div className="truncate text-sm font-bold text-[#0F172A]">{c.name}</div>
                          <div className="text-[11px] text-[#475569]">
                            {c.phone || '—'} • {c.is_archived ? t('common.archived') : t('common.active')}
                          </div>
                        </div>
                      </div>
                      <span
                        className={`shrink-0 text-sm font-bold tabular-nums ${
                          c.balance_paise > 0 ? 'text-amber-700' : 'text-[#059669]'
                        }`}
                      >
                        {formatCurrency(c.balance_paise)}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </div>

        {/* Digital Passbook Column */}
        <div className="lg:col-span-7">
          {!detail ? (
            <EmptyState
              icon={<Users className="h-6 w-6" />}
              title={t('customers.selectCustomer')}
              description={t('customers.noCustomersDesc')}
            />
          ) : (
            <Card className="space-y-5 p-5 sm:p-6">
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
                <div className="flex items-start gap-3">
                  <Avatar name={detail.customer.name} size="lg" />
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-lg font-semibold text-[#0F172A]">
                        {detail.customer.name}
                      </h2>
                      <AccountStatusBadge
                        status={detail.customer.is_archived ? 'ARCHIVED' : 'ACTIVE'}
                      />
                    </div>
                    <p className="mt-0.5 text-xs text-[#475569]">
                      {detail.customer.phone || '—'} • {detail.customer.preferred_language}
                      {detail.customer.address ? ` • ${detail.customer.address}` : ''}
                    </p>
                    <div className="mt-2 flex flex-wrap gap-2">
                      <Button type="button" variant="outline" size="sm" onClick={openEditModal}>
                        <Edit3 className="h-3.5 w-3.5" />
                        {t('common.edit')}
                      </Button>
                      {isOwner && !detail.customer.is_archived && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setConfirmArchive(true)}
                        >
                          <Archive className="h-3.5 w-3.5" />
                          {t('common.archive')}
                        </Button>
                      )}
                    </div>
                  </div>
                </div>

                <div className="rounded-2xl bg-[#F8FAF9] px-4 py-3 text-right">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-[#475569]">
                    {t('customers.currentBalance')}
                  </div>
                  <div className="mt-0.5 text-2xl font-bold text-amber-700 tabular-nums">
                    {formatCurrency(detail.customer.balance_paise)}
                  </div>
                  <div className="mt-1 flex justify-end gap-3 text-[11px] text-[#475569]">
                    <span>{t('customers.totalCredit')}: {formatCurrency(totalCreditPaise)}</span>
                    <span>{t('customers.totalRepaid')}: {formatCurrency(totalPaidPaise)}</span>
                  </div>
                </div>
              </div>

              {isOwner && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-[#F8FAF9] px-4 py-3 text-xs">
                  <span className="font-bold text-[#0F172A]">{t('customers.consentTitle')}</span>
                  <div className="flex flex-wrap gap-4">
                    <label className="inline-flex items-center gap-1.5 font-semibold text-[#0F172A]">
                      <input
                        type="checkbox"
                        checked={detail.customer.whatsapp_opted_in}
                        onChange={(e) =>
                          void handleConsentToggle('whatsapp_opted_in', e.target.checked)
                        }
                      />
                      {t('customers.whatsappConsent')}
                    </label>
                    <label className="inline-flex items-center gap-1.5 font-semibold text-[#0F172A]">
                      <input
                        type="checkbox"
                        checked={detail.customer.sms_opted_in}
                        onChange={(e) => void handleConsentToggle('sms_opted_in', e.target.checked)}
                      />
                      {t('customers.smsConsent')}
                    </label>
                  </div>
                </div>
              )}

              {txMessage && <InlineBanner tone="success" message={txMessage} />}

              {!detail.customer.is_archived && (
                <form
                  onSubmit={handlePreviewTx}
                  className="space-y-3 rounded-2xl border border-slate-200 bg-[#F8FAF9] p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs font-semibold uppercase tracking-wider text-[#0F172A]">
                      {txType === 'CREDIT' ? t('customers.recordCredit') : t('customers.recordRepayment')}
                    </div>
                    <div className="flex gap-1.5">
                      <button
                        type="button"
                        onClick={() => {
                          setTxType('CREDIT');
                          setPreview(null);
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-bold ${
                          txType === 'CREDIT'
                            ? 'bg-amber-600 text-white'
                            : 'bg-white text-[#475569] ring-1 ring-slate-200'
                        }`}
                      >
                        <ArrowUpRight className="h-3.5 w-3.5" />
                        {t('tx.credit')}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setTxType('PAYMENT');
                          setPreview(null);
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-bold ${
                          txType === 'PAYMENT'
                            ? 'bg-[#059669] text-white'
                            : 'bg-white text-[#475569] ring-1 ring-slate-200'
                        }`}
                      >
                        <ArrowDownLeft className="h-3.5 w-3.5" />
                        {t('tx.payment')}
                      </button>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                    <input
                      type="number"
                      step="0.01"
                      min="1"
                      placeholder={t('customers.amountLabel')}
                      aria-label={t('customers.amountLabel')}
                      value={amountRupees}
                      onChange={(e) => {
                        setAmountRupees(e.target.value);
                        setPreview(null);
                      }}
                      required
                      className="min-h-[42px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
                    />
                    <input
                      type="text"
                      placeholder={t('customers.noteLabel')}
                      aria-label={t('customers.noteLabel')}
                      value={txNote}
                      onChange={(e) => setTxNote(e.target.value)}
                      className="min-h-[42px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
                    />
                  </div>

                  {!preview ? (
                    <Button type="submit" size="sm" loading={txBusy}>
                      {t('customers.previewEntry')}
                    </Button>
                  ) : (
                    <div className="space-y-3 rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-amber-950">
                          {formatCurrency(preview.amount_paise)} • {preview.customer_name}
                        </span>
                        <TxTypeBadge txType={preview.tx_type} />
                      </div>
                      <div className="text-amber-900">
                        {t('customers.expectedBalance')}:{' '}
                        <strong className="tabular-nums">{formatCurrency(preview.projected_balance_paise)}</strong>
                      </div>
                      <div className="flex gap-2">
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
                </form>
              )}

              <div>
                <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-[#475569]">
                  {t('customers.passbookHistory')}
                </h3>
                {detail.transactions.length === 0 ? (
                  <p className="py-6 text-center text-xs text-[#475569]">
                    {t('customers.noTxYet')}
                  </p>
                ) : (
                  <ul className="divide-y divide-slate-100">
                    {detail.transactions.map((tx) => (
                      <TransactionItem key={tx.id} tx={tx} showCustomerName={false} />
                    ))}
                  </ul>
                )}
              </div>
            </Card>
          )}
        </div>
      </div>

      {/* Add Customer Modal */}
      <Modal open={showCreate} title={t('customers.createModalTitle')} onClose={() => setShowCreate(false)}>
        <form onSubmit={handleCreateCustomer} className="space-y-3.5">
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">{t('customers.nameLabel')}</label>
            <input
              type="text"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              required
              placeholder="e.g. Suresh Sharma"
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">
              {t('customers.phoneLabel')}
            </label>
            <input
              type="tel"
              value={newPhone}
              onChange={(e) => setNewPhone(e.target.value)}
              placeholder={t('auth.phonePlaceholder')}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">
              {t('customers.addressLabel')}
            </label>
            <input
              type="text"
              value={newAddress}
              onChange={(e) => setNewAddress(e.target.value)}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">
              {t('customers.preferredLanguageLabel')}
            </label>
            <select
              value={newLang}
              onChange={(e) => setNewLang(e.target.value as R3SupportedLang)}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            >
              <option value="en-IN">English (India)</option>
              <option value="hi-IN">हिन्दी</option>
              <option value="te-IN">తెలుగు</option>
              <option value="kn-IN">ಕನ್ನಡ</option>
              <option value="ta-IN">தமிழ்</option>
            </select>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" size="sm" onClick={() => setShowCreate(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" size="sm" loading={creating}>
              {t('common.save')}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Edit Customer Modal */}
      <Modal open={showEdit} title={t('customers.editModalTitle')} onClose={() => setShowEdit(false)}>
        <form onSubmit={handleSaveEdit} className="space-y-3.5">
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">{t('customers.nameLabel')}</label>
            <input
              type="text"
              value={editName}
              onChange={(e) => setEditName(e.target.value)}
              required
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">
              {t('customers.phoneLabel')}
            </label>
            <input
              type="tel"
              value={editPhone}
              onChange={(e) => setEditPhone(e.target.value)}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">
              {t('customers.addressLabel')}
            </label>
            <input
              type="text"
              value={editAddress}
              onChange={(e) => setEditAddress(e.target.value)}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">
              {t('customers.preferredLanguageLabel')}
            </label>
            <select
              value={editLang}
              onChange={(e) => setEditLang(e.target.value as R3SupportedLang)}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            >
              <option value="en-IN">English (India)</option>
              <option value="hi-IN">हिन्दी</option>
              <option value="te-IN">తెలుగు</option>
              <option value="kn-IN">ಕನ್ನಡ</option>
              <option value="ta-IN">தமிழ்</option>
            </select>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" size="sm" onClick={() => setShowEdit(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" size="sm" loading={savingEdit}>
              {t('customers.saveChanges')}
            </Button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={confirmArchive}
        title={t('customers.archiveConfirmTitle', { name: detail?.customer.name ?? '' })}
        description={t('customers.archiveConfirmDesc')}
        confirmLabel={t('customers.archiveCustomer')}
        danger
        loading={archiving}
        onConfirm={() => void handleArchive()}
        onCancel={() => setConfirmArchive(false)}
      />
    </div>
  );
}
