import { useCallback, useEffect, useState } from 'react';
import { BellRing, LayoutDashboard, Mic, Users } from 'lucide-react';
import { CustomersView } from './components/CustomersView';
import { DashboardView } from './components/DashboardView';
import { RemindersView } from './components/RemindersView';
import { VoiceAssistantView } from './components/VoiceAssistantView';
import { VoiceStatusBadge } from './components/VoiceStatusBadge';
import { useVoiceSession } from './hooks/useVoiceSession';
import { api, ApiError } from './services/api';
import type {
  AppTab,
  CustomerOut,
  DashboardSummary,
  SupportedLanguage,
} from './types/api';
import { LANGUAGE_OPTIONS } from './utils/format';

const LANG_STORAGE_KEY = 'voicekhata_language';

function loadSavedLanguage(): SupportedLanguage {
  try {
    const raw = window.localStorage.getItem(LANG_STORAGE_KEY);
    if (raw === 'en-IN' || raw === 'hi-IN' || raw === 'te-IN') {
      return raw;
    }
  } catch {
    // Ignore storage errors
  }
  return 'en-IN';
}

export default function App() {
  const [activeTab, setActiveTab] = useState<AppTab>('dashboard');
  const [language, setLanguage] = useState<SupportedLanguage>(loadSavedLanguage);

  const handleLanguageChange = useCallback((nextLang: SupportedLanguage) => {
    setLanguage(nextLang);
    try {
      window.localStorage.setItem(LANG_STORAGE_KEY, nextLang);
    } catch {
      // Ignore storage errors
    }
  }, []);

  const [dashboard, setDashboard] = useState<DashboardSummary | null>(null);
  const [customers, setCustomers] = useState<CustomerOut[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedCustomerId, setSelectedCustomerId] = useState<number | null>(null);
  const [openAddCustomerTrigger, setOpenAddCustomerTrigger] = useState<number>(0);

  const refreshAll = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [dashData, custData] = await Promise.all([
        api.getDashboard(),
        api.listCustomers(),
      ]);
      setDashboard(dashData);
      setCustomers(custData);
    } catch (err) {
      setLoadError(
        err instanceof ApiError
          ? err.detail
          : 'Unable to reach VoiceKhata server. Ensure backend is running.',
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const voice = useVoiceSession({
    language,
    onDataChanged: () => {
      void refreshAll();
    },
  });

  const handleSaveShopName = async (name: string) => {
    await api.updateShopName(name);
    await refreshAll();
  };

  const handleOpenCustomer = (customerId: number | null) => {
    setSelectedCustomerId(customerId);
    setActiveTab('customers');
  };

  const handleStartVoiceFromDashboard = () => {
    setActiveTab('voice');
    voice.startListening();
  };

  const handleOpenManualFromDashboard = () => {
    setActiveTab('voice');
    voice.openManualDraft();
  };

  const handleTrySampleVoiceFromDashboard = async (sampleText: string) => {
    setActiveTab('voice');
    await voice.processTranscript(sampleText);
  };

  const handleOpenAddCustomerFromDashboard = () => {
    setSelectedCustomerId(null);
    setActiveTab('customers');
    setOpenAddCustomerTrigger((n) => n + 1);
  };

  const handleQuickSettleCustomer = (cust: CustomerOut) => {
    setActiveTab('voice');
    voice.openPrefilledDraft({
      txType: 'PAYMENT',
      customerId: cust.id,
      customerName: cust.name,
      currentBalancePaise: cust.balance_paise,
      amountRupees: cust.balance_rupees,
      note: 'Balance settlement',
    });
  };

  return (
    <div className="min-h-screen bg-stone-100 pb-24 text-stone-900">
      {/* Sticky Top Header */}
      <header className="sticky top-0 z-30 border-b border-stone-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-4xl items-center justify-between gap-2 px-4 py-3">
          <button
            type="button"
            onClick={() => setActiveTab('dashboard')}
            className="flex items-center gap-2.5 text-left"
          >
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-700 font-black text-white shadow-sm">
              VK
            </div>
            <div>
              <div className="text-base font-extrabold leading-tight text-stone-900">
                VoiceKhata
              </div>
              <div className="text-[11px] font-medium text-stone-500">
                Speak. Record. Remind. Collect.
              </div>
            </div>
          </button>

          <div className="flex items-center gap-2">
            <select
              value={language}
              onChange={(e) => handleLanguageChange(e.target.value as SupportedLanguage)}
              aria-label="Select voice language"
              className="min-h-[40px] rounded-xl border border-stone-300 bg-stone-50 px-2.5 text-xs font-bold text-stone-800"
            >
              {LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.code} value={opt.code}>
                  {opt.nativeLabel} ({opt.code})
                </option>
              ))}
            </select>
            <VoiceStatusBadge state={voice.voiceState} />
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-4xl px-4 py-4 sm:py-6">
        {activeTab === 'dashboard' && (
          <DashboardView
            dashboard={dashboard}
            customers={customers}
            loading={loading}
            error={loadError}
            language={language}
            voiceState={voice.voiceState}
            onLanguageChange={handleLanguageChange}
            onSaveShopName={handleSaveShopName}
            onStartVoiceEntry={handleStartVoiceFromDashboard}
            onTrySampleVoice={handleTrySampleVoiceFromDashboard}
            onOpenManualEntry={handleOpenManualFromDashboard}
            onOpenAddCustomer={handleOpenAddCustomerFromDashboard}
            onQuickSettleCustomer={handleQuickSettleCustomer}
            onSelectCustomer={(id) => handleOpenCustomer(id)}
            onGoToReminders={() => setActiveTab('reminders')}
            onRetryLoad={() => void refreshAll()}
          />
        )}

        {activeTab === 'voice' && (
          <VoiceAssistantView
            language={language}
            onLanguageChange={handleLanguageChange}
            customers={customers}
            voiceState={voice.voiceState}
            transcript={voice.transcript}
            interimTranscript={voice.interimTranscript}
            assistantMessage={voice.assistantMessage}
            parseResult={voice.parseResult}
            draft={voice.draft}
            committedTx={voice.committedTx}
            createdCustomer={voice.createdCustomer}
            deletedCustomer={voice.deletedCustomer}
            errorMessage={voice.errorMessage}
            isSubmitting={voice.isSubmitting}
            ttsEnabled={voice.ttsEnabled}
            recentOutcome={voice.recentOutcome}
            isListeningForConfirmation={voice.isListeningForConfirmation}
            confirmationState={voice.confirmationState}
            confirmationHint={voice.confirmationHint}
            onToggleTts={() => voice.setTtsEnabled((prev) => !prev)}
            onReplayPrompt={voice.replayPrompt}
            onStartListening={voice.startListening}
            onStopListening={voice.stopListening}
            onStartConfirmationListening={voice.startConfirmationListening}
            onStopConfirmationListening={voice.stopConfirmationListening}
            onProcessText={voice.processTranscript}
            onSelectCandidate={voice.selectCandidateCustomer}
            onUpdateDraft={voice.updateDraft}
            onOpenManualDraft={voice.openManualDraft}
            onConfirmDraft={voice.confirmDraft}
            onCancelDraft={voice.cancelDraft}
            onResetToIdle={voice.resetToIdle}
            onViewCustomer={(id) => handleOpenCustomer(id)}
            onGoToReminders={() => setActiveTab('reminders')}
            onGoToDashboard={() => setActiveTab('dashboard')}
          />
        )}

        {activeTab === 'customers' && (
          <CustomersView
            customers={customers}
            loading={loading}
            error={loadError}
            selectedCustomerId={selectedCustomerId}
            defaultLanguage={language}
            openAddTrigger={openAddCustomerTrigger}
            onSelectCustomer={setSelectedCustomerId}
            onRefreshAll={refreshAll}
          />
        )}

        {activeTab === 'reminders' && <RemindersView />}
      </main>

      {/* Mobile-First Bottom Navigation */}
      <nav
        aria-label="Primary navigation"
        className="fixed bottom-0 left-0 right-0 z-40 border-t border-stone-200 bg-white/95 shadow-lg backdrop-blur"
      >
        <div className="mx-auto grid max-w-4xl grid-cols-4">
          <NavButton
            active={activeTab === 'dashboard'}
            onClick={() => setActiveTab('dashboard')}
            icon={<LayoutDashboard className="h-5 w-5" />}
            label="Dashboard"
          />
          <NavButton
            active={activeTab === 'voice'}
            onClick={() => setActiveTab('voice')}
            icon={<Mic className="h-5 w-5" />}
            label="Voice"
            highlight={voice.voiceState === 'Listening' || voice.voiceState === 'Confirming'}
          />
          <NavButton
            active={activeTab === 'customers'}
            onClick={() => {
              setSelectedCustomerId(null);
              setActiveTab('customers');
            }}
            icon={<Users className="h-5 w-5" />}
            label="Customers"
          />
          <NavButton
            active={activeTab === 'reminders'}
            onClick={() => setActiveTab('reminders')}
            icon={<BellRing className="h-5 w-5" />}
            label="Reminders"
          />
        </div>
      </nav>
    </div>
  );
}

interface NavButtonProps {
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
  highlight?: boolean;
}

function NavButton({ active, onClick, icon, label, highlight = false }: NavButtonProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`flex min-h-[60px] flex-col items-center justify-center gap-1 text-xs font-bold transition ${
        active
          ? 'text-emerald-700 bg-emerald-50/70 border-t-2 border-emerald-700'
          : highlight
            ? 'text-rose-700'
            : 'text-stone-600 hover:bg-stone-50 hover:text-stone-900'
      }`}
    >
      {icon}
      <span>{label}</span>
    </button>
  );
}
