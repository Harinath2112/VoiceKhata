import { useCallback, useEffect, useState } from 'react';
import {
  ArrowDownLeft,
  ArrowLeft,
  ArrowUpRight,
  Bell,
  BellOff,
  Edit2,
  Phone,
  Plus,
  Search,
  Trash2,
  UserPlus,
  X,
} from 'lucide-react';
import { api, ApiError } from '../services/api';
import type {
  CustomerDetailOut,
  CustomerOut,
  SupportedLanguage,
  TransactionType,
} from '../types/api';
import {
  LANGUAGE_OPTIONS,
  formatRelativeDateTime,
  generateClientTxId,
  getLanguageLabel,
} from '../utils/format';

interface CustomersViewProps {
  customers: CustomerOut[];
  loading: boolean;
  error: string | null;
  selectedCustomerId: number | null;
  defaultLanguage: SupportedLanguage;
  openAddTrigger?: number;
  onSelectCustomer: (id: number | null) => void;
  onRefreshAll: () => Promise<void>;
}

export function CustomersView({
  customers,
  loading,
  error,
  selectedCustomerId,
  defaultLanguage,
  openAddTrigger = 0,
  onSelectCustomer,
  onRefreshAll,
}: CustomersViewProps) {
  const [search, setSearch] = useState('');
  const [dueOnly, setDueOnly] = useState(false);

  // Add Customer modal state
  const [showAddModal, setShowAddModal] = useState(false);
  const [newName, setNewName] = useState('');
  const [newPhone, setNewPhone] = useState('');
  const [newLang, setNewLang] = useState<string>(defaultLanguage);
  const [newConsent, setNewConsent] = useState(true);
  const [newNotes, setNewNotes] = useState('');
  const [createError, setCreateError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  // Customer Detail / Passbook state
  const [detail, setDetail] = useState<CustomerDetailOut | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // Edit profile state inside passbook
  const [editingProfile, setEditingProfile] = useState(false);
  const [editName, setEditName] = useState('');
  const [editPhone, setEditPhone] = useState('');
  const [editLang, setEditLang] = useState('en-IN');
  const [editConsent, setEditConsent] = useState(true);
  const [editNotes, setEditNotes] = useState('');
  const [savingProfile, setSavingProfile] = useState(false);

  // Quick manual entry inside passbook
  const [txType, setTxType] = useState<TransactionType>('CREDIT');
  const [txAmount, setTxAmount] = useState('');
  const [txNote, setTxNote] = useState('');
  const [txSubmitting, setTxSubmitting] = useState(false);
  const [txError, setTxError] = useState<string | null>(null);
  const [clientTxId, setClientTxId] = useState<string>(() => generateClientTxId('mtx'));

  const [togglingConsentId, setTogglingConsentId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deletingCustomer, setDeletingCustomer] = useState(false);

  const openAddCustomerModal = useCallback(() => {
    setNewLang(defaultLanguage);
    setCreateError(null);
    setShowAddModal(true);
  }, [defaultLanguage]);

  useEffect(() => {
    if (openAddTrigger > 0) {
      openAddCustomerModal();
    }
  }, [openAddTrigger, openAddCustomerModal]);

  const loadDetail = useCallback(async (customerId: number) => {
    setDetailLoading(true);
    setDetailError(null);
    try {
      const data = await api.getCustomerDetail(customerId);
      setDetail(data);
    } catch (err) {
      setDetailError(err instanceof ApiError ? err.detail : 'Could not load customer passbook.');
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedCustomerId !== null) {
      setEditingProfile(false);
      setConfirmingDelete(false);
      setActionError(null);
      setTxError(null);
      setTxAmount('');
      setTxNote('');
      setClientTxId(generateClientTxId('mtx'));
      void loadDetail(selectedCustomerId);
    } else {
      setDetail(null);
    }
  }, [selectedCustomerId, loadDetail]);

  const handleDeleteCustomer = async () => {
    if (!detail) return;
    setDeletingCustomer(true);
    setActionError(null);
    try {
      await api.deleteCustomer(detail.customer.id);
      setConfirmingDelete(false);
      onSelectCustomer(null);
      await onRefreshAll();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : 'Failed to remove customer.');
    } finally {
      setDeletingCustomer(false);
    }
  };

  const handleToggleConsent = async (cust: CustomerOut) => {
    setTogglingConsentId(cust.id);
    setActionError(null);
    try {
      await api.updateCustomer(cust.id, { reminder_consent: !cust.reminder_consent });
      await onRefreshAll();
      if (selectedCustomerId === cust.id) {
        await loadDetail(cust.id);
      }
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : 'Failed to update reminder consent.');
    } finally {
      setTogglingConsentId(null);
    }
  };

  const handleCreateCustomer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) {
      setCreateError('Customer name is required.');
      return;
    }
    setCreating(true);
    setCreateError(null);
    try {
      const created = await api.createCustomer({
        name: newName.trim(),
        phone: newPhone.trim() || null,
        preferred_language: newLang,
        reminder_consent: newConsent,
        notes: newNotes.trim(),
      });
      setShowAddModal(false);
      setNewName('');
      setNewPhone('');
      setNewNotes('');
      setNewConsent(true);
      await onRefreshAll();
      onSelectCustomer(created.id);
    } catch (err) {
      setCreateError(err instanceof ApiError ? err.detail : 'Failed to create customer.');
    } finally {
      setCreating(false);
    }
  };

  const startEditingProfile = () => {
    if (!detail) return;
    setEditName(detail.customer.name);
    setEditPhone(detail.customer.phone ?? '');
    setEditLang(detail.customer.preferred_language);
    setEditConsent(detail.customer.reminder_consent);
    setEditNotes(detail.customer.notes);
    setEditingProfile(true);
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail || !editName.trim()) return;
    setSavingProfile(true);
    setActionError(null);
    try {
      await api.updateCustomer(detail.customer.id, {
        name: editName.trim(),
        phone: editPhone.trim(),
        preferred_language: editLang,
        reminder_consent: editConsent,
        notes: editNotes.trim(),
      });
      setEditingProfile(false);
      await Promise.all([onRefreshAll(), loadDetail(detail.customer.id)]);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : 'Failed to update customer profile.');
    } finally {
      setSavingProfile(false);
    }
  };

  const handleQuickTransaction = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail) return;
    if (!txAmount.trim() || Number(txAmount) <= 0 || Number.isNaN(Number(txAmount))) {
      setTxError('Enter a valid amount greater than ₹0.');
      return;
    }

    setTxSubmitting(true);
    setTxError(null);
    try {
      await api.commitTransaction({
        client_tx_id: clientTxId,
        customer_id: detail.customer.id,
        tx_type: txType,
        amount_rupees: txAmount.trim(),
        note: txNote.trim(),
        source: 'manual',
      });
      setTxAmount('');
      setTxNote('');
      setClientTxId(generateClientTxId('mtx'));
      await Promise.all([onRefreshAll(), loadDetail(detail.customer.id)]);
    } catch (err) {
      setTxError(err instanceof ApiError ? err.detail : 'Failed to record entry.');
    } finally {
      setTxSubmitting(false);
    }
  };

  // PASSBOOK DETAIL VIEW
  if (selectedCustomerId !== null) {
    return (
      <div className="space-y-4">
        <button
          type="button"
          onClick={() => onSelectCustomer(null)}
          className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-stone-300 bg-white px-4 text-sm font-semibold text-stone-800 hover:bg-stone-100"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>Back to All Customers</span>
        </button>

        {detailLoading && !detail && (
          <div className="h-52 animate-pulse rounded-2xl bg-stone-200" />
        )}

        {detailError && !detail && (
          <div className="rounded-2xl border border-red-300 bg-red-50 p-5 text-center">
            <p className="text-sm font-semibold text-red-900">{detailError}</p>
            <button
              type="button"
              onClick={() => void loadDetail(selectedCustomerId)}
              className="mt-3 min-h-[44px] rounded-xl bg-red-700 px-4 text-xs font-bold text-white"
            >
              Retry
            </button>
          </div>
        )}

        {actionError && (
          <div className="rounded-2xl border border-red-300 bg-red-50 p-3.5 text-xs font-semibold text-red-900">
            {actionError}
          </div>
        )}

        {detail && (
          <>
            {/* Customer Summary Card */}
            <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm sm:p-6">
              {editingProfile ? (
                <form onSubmit={handleSaveProfile} className="space-y-3">
                  <div className="flex items-center justify-between">
                    <h3 className="text-base font-bold text-stone-900">Edit Customer Profile</h3>
                    <button
                      type="button"
                      onClick={() => setEditingProfile(false)}
                      className="min-h-[36px] rounded-lg px-2 text-xs font-semibold text-stone-600 hover:bg-stone-100"
                    >
                      Cancel
                    </button>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label className="block text-xs font-semibold text-stone-700">Name</label>
                      <input
                        type="text"
                        value={editName}
                        onChange={(e) => setEditName(e.target.value)}
                        required
                        className="mt-1 min-h-[44px] w-full rounded-xl border border-stone-300 px-3 text-sm"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-stone-700">
                        Phone (optional)
                      </label>
                      <input
                        type="tel"
                        value={editPhone}
                        onChange={(e) => setEditPhone(e.target.value)}
                        className="mt-1 min-h-[44px] w-full rounded-xl border border-stone-300 px-3 text-sm"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-stone-700">
                        Preferred Language
                      </label>
                      <select
                        value={editLang}
                        onChange={(e) => setEditLang(e.target.value)}
                        className="mt-1 min-h-[44px] w-full rounded-xl border border-stone-300 bg-white px-3 text-sm"
                      >
                        {LANGUAGE_OPTIONS.map((opt) => (
                          <option key={opt.code} value={opt.code}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-stone-700">Notes</label>
                      <input
                        type="text"
                        value={editNotes}
                        onChange={(e) => setEditNotes(e.target.value)}
                        className="mt-1 min-h-[44px] w-full rounded-xl border border-stone-300 px-3 text-sm"
                      />
                    </div>
                  </div>
                  <label className="flex min-h-[44px] cursor-pointer items-center gap-2.5 text-sm font-medium text-stone-800">
                    <input
                      type="checkbox"
                      checked={editConsent}
                      onChange={(e) => setEditConsent(e.target.checked)}
                      className="h-5 w-5 rounded border-stone-300 text-emerald-700"
                    />
                    <span>Customer consented to monthly payment reminders</span>
                  </label>
                  <button
                    type="submit"
                    disabled={savingProfile}
                    className="min-h-[48px] rounded-xl bg-emerald-700 px-5 text-sm font-bold text-white hover:bg-emerald-800"
                  >
                    {savingProfile ? 'Saving...' : 'Save Changes'}
                  </button>
                </form>
              ) : (
                <>
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h2 className="text-xl font-extrabold text-stone-900">
                        {detail.customer.name}
                      </h2>
                      <div className="mt-1 flex flex-wrap items-center gap-3 text-xs text-stone-600">
                        <span className="inline-flex items-center gap-1">
                          <Phone className="h-3.5 w-3.5" />
                          {detail.customer.phone ?? 'No phone'}
                        </span>
                        <span className="rounded-full bg-stone-100 px-2.5 py-0.5 font-semibold text-stone-700">
                          {getLanguageLabel(detail.customer.preferred_language)}
                        </span>
                      </div>
                      {detail.customer.notes && (
                        <p className="mt-1.5 text-xs text-stone-500">{detail.customer.notes}</p>
                      )}
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={togglingConsentId === detail.customer.id}
                        onClick={() => void handleToggleConsent(detail.customer)}
                        className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border px-3 text-xs font-semibold ${
                          detail.customer.reminder_consent
                            ? 'border-emerald-300 bg-emerald-50 text-emerald-900'
                            : 'border-stone-300 bg-stone-100 text-stone-600'
                        }`}
                      >
                        {detail.customer.reminder_consent ? (
                          <Bell className="h-4 w-4 text-emerald-700" />
                        ) : (
                          <BellOff className="h-4 w-4 text-stone-500" />
                        )}
                        <span>
                          {detail.customer.reminder_consent ? 'Reminders On' : 'Reminders Off'}
                        </span>
                      </button>

                      <button
                        type="button"
                        onClick={startEditingProfile}
                        className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-stone-300 bg-white px-3 text-xs font-semibold text-stone-800 hover:bg-stone-100"
                      >
                        <Edit2 className="h-4 w-4" />
                        <span>Edit</span>
                      </button>

                      {confirmingDelete ? (
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={deletingCustomer}
                            onClick={() => void handleDeleteCustomer()}
                            className="inline-flex min-h-[44px] items-center gap-1 rounded-xl bg-red-700 px-3 text-xs font-bold text-white hover:bg-red-800 disabled:opacity-50"
                          >
                            <span>{deletingCustomer ? 'Removing...' : 'Confirm Delete'}</span>
                          </button>
                          <button
                            type="button"
                            disabled={deletingCustomer}
                            onClick={() => setConfirmingDelete(false)}
                            className="inline-flex min-h-[44px] items-center rounded-xl border border-stone-300 bg-white px-2.5 text-xs font-semibold text-stone-700"
                          >
                            <span>Cancel</span>
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setConfirmingDelete(true)}
                          aria-label={`Remove ${detail.customer.name}`}
                          className="inline-flex min-h-[44px] items-center gap-1 rounded-xl border border-red-200 bg-red-50 px-3 text-xs font-semibold text-red-800 hover:bg-red-100"
                        >
                          <Trash2 className="h-4 w-4" />
                          <span>Remove</span>
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Balance & Totals */}
                  <div className="mt-4 grid grid-cols-3 gap-2.5">
                    <div className="rounded-xl border border-stone-200 bg-stone-50 p-3">
                      <div className="text-[11px] font-bold uppercase text-stone-500">
                        Current Balance
                      </div>
                      <div
                        className={`mt-1 text-lg font-extrabold ${
                          detail.customer.balance_paise > 0
                            ? 'text-rose-700'
                            : detail.customer.balance_paise < 0
                              ? 'text-sky-700'
                              : 'text-emerald-700'
                        }`}
                      >
                        {detail.customer.balance_display}
                      </div>
                    </div>
                    <div className="rounded-xl border border-stone-200 bg-stone-50 p-3">
                      <div className="text-[11px] font-bold uppercase text-stone-500">
                        Total Credit
                      </div>
                      <div className="mt-1 text-lg font-bold text-stone-900">
                        {detail.total_credit_display}
                      </div>
                    </div>
                    <div className="rounded-xl border border-stone-200 bg-stone-50 p-3">
                      <div className="text-[11px] font-bold uppercase text-stone-500">
                        Total Paid
                      </div>
                      <div className="mt-1 text-lg font-bold text-emerald-700">
                        {detail.total_paid_display}
                      </div>
                    </div>
                  </div>
                </>
              )}
            </section>

            {/* Quick Entry Form */}
            <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
              <h3 className="text-sm font-bold text-stone-900">Add Manual Khata Entry</h3>
              <form onSubmit={handleQuickTransaction} className="mt-3 space-y-3">
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setTxType('CREDIT')}
                    className={`min-h-[48px] rounded-xl border text-sm font-bold ${
                      txType === 'CREDIT'
                        ? 'border-rose-700 bg-rose-700 text-white'
                        : 'border-stone-300 bg-stone-50 text-stone-800'
                    }`}
                  >
                    + Credit (Udhaar)
                  </button>
                  <button
                    type="button"
                    onClick={() => setTxType('PAYMENT')}
                    className={`min-h-[48px] rounded-xl border text-sm font-bold ${
                      txType === 'PAYMENT'
                        ? 'border-emerald-700 bg-emerald-700 text-white'
                        : 'border-stone-300 bg-stone-50 text-stone-800'
                    }`}
                  >
                    - Payment (Jama)
                  </button>
                </div>

                <div className="grid gap-2.5 sm:grid-cols-3">
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    inputMode="decimal"
                    value={txAmount}
                    onChange={(e) => setTxAmount(e.target.value)}
                    placeholder="Amount (₹)"
                    aria-label="Transaction amount in rupees"
                    className="min-h-[48px] rounded-xl border border-stone-300 px-3 text-sm font-semibold"
                  />
                  <input
                    type="text"
                    value={txNote}
                    onChange={(e) => setTxNote(e.target.value)}
                    placeholder="Item / Note (optional)"
                    aria-label="Item or note"
                    className="min-h-[48px] rounded-xl border border-stone-300 px-3 text-sm"
                  />
                  <button
                    type="submit"
                    disabled={txSubmitting}
                    className="min-h-[48px] rounded-xl bg-stone-900 px-4 text-sm font-bold text-white hover:bg-stone-800 disabled:opacity-50"
                  >
                    {txSubmitting ? 'Saving...' : 'Confirm & Save'}
                  </button>
                </div>
                {txError && <p className="text-xs font-semibold text-red-700">{txError}</p>}
              </form>
            </section>

            {/* Full Passbook History */}
            <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
              <h3 className="text-sm font-bold uppercase tracking-wider text-stone-700">
                Passbook History ({detail.transactions.length})
              </h3>

              {detail.transactions.length === 0 ? (
                <p className="mt-4 rounded-xl bg-stone-50 p-5 text-center text-sm text-stone-500">
                  No transactions recorded for {detail.customer.name} yet.
                </p>
              ) : (
                <div className="mt-3 space-y-2.5">
                  {detail.transactions.map((tx) => {
                    const isCredit = tx.tx_type === 'CREDIT';
                    return (
                      <div
                        key={tx.id}
                        className="flex items-start justify-between gap-3 rounded-xl border border-stone-200 bg-stone-50 p-3.5"
                      >
                        <div className="flex items-start gap-3">
                          <span
                            className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full ${
                              isCredit
                                ? 'bg-rose-100 text-rose-700'
                                : 'bg-emerald-100 text-emerald-700'
                            }`}
                          >
                            {isCredit ? (
                              <ArrowUpRight className="h-4 w-4" />
                            ) : (
                              <ArrowDownLeft className="h-4 w-4" />
                            )}
                          </span>
                          <div>
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="text-sm font-bold text-stone-900">
                                {isCredit ? 'Credit Given' : 'Payment Received'}
                              </span>
                              <span className="rounded bg-white px-1.5 py-0.5 text-[10px] font-bold uppercase text-stone-600 border border-stone-200">
                                {tx.source}
                              </span>
                            </div>
                            {tx.note && (
                              <p className="mt-0.5 text-xs font-medium text-stone-700">{tx.note}</p>
                            )}
                            {tx.raw_transcript && (
                              <p className="mt-0.5 text-[11px] italic text-stone-500">
                                Voice: “{tx.raw_transcript}”
                              </p>
                            )}
                            <div className="mt-1 text-[11px] text-stone-500">
                              {formatRelativeDateTime(tx.created_at)}
                            </div>
                          </div>
                        </div>

                        <div className="text-right">
                          <div
                            className={`text-base font-extrabold ${
                              isCredit ? 'text-rose-700' : 'text-emerald-700'
                            }`}
                          >
                            {isCredit ? '+' : '-'}
                            {tx.amount_display}
                          </div>
                          <div className="text-xs font-semibold text-stone-600">
                            Bal: {tx.balance_after_display}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </>
        )}
      </div>
    );
  }

  // CUSTOMER LIST VIEW
  const normalizedSearch = search.trim().toLowerCase();
  const filteredCustomers = customers.filter((c) => {
    if (dueOnly && c.balance_paise <= 0) return false;
    if (!normalizedSearch) return true;
    return (
      c.name.toLowerCase().includes(normalizedSearch) ||
      (c.phone ?? '').toLowerCase().includes(normalizedSearch)
    );
  });

  return (
    <div className="space-y-4">
      {/* Search & Filter Bar */}
      <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-lg font-bold text-stone-900">Customers &amp; Khata Passbooks</h2>
            <p className="text-xs text-stone-600">
              Tap a customer for full history, manual entries, or reminder consent.
            </p>
          </div>
          <button
            type="button"
            onClick={openAddCustomerModal}
            className="inline-flex min-h-[48px] items-center gap-1.5 rounded-xl bg-emerald-700 px-4 text-sm font-bold text-white hover:bg-emerald-800"
          >
            <UserPlus className="h-4 w-4" />
            <span>Add Customer</span>
          </button>
        </div>

        <div className="mt-3 flex flex-col gap-2.5 sm:flex-row">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-stone-400" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search customer name or phone..."
              aria-label="Search customers"
              className="min-h-[48px] w-full rounded-xl border border-stone-300 bg-stone-50 pl-10 pr-3 text-sm text-stone-900 focus:border-emerald-700 focus:bg-white focus:outline-none"
            />
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setDueOnly(false)}
              className={`min-h-[48px] rounded-xl border px-4 text-xs font-bold ${
                !dueOnly
                  ? 'border-stone-900 bg-stone-900 text-white'
                  : 'border-stone-300 bg-white text-stone-700'
              }`}
            >
              All ({customers.length})
            </button>
            <button
              type="button"
              onClick={() => setDueOnly(true)}
              className={`min-h-[48px] rounded-xl border px-4 text-xs font-bold ${
                dueOnly
                  ? 'border-rose-700 bg-rose-700 text-white'
                  : 'border-stone-300 bg-white text-stone-700'
              }`}
            >
              With Dues ({customers.filter((c) => c.balance_paise > 0).length})
            </button>
          </div>
        </div>
      </section>

      {(error || actionError) && (
        <div className="rounded-2xl border border-red-300 bg-red-50 p-4 text-sm font-medium text-red-900">
          {error || actionError}
        </div>
      )}

      {loading && customers.length === 0 ? (
        <div className="space-y-2.5">
          <div className="h-20 animate-pulse rounded-2xl bg-stone-200" />
          <div className="h-20 animate-pulse rounded-2xl bg-stone-200" />
        </div>
      ) : filteredCustomers.length === 0 ? (
        <div className="rounded-2xl border border-stone-200 bg-white p-8 text-center">
          <p className="text-sm font-semibold text-stone-700">
            {customers.length === 0
              ? 'No customers added yet.'
              : 'No customers match your search filter.'}
          </p>
          <button
            type="button"
            onClick={openAddCustomerModal}
            className="mt-3 inline-flex min-h-[48px] items-center gap-1.5 rounded-xl bg-emerald-700 px-4 text-sm font-bold text-white"
          >
            <Plus className="h-4 w-4" />
            <span>Create Customer</span>
          </button>
        </div>
      ) : (
        <div className="space-y-2.5">
          {filteredCustomers.map((cust) => {
            const hasDue = cust.balance_paise > 0;
            const hasAdvance = cust.balance_paise < 0;
            return (
              <div
                key={cust.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-stone-200 bg-white p-4 shadow-sm"
              >
                <button
                  type="button"
                  onClick={() => onSelectCustomer(cust.id)}
                  className="min-w-0 flex-1 text-left"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-base font-bold text-stone-900">{cust.name}</span>
                    <span className="rounded-full bg-stone-100 px-2 py-0.5 text-[11px] font-semibold text-stone-600">
                      {cust.preferred_language}
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-stone-500">
                    {cust.phone ?? 'No phone'} • Tap to view passbook
                  </div>
                </button>

                <div className="flex items-center gap-2.5">
                  <button
                    type="button"
                    disabled={togglingConsentId === cust.id}
                    onClick={() => void handleToggleConsent(cust)}
                    title={
                      cust.reminder_consent
                        ? 'Monthly reminder consent ON (tap to pause)'
                        : 'Monthly reminder consent OFF (tap to enable)'
                    }
                    aria-label={`Toggle reminder consent for ${cust.name}`}
                    className={`inline-flex min-h-[44px] items-center gap-1 rounded-xl border px-3 text-xs font-semibold ${
                      cust.reminder_consent
                        ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                        : 'border-stone-200 bg-stone-100 text-stone-500'
                    }`}
                  >
                    {cust.reminder_consent ? (
                      <Bell className="h-4 w-4" />
                    ) : (
                      <BellOff className="h-4 w-4" />
                    )}
                    <span className="hidden sm:inline">
                      {cust.reminder_consent ? 'Consent On' : 'Paused'}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => onSelectCustomer(cust.id)}
                    className={`min-h-[44px] min-w-[96px] rounded-xl px-3.5 text-right ${
                      hasDue
                        ? 'bg-rose-50 text-rose-800 border border-rose-200'
                        : hasAdvance
                          ? 'bg-sky-50 text-sky-800 border border-sky-200'
                          : 'bg-emerald-50 text-emerald-800 border border-emerald-200'
                    }`}
                  >
                    <div className="text-sm font-extrabold">{cust.balance_display}</div>
                    <div className="text-[10px] font-bold uppercase">
                      {hasDue ? 'Due' : hasAdvance ? 'Advance' : 'Settled'}
                    </div>
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Add Customer Modal */}
      {showAddModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Add Customer"
          className="fixed inset-0 z-50 flex items-end justify-center bg-stone-950/50 p-0 sm:items-center sm:p-4"
        >
          <div className="max-h-[90vh] w-full max-w-md overflow-y-auto rounded-t-3xl bg-white p-5 shadow-xl sm:rounded-2xl sm:p-6">
            <div className="flex items-center justify-between border-b border-stone-200 pb-3">
              <h3 className="text-lg font-bold text-stone-900">New Customer Khata</h3>
              <button
                type="button"
                onClick={() => setShowAddModal(false)}
                aria-label="Close modal"
                className="inline-flex min-h-[40px] min-w-[40px] items-center justify-center rounded-xl text-stone-500 hover:bg-stone-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={handleCreateCustomer} className="mt-4 space-y-3.5">
              <div>
                <label className="block text-xs font-bold text-stone-700">
                  Customer Name *
                </label>
                <input
                  type="text"
                  required
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="e.g. Kiran Patel"
                  className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 px-3 text-sm"
                />
              </div>

              <div>
                <label className="block text-xs font-bold text-stone-700">
                  Phone Number (optional)
                </label>
                <input
                  type="tel"
                  value={newPhone}
                  onChange={(e) => setNewPhone(e.target.value)}
                  placeholder="+91 98765 43210"
                  className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 px-3 text-sm"
                />
              </div>

              <div>
                <label className="block text-xs font-bold text-stone-700">
                  Preferred Reminder Language
                </label>
                <select
                  value={newLang}
                  onChange={(e) => setNewLang(e.target.value)}
                  className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 bg-white px-3 text-sm"
                >
                  {LANGUAGE_OPTIONS.map((opt) => (
                    <option key={opt.code} value={opt.code}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs font-bold text-stone-700">
                  Notes (optional)
                </label>
                <input
                  type="text"
                  value={newNotes}
                  onChange={(e) => setNewNotes(e.target.value)}
                  placeholder="e.g. Near bus stand, monthly settlement"
                  className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 px-3 text-sm"
                />
              </div>

              <label className="flex min-h-[44px] cursor-pointer items-center gap-2.5 rounded-xl border border-stone-200 bg-stone-50 px-3 text-sm font-medium text-stone-800">
                <input
                  type="checkbox"
                  checked={newConsent}
                  onChange={(e) => setNewConsent(e.target.checked)}
                  className="h-5 w-5 rounded border-stone-300 text-emerald-700"
                />
                <span>Reminder consent enabled</span>
              </label>

              {createError && (
                <p className="text-xs font-semibold text-red-700">{createError}</p>
              )}

              <div className="flex gap-2.5 pt-2">
                <button
                  type="button"
                  onClick={() => setShowAddModal(false)}
                  className="min-h-[48px] flex-1 rounded-xl border border-stone-300 text-sm font-semibold text-stone-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creating}
                  className="min-h-[48px] flex-1 rounded-xl bg-emerald-700 text-sm font-bold text-white hover:bg-emerald-800 disabled:opacity-50"
                >
                  {creating ? 'Creating...' : 'Create Customer'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
