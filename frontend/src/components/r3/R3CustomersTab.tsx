import { useCallback, useEffect, useState } from 'react';
import {
  Archive,
  CheckCircle2,
  Plus,
  Search,
  UserPlus,
  X,
} from 'lucide-react';
import { R3ApiError, r3Api } from '../../services/r3Api';
import type {
  R3Customer,
  R3CustomerDetail,
  R3SupportedLang,
  R3TransactionPreview,
  R3TxKind,
} from '../../types/r3';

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

  // Create customer form
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState('');
  const [newPhone, setNewPhone] = useState('');
  const [newAddress, setNewAddress] = useState('');
  const [newLang, setNewLang] = useState<R3SupportedLang>('en-IN');
  const [creating, setCreating] = useState(false);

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
        setError(err instanceof R3ApiError ? err.detail : 'Failed to load customer detail.');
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

  const handlePreviewTx = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail) return;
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
    if (!preview || !detail) return;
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
        {
          [channel]: nextValue,
        },
        { shopId, shopContextVersion },
      );
      await Promise.all([loadDetail(detail.customer.id), loadCustomers()]);
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to update consent.');
    }
  };

  const handleArchive = async () => {
    if (!detail) return;
    setError(null);
    try {
      await r3Api.archiveCustomer(accessToken, detail.customer.id, {
        shopId,
        shopContextVersion,
      });
      setPreview(null);
      await Promise.all([loadDetail(detail.customer.id), loadCustomers()]);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to archive customer.');
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-extrabold text-stone-900">Customers</h1>
          <p className="text-xs text-stone-500">
            Shop-isolated customer directory, consents, and ledger history.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setShowCreate((prev) => !prev)}
          className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-emerald-800 px-3.5 text-xs font-bold text-white hover:bg-emerald-900"
        >
          <UserPlus className="h-4 w-4" />
          Add Customer
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-800">
          {error}
        </div>
      )}

      {showCreate && (
        <form
          onSubmit={handleCreateCustomer}
          className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm"
        >
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-extrabold text-stone-900">New Customer</h2>
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="text-stone-400 hover:text-stone-700"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <input
              type="text"
              placeholder="Customer name *"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              required
              className="rounded-xl border border-stone-300 px-3 py-2 text-sm"
            />
            <input
              type="tel"
              placeholder="Mobile number (optional)"
              value={newPhone}
              onChange={(e) => setNewPhone(e.target.value)}
              className="rounded-xl border border-stone-300 px-3 py-2 text-sm"
            />
            <input
              type="text"
              placeholder="Address (optional)"
              value={newAddress}
              onChange={(e) => setNewAddress(e.target.value)}
              className="rounded-xl border border-stone-300 px-3 py-2 text-sm"
            />
            <select
              value={newLang}
              onChange={(e) => setNewLang(e.target.value as R3SupportedLang)}
              className="rounded-xl border border-stone-300 px-3 py-2 text-sm"
            >
              <option value="en-IN">English (India)</option>
              <option value="hi-IN">Hindi</option>
              <option value="te-IN">Telugu</option>
              <option value="kn-IN">Kannada</option>
              <option value="ta-IN">Tamil</option>
            </select>
          </div>
          <div className="mt-3 flex justify-end">
            <button
              type="submit"
              disabled={creating}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl bg-emerald-800 px-4 text-xs font-bold text-white hover:bg-emerald-900 disabled:opacity-60"
            >
              <Plus className="h-3.5 w-3.5" />
              {creating ? 'Creating...' : 'Save Customer'}
            </button>
          </div>
        </form>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-5">
        <div className="space-y-3 lg:col-span-2">
          <div className="rounded-2xl border border-stone-200 bg-white p-3 shadow-sm">
            <div className="relative">
              <Search className="absolute left-3 top-2.5 h-4 w-4 text-stone-400" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search by name or phone..."
                className="w-full rounded-xl border border-stone-200 py-2 pl-9 pr-3 text-xs"
              />
            </div>
            <div className="mt-2.5 flex flex-wrap gap-3 text-xs">
              <label className="inline-flex items-center gap-1.5 font-semibold text-stone-700">
                <input
                  type="checkbox"
                  checked={dueOnly}
                  onChange={(e) => setDueOnly(e.target.checked)}
                />
                Due only
              </label>
              <label className="inline-flex items-center gap-1.5 font-semibold text-stone-700">
                <input
                  type="checkbox"
                  checked={includeArchived}
                  onChange={(e) => setIncludeArchived(e.target.checked)}
                />
                Include archived
              </label>
            </div>
          </div>

          <div className="rounded-2xl border border-stone-200 bg-white shadow-sm">
            {loading ? (
              <p className="p-6 text-center text-xs text-stone-500">Loading customers...</p>
            ) : customers.length === 0 ? (
              <p className="p-6 text-center text-xs text-stone-500">No customers found.</p>
            ) : (
              <ul className="divide-y divide-stone-100">
                {customers.map((c) => (
                  <li key={c.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedId(c.id);
                        setPreview(null);
                        setTxMessage(null);
                      }}
                      className={`flex w-full items-center justify-between px-4 py-3 text-left transition ${
                        selectedId === c.id ? 'bg-emerald-50' : 'hover:bg-stone-50'
                      }`}
                    >
                      <div>
                        <div className="text-sm font-bold text-stone-900">
                          {c.name}
                          {c.is_archived && (
                            <span className="ml-2 rounded bg-stone-200 px-1.5 py-0.5 text-[10px] font-bold text-stone-600">
                              Archived
                            </span>
                          )}
                        </div>
                        <div className="text-[11px] text-stone-500">
                          {c.phone || 'No phone'} • {c.preferred_language}
                        </div>
                      </div>
                      <span
                        className={`text-sm font-black ${
                          c.balance_paise > 0 ? 'text-amber-700' : 'text-emerald-700'
                        }`}
                      >
                        {c.balance_display}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>

        <div className="lg:col-span-3">
          {!detail ? (
            <div className="rounded-2xl border border-dashed border-stone-300 bg-white p-10 text-center text-xs text-stone-500">
              Select a customer to view balance, consents, and record credit or repayments.
            </div>
          ) : (
            <div className="space-y-4 rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-stone-100 pb-4">
                <div>
                  <h2 className="text-lg font-extrabold text-stone-900">{detail.customer.name}</h2>
                  <p className="text-xs text-stone-500">
                    {detail.customer.phone || 'No phone'} • {detail.customer.preferred_language}
                    {detail.customer.address ? ` • ${detail.customer.address}` : ''}
                  </p>
                </div>
                <div className="text-right">
                  <div className="text-[11px] font-bold uppercase text-stone-400">
                    Outstanding Balance
                  </div>
                  <div className="text-2xl font-black text-amber-700">
                    {detail.customer.balance_display}
                  </div>
                </div>
              </div>

              {isOwner && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-stone-50 p-3 text-xs">
                  <div className="flex flex-wrap gap-4">
                    <label className="inline-flex items-center gap-1.5 font-semibold text-stone-700">
                      <input
                        type="checkbox"
                        checked={detail.customer.whatsapp_opted_in}
                        onChange={(e) =>
                          void handleConsentToggle('whatsapp_opted_in', e.target.checked)
                        }
                      />
                      WhatsApp Consent
                    </label>
                    <label className="inline-flex items-center gap-1.5 font-semibold text-stone-700">
                      <input
                        type="checkbox"
                        checked={detail.customer.sms_opted_in}
                        onChange={(e) => void handleConsentToggle('sms_opted_in', e.target.checked)}
                      />
                      SMS Consent
                    </label>
                  </div>
                  {!detail.customer.is_archived && (
                    <button
                      type="button"
                      onClick={() => void handleArchive()}
                      className="inline-flex items-center gap-1 rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-[11px] font-bold text-stone-700 hover:bg-stone-100"
                    >
                      <Archive className="h-3.5 w-3.5" />
                      Archive
                    </button>
                  )}
                </div>
              )}

              {txMessage && (
                <div className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-semibold text-emerald-800">
                  <CheckCircle2 className="h-4 w-4" />
                  {txMessage}
                </div>
              )}

              {!detail.customer.is_archived && (
                <form
                  onSubmit={handlePreviewTx}
                  className="space-y-3 rounded-xl border border-stone-200 p-3.5"
                >
                  <div className="text-xs font-extrabold text-stone-800">
                    Record Credit / Repayment
                  </div>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                    <select
                      value={txType}
                      onChange={(e) => {
                        setTxType(e.target.value as R3TxKind);
                        setPreview(null);
                      }}
                      className="rounded-xl border border-stone-300 px-3 py-2 text-xs font-bold"
                    >
                      <option value="CREDIT">Credit (+)</option>
                      <option value="PAYMENT">Repayment (-)</option>
                    </select>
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
                      className="rounded-xl border border-stone-300 px-3 py-2 text-xs"
                    />
                    <input
                      type="text"
                      placeholder="Note (optional)"
                      value={txNote}
                      onChange={(e) => setTxNote(e.target.value)}
                      className="rounded-xl border border-stone-300 px-3 py-2 text-xs"
                    />
                  </div>
                  {!preview ? (
                    <button
                      type="submit"
                      disabled={txBusy}
                      className="rounded-xl bg-stone-900 px-4 py-2 text-xs font-bold text-white hover:bg-stone-800 disabled:opacity-60"
                    >
                      {txBusy ? 'Preparing...' : 'Preview Transaction'}
                    </button>
                  ) : (
                    <div className="space-y-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs">
                      <div className="font-bold text-amber-950">
                        Confirm {preview.tx_type} of {preview.amount_display} for{' '}
                        {preview.customer_name}
                      </div>
                      <div className="text-amber-900">
                        Projected Balance: <strong>{preview.projected_balance_display}</strong>
                      </div>
                      <div className="flex gap-2">
                        <button
                          type="button"
                          disabled={txBusy}
                          onClick={() => void handleCommitTx()}
                          className="rounded-lg bg-emerald-800 px-3.5 py-1.5 font-bold text-white hover:bg-emerald-900 disabled:opacity-60"
                        >
                          {txBusy ? 'Saving...' : 'Confirm & Save'}
                        </button>
                        <button
                          type="button"
                          disabled={txBusy}
                          onClick={async () => {
                            if (!preview) return;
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
                              setError(
                                err instanceof R3ApiError
                                  ? err.detail
                                  : 'Failed to cancel pending transaction.',
                              );
                            } finally {
                              setTxBusy(false);
                            }
                          }}
                          className="rounded-lg border border-stone-300 bg-white px-3 py-1.5 font-bold text-stone-700 disabled:opacity-60"
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}
                </form>
              )}

              <div>
                <h3 className="mb-2 text-xs font-extrabold uppercase tracking-wider text-stone-500">
                  Transaction History
                </h3>
                {detail.transactions.length === 0 ? (
                  <p className="py-4 text-xs text-stone-500">No transactions yet.</p>
                ) : (
                  <ul className="divide-y divide-stone-100">
                    {detail.transactions.map((tx) => (
                      <li key={tx.id} className="flex items-center justify-between py-2 text-xs">
                        <div>
                          <div className="font-bold text-stone-900">
                            {tx.tx_type} • {tx.source}
                          </div>
                          <div className="text-[11px] text-stone-500">
                            {new Date(tx.created_at).toLocaleString()}
                            {tx.created_by_name ? ` • By ${tx.created_by_name}` : ''}
                            {tx.note ? ` • ${tx.note}` : ''}
                          </div>
                        </div>
                        <span
                          className={`font-black ${
                            tx.tx_type === 'PAYMENT' ? 'text-emerald-700' : 'text-amber-700'
                          }`}
                        >
                          {tx.tx_type === 'PAYMENT' ? '-' : '+'}
                          {tx.amount_display}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
