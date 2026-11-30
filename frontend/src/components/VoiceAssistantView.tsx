import { useState } from 'react';
import {
  AlertTriangle,
  ArrowDownLeft,
  ArrowUpRight,
  BellRing,
  Check,
  CheckCircle2,
  Edit3,
  History,
  Mic,
  MicOff,
  RotateCcw,
  Send,
  ShieldCheck,
  Store,
  Trash2,
  UserCheck,
  UserPlus,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import type { EditableDraft } from '../hooks/useVoiceSession';
import { isSpeechRecognitionSupported, isSpeechSynthesisSupported } from '../services/speech';
import type { ConfirmationSnapshot, ConfirmationStage } from '../utils/confirmationLifecycle';
import type {
  CandidateCustomer,
  CustomerOut,
  DeleteCustomerOut,
  SupportedLanguage,
  TransactionOut,
  VoiceParseResponse,
  VoiceState,
} from '../types/api';
import {
  LANGUAGE_OPTIONS,
  formatPaiseInr,
  formatRelativeDateTime,
  getLocalizedVoiceStrings,
  getVoiceStateCopy,
  rupeesStrToPaise,
} from '../utils/format';
import { VoiceStatusBadge } from './VoiceStatusBadge';

interface VoiceAssistantViewProps {
  language: SupportedLanguage;
  onLanguageChange: (lang: SupportedLanguage) => void;
  customers: CustomerOut[];
  voiceState: VoiceState;
  transcript: string;
  interimTranscript: string;
  assistantMessage: string;
  parseResult: VoiceParseResponse | null;
  draft: EditableDraft | null;
  committedTx: TransactionOut | null;
  createdCustomer: CustomerOut | null;
  deletedCustomer: DeleteCustomerOut | null;
  errorMessage: string | null;
  isSubmitting: boolean;
  ttsEnabled: boolean;
  recentOutcome?: 'cancelled' | null;
  isListeningForConfirmation: boolean;
  confirmationState?: ConfirmationSnapshot;
  confirmationHint: string | null;
  onToggleTts: () => void;
  onReplayPrompt: () => void;
  onStartListening: () => void;
  onStopListening: () => void;
  onStartConfirmationListening: (langOverride?: SupportedLanguage) => void;
  onStopConfirmationListening: () => void;
  onProcessText: (text: string) => Promise<void>;
  onSelectCandidate: (customer: CustomerOut | CandidateCustomer) => void;
  onUpdateDraft: (patch: Partial<EditableDraft>) => void;
  onOpenManualDraft: () => void;
  onConfirmDraft: () => Promise<void>;
  onCancelDraft: () => void;
  onResetToIdle: () => void;
  onViewCustomer: (customerId: number) => void;
  onGoToReminders: () => void;
  onGoToDashboard: () => void;
}

const EXTRA_COMMAND_SAMPLES = [
  'Tell me the balance of Suresh',
  'Tell me the total pending balance',
  'Add new customer Kiran 9876543210',
  'Remove customer Lakshmi',
];

function getConfirmationStageLabel(stage?: ConfirmationStage): string {
  switch (stage) {
    case 'speaking':
      return 'Speaking confirmation question...';
    case 'starting_mic':
      return 'Preparing microphone...';
    case 'listening':
      return 'Listening for confirmation...';
    case 'processing':
      return 'Processing confirmation...';
    case 'recognized':
      return 'Confirmation recognized';
    case 'unclear':
      return 'Retry required — Confirmation unclear';
    case 'saved':
      return 'Transaction successful';
    case 'cancelled':
      return 'Transaction cancelled';
    default:
      return 'Confirm by voice or tap buttons below';
  }
}

export function VoiceAssistantView({
  language,
  onLanguageChange,
  customers,
  voiceState,
  transcript,
  interimTranscript,
  assistantMessage,
  parseResult,
  draft,
  committedTx,
  createdCustomer,
  deletedCustomer,
  errorMessage,
  isSubmitting,
  ttsEnabled,
  recentOutcome = null,
  isListeningForConfirmation,
  confirmationState,
  confirmationHint,
  onToggleTts,
  onReplayPrompt,
  onStartListening,
  onStopListening,
  onStartConfirmationListening,
  onStopConfirmationListening,
  onProcessText,
  onSelectCandidate,
  onUpdateDraft,
  onOpenManualDraft,
  onConfirmDraft,
  onCancelDraft,
  onResetToIdle,
  onViewCustomer,
  onGoToReminders,
  onGoToDashboard,
}: VoiceAssistantViewProps) {
  const [manualCommand, setManualCommand] = useState<string>('');
  const [showManualFields, setShowManualFields] = useState<boolean>(false);

  const micSupported = isSpeechRecognitionSupported();
  const ttsSupported = isSpeechSynthesisSupported() || typeof Audio !== 'undefined';
  const stateCopy = getVoiceStateCopy(language);
  const localizedStrings = getLocalizedVoiceStrings(language);
  const currentLangOption =
    LANGUAGE_OPTIONS.find((opt) => opt.code === language) ?? LANGUAGE_OPTIONS[0];

  const handleTextSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!manualCommand.trim()) return;
    await onProcessText(manualCommand);
  };

  const handleMicClick = () => {
    if (voiceState === 'Listening') {
      onStopListening();
    } else {
      onStartListening();
    }
  };

  return (
    <div className="space-y-4">
      {/* Voice Controls & Language Card */}
      <section className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold text-stone-900">Voice Khata Assistant</h2>
            <p className="text-xs text-stone-600">
              Add/pay credit, check any customer&apos;s balance, add or remove customers — nothing changes until you confirm.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <VoiceStatusBadge state={voiceState} />
            {ttsSupported && (
              <button
                type="button"
                onClick={onToggleTts}
                aria-label={ttsEnabled ? 'Mute voice replies' : 'Unmute voice replies'}
                className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-stone-300 bg-stone-50 px-3 text-stone-700 hover:bg-stone-100"
              >
                {ttsEnabled ? (
                  <Volume2 className="h-5 w-5 text-emerald-700" />
                ) : (
                  <VolumeX className="h-5 w-5 text-stone-500" />
                )}
              </button>
            )}
          </div>
        </div>

        {/* Language Pills */}
        <div className="mt-4 grid grid-cols-3 gap-2">
          {LANGUAGE_OPTIONS.map((opt) => {
            const active = opt.code === language;
            return (
              <button
                key={opt.code}
                type="button"
                onClick={() => onLanguageChange(opt.code)}
                className={`min-h-[48px] rounded-xl border px-2 py-2 text-center text-xs font-semibold transition ${
                  active
                    ? 'border-emerald-700 bg-emerald-700 text-white shadow-sm'
                    : 'border-stone-300 bg-stone-50 text-stone-800 hover:bg-stone-100'
                }`}
              >
                <div className="text-sm font-bold">{opt.nativeLabel}</div>
                <div className={`text-[11px] ${active ? 'text-emerald-100' : 'text-stone-500'}`}>
                  {opt.code}
                </div>
              </button>
            );
          })}
        </div>

        {/* Large Center Mic Button */}
        <div className="mt-6 flex flex-col items-center text-center">
          <button
            type="button"
            onClick={handleMicClick}
            disabled={voiceState === 'Processing' || isSubmitting}
            aria-label={voiceState === 'Listening' ? 'Stop listening' : 'Start listening'}
            className={`relative flex h-24 w-24 items-center justify-center rounded-full shadow-lg transition focus:outline-none focus:ring-4 ${
              voiceState === 'Listening'
                ? 'bg-rose-600 text-white ring-rose-200 animate-pulse'
                : voiceState === 'Processing'
                  ? 'bg-amber-500 text-white ring-amber-200 cursor-wait'
                  : 'bg-emerald-700 text-white hover:bg-emerald-800 ring-emerald-200'
            }`}
          >
            {voiceState === 'Listening' ? (
              <MicOff className="h-10 w-10" />
            ) : (
              <Mic className="h-10 w-10" />
            )}
          </button>

          <p className="mt-3 text-sm font-semibold text-stone-900">
            {voiceState === 'Listening' && stateCopy.listening}
            {voiceState === 'Processing' && stateCopy.processing}
            {voiceState === 'Confirming' && stateCopy.confirming}
            {voiceState === 'Success' && 'Transaction successful'}
            {voiceState === 'Error' && stateCopy.error}
            {voiceState === 'Idle' &&
              (recentOutcome === 'cancelled' ? 'Transaction cancelled' : `Ready — ${stateCopy.tapToSpeak}`)}
          </p>

          <p className="mt-1.5 rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-1.5 text-xs font-semibold text-emerald-900">
            {localizedStrings.instruction}
          </p>

          {!micSupported && (
            <p className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-800">
              Web Speech mic is unavailable in this browser. Type a command or tap a sample phrase below.
            </p>
          )}
        </div>

        {/* Recognized Transcript & Assistant Reply */}
        {(interimTranscript || transcript || assistantMessage) && (
          <div className="mt-5 space-y-2 rounded-xl border border-stone-200 bg-stone-50 p-3.5">
            {(interimTranscript || transcript) && (
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wider text-stone-500">
                  Recognized Transcript
                </div>
                <p className="mt-0.5 text-sm font-medium text-stone-900">
                  “{interimTranscript || transcript}”
                </p>
              </div>
            )}

            <div className="flex items-start justify-between gap-2 border-t border-stone-200 pt-2">
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wider text-emerald-700">
                  VoiceKhata Assistant
                </div>
                <p className="mt-0.5 text-sm text-stone-800">{assistantMessage}</p>
              </div>
              {ttsSupported && assistantMessage && (
                <button
                  type="button"
                  onClick={onReplayPrompt}
                  aria-label="Speak assistant message again"
                  className="inline-flex min-h-[40px] min-w-[40px] shrink-0 items-center justify-center rounded-lg border border-stone-300 bg-white text-stone-700 hover:bg-stone-100"
                >
                  <Volume2 className="h-4 w-4" />
                </button>
              )}
            </div>
          </div>
        )}

        {/* Text / Manual Command Fallback */}
        <form onSubmit={handleTextSubmit} className="mt-4">
          <label htmlFor="voice-text-input" className="block text-xs font-semibold text-stone-700">
            Type any voice command (offline / noisy-shop fallback)
          </label>
          <div className="mt-1.5 flex gap-2">
            <input
              id="voice-text-input"
              type="text"
              value={manualCommand}
              onChange={(e) => setManualCommand(e.target.value)}
              placeholder={currentLangOption.samplePrompts[0]}
              className="min-h-[48px] flex-1 rounded-xl border border-stone-300 bg-white px-3.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-700 focus:outline-none"
            />
            <button
              type="submit"
              disabled={voiceState === 'Processing' || !manualCommand.trim()}
              className="inline-flex min-h-[48px] items-center gap-1.5 rounded-xl bg-stone-900 px-4 text-sm font-semibold text-white hover:bg-stone-800 disabled:opacity-40"
            >
              <Send className="h-4 w-4" />
              <span>Run</span>
            </button>
          </div>
        </form>

        {/* Quick Sample Commands + Direct Manual Entry */}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-stone-500">Try:</span>
          {[...currentLangOption.samplePrompts, ...EXTRA_COMMAND_SAMPLES].map((sample) => (
            <button
              key={sample}
              type="button"
              onClick={() => {
                setManualCommand(sample);
                void onProcessText(sample);
              }}
              className="min-h-[36px] rounded-full border border-stone-300 bg-stone-50 px-3 py-1 text-xs font-medium text-stone-800 hover:border-emerald-600 hover:bg-emerald-50"
            >
              {sample}
            </button>
          ))}
          <button
            type="button"
            onClick={onOpenManualDraft}
            className="min-h-[36px] rounded-full border border-sky-300 bg-sky-50 px-3 py-1 text-xs font-semibold text-sky-900 hover:bg-sky-100"
          >
            + Manual Form Entry
          </button>
        </div>
      </section>

      {/* Error Alert */}
      {errorMessage && (
        <div
          role="alert"
          className="flex flex-col gap-3 rounded-2xl border border-red-300 bg-red-50 p-4 text-red-900 sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-red-700" />
            <div className="text-sm font-medium">{errorMessage}</div>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={onStartListening}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl bg-red-700 px-3.5 text-xs font-semibold text-white hover:bg-red-800"
            >
              <RotateCcw className="h-4 w-4" />
              <span>Retry Voice</span>
            </button>
            <button
              type="button"
              onClick={onOpenManualDraft}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-red-300 bg-white px-3.5 text-xs font-semibold text-red-900 hover:bg-red-100"
            >
              <Edit3 className="h-4 w-4" />
              <span>Manual Entry</span>
            </button>
          </div>
        </div>
      )}

      {/* Transaction History Result Card (Read-Only) */}
      {voiceState === 'Confirming' && parseResult?.intent === 'TRANSACTION_HISTORY' && (
        <section className="rounded-2xl border-2 border-sky-300 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <History className="h-5 w-5 text-sky-700" />
              <h3 className="text-base font-bold text-stone-900">
                {parseResult.parsed.customer_name
                  ? `Passbook: ${parseResult.parsed.customer_name}`
                  : 'Transaction History'}
              </h3>
            </div>
            <button
              type="button"
              onClick={onResetToIdle}
              className="min-h-[40px] rounded-lg border border-stone-300 px-3 text-xs font-semibold text-stone-700 hover:bg-stone-100"
            >
              Done
            </button>
          </div>

          {parseResult.needs_disambiguation && parseResult.candidates.length > 0 ? (
            <div className="mt-3 space-y-2">
              <p className="text-xs font-semibold text-stone-600">
                Multiple customers matched. Open a passbook below:
              </p>
              {parseResult.candidates.map((cand) => (
                <div
                  key={cand.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-stone-200 bg-stone-50 p-3.5"
                >
                  <div>
                    <div className="font-bold text-stone-900">{cand.name}</div>
                    <div className="text-xs text-stone-600">{cand.phone ?? 'No phone saved'}</div>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="text-sm font-bold text-rose-700">{cand.balance_display}</span>
                    <button
                      type="button"
                      onClick={() => onViewCustomer(cand.id)}
                      className="min-h-[40px] rounded-xl bg-stone-900 px-3 text-xs font-semibold text-white hover:bg-stone-800"
                    >
                      Open Passbook
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ) : parseResult.recent_transactions && parseResult.recent_transactions.length > 0 ? (
            <div className="mt-3 space-y-2">
              {parseResult.recent_transactions.map((tx) => {
                const isCredit = tx.tx_type === 'CREDIT';
                return (
                  <div
                    key={tx.id}
                    className="flex items-center justify-between rounded-xl border border-stone-200 bg-stone-50 px-3.5 py-2.5"
                  >
                    <div className="flex items-center gap-2.5">
                      <span
                        className={`flex h-8 w-8 items-center justify-center rounded-full ${
                          isCredit ? 'bg-rose-100 text-rose-700' : 'bg-emerald-100 text-emerald-700'
                        }`}
                      >
                        {isCredit ? (
                          <ArrowUpRight className="h-4 w-4" />
                        ) : (
                          <ArrowDownLeft className="h-4 w-4" />
                        )}
                      </span>
                      <div>
                        <div className="text-xs font-bold text-stone-900">
                          {tx.note || (isCredit ? 'Credit added' : 'Payment received')}
                        </div>
                        <div className="text-[11px] text-stone-500">
                          {formatRelativeDateTime(tx.created_at)}
                        </div>
                      </div>
                    </div>
                    <div className="text-right">
                      <div
                        className={`text-sm font-extrabold ${
                          isCredit ? 'text-rose-700' : 'text-emerald-700'
                        }`}
                      >
                        {isCredit ? '+' : '-'}
                        {tx.amount_display}
                      </div>
                      <div className="text-[11px] text-stone-500">
                        Bal: {tx.balance_after_display}
                      </div>
                    </div>
                  </div>
                );
              })}
              {parseResult.parsed.matched_customer_id !== null && (
                <button
                  type="button"
                  onClick={() => onViewCustomer(parseResult.parsed.matched_customer_id!)}
                  className="mt-2 min-h-[44px] w-full rounded-xl bg-stone-900 px-4 text-xs font-bold text-white hover:bg-stone-800"
                >
                  Open Full Passbook
                </button>
              )}
            </div>
          ) : (
            <p className="mt-3 text-sm text-stone-700">
              {parseResult.tts_prompt}
            </p>
          )}
        </section>
      )}

      {/* Balance Query Result Card */}
      {voiceState === 'Confirming' && parseResult?.intent === 'BALANCE_QUERY' && (
        <section className="rounded-2xl border-2 border-sky-300 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <h3 className="text-base font-bold text-stone-900">Khata Balance Enquiry</h3>
            <button
              type="button"
              onClick={onResetToIdle}
              className="min-h-[40px] rounded-lg border border-stone-300 px-3 text-xs font-semibold text-stone-700 hover:bg-stone-100"
            >
              Done
            </button>
          </div>

          {parseResult.candidates.length > 0 ? (
            <div className="mt-3 space-y-2">
              {parseResult.candidates.map((cand) => (
                <div
                  key={cand.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-stone-200 bg-stone-50 p-3.5"
                >
                  <div>
                    <div className="font-bold text-stone-900">{cand.name}</div>
                    <div className="text-xs text-stone-600">{cand.phone ?? 'No phone saved'}</div>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="text-base font-bold text-rose-700">{cand.balance_display}</span>
                    <button
                      type="button"
                      onClick={() => onViewCustomer(cand.id)}
                      className="min-h-[40px] rounded-xl bg-stone-900 px-3 text-xs font-semibold text-white hover:bg-stone-800"
                    >
                      Open Passbook
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="mt-3 text-sm text-stone-700">
              No matching customer found. Check the Customers tab or add them directly.
            </p>
          )}
        </section>
      )}

      {/* Shop Summary Card */}
      {voiceState === 'Confirming' && parseResult?.intent === 'SHOP_SUMMARY' && (
        <section className="rounded-2xl border-2 border-emerald-300 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Store className="h-5 w-5 text-emerald-700" />
              <h3 className="text-base font-bold text-stone-900">Shop Khata Summary</h3>
            </div>
            <button
              type="button"
              onClick={onResetToIdle}
              className="min-h-[40px] rounded-lg border border-stone-300 px-3 text-xs font-semibold text-stone-700 hover:bg-stone-100"
            >
              Done
            </button>
          </div>
          <p className="mt-2 text-sm text-stone-800">{parseResult.tts_prompt}</p>
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={onGoToDashboard}
              className="min-h-[44px] rounded-xl bg-emerald-700 px-4 text-xs font-bold text-white hover:bg-emerald-800"
            >
              View Full Dashboard
            </button>
            <button
              type="button"
              onClick={onGoToReminders}
              className="min-h-[44px] rounded-xl border border-amber-300 bg-amber-50 px-4 text-xs font-bold text-amber-950 hover:bg-amber-100"
            >
              Preview Reminders
            </button>
          </div>
        </section>
      )}

      {/* Reminder Query Card */}
      {voiceState === 'Confirming' && parseResult?.intent === 'REMINDER_QUERY' && (
        <section className="rounded-2xl border-2 border-amber-300 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <BellRing className="h-5 w-5 text-amber-700" />
              <h3 className="text-base font-bold text-stone-900">Monthly Payment Reminders</h3>
            </div>
            <button
              type="button"
              onClick={onResetToIdle}
              className="min-h-[40px] rounded-lg border border-stone-300 px-3 text-xs font-semibold text-stone-700 hover:bg-stone-100"
            >
              Done
            </button>
          </div>
          <p className="mt-2 text-sm text-stone-800">{parseResult.tts_prompt}</p>
          <button
            type="button"
            onClick={onGoToReminders}
            className="mt-4 min-h-[44px] rounded-xl bg-amber-600 px-4 text-xs font-bold text-white hover:bg-amber-700"
          >
            Open Simulated Reminders
          </button>
        </section>
      )}

      {/* Explicit Confirmation & Disambiguation Card (Transaction / Create / Delete) */}
      {voiceState === 'Confirming' && draft && (
        <section
          className={`rounded-2xl border-2 bg-white p-4 shadow-md sm:p-6 ${
            draft.actionKind === 'DELETE_CUSTOMER'
              ? 'border-red-500'
              : draft.actionKind === 'CREATE_CUSTOMER'
                ? 'border-sky-600'
                : 'border-emerald-600'
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-stone-200 pb-3">
            <div className="flex items-center gap-2">
              {draft.actionKind === 'DELETE_CUSTOMER' ? (
                <Trash2 className="h-5 w-5 text-red-700" />
              ) : draft.actionKind === 'CREATE_CUSTOMER' ? (
                <UserPlus className="h-5 w-5 text-sky-700" />
              ) : (
                <ShieldCheck className="h-5 w-5 text-emerald-700" />
              )}
              <h3 className="text-base font-bold text-stone-900">
                {draft.actionKind === 'DELETE_CUSTOMER'
                  ? 'Confirm Removing Customer'
                  : draft.actionKind === 'CREATE_CUSTOMER'
                    ? 'Confirm New Customer'
                    : 'Confirm Ledger Entry'}
              </h3>
            </div>
            {draft.actionKind === 'TRANSACTION' && (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowManualFields((prev) => !prev)}
                  className="inline-flex min-h-[36px] items-center gap-1 rounded-lg border border-stone-300 px-2.5 text-xs font-semibold text-stone-700 hover:bg-stone-100"
                >
                  <Edit3 className="h-3.5 w-3.5" />
                  <span>{showManualFields ? 'Hide Edits' : 'Edit Fields'}</span>
                </button>
              </div>
            )}
          </div>

          {/* Warnings */}
          {parseResult && parseResult.warnings.length > 0 && (
            <div className="mt-3 space-y-1.5">
              {parseResult.warnings.map((w) => (
                <div
                  key={w}
                  className="flex items-start gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-900"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}

          {/* Candidate Selection / Disambiguation */}
          {draft.actionKind !== 'CREATE_CUSTOMER' &&
            parseResult &&
            parseResult.candidates.length > 0 &&
            (parseResult.needs_disambiguation || draft.customerId === null) && (
              <div className="mt-4">
                <div className="text-xs font-bold uppercase tracking-wider text-stone-600">
                  Select Matching Customer
                </div>
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  {parseResult.candidates.map((cand) => {
                    const selected = draft.customerId === cand.id;
                    return (
                      <button
                        key={cand.id}
                        type="button"
                        onClick={() => onSelectCandidate(cand)}
                        className={`flex min-h-[56px] items-center justify-between rounded-xl border p-3 text-left transition ${
                          selected
                            ? 'border-emerald-700 bg-emerald-50 ring-2 ring-emerald-200'
                            : 'border-stone-300 bg-stone-50 hover:border-emerald-600'
                        }`}
                      >
                        <div>
                          <div className="flex items-center gap-1.5 text-sm font-bold text-stone-900">
                            <UserCheck className="h-4 w-4 text-emerald-700" />
                            <span>{cand.name}</span>
                          </div>
                          <div className="text-xs text-stone-600">
                            {cand.phone ?? 'No phone'} • Current: {cand.balance_display}
                          </div>
                        </div>
                        {selected && <Check className="h-5 w-5 text-emerald-700" />}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

          {/* Action-specific body */}
          {draft.actionKind === 'DELETE_CUSTOMER' && (
            <div className="mt-4 space-y-3 rounded-xl border border-red-200 bg-red-50 p-4">
              <div>
                <label className="block text-xs font-bold text-red-900">
                  Customer to Remove
                </label>
                <select
                  value={draft.customerId ?? ''}
                  onChange={(e) => {
                    const val = e.target.value;
                    if (!val) {
                      onUpdateDraft({ customerId: null, customerName: '' });
                    } else {
                      const found = customers.find((c) => c.id === Number(val));
                      if (found) onSelectCandidate(found);
                    }
                  }}
                  className="mt-1 min-h-[48px] w-full rounded-xl border border-red-300 bg-white px-3 text-sm font-semibold text-stone-900"
                >
                  <option value="">-- Select customer to remove --</option>
                  {customers.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name} ({c.balance_display})
                    </option>
                  ))}
                </select>
              </div>
              <p className="text-xs font-medium text-red-800">
                Warning: Removing this customer will permanently delete their khata profile and passbook history.
              </p>
            </div>
          )}

          {draft.actionKind === 'CREATE_CUSTOMER' && (
            <div className="mt-4 grid gap-3 rounded-xl border border-sky-200 bg-sky-50/50 p-4 sm:grid-cols-2">
              <div>
                <label className="block text-xs font-bold text-stone-700">Customer Name *</label>
                <input
                  type="text"
                  value={draft.customerName}
                  onChange={(e) => onUpdateDraft({ customerName: e.target.value, customerId: null })}
                  placeholder="e.g. Kiran Patel"
                  className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 bg-white px-3 text-sm font-semibold text-stone-900"
                />
              </div>
              <div>
                <label className="block text-xs font-bold text-stone-700">
                  Phone Number (optional)
                </label>
                <input
                  type="tel"
                  value={draft.customerPhone}
                  onChange={(e) => onUpdateDraft({ customerPhone: e.target.value })}
                  placeholder="+91 98765 43210"
                  className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 bg-white px-3 text-sm text-stone-900"
                />
              </div>
            </div>
          )}

          {draft.actionKind === 'TRANSACTION' && (() => {
            const parsedAmtPaise = rupeesStrToPaise(draft.amountRupees);
            const curPaise = draft.currentBalancePaise;
            const projectedPaise =
              curPaise !== null && parsedAmtPaise !== null
                ? draft.txType === 'CREDIT'
                  ? curPaise + parsedAmtPaise
                  : curPaise - parsedAmtPaise
                : null;
            return (
            <>
              <div className="mt-4 space-y-3 rounded-xl border border-stone-200 bg-stone-50 p-4">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <div className="text-[11px] font-bold uppercase tracking-wider text-stone-500">
                      Customer
                    </div>
                    <div className="mt-1 text-base font-bold text-stone-900">
                      {draft.customerName || 'Not selected'}
                      {draft.customerId === null && draft.customerName && (
                        <span className="ml-1.5 rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-800">
                          New Account
                        </span>
                      )}
                    </div>
                  </div>

                  <div>
                    <div className="text-[11px] font-bold uppercase tracking-wider text-stone-500">
                      Transaction Type
                    </div>
                    <div
                      className={`mt-1 inline-flex rounded-full px-3 py-1 text-xs font-bold ${
                        draft.txType === 'CREDIT'
                          ? 'bg-rose-100 text-rose-800'
                          : 'bg-emerald-100 text-emerald-800'
                      }`}
                    >
                      {draft.txType === 'CREDIT' ? 'Credit (Udhaar +)' : 'Payment (Jama -)'}
                    </div>
                  </div>
                </div>

                {/* Current -> Transaction -> Projected Balance Breakdown */}
                <div className="grid grid-cols-3 gap-2 border-t border-stone-200 pt-3">
                  <div className="rounded-lg bg-white p-2.5 border border-stone-200">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-stone-500">
                      Current Balance
                    </div>
                    <div className="mt-0.5 text-sm font-extrabold text-stone-900">
                      {curPaise !== null
                        ? curPaise < 0
                          ? `Advance ${formatPaiseInr(Math.abs(curPaise))}`
                          : formatPaiseInr(curPaise)
                        : '—'}
                    </div>
                  </div>

                  <div className="rounded-lg bg-white p-2.5 border border-stone-200">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-stone-500">
                      Transaction
                    </div>
                    <div
                      className={`mt-0.5 text-sm font-extrabold ${
                        draft.txType === 'CREDIT' ? 'text-rose-700' : 'text-emerald-700'
                      }`}
                    >
                      {parsedAmtPaise !== null
                        ? `${draft.txType === 'CREDIT' ? '+' : '-'}${formatPaiseInr(parsedAmtPaise)}`
                        : draft.amountRupees
                          ? `₹${draft.amountRupees}`
                          : '—'}
                    </div>
                  </div>

                  <div className="rounded-lg bg-emerald-50 p-2.5 border border-emerald-200">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-emerald-800">
                      Projected Balance
                    </div>
                    <div className="mt-0.5 text-sm font-extrabold text-emerald-950">
                      {projectedPaise !== null
                        ? projectedPaise < 0
                          ? `Advance ${formatPaiseInr(Math.abs(projectedPaise))}`
                          : formatPaiseInr(projectedPaise)
                        : '—'}
                    </div>
                    <div className="text-[9px] font-semibold text-emerald-700">
                      Not saved yet
                    </div>
                  </div>
                </div>
              </div>

              {(showManualFields || !parseResult || !draft.amountRupees || !draft.customerName || draft.conflictUnresolved) && (
                <div className="mt-4 space-y-3 rounded-xl border border-stone-200 p-4">
                  <div className="text-xs font-bold uppercase tracking-wider text-stone-600">
                    Edit Details Manually
                  </div>

                  <div className="grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      onClick={() => onUpdateDraft({ txType: 'CREDIT' })}
                      className={`min-h-[48px] rounded-xl border text-sm font-bold ${
                        draft.txType === 'CREDIT'
                          ? 'border-rose-700 bg-rose-700 text-white'
                          : 'border-stone-300 bg-white text-stone-800'
                      }`}
                    >
                      Credit (Udhaar +)
                    </button>
                    <button
                      type="button"
                      onClick={() => onUpdateDraft({ txType: 'PAYMENT' })}
                      className={`min-h-[48px] rounded-xl border text-sm font-bold ${
                        draft.txType === 'PAYMENT'
                          ? 'border-emerald-700 bg-emerald-700 text-white'
                          : 'border-stone-300 bg-white text-stone-800'
                      }`}
                    >
                      Payment (Jama -)
                    </button>
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label className="block text-xs font-semibold text-stone-700">
                        Existing Customer (optional)
                      </label>
                      <select
                        value={draft.customerId ?? ''}
                        onChange={(e) => {
                          const val = e.target.value;
                          if (!val) {
                            onUpdateDraft({
                              customerId: null,
                              currentBalancePaise: draft.customerName.trim() ? 0 : null,
                              isNewCustomer: Boolean(draft.customerName.trim()),
                            });
                          } else {
                            const found = customers.find((c) => c.id === Number(val));
                            if (found) {
                              onSelectCandidate(found);
                            }
                          }
                        }}
                        className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 bg-white px-3 text-sm text-stone-900"
                      >
                        <option value="">-- Create or type new customer --</option>
                        {customers.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.name} ({c.balance_display})
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label className="block text-xs font-semibold text-stone-700">
                        Customer Name
                      </label>
                      <input
                        type="text"
                        value={draft.customerName}
                        onChange={(e) =>
                          onUpdateDraft({
                            customerName: e.target.value,
                            customerId: null,
                            currentBalancePaise: e.target.value.trim() ? 0 : null,
                            isNewCustomer: Boolean(e.target.value.trim()),
                          })
                        }
                        placeholder="e.g. Ramesh Kumar"
                        className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 bg-white px-3 text-sm text-stone-900"
                      />
                    </div>
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label className="block text-xs font-semibold text-stone-700">
                        Amount (₹)
                      </label>
                      <input
                        type="number"
                        step="0.01"
                        min="0.01"
                        inputMode="decimal"
                        value={draft.amountRupees}
                        onChange={(e) => onUpdateDraft({ amountRupees: e.target.value })}
                        placeholder="e.g. 100"
                        className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 bg-white px-3 text-sm font-semibold text-stone-900"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-stone-700">
                        Item / Note (optional)
                      </label>
                      <input
                        type="text"
                        value={draft.note}
                        onChange={(e) => onUpdateDraft({ note: e.target.value })}
                        placeholder="e.g. Milk, Rice 5kg"
                        className="mt-1 min-h-[48px] w-full rounded-xl border border-stone-300 bg-white px-3 text-sm text-stone-900"
                      />
                    </div>
                  </div>
                </div>
              )}
            </>
            );
          })()}

          {/* Voice Confirmation Banner */}
          {micSupported && (
            <div
              className={`mt-4 flex flex-wrap items-center justify-between gap-2.5 rounded-xl border p-3 ${
                isListeningForConfirmation
                  ? 'border-rose-300 bg-rose-50 text-rose-950'
                  : confirmationState?.stage === 'unclear'
                    ? 'border-amber-300 bg-amber-50 text-amber-950'
                    : confirmationState?.stage === 'recognized'
                      ? 'border-emerald-300 bg-emerald-50 text-emerald-950'
                      : 'border-sky-200 bg-sky-50 text-sky-950'
              }`}
            >
              <div className="flex items-start gap-2 text-xs font-medium">
                <Mic
                  className={`mt-0.5 h-4 w-4 shrink-0 ${
                    isListeningForConfirmation
                      ? 'animate-pulse text-rose-600'
                      : confirmationState?.stage === 'unclear'
                        ? 'text-amber-700'
                        : confirmationState?.stage === 'recognized'
                          ? 'text-emerald-700'
                          : 'text-sky-700'
                  }`}
                />
                <div className="space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2 font-bold">
                    <span>{getConfirmationStageLabel(confirmationState?.stage)}</span>
                    {confirmationState && confirmationState.attempt > 0 && (
                      <span className="rounded bg-white/80 px-1.5 py-0.5 text-[10px] font-bold">
                        {confirmationState.usingEnglishFallback
                          ? `English fallback ${confirmationState.attempt}/${confirmationState.maxAttempts}`
                          : `Attempt ${confirmationState.attempt}/${confirmationState.maxAttempts}`}
                      </span>
                    )}
                  </div>

                  {confirmationState?.recognizedTranscript && (
                    <div className="text-[11px]">
                      <span className="font-bold">You said:</span>{' '}
                      <span>&ldquo;{confirmationState.recognizedTranscript}&rdquo;</span>
                      {confirmationState.decision?.classification === 'CONFIRM' ? (
                        <span className="ml-2 font-bold text-emerald-800">
                          • Confirmation understood: Confirmed
                        </span>
                      ) : confirmationState.decision?.classification === 'CANCEL' ? (
                        <span className="ml-2 font-bold text-rose-800">
                          • Confirmation understood: Cancel
                        </span>
                      ) : (
                        <span className="ml-2 font-bold text-amber-900">
                          • Please say Okay, No, Avunu or Haan.
                        </span>
                      )}
                    </div>
                  )}

                  <div className="text-[11px] opacity-90">
                    {isListeningForConfirmation && interimTranscript
                      ? `Hearing: “${interimTranscript}”`
                      : (confirmationState?.hint ??
                        confirmationHint ??
                        localizedStrings.confirmHint)}
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={isSubmitting}
                  onClick={
                    isListeningForConfirmation
                      ? onStopConfirmationListening
                      : () => onStartConfirmationListening()
                  }
                  className={`inline-flex min-h-[40px] items-center gap-1.5 rounded-xl px-3 text-xs font-bold ${
                    isListeningForConfirmation
                      ? 'bg-rose-600 text-white hover:bg-rose-700'
                      : 'bg-sky-700 text-white hover:bg-sky-800'
                  }`}
                >
                  {isListeningForConfirmation ? (
                    <>
                      <MicOff className="h-3.5 w-3.5" />
                      <span>Pause Mic</span>
                    </>
                  ) : (
                    <>
                      <Mic className="h-3.5 w-3.5" />
                      <span>
                        {confirmationState?.retriesExhausted || confirmationState?.stage === 'unclear'
                          ? 'Try speaking again'
                          : 'Listen Okay / No'}
                      </span>
                    </>
                  )}
                </button>

                {!isListeningForConfirmation && language !== 'en-IN' && (
                  <button
                    type="button"
                    disabled={isSubmitting}
                    onClick={() => onStartConfirmationListening('en-IN')}
                    className="inline-flex min-h-[40px] items-center rounded-xl border border-sky-300 bg-white px-3 text-xs font-bold text-sky-900 hover:bg-sky-100"
                  >
                    Retry in English
                  </button>
                )}
              </div>
            </div>
          )}

          {/* Confirm / Retry / Cancel Buttons */}
          <div className="mt-4 grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <button
              type="button"
              disabled={isSubmitting}
              onClick={() => void onConfirmDraft()}
              className={`inline-flex min-h-[52px] items-center justify-center gap-2 rounded-xl px-4 text-sm font-bold text-white shadow-sm disabled:cursor-not-allowed disabled:opacity-45 sm:col-span-1 ${
                draft.actionKind === 'DELETE_CUSTOMER'
                  ? 'bg-red-700 hover:bg-red-800'
                  : 'bg-emerald-700 hover:bg-emerald-800'
              }`}
            >
              <Check className="h-5 w-5" />
              <span>
                {isSubmitting
                  ? 'Processing...'
                  : draft.actionKind === 'DELETE_CUSTOMER'
                    ? 'Confirm Delete'
                    : draft.actionKind === 'CREATE_CUSTOMER'
                      ? 'Confirm Add'
                      : 'Confirm'}
              </span>
            </button>

            <button
              type="button"
              disabled={isSubmitting}
              onClick={onStartListening}
              className="inline-flex min-h-[52px] items-center justify-center gap-2 rounded-xl border border-stone-300 bg-stone-50 px-4 text-sm font-semibold text-stone-800 hover:bg-stone-100"
            >
              <RotateCcw className="h-4 w-4" />
              <span>Retry</span>
            </button>

            <button
              type="button"
              disabled={isSubmitting}
              onClick={onCancelDraft}
              className="inline-flex min-h-[52px] items-center justify-center gap-2 rounded-xl border border-red-300 bg-red-50 px-4 text-sm font-semibold text-red-800 hover:bg-red-100"
            >
              <X className="h-4 w-4" />
              <span>Cancel</span>
            </button>
          </div>
        </section>
      )}

      {/* Success Receipt Cards */}
      {voiceState === 'Success' && (committedTx || createdCustomer || deletedCustomer) && (
        <section className="rounded-2xl border-2 border-emerald-500 bg-emerald-50 p-5 shadow-sm">
          <div className="flex items-start gap-3">
            <CheckCircle2 className="mt-0.5 h-6 w-6 shrink-0 text-emerald-700" />
            <div className="flex-1">
              {committedTx && (
                <>
                  <h3 className="text-base font-bold text-emerald-950">
                    Transaction Recorded ({committedTx.amount_display})
                  </h3>
                  <p className="mt-1 text-sm text-emerald-900">
                    {committedTx.tx_type === 'CREDIT' ? 'Added to' : 'Payment received from'}{' '}
                    <span className="font-bold">{committedTx.customer_name}</span>. Updated balance:{' '}
                    <span className="font-bold">{committedTx.balance_after_display}</span>.
                  </p>
                </>
              )}

              {createdCustomer && (
                <>
                  <h3 className="text-base font-bold text-emerald-950">
                    Customer Added ({createdCustomer.name})
                  </h3>
                  <p className="mt-1 text-sm text-emerald-900">
                    New khata created for <span className="font-bold">{createdCustomer.name}</span>.
                  </p>
                </>
              )}

              {deletedCustomer && (
                <>
                  <h3 className="text-base font-bold text-emerald-950">
                    Customer Removed ({deletedCustomer.deleted_name})
                  </h3>
                  <p className="mt-1 text-sm text-emerald-900">
                    Removed <span className="font-bold">{deletedCustomer.deleted_name}</span> from VoiceKhata.
                  </p>
                </>
              )}

              <div className="mt-4 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={onStartListening}
                  className="inline-flex min-h-[48px] items-center gap-2 rounded-xl bg-emerald-700 px-4 text-sm font-bold text-white hover:bg-emerald-800"
                >
                  <Mic className="h-4 w-4" />
                  <span>Speak Another</span>
                </button>
                {(committedTx || createdCustomer) && (
                  <button
                    type="button"
                    onClick={() =>
                      onViewCustomer(
                        committedTx ? committedTx.customer_id : createdCustomer!.id,
                      )
                    }
                    className="inline-flex min-h-[48px] items-center gap-2 rounded-xl border border-emerald-700 bg-white px-4 text-sm font-semibold text-emerald-900 hover:bg-emerald-100"
                  >
                    <span>Open Passbook</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={onResetToIdle}
                  className="inline-flex min-h-[48px] items-center rounded-xl border border-stone-300 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-100"
                >
                  <span>Done</span>
                </button>
              </div>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
