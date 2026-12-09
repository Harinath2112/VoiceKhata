import { useEffect, useRef, useState } from 'react';
import {
  Check,
  ChevronDown,
  ChevronUp,
  HelpCircle,
  MessageSquare,
  Mic,
  MicOff,
  Send,
  Sparkles,
  X,
} from 'lucide-react';
import { R3ApiError, r3Api } from '../../services/r3Api';
import {
  isSpeechRecognitionSupported,
  speakText,
  startSpeechRecognition,
  stopSpeaking,
} from '../../services/speech';
import { formatPaiseInr } from '../../utils/format';
import type { R3Transaction, R3TxKind, R3VoiceParseResult } from '../../types/r3';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { InlineBanner, PageHeader } from '../ui/FeedbackStates';
import { StatusBadge, TxTypeBadge } from '../ui/StatusBadge';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
  shopName: string;
  defaultLanguage: string;
  onDataChanged: () => void;
}

type VoiceUiState =
  | 'Ready'
  | 'Listening'
  | 'Processing'
  | 'Awaiting confirmation'
  | 'Transaction saved'
  | 'Cancelled'
  | 'Recognition error'
  | 'Microphone unavailable';

const COMMAND_GROUPS = [
  {
    title: 'Record Credit (Udhar)',
    commands: ['Add 200 credit to Ramesh', 'Ramesh took 500 rice credit'],
  },
  {
    title: 'Record Repayment',
    commands: ['Ramesh paid 100', 'Received 250 from Ramesh'],
  },
  {
    title: 'Balance & History',
    commands: ['How much total due?', 'How much does Ramesh owe?'],
  },
];

export function R3VoiceTab({
  accessToken,
  shopId,
  shopContextVersion,
  shopName,
  defaultLanguage,
  onDataChanged,
}: Props) {
  const speechAvailable = isSpeechRecognitionSupported();
  const [language, setLanguage] = useState<'en-IN' | 'hi-IN' | 'te-IN'>(
    defaultLanguage === 'hi-IN' || defaultLanguage === 'te-IN' ? defaultLanguage : 'en-IN',
  );
  const [transcript, setTranscript] = useState('');
  const [listening, setListening] = useState(false);
  const [busy, setBusy] = useState(false);
  const [uiState, setUiState] = useState<VoiceUiState>(
    speechAvailable ? 'Ready' : 'Microphone unavailable',
  );
  const [result, setResult] = useState<R3VoiceParseResult | null>(null);
  const [committedTx, setCommittedTx] = useState<R3Transaction | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mobileCommandsOpen, setMobileCommandsOpen] = useState(false);

  const micRef = useRef<{ stop: () => void; abort: () => void } | null>(null);
  const parseAbortRef = useRef<AbortController | null>(null);

  // Clear all voice state and stop mic/speech whenever shopId changes
  useEffect(() => {
    micRef.current?.abort();
    micRef.current = null;
    parseAbortRef.current?.abort();
    parseAbortRef.current = null;
    stopSpeaking();
    setListening(false);
    setTranscript('');
    setResult(null);
    setCommittedTx(null);
    setError(null);
    setUiState(isSpeechRecognitionSupported() ? 'Ready' : 'Microphone unavailable');
  }, [shopId]);

  useEffect(() => {
    return () => {
      micRef.current?.abort();
      parseAbortRef.current?.abort();
      stopSpeaking();
    };
  }, []);

  const runParse = async (text: string) => {
    const clean = text.trim();
    if (!clean) return;
    parseAbortRef.current?.abort();
    const controller = new AbortController();
    parseAbortRef.current = controller;

    setBusy(true);
    setUiState('Processing');
    setError(null);
    setCommittedTx(null);
    try {
      const res = await r3Api.parseVoice(
        accessToken,
        { transcript: clean, language },
        controller.signal,
        { shopId, shopContextVersion },
      );
      if (controller.signal.aborted || res.shop_id !== shopId) return;
      setResult(res);
      setUiState(res.can_commit && res.confirmation_token ? 'Awaiting confirmation' : 'Ready');
      if (res.spoken_reply) {
        void speakText(res.spoken_reply, language);
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(err instanceof R3ApiError ? err.detail : 'Failed to parse voice command.');
      setUiState('Recognition error');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };

  const handleToggleMic = () => {
    if (listening) {
      micRef.current?.stop();
      setListening(false);
      setUiState('Ready');
      return;
    }
    if (!isSpeechRecognitionSupported()) {
      setUiState('Microphone unavailable');
      setError('Browser speech recognition is unavailable here. Type a command below.');
      return;
    }
    setError(null);
    setListening(true);
    setUiState('Listening');
    micRef.current = startSpeechRecognition({
      mode: 'command',
      language,
      onInterim: (interim) => setTranscript(interim),
      onFinal: (finalRes) => {
        setListening(false);
        setTranscript(finalRes.primaryTranscript);
        void runParse(finalRes.primaryTranscript);
      },
      onError: (msg) => {
        setListening(false);
        setUiState('Recognition error');
        setError(msg);
      },
      onEnd: () => {
        setListening(false);
        setUiState((prev) => (prev === 'Listening' ? 'Ready' : prev));
      },
    });
  };

  const handleConfirm = async () => {
    if (
      busy ||
      !result ||
      !result.can_commit ||
      !result.confirmation_token ||
      !result.client_tx_id ||
      !result.parsed.matched_customer_id ||
      !result.parsed.amount_paise
    ) {
      return;
    }
    if (result.shop_id !== shopId) {
      setError('Shop changed. Please speak or submit your command again.');
      setResult(null);
      setUiState('Ready');
      return;
    }
    setBusy(true);
    setUiState('Processing');
    setError(null);
    try {
      const tx = await r3Api.commitTransaction(
        accessToken,
        {
          customer_id: result.parsed.matched_customer_id,
          tx_type: result.intent as R3TxKind,
          amount_paise: result.parsed.amount_paise,
          note: result.parsed.note ?? '',
          source: 'VOICE',
          raw_transcript: result.transcript,
          client_tx_id: result.client_tx_id,
          confirmation_token: result.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      setCommittedTx(tx);
      setResult(null);
      setUiState('Transaction saved');
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to confirm transaction.');
      setUiState('Recognition error');
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async () => {
    if (busy) return;
    if (!result?.client_tx_id || !result.confirmation_token) {
      setResult(null);
      setUiState('Cancelled');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await r3Api.cancelTransaction(
        accessToken,
        {
          client_tx_id: result.client_tx_id,
          confirmation_token: result.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      if (res.cancelled) {
        setResult({
          ...result,
          can_commit: false,
          confirmation_token: null,
          confirmation_prompt: null,
          assistant_reply: 'Pending voice transaction cancelled.',
        });
        setUiState('Cancelled');
      }
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to cancel pending voice transaction.');
    } finally {
      setBusy(false);
    }
  };

  const stateTone =
    uiState === 'Transaction saved'
      ? 'emerald'
      : uiState === 'Awaiting confirmation'
        ? 'amber'
        : uiState === 'Recognition error' || uiState === 'Microphone unavailable'
          ? 'rose'
          : 'slate';

  return (
    <div className="space-y-5">
      <PageHeader
        title="Voice Assistant"
        subtitle={`Conversational khata workspace for ${shopName}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge label={uiState} tone={stateTone} />
            <label htmlFor="voice-lang-select" className="sr-only">
              Voice language
            </label>
            <select
              id="voice-lang-select"
              aria-label="Voice language"
              value={language}
              onChange={(e) => setLanguage(e.target.value as 'en-IN' | 'hi-IN' | 'te-IN')}
              className="min-h-[38px] rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-[#0F172A]"
            >
              <option value="en-IN">English (India)</option>
              <option value="hi-IN">Hindi (हिन्दी)</option>
              <option value="te-IN">Telugu (తెలుగు)</option>
            </select>
          </div>
        }
      />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Main Conversation Workspace */}
        <div className="space-y-4 lg:col-span-8">
          <Card className="overflow-hidden border-emerald-200/80 bg-white">
            {/* Mic & Live Status Bar */}
            <div className="border-b border-slate-100 bg-gradient-to-r from-[#064E3B] to-[#065F46] px-5 py-5 text-white">
              <div className="flex flex-col items-center gap-4 sm:flex-row sm:justify-between">
                <div className="flex items-center gap-4">
                  <button
                    type="button"
                    onClick={handleToggleMic}
                    aria-label={listening ? 'Stop microphone' : 'Start speaking'}
                    className={`flex h-16 w-16 shrink-0 items-center justify-center rounded-full shadow-lg transition ${
                      listening
                        ? 'vk-mic-pulse bg-rose-500 text-white hover:bg-rose-600'
                        : 'bg-white text-[#064E3B] hover:bg-[#D1FAE5]'
                    }`}
                  >
                    {listening ? <MicOff className="h-7 w-7" /> : <Mic className="h-7 w-7" />}
                  </button>
                  <div className="text-left">
                    <div className="text-base font-semibold">
                      {listening
                        ? 'Listening now...'
                        : speechAvailable
                          ? 'Speak or type a khata command'
                          : 'Typed command mode'}
                    </div>
                    <p className="mt-0.5 text-xs text-emerald-100">
                      {listening
                        ? 'Speak clearly in your selected language.'
                        : speechAvailable
                          ? 'Tap the microphone to record, or enter a command below.'
                          : 'Browser speech recognition is unavailable — type your command below.'}
                    </p>
                  </div>
                </div>

                {/* Waveform visualizer: animates ONLY when actually listening */}
                <div className="flex h-7 items-center gap-1.5 rounded-full bg-white/10 px-3" aria-hidden="true">
                  {[0, 1, 2, 3, 4, 5, 6].map((idx) => (
                    <span
                      key={idx}
                      style={{ animationDelay: `${idx * 90}ms` }}
                      className={`w-1.5 rounded-full transition-all ${
                        listening ? 'vk-wave-bar h-5 bg-[#D1FAE5]' : 'h-2 bg-emerald-200/50'
                      }`}
                    />
                  ))}
                </div>
              </div>
            </div>

            {/* Conversation Stream */}
            <div className="space-y-4 bg-[#F8FAF9] p-5">
              {error && <InlineBanner tone="error" message={error} />}

              {committedTx && (
                <InlineBanner
                  tone="success"
                  title="Transaction Saved"
                  message={`${committedTx.tx_type} of ${committedTx.amount_display} recorded for ${committedTx.customer_name}.`}
                />
              )}

              {!result && !committedTx && !error && (
                <div className="rounded-2xl border border-dashed border-slate-200 bg-white px-5 py-7 text-center">
                  <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-xl bg-[#D1FAE5] text-[#064E3B]">
                    <MessageSquare className="h-5 w-5" />
                  </div>
                  <h2 className="mt-3 text-base font-semibold text-[#0F172A]">
                    Ready for your command
                  </h2>
                  <p className="mx-auto mt-1 max-w-md text-xs text-[#475569]">
                    Ask for customer dues, record credit, or log a repayment. Financial entries
                    always show a confirmation card before saving to your ledger.
                  </p>
                </div>
              )}

              {result && (
                <div className="space-y-4">
                  {/* User transcript bubble */}
                  <div className="flex justify-end">
                    <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-[#064E3B] px-4 py-2.5 text-sm font-medium text-white shadow-sm">
                      &ldquo;{result.transcript}&rdquo;
                    </div>
                  </div>

                  {/* Assistant reply bubble */}
                  <div className="flex items-start gap-3">
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#D1FAE5] text-[#064E3B]">
                      <MessageSquare className="h-4 w-4" />
                    </div>
                    <div className="flex-1 rounded-2xl rounded-tl-sm border border-slate-200 bg-white p-4 shadow-sm">
                      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
                        <span>Intent: {result.intent}</span>
                        <span>Confidence: {Math.round(result.confidence * 100)}%</span>
                      </div>
                      <p className="text-[15px] font-medium text-[#0F172A]">{result.assistant_reply}</p>
                    </div>
                  </div>

                  {/* Transaction Confirmation Card */}
                  {result.can_commit && result.confirmation_token && result.parsed.amount_paise && (
                    <div className="rounded-2xl border border-amber-200 bg-amber-50/80 p-4 shadow-sm">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="text-sm font-semibold text-[#0F172A]">
                          Confirm Ledger Entry: {result.parsed.matched_customer_name ?? 'Customer'}
                        </div>
                        <TxTypeBadge txType={result.intent} />
                      </div>

                      <div className="mt-3 grid grid-cols-1 gap-2 rounded-xl bg-white p-3.5 text-xs sm:grid-cols-3">
                        <div>
                          <div className="text-[#475569]">Amount</div>
                          <div className="mt-0.5 text-lg font-bold text-[#0F172A] tabular-nums">
                            {formatPaiseInr(result.parsed.amount_paise)}
                          </div>
                        </div>
                        {result.current_balance_paise != null && (
                          <div>
                            <div className="text-[#475569]">Current Balance</div>
                            <div className="mt-0.5 text-sm font-semibold text-[#0F172A] tabular-nums">
                              {formatPaiseInr(result.current_balance_paise)}
                            </div>
                          </div>
                        )}
                        {result.projected_balance_paise != null && (
                          <div>
                            <div className="text-[#475569]">Resulting Balance</div>
                            <div className="mt-0.5 text-sm font-bold text-[#059669] tabular-nums">
                              {formatPaiseInr(result.projected_balance_paise)}
                            </div>
                          </div>
                        )}
                      </div>

                      <div className="mt-3.5 flex flex-wrap gap-2">
                        <Button type="button" size="sm" loading={busy} onClick={() => void handleConfirm()}>
                          <Check className="h-4 w-4" />
                          Confirm & Save
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={busy}
                          onClick={() => void handleCancel()}
                        >
                          <X className="h-4 w-4" />
                          Cancel
                        </Button>
                      </div>
                    </div>
                  )}

                  {result.history_transactions.length > 0 && (
                    <div className="rounded-xl border border-slate-200 bg-white p-3.5">
                      <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-[#475569]">
                        Recent Matching Transactions
                      </div>
                      <ul className="divide-y divide-slate-100">
                        {result.history_transactions.map((tx) => (
                          <li key={tx.id} className="flex items-center justify-between py-2 text-xs">
                            <span className="text-[#475569]">
                              {tx.tx_type} • {new Date(tx.created_at).toLocaleDateString()}
                            </span>
                            <span className="font-semibold text-[#0F172A] tabular-nums">{tx.amount_display}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Typed Command Input Dock */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void runParse(transcript);
              }}
              className="border-t border-slate-200 bg-white p-4"
            >
              <label htmlFor="voice-command-input" className="mb-1.5 block text-xs font-semibold text-[#475569]">
                Command Input
              </label>
              <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  id="voice-command-input"
                  type="text"
                  value={transcript}
                  onChange={(e) => setTranscript(e.target.value)}
                  placeholder='e.g. "Add 200 credit to Ramesh" or "How much total due?"'
                  className="min-h-[46px] flex-1 rounded-xl border border-slate-300 bg-[#F8FAF9] px-3.5 text-sm text-[#0F172A] placeholder:text-slate-400 focus:bg-white"
                />
                <Button type="submit" loading={busy} disabled={busy || !transcript.trim()}>
                  <Send className="h-4 w-4" />
                  Run Command
                </Button>
              </div>
            </form>
          </Card>

          {/* Mobile Expandable Command Suggestions */}
          <div className="lg:hidden">
            <Card className="p-3.5">
              <button
                type="button"
                onClick={() => setMobileCommandsOpen((prev) => !prev)}
                aria-expanded={mobileCommandsOpen}
                className="flex w-full items-center justify-between text-left text-xs font-semibold text-[#0F172A]"
              >
                <span className="inline-flex items-center gap-1.5">
                  <Sparkles className="h-4 w-4 text-[#059669]" />
                  Supported Example Commands
                </span>
                {mobileCommandsOpen ? (
                  <ChevronUp className="h-4 w-4 text-[#475569]" />
                ) : (
                  <ChevronDown className="h-4 w-4 text-[#475569]" />
                )}
              </button>
              {mobileCommandsOpen && (
                <div className="mt-3 space-y-3 border-t border-slate-100 pt-3">
                  {COMMAND_GROUPS.map((group) => (
                    <div key={group.title}>
                      <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
                        {group.title}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {group.commands.map((cmd) => (
                          <button
                            key={cmd}
                            type="button"
                            onClick={() => {
                              setTranscript(cmd);
                              void runParse(cmd);
                            }}
                            className="rounded-lg border border-slate-200 bg-[#F8FAF9] px-2.5 py-1.5 text-xs font-medium text-[#0F172A] hover:border-[#059669]"
                          >
                            {cmd}
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </div>
        </div>

        {/* Desktop Secondary Panel: Supported Commands & Helpful Instructions */}
        <aside className="hidden space-y-4 lg:col-span-4 lg:block">
          <Card className="p-5">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-[#059669]" />
              <h2 className="text-base font-semibold text-[#0F172A]">Example Commands</h2>
            </div>
            <p className="mt-1 text-xs text-[#475569]">
              Click any example to test it against {shopName}.
            </p>
            <div className="mt-4 space-y-4">
              {COMMAND_GROUPS.map((group) => (
                <div key={group.title}>
                  <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
                    {group.title}
                  </div>
                  <div className="space-y-1.5">
                    {group.commands.map((cmd) => (
                      <button
                        key={cmd}
                        type="button"
                        onClick={() => {
                          setTranscript(cmd);
                          void runParse(cmd);
                        }}
                        className="flex w-full items-center justify-between rounded-xl border border-slate-200 bg-[#F8FAF9] px-3 py-2 text-left text-xs font-medium text-[#0F172A] transition hover:border-[#059669] hover:bg-[#D1FAE5]/30"
                      >
                        <span className="truncate">{cmd}</span>
                        <Send className="h-3.5 w-3.5 shrink-0 text-[#059669]" />
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </Card>

          <Card className="p-5">
            <div className="flex items-center gap-2">
              <HelpCircle className="h-4 w-4 text-[#059669]" />
              <h2 className="text-base font-semibold text-[#0F172A]">How Safety Works</h2>
            </div>
            <ul className="mt-3 space-y-2 text-xs text-[#475569]">
              <li>1. Voice commands are parsed for the active shop only.</li>
              <li>2. Credit and repayment entries require explicit confirmation.</li>
              <li>3. Switching shops clears pending confirmations automatically.</li>
            </ul>
          </Card>
        </aside>
      </div>
    </div>
  );
}
