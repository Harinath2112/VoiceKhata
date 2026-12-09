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
import { formatPaiseInr } from '../../utils/format';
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
      setError('Enter a valid amount greater than zero.');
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
      setError(err instanceof R3ApiError ? err.detail : 'Failed to preview transaction.');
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
      setTxMessage(`${saved.tx_type} of ${saved.amount_display} recorded.`);
      await Promise.all([loadDetail(detail.customer.id), loadCustomers()]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to commit transaction.');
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
        setTxMessage('Pending transaction cancelled.');
      }
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to cancel pending transaction.');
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
        title="Customers & Passbook"
        subtitle={`${customers.length} customer(s) shown in current filter`}
        actions={
          <Button type="button" onClick={() => setShowCreate(true)}>
            <UserPlus className="h-4 w-4" />
            Add Customer
          </Button>
        }
      />

      {error && <InlineBanner tone="error" message={error} />}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Directory Column */}
        <div className="space-y-3 lg:col-span-5">
          <Card className="p-3.5">
            <div className="relative">
              <Search className="absolute left-3 top-3 h-4 w-4 text-[#64748B]" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search by name or phone..."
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
                Due only
              </label>
              <label className="inline-flex items-center gap-1.5 font-semibold text-[#0F172A]">
                <input
                  type="checkbox"
                  checked={includeArchived}
                  onChange={(e) => setIncludeArchived(e.target.checked)}
                />
                Include archived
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
              title="No customers found"
              description="Try clearing your search filter or add a new customer to start their passbook."
              action={
                <Button type="button" size="sm" onClick={() => setShowCreate(true)}>
                  <Plus className="h-3.5 w-3.5" />
                  Add Customer
                </Button>
              }
            />
          ) : (
            <Card className="overflow-hidden">
              {/* Desktop Table */}
              <div className="hidden md:block">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-100 bg-[#F8FAF9] text-[10px] font-bold uppercase tracking-wider text-[#64748B]">
                    <tr>
                      <th className="px-4 py-2.5">Customer</th>
                      <th className="px-3 py-2.5">Status</th>
                      <th className="px-4 py-2.5 text-right">Balance</th>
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
                                <div className="text-[11px] text-[#64748B]">
                                  {c.phone || 'No phone'}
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
                            {c.balance_display}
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
                          <div className="text-[11px] text-[#64748B]">
                            {c.phone || 'No phone'} • {c.is_archived ? 'Archived' : 'Active'}
                          </div>
                        </div>
                      </div>
                      <span
                        className={`shrink-0 text-sm font-bold tabular-nums ${
                          c.balance_paise > 0 ? 'text-amber-700' : 'text-[#059669]'
                        }`}
                      >
                        {c.balance_display}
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
              title="Select a customer passbook"
              description="Choose a customer from the directory to view their balance, timeline, consents, and record credit or repayments."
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
                    <p className="mt-0.5 text-xs text-[#64748B]">
                      {detail.customer.phone || 'No phone'} • {detail.customer.preferred_language}
                      {detail.customer.address ? ` • ${detail.customer.address}` : ''}
                    </p>
                    <div className="mt-2 flex flex-wrap gap-2">
                      <Button type="button" variant="outline" size="sm" onClick={openEditModal}>
                        <Edit3 className="h-3.5 w-3.5" />
                        Edit
                      </Button>
                      {isOwner && !detail.customer.is_archived && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setConfirmArchive(true)}
                        >
                          <Archive className="h-3.5 w-3.5" />
                          Archive
                        </Button>
                      )}
                    </div>
                  </div>
                </div>

                <div className="rounded-2xl bg-[#F8FAF9] px-4 py-3 text-right">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-[#64748B]">
                    Outstanding Balance
                  </div>
                  <div className="mt-0.5 text-2xl font-bold text-amber-700 tabular-nums">
                    {detail.customer.balance_display}
                  </div>
                  <div className="mt-1 flex justify-end gap-3 text-[11px] text-[#64748B]">
                    <span>Credit: {formatPaiseInr(totalCreditPaise)}</span>
                    <span>Paid: {formatPaiseInr(totalPaidPaise)}</span>
                  </div>
                </div>
              </div>

              {isOwner && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-[#F8FAF9] px-4 py-3 text-xs">
                  <span className="font-bold text-[#0F172A]">Reminder Consents</span>
                  <div className="flex flex-wrap gap-4">
                    <label className="inline-flex items-center gap-1.5 font-semibold text-[#0F172A]">
                      <input
                        type="checkbox"
                        checked={detail.customer.whatsapp_opted_in}
                        onChange={(e) =>
                          void handleConsentToggle('whatsapp_opted_in', e.target.checked)
                        }
                      />
                      WhatsApp
                    </label>
                    <label className="inline-flex items-center gap-1.5 font-semibold text-[#0F172A]">
                      <input
                        type="checkbox"
                        checked={detail.customer.sms_opted_in}
                        onChange={(e) => void handleConsentToggle('sms_opted_in', e.target.checked)}
                      />
                      SMS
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
                      Record Credit or Repayment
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
                            : 'bg-white text-[#64748B] ring-1 ring-slate-200'
                        }`}
                      >
                        <ArrowUpRight className="h-3.5 w-3.5" />
                        Credit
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
                            : 'bg-white text-[#64748B] ring-1 ring-slate-200'
                        }`}
                      >
                        <ArrowDownLeft className="h-3.5 w-3.5" />
                        Repayment
                      </button>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                    <input
                      type="number"
                      step="0.01"
                      min="1"
                      placeholder="Amount (₹)"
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
                      placeholder="Note (optional)"
                      value={txNote}
                      onChange={(e) => setTxNote(e.target.value)}
                      className="min-h-[42px] rounded-xl border border-slate-300 bg-white px-3 text-sm"
                    />
                  </div>

                  {!preview ? (
                    <Button type="submit" size="sm" loading={txBusy}>
                      Preview Transaction
                    </Button>
                  ) : (
                    <div className="space-y-3 rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-amber-950">
                          Confirm {preview.amount_display} for {preview.customer_name}
                        </span>
                        <TxTypeBadge txType={preview.tx_type} />
                      </div>
                      <div className="text-amber-900">
                        Resulting Balance:{' '}
                        <strong className="tabular-nums">{preview.projected_balance_display}</strong>
                      </div>
                      <div className="flex gap-2">
                        <Button
                          type="button"
                          size="sm"
                          loading={txBusy}
                          onClick={() => void handleCommitTx()}
                        >
                          Confirm & Save
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={txBusy}
                          onClick={() => void handleCancelPreview()}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  )}
                </form>
              )}

              <div>
                <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-[#64748B]">
                  Passbook Timeline
                </h3>
                {detail.transactions.length === 0 ? (
                  <p className="py-6 text-center text-xs text-[#64748B]">
                    No transactions recorded yet for this customer.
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
      <Modal open={showCreate} title="Add New Customer" onClose={() => setShowCreate(false)}>
        <form onSubmit={handleCreateCustomer} className="space-y-3.5">
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">Customer Name *</label>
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
              Mobile Number (optional)
            </label>
            <input
              type="tel"
              value={newPhone}
              onChange={(e) => setNewPhone(e.target.value)}
              placeholder="10-digit Indian mobile"
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">
              Address (optional)
            </label>
            <input
              type="text"
              value={newAddress}
              onChange={(e) => setNewAddress(e.target.value)}
              placeholder="Area or street"
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">
              Preferred Language
            </label>
            <select
              value={newLang}
              onChange={(e) => setNewLang(e.target.value as R3SupportedLang)}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            >
              <option value="en-IN">English (India)</option>
              <option value="hi-IN">Hindi</option>
              <option value="te-IN">Telugu</option>
              <option value="kn-IN">Kannada</option>
              <option value="ta-IN">Tamil</option>
            </select>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" size="sm" onClick={() => setShowCreate(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" loading={creating}>
              Save Customer
            </Button>
          </div>
        </form>
      </Modal>

      {/* Edit Customer Modal */}
      <Modal open={showEdit} title="Edit Customer" onClose={() => setShowEdit(false)}>
        <form onSubmit={handleSaveEdit} className="space-y-3.5">
          <div>
            <label className="mb-1 block text-xs font-bold text-[#0F172A]">Customer Name *</label>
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
              Mobile Number (optional)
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
              Address (optional)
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
              Preferred Language
            </label>
            <select
              value={editLang}
              onChange={(e) => setEditLang(e.target.value as R3SupportedLang)}
              className="min-h-[42px] w-full rounded-xl border border-slate-300 px-3 text-sm"
            >
              <option value="en-IN">English (India)</option>
              <option value="hi-IN">Hindi</option>
              <option value="te-IN">Telugu</option>
              <option value="kn-IN">Kannada</option>
              <option value="ta-IN">Tamil</option>
            </select>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" size="sm" onClick={() => setShowEdit(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" loading={savingEdit}>
              Save Changes
            </Button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={confirmArchive}
        title="Archive Customer?"
        description="Archiving hides this customer from active lists and blocks new transactions, while preserving their complete passbook history and outstanding balance."
        confirmLabel="Archive Customer"
        danger
        loading={archiving}
        onConfirm={() => void handleArchive()}
        onCancel={() => setConfirmArchive(false)}
      />
    </div>
  );
}
