import { useEffect, useRef, useState } from 'react';
import {
  Check,
  ChevronDown,
  ChevronUp,
  HelpCircle,
  MessageSquare,
  Mic,
  MicOff,
  RotateCcw,
  Send,
  Sparkles,
  Square,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { R3ApiError, r3Api } from '../../services/r3Api';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../hooks/useTranslation';
import { R3_LANGUAGE_OPTIONS, type R3Language } from '../../types/auth';
import {
  PendingInvalidationController,
  hasExecutablePending,
  routeTypedConfirmationInput,
} from '../../utils/pendingConfirmationGuard';
import {
  ConfirmationLifecycleController,
  formatConfirmationDiagnostic,
  type ConfirmationSnapshot,
} from '../../utils/confirmationLifecycle';
import {
  isSpeechPlaying,
  isSpeechRecognitionSupported,
  speakText,
  startSpeechRecognition,
  stopSpeaking,
} from '../../services/speech';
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
  selectedCustomerContext?: { id: number; name: string } | null;
  onClearCustomerContext?: () => void;
  onOpenCustomerProfile?: (customerId: number) => void;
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
  selectedCustomerContext = null,
  onClearCustomerContext,
  onOpenCustomerProfile,
  onDataChanged,
}: Props) {
  const { user } = useAuth();
  const { t, formatCurrency, formatDate, mapError } = useTranslation();
  const speechAvailable = isSpeechRecognitionSupported();
  const voiceStorageKey = user?.id != null ? `vk_voice_lang:user:${user.id}` : 'vk_voice_lang:anon';
  const spokenStorageKey = user?.id != null ? `vk_voice_spoken:user:${user.id}` : 'vk_voice_spoken:anon';

  const [spokenEnabled, setSpokenEnabledState] = useState<boolean>(() => {
    try {
      const saved = typeof window !== 'undefined' ? window.localStorage.getItem(spokenStorageKey) : null;
      return saved === 'false' ? false : true;
    } catch {
      return true;
    }
  });

  const setSpokenEnabled = (next: boolean) => {
    setSpokenEnabledState(next);
    if (!next) {
      stopSpeaking();
      setSpeaking(false);
    }
    try {
      if (typeof window !== 'undefined' && window.localStorage) {
        window.localStorage.setItem(spokenStorageKey, String(next));
      }
    } catch {
      // ignore
    }
  };

  const [language, setLanguageState] = useState<R3Language>(() => {
    try {
      const saved = typeof window !== 'undefined' ? window.localStorage.getItem(voiceStorageKey) : null;
      if (saved && R3_LANGUAGE_OPTIONS.some((o) => o.code === saved)) {
        return saved as R3Language;
      }
    } catch {
      // ignore
    }
    return R3_LANGUAGE_OPTIONS.some((o) => o.code === defaultLanguage)
      ? (defaultLanguage as R3Language)
      : 'en-IN';
  });

  const setLanguage = (next: R3Language) => {
    langRef.current = next;
    micEpochRef.current += 1;
    parseEpochRef.current += 1;
    micRef.current?.abort();
    micRef.current = null;
    parseAbortRef.current?.abort();
    parseAbortRef.current = null;
    stopSpeaking();
    confirmLifecycleRef.current?.reset();
    confirmLockRef.current = false;
    setSpeaking(false);
    setListening(false);
    setSpokenNotice(null);
    setConfirmSnapshot(null);
    setLanguageState(next);
    try {
      if (typeof window !== 'undefined' && window.localStorage) {
        window.localStorage.setItem(voiceStorageKey, next);
      }
    } catch {
      // ignore
    }
  };
  const [transcript, setTranscript] = useState('');
  const [listening, setListening] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [invalidationBlocked, setInvalidationBlocked] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [lastSpoken, setLastSpoken] = useState<{ text: string; lang: R3Language } | null>(null);
  const [spokenNotice, setSpokenNotice] = useState<string | null>(null);
  const [uiState, setUiState] = useState<VoiceUiState>(
    speechAvailable ? 'Ready' : 'Microphone unavailable',
  );
  const [result, setResult] = useState<R3VoiceParseResult | null>(null);
  const [committedTx, setCommittedTx] = useState<R3Transaction | null>(null);
  const [createdCustomerName, setCreatedCustomerName] = useState<string | null>(null);
  const [contextToken, setContextToken] = useState<string | null>(null);
  const [conversationContext, setConversationContext] = useState<
    R3VoiceParseResult['conversation_context'] | null
  >(null);
  const [contextExpiredNotice, setContextExpiredNotice] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mobileCommandsOpen, setMobileCommandsOpen] = useState(false);
  const [confirmSnapshot, setConfirmSnapshot] = useState<ConfirmationSnapshot | null>(null);

  const micRef = useRef<{ stop: () => void; abort: () => void } | null>(null);
  const micEpochRef = useRef<number>(0);
  const shopIdRef = useRef<number>(shopId);
  shopIdRef.current = shopId;
  const langRef = useRef<R3Language>(language);
  langRef.current = language;
  const prevShopIdRef = useRef<number>(shopId);
  const unmountedRef = useRef<boolean>(false);
  const parseAbortRef = useRef<AbortController | null>(null);
  const parseEpochRef = useRef<number>(0);
  const invalidationRef = useRef(new PendingInvalidationController());
  const confirmLockRef = useRef<boolean>(false);
  const confirmLifecycleRef = useRef<ConfirmationLifecycleController | null>(null);
  const resultRef = useRef<R3VoiceParseResult | null>(null);
  resultRef.current = result;
  const uiStateRef = useRef<VoiceUiState>(uiState);
  uiStateRef.current = uiState;
  const invalidationBlockedRef = useRef<boolean>(invalidationBlocked);
  invalidationBlockedRef.current = invalidationBlocked;
  const latestLifecycleHandlersRef = useRef<{
    speak: (text: string, lang: R3Language, force?: boolean, onCompleteCb?: () => void) => void;
    onCommit: (targetResult: R3VoiceParseResult | null) => Promise<void>;
    onCancel: (targetResult: R3VoiceParseResult | null) => Promise<void>;
  } | null>(null);

  const ensurePendingCancelled = async (): Promise<boolean> => {
    if (!hasExecutablePending(result)) {
      setInvalidationBlocked(false);
      return true;
    }
    const startShopId = shopIdRef.current;
    const startEpoch = micEpochRef.current;
    setInvalidationBlocked(true);
    setCancelling(true);
    try {
      const outcome = await invalidationRef.current.cancelPending(
        result,
        startShopId,
        (clientTxId, confirmationToken) =>
          r3Api.cancelTransaction(
            accessToken,
            { client_tx_id: clientTxId, confirmation_token: confirmationToken },
            { shopId: startShopId, shopContextVersion },
          ),
        mapError,
      );
      if (
        unmountedRef.current ||
        shopIdRef.current !== startShopId ||
        micEpochRef.current !== startEpoch
      ) {
        return false;
      }
      if (outcome.ok) {
        setInvalidationBlocked(false);
        setResult(null);
        setUiState('Ready');
        return true;
      }
      setError(outcome.error ?? mapError(undefined));
      return false;
    } finally {
      if (!unmountedRef.current && shopIdRef.current === startShopId) {
        setCancelling(false);
      }
    }
  };

  const speakAssistantResponse = (
    text: string,
    lang: R3Language,
    force = false,
    onCompleteCb?: () => void,
  ) => {
    const clean = text.trim();
    if (!clean) {
      onCompleteCb?.();
      return;
    }
    setLastSpoken({ text: clean, lang });
    setSpokenNotice(null);
    if (!spokenEnabled && !force) {
      onCompleteCb?.();
      return;
    }
    // Self-confirmation prevention: abort any active mic recognition before playback
    micEpochRef.current += 1;
    micRef.current?.abort();
    micRef.current = null;
    setListening(false);

    const startShopId = shopIdRef.current;
    const startEpoch = micEpochRef.current;
    setSpeaking(true);
    speakText(clean, lang, {
      authToken: accessToken,
      onDiagnostic: (diag) => {
        if (unmountedRef.current || shopIdRef.current !== startShopId || langRef.current !== lang) return;
        if (diag.status === 'no_compatible_voice' || diag.status === 'unsupported') {
          setSpokenNotice(t('voice.spokenUnavailable'));
        }
      },
      onComplete: () => {
        if (
          unmountedRef.current ||
          shopIdRef.current !== startShopId ||
          langRef.current !== lang ||
          micEpochRef.current !== startEpoch
        ) {
          return;
        }
        setSpeaking(false);
        onCompleteCb?.();
      },
    });
  };

  const getConfirmLifecycle = (): ConfirmationLifecycleController => {
    if (confirmLifecycleRef.current) {
      return confirmLifecycleRef.current;
    }
    const isDev = Boolean((import.meta as { env?: { DEV?: boolean } }).env?.DEV);
    const controller = new ConfirmationLifecycleController({
      speak: (text, lang, onComplete) => {
        latestLifecycleHandlersRef.current?.speak(text, lang as R3Language, false, onComplete);
      },
      stopSpeak: () => {
        stopSpeaking();
        setSpeaking(false);
      },
      startMic: (callbacks) => startSpeechRecognition(callbacks),
      canUseMic: () =>
        isSpeechRecognitionSupported() &&
        !unmountedRef.current &&
        !invalidationBlockedRef.current &&
        !invalidationRef.current.isCancelling(),
      confirmLockRef,
      getSessionState: () => uiStateRef.current,
      canAcceptConfirmation: () =>
        !unmountedRef.current &&
        !invalidationBlockedRef.current &&
        !invalidationRef.current.isCancelling() &&
        hasExecutablePending(resultRef.current) &&
        resultRef.current?.shop_id === shopIdRef.current,
      onCommit: () => latestLifecycleHandlersRef.current?.onCommit(resultRef.current),
      onCancel: () => {
        void latestLifecycleHandlersRef.current?.onCancel(resultRef.current);
      },
      onChange: (snap) => {
        if (!unmountedRef.current) {
          setConfirmSnapshot(snap);
        }
      },
      isDev,
      onDiagnosticLog: (payload) => {
        if (isDev) {
          console.info(formatConfirmationDiagnostic(payload));
        }
      },
    });
    confirmLifecycleRef.current = controller;
    return controller;
  };

  // Clear all voice state and stop mic/speech whenever shopId actually changes (not on initial mount)
  useEffect(() => {
    if (prevShopIdRef.current !== shopId) {
      prevShopIdRef.current = shopId;
      onClearCustomerContext?.();
    }
    confirmLifecycleRef.current?.reset();
    confirmLockRef.current = false;
    setConfirmSnapshot(null);
    micEpochRef.current += 1;
    micRef.current?.abort();
    micRef.current = null;
    parseEpochRef.current += 1;
    parseAbortRef.current?.abort();
    parseAbortRef.current = null;
    stopSpeaking();
    setSpeaking(false);
    setLastSpoken(null);
    setSpokenNotice(null);
    setListening(false);
    setCancelling(false);
    setInvalidationBlocked(false);
    setTranscript('');
    setResult(null);
    setCommittedTx(null);
    setCreatedCustomerName(null);
    setContextToken(null);
    setConversationContext(null);
    setContextExpiredNotice(false);
    setError(null);
    setUiState(isSpeechRecognitionSupported() ? 'Ready' : 'Microphone unavailable');
  }, [shopId, shopContextVersion]);

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
      confirmLifecycleRef.current?.reset();
      confirmLockRef.current = false;
      micEpochRef.current += 1;
      micRef.current?.abort();
      parseAbortRef.current?.abort();
      stopSpeaking();
    };
  }, []);

  const runParse = async (
    text: string,
    fromVoice = false,
    explicitCustomerId?: number,
    disambiguationToken?: string,
  ) => {
    const clean = text.trim();
    if (!clean || cancelling || invalidationRef.current.isCancelling()) return;

    confirmLifecycleRef.current?.reset();
    confirmLockRef.current = false;
    setConfirmSnapshot(null);

    if (hasExecutablePending(result)) {
      const cancelled = await ensurePendingCancelled();
      if (!cancelled) {
        return;
      }
    }

    parseAbortRef.current?.abort();
    const controller = new AbortController();
    parseAbortRef.current = controller;
    parseEpochRef.current += 1;
    const startParseEpoch = parseEpochRef.current;

    const interactionLang = language;
    setBusy(true);
    setUiState('Processing');
    setError(null);
    setCommittedTx(null);
    setCreatedCustomerName(null);
    try {
      const res = await r3Api.parseVoice(
        accessToken,
        {
          transcript: clean,
          language: interactionLang,
          selected_customer_id: explicitCustomerId ?? selectedCustomerContext?.id,
          disambiguation_token: disambiguationToken ?? null,
          context_token: contextToken,
        },
        controller.signal,
        { shopId, shopContextVersion },
      );
      if (
        controller.signal.aborted ||
        unmountedRef.current ||
        parseEpochRef.current !== startParseEpoch ||
        langRef.current !== interactionLang ||
        res.shop_id !== shopId ||
        res.shop_context_version !== shopContextVersion
      ) {
        return;
      }
      setResult(res);
      setContextToken(res.context_token ?? null);
      setConversationContext(res.conversation_context ?? null);
      setContextExpiredNotice(Boolean(res.context_expired));
      setUiState(hasExecutablePending(res) ? 'Awaiting confirmation' : 'Ready');
      if (hasExecutablePending(res) && fromVoice && speechAvailable && spokenEnabled) {
        getConfirmLifecycle().begin(
          res.spoken_reply || res.confirmation_prompt || res.assistant_reply,
          interactionLang,
          true,
        );
      } else if (res.spoken_reply) {
        speakAssistantResponse(res.spoken_reply, interactionLang);
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
      setUiState('Recognition error');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };

  const handleToggleMic = async () => {
    if (listening) {
      micEpochRef.current += 1;
      micRef.current?.stop();
      micRef.current = null;
      setListening(false);
      setUiState('Ready');
      return;
    }
    if (cancelling || invalidationRef.current.isCancelling()) {
      return;
    }
    if (!isSpeechRecognitionSupported()) {
      setUiState('Microphone unavailable');
      setError(t('voice.typedOnlyPrompt'));
      return;
    }
    if (hasExecutablePending(result)) {
      confirmLifecycleRef.current?.reset();
      confirmLockRef.current = false;
      setConfirmSnapshot(null);
      const cancelled = await ensurePendingCancelled();
      if (!cancelled) {
        return;
      }
    }
    if (speaking || isSpeechPlaying()) {
      setSpokenNotice(t('voice.speaking'));
      return;
    }
    confirmLifecycleRef.current?.reset();
    setConfirmSnapshot(null);
    micRef.current?.abort();
    const myEpoch = ++micEpochRef.current;
    setError(null);
    setResult(null);
    setListening(true);
    setUiState('Listening');
    micRef.current = startSpeechRecognition({
      mode: 'command',
      language,
      onInterim: (interim) => {
        if (micEpochRef.current !== myEpoch || invalidationRef.current.isCancelling()) return;
        setTranscript(interim);
      },
      onFinal: (finalRes) => {
        if (micEpochRef.current !== myEpoch || invalidationRef.current.isCancelling()) return;
        setListening(false);
        setTranscript(finalRes.primaryTranscript);
        void runParse(finalRes.primaryTranscript, true);
      },
      onError: (msg) => {
        if (micEpochRef.current !== myEpoch) return;
        setListening(false);
        setUiState('Recognition error');
        setError(msg);
      },
      onEnd: () => {
        if (micEpochRef.current !== myEpoch) return;
        setListening(false);
        setUiState((prev) => (prev === 'Listening' ? 'Ready' : prev));
      },
    });
  };

  const handleConfirm = async (targetResult: R3VoiceParseResult | null = result) => {
    if (
      busy ||
      cancelling ||
      invalidationBlocked ||
      !hasExecutablePending(targetResult) ||
      !targetResult ||
      !targetResult.confirmation_token ||
      !targetResult.client_tx_id
    ) {
      return;
    }
    if (targetResult.shop_id !== shopId) {
      setError('Shop changed. Please speak or submit your command again.');
      setResult(null);
      setUiState('Ready');
      return;
    }
    confirmLifecycleRef.current?.reset();
    setConfirmSnapshot(null);
    setBusy(true);
    setUiState('Processing');
    setError(null);
    try {
      if (targetResult.intent === 'CREATE_CUSTOMER') {
        const customerName = (
          targetResult.parsed.customer_name ??
          targetResult.parsed.new_customer_name ??
          ''
        ).trim();
        if (!customerName) {
          setError(mapError(400, 'Customer name is required.'));
          setUiState('Recognition error');
          return;
        }
        const created = await r3Api.commitVoiceCustomer(
          accessToken,
          {
            name: customerName,
            preferred_language: language,
            client_tx_id: targetResult.client_tx_id,
            confirmation_token: targetResult.confirmation_token,
            raw_transcript: targetResult.transcript,
          },
          { shopId, shopContextVersion },
        );
        setCommittedTx(null);
        setCreatedCustomerName(created.customer.name);
        setResult(null);
        setInvalidationBlocked(false);
        setUiState('Transaction saved');
        onDataChanged();
        const createdText = t('voice.customerCreated', { name: created.customer.name });
        speakAssistantResponse(createdText, language);
        return;
      }

      if (!targetResult.parsed.matched_customer_id || !targetResult.parsed.amount_paise) {
        return;
      }
      const tx = await r3Api.commitTransaction(
        accessToken,
        {
          customer_id: targetResult.parsed.matched_customer_id,
          tx_type: targetResult.intent as R3TxKind,
          amount_paise: targetResult.parsed.amount_paise,
          note: targetResult.parsed.note ?? '',
          source: 'VOICE',
          raw_transcript: targetResult.transcript,
          client_tx_id: targetResult.client_tx_id,
          confirmation_token: targetResult.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      setCreatedCustomerName(null);
      setCommittedTx(tx);
      setResult(null);
      setInvalidationBlocked(false);
      setUiState('Transaction saved');
      onDataChanged();
      const savedText = t('customers.txSaved', {
        type: tx.tx_type === 'PAYMENT' ? t('tx.payment') : t('tx.credit'),
        amount: formatCurrency(tx.amount_paise).replace('₹', ''),
        name: tx.customer_name,
      });
      speakAssistantResponse(savedText, language);
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
      setUiState('Recognition error');
    } finally {
      confirmLockRef.current = false;
      setBusy(false);
    }
  };

  const handleCancel = async (targetResult: R3VoiceParseResult | null = result) => {
    if (busy) return;
    confirmLifecycleRef.current?.markCancelled();
    confirmLockRef.current = false;
    setConfirmSnapshot(null);
    if (!targetResult?.client_tx_id || !targetResult.confirmation_token) {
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
          client_tx_id: targetResult.client_tx_id,
          confirmation_token: targetResult.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      if (res.cancelled) {
        setInvalidationBlocked(false);
        setResult({
          ...targetResult,
          can_commit: false,
          confirmation_token: null,
          confirmation_prompt: null,
          assistant_reply: t('customers.txCancelled'),
        });
        setUiState('Cancelled');
        speakAssistantResponse(t('customers.txCancelled'), language);
      }
    } catch (err) {
      setError(err instanceof R3ApiError ? mapError(err.status, err.detail) : mapError(undefined));
    } finally {
      setBusy(false);
    }
  };

  // Keep cached ConfirmationLifecycleController callbacks bound to the latest render's tokens/shop context
  latestLifecycleHandlersRef.current = {
    speak: speakAssistantResponse,
    onCommit: handleConfirm,
    onCancel: handleCancel,
  };

  const stateTone =
    uiState === 'Transaction saved'
      ? 'emerald'
      : uiState === 'Awaiting confirmation'
        ? 'amber'
        : uiState === 'Recognition error' || uiState === 'Microphone unavailable'
          ? 'rose'
          : 'slate';

  const stateLabelMap: Record<VoiceUiState, string> = {
    Ready: t('voice.ready'),
    Listening: t('voice.listening'),
    Processing: t('voice.processing'),
    'Awaiting confirmation': t('voice.awaitingConfirmation'),
    'Transaction saved': t('voice.txSaved'),
    Cancelled: t('voice.cancelled'),
    'Recognition error': t('voice.recognitionError'),
    'Microphone unavailable': t('voice.micUnavailable'),
  };

  const handleClearConversation = async () => {
    parseEpochRef.current += 1;
    parseAbortRef.current?.abort();
    parseAbortRef.current = null;
    const ok = await ensurePendingCancelled();
    if (!ok) return;
    stopSpeaking();
    setSpeaking(false);
    setContextToken(null);
    setConversationContext(null);
    setContextExpiredNotice(false);
    setResult(null);
    setCommittedTx(null);
    setTranscript('');
    setError(null);
    onClearCustomerContext?.();
  };

  const groupTitles: Record<string, string> = {
    'Record Credit (Udhar)': t('voice.groupCredit'),
    'Record Repayment': t('voice.groupRepayment'),
    'Balance & History': t('voice.groupBalance'),
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title={t('voice.title')}
        subtitle={t('voice.subtitle', { shopName })}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {speaking && <StatusBadge label={t('voice.speaking')} tone="emerald" />}
            {selectedCustomerContext && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-900">
                {selectedCustomerContext.name}
                {onClearCustomerContext && (
                  <button
                    type="button"
                    onClick={onClearCustomerContext}
                    aria-label={t('common.clear')}
                    className="rounded-full p-0.5 hover:bg-emerald-200/70"
                  >
                    <X className="h-3 w-3" />
                  </button>
                )}
              </span>
            )}
            {conversationContext?.active_customer_name && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-teal-200 bg-teal-50 px-2.5 py-1 text-xs font-semibold text-teal-900">
                {t('voice.contextCustomerLabel', { name: conversationContext.active_customer_name })}
                {conversationContext.last_period && (
                  <span className="rounded bg-teal-100 px-1.5 py-0.5 text-[10px]">
                    {conversationContext.last_period}
                  </span>
                )}
              </span>
            )}
            {(contextToken || conversationContext || result) && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void handleClearConversation()}
              >
                {t('voice.clearConversation')}
              </Button>
            )}
            <StatusBadge label={stateLabelMap[uiState]} tone={stateTone} />
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setSpokenEnabled(!spokenEnabled)}
              aria-pressed={spokenEnabled}
            >
              {spokenEnabled ? (
                <Volume2 className="h-3.5 w-3.5 text-[#059669]" />
              ) : (
                <VolumeX className="h-3.5 w-3.5 text-[#475569]" />
              )}
              {spokenEnabled ? t('voice.unmuteSpoken') : t('voice.muteSpoken')}
            </Button>
            {speaking && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  stopSpeaking();
                  setSpeaking(false);
                }}
              >
                <Square className="h-3.5 w-3.5 text-rose-600" />
                {t('voice.stopSpeaking')}
              </Button>
            )}
            {!speaking && lastSpoken && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => speakAssistantResponse(lastSpoken.text, lastSpoken.lang, true)}
              >
                <RotateCcw className="h-3.5 w-3.5 text-[#059669]" />
                {t('voice.replayResponse')}
              </Button>
            )}
            <label htmlFor="voice-lang-select" className="sr-only">
              {t('voice.voiceLangLabel')}
            </label>
            <select
              id="voice-lang-select"
              aria-label={t('voice.voiceLangLabel')}
              value={language}
              onChange={(e) => setLanguage(e.target.value as R3Language)}
              className="min-h-[38px] rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-[#0F172A]"
            >
              {R3_LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.code} value={opt.code}>
                  {opt.nativeLabel} — {opt.label}
                </option>
              ))}
            </select>
          </div>
        }
      />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Main Conversation Workspace */}
        <div className="min-w-0 space-y-4 lg:col-span-8">
          <Card className="overflow-hidden border-emerald-200/80 bg-white">
            {/* Mic & Live Status Bar */}
            <div className="border-b border-slate-100 bg-gradient-to-r from-[#064E3B] to-[#065F46] px-5 py-5 text-white">
              <div className="flex flex-col items-center gap-4 sm:flex-row sm:justify-between">
                <div className="flex min-w-0 items-center gap-4">
                  <button
                    type="button"
                    onClick={handleToggleMic}
                    aria-label={listening ? t('voice.micStopLabel') : t('voice.micStartLabel')}
                    className={`flex h-16 w-16 shrink-0 items-center justify-center rounded-full shadow-lg transition ${
                      listening
                        ? 'vk-mic-pulse bg-rose-500 text-white hover:bg-rose-600'
                        : 'bg-white text-[#064E3B] hover:bg-[#D1FAE5]'
                    }`}
                  >
                    {listening ? <MicOff className="h-7 w-7" /> : <Mic className="h-7 w-7" />}
                  </button>
                  <div className="min-w-0 text-left" aria-live="polite">
                    <div className="text-base font-semibold">
                      {listening
                        ? t('voice.listening')
                        : busy
                          ? t('voice.processing')
                          : speaking
                            ? t('voice.speaking')
                            : uiState === 'Awaiting confirmation'
                              ? t('voice.awaitingConfirmation')
                              : uiState === 'Transaction saved'
                                ? t('voice.txSaved')
                                : uiState === 'Cancelled'
                                  ? t('voice.cancelled')
                                  : speechAvailable
                                    ? t('voice.ready')
                                    : t('voice.micUnavailable')}
                    </div>
                    <p className="mt-0.5 text-xs text-emerald-100">
                      {listening
                        ? t('voice.listeningPrompt')
                        : speechAvailable
                          ? t('voice.tapToSpeakPrompt')
                          : t('voice.typedOnlyPrompt')}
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
              {spokenNotice && <InlineBanner tone="info" message={spokenNotice} />}
              {error && <InlineBanner tone="error" message={error} />}

              {committedTx && (
                <InlineBanner
                  tone="success"
                  title={t('voice.txSaved')}
                  message={t('customers.txSaved', {
                    type: committedTx.tx_type === 'PAYMENT' ? t('tx.payment') : t('tx.credit'),
                    amount: formatCurrency(committedTx.amount_paise),
                    name: committedTx.customer_name,
                  })}
                />
              )}

              {createdCustomerName && (
                <InlineBanner
                  tone="success"
                  title={t('voice.newCustomerLabel')}
                  message={t('voice.customerCreated', { name: createdCustomerName })}
                />
              )}

              {!result && !committedTx && !createdCustomerName && !error && (
                <div className="rounded-2xl border border-dashed border-slate-200 bg-white px-5 py-7 text-center">
                  <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-xl bg-[#D1FAE5] text-[#064E3B]">
                    <MessageSquare className="h-5 w-5" />
                  </div>
                  <h2 className="mt-3 text-base font-semibold text-[#0F172A]">
                    {t('voice.readyTitle')}
                  </h2>
                  <p className="mx-auto mt-1 max-w-md text-xs text-[#475569]">
                    {t('voice.readyDesc')}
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
                        <span>{t('voice.intentLabel', { intent: result.intent })}</span>
                        <span>{t('voice.confidenceLabel', { percent: Math.round(result.confidence * 100) })}</span>
                      </div>
                      <p className="text-[15px] font-medium text-[#0F172A]">{result.assistant_reply}</p>
                    </div>
                  </div>

                  {/* Transaction or Customer-Creation Confirmation Card */}
                  {hasExecutablePending(result) && (
                    <div className="rounded-2xl border border-amber-200 bg-amber-50/80 p-4 shadow-sm">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="text-sm font-semibold text-[#0F172A]">
                          {result.intent === 'CREATE_CUSTOMER'
                            ? t('voice.confirmCreateCustomerTitle', {
                                name:
                                  result.parsed.customer_name ??
                                  result.parsed.new_customer_name ??
                                  t('nav.customers'),
                              })
                            : t('voice.confirmCardTitle', {
                                name: result.parsed.matched_customer_name ?? t('nav.customers'),
                              })}
                        </div>
                        {result.intent === 'CREATE_CUSTOMER' ? (
                          <StatusBadge tone="emerald" label={t('voice.newCustomerLabel')} />
                        ) : (
                          <TxTypeBadge txType={result.intent} />
                        )}
                      </div>

                      {result.intent !== 'CREATE_CUSTOMER' && result.parsed.amount_paise != null && (
                        <div className="mt-3 grid grid-cols-1 gap-2 rounded-xl bg-white p-3.5 text-xs sm:grid-cols-3">
                          <div>
                            <div className="text-[#475569]">{t('common.amount')}</div>
                            <div className="mt-0.5 text-lg font-bold text-[#0F172A] tabular-nums">
                              {formatCurrency(result.parsed.amount_paise)}
                            </div>
                          </div>
                          {result.current_balance_paise != null && (
                            <div>
                              <div className="text-[#475569]">{t('voice.currentBalance')}</div>
                              <div className="mt-0.5 text-sm font-semibold text-[#0F172A] tabular-nums">
                                {formatCurrency(result.current_balance_paise)}
                              </div>
                            </div>
                          )}
                          {result.projected_balance_paise != null && (
                            <div>
                              <div className="text-[#475569]">{t('voice.resultingBalance')}</div>
                              <div className="mt-0.5 text-sm font-bold text-[#059669] tabular-nums">
                                {formatCurrency(result.projected_balance_paise)}
                              </div>
                            </div>
                          )}
                        </div>
                      )}

                      {confirmSnapshot &&
                        (confirmSnapshot.stage === 'speaking' ||
                          confirmSnapshot.stage === 'starting_mic' ||
                          confirmSnapshot.stage === 'listening' ||
                          confirmSnapshot.stage === 'unclear') && (
                          <div className="mt-3 rounded-xl border border-amber-300 bg-white/90 px-3 py-2 text-xs text-amber-950">
                            <div className="flex items-center justify-between gap-2 font-semibold">
                              <span>
                                {confirmSnapshot.stage === 'speaking'
                                  ? t('voice.speaking')
                                  : confirmSnapshot.stage === 'starting_mic' ||
                                      confirmSnapshot.stage === 'listening'
                                    ? t('voice.listeningForConfirm')
                                    : confirmSnapshot.hint || t('voice.confirmUnclear')}
                              </span>
                              {confirmSnapshot.attempt > 0 && (
                                <span className="tabular-nums text-[11px] text-amber-700">
                                  {confirmSnapshot.attempt}/{confirmSnapshot.maxAttempts}
                                </span>
                              )}
                            </div>
                            {confirmSnapshot.lastError && (
                              <div className="mt-1 text-[11px] text-rose-700">
                                {confirmSnapshot.lastError}
                              </div>
                            )}
                          </div>
                        )}

                      <div className="mt-3.5 flex flex-wrap gap-2">
                        <Button
                          type="button"
                          size="sm"
                          loading={busy}
                          disabled={busy || cancelling || invalidationBlocked}
                          onClick={() => void handleConfirm()}
                        >
                          <Check className="h-4 w-4" />
                          {t('voice.confirmAndSave')}
                        </Button>
                        {speechAvailable && (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={
                              busy ||
                              cancelling ||
                              invalidationBlocked ||
                              speaking ||
                              confirmSnapshot?.stage === 'listening' ||
                              confirmSnapshot?.stage === 'starting_mic'
                            }
                            onClick={() => {
                              if (!result) return;
                              getConfirmLifecycle().startManualListen(language);
                            }}
                          >
                            <Mic className="h-4 w-4 text-[#059669]" />
                            {t('voice.speakConfirmation')}
                          </Button>
                        )}
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          loading={cancelling}
                          disabled={busy || cancelling}
                          onClick={() => void handleCancel()}
                        >
                          <X className="h-4 w-4" />
                          {t('common.cancel')}
                        </Button>
                      </div>
                    </div>
                  )}

                  {!result.can_commit &&
                    Array.isArray((result.parsed as { candidate_customers?: unknown }).candidate_customers) &&
                    ((result.parsed as {
                      candidate_customers: Array<{
                        id: number;
                        name: string;
                        phone?: string;
                        balance_display?: string;
                      }>;
                    }).candidate_customers.length > 1) && (
                      <div className="rounded-2xl border border-sky-200 bg-sky-50/70 p-4">
                        <div className="text-xs font-semibold text-sky-950">
                          {t('voice.selectCustomerPrompt')}
                        </div>
                        <div className="mt-2 flex flex-wrap gap-2">
                          {(
                            result.parsed as {
                              candidate_customers: Array<{
                                id: number;
                                name: string;
                                phone?: string;
                                balance_display?: string;
                              }>;
                            }
                          ).candidate_customers.map((cand) => (
                            <Button
                              key={cand.id}
                              type="button"
                              size="sm"
                              variant="outline"
                              onClick={() => {
                                void runParse(
                                  result.transcript,
                                  false,
                                  cand.id,
                                  result.disambiguation_token ?? undefined,
                                );
                              }}
                            >
                              <span>{cand.name}</span>
                              {cand.phone ? (
                                <span className="ml-1.5 text-[11px] opacity-75">{cand.phone}</span>
                              ) : null}
                              {cand.balance_display ? (
                                <span className="ml-1.5 text-[11px] font-semibold">
                                  ({cand.balance_display})
                                </span>
                              ) : null}
                            </Button>
                          ))}
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            onClick={() => {
                              setResult(null);
                              setUiState('Ready');
                              setError(null);
                            }}
                          >
                            {t('common.cancel')}
                          </Button>
                        </div>
                      </div>
                    )}

                  {result.history_transactions.length > 0 && (
                    <div className="rounded-xl border border-slate-200 bg-white p-3.5">
                      <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-[#475569]">
                        {t('voice.recentMatchingTx')}
                      </div>
                      <ul className="divide-y divide-slate-100">
                        {result.history_transactions.map((tx) => (
                          <li key={tx.id} className="flex items-center justify-between py-2 text-xs">
                            <span className="text-[#475569]">
                              {tx.tx_type === 'PAYMENT' ? t('tx.payment') : t('tx.credit')} • {formatDate(tx.created_at)}
                            </span>
                            <span className="font-semibold text-[#0F172A] tabular-nums">
                              {formatCurrency(tx.amount_paise)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {contextExpiredNotice && (
                    <div className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-900">
                      {t('voice.contextExpiredNotice')}
                    </div>
                  )}

                  {!result.can_commit && result.query_result && (
                    <div className="rounded-2xl border border-emerald-200 bg-white p-4 shadow-sm space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-[#064E3B]">
                          {result.query_result.headline}
                        </span>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {(result.used_context || result.query_result.used_context) && (
                            <span className="rounded-full bg-teal-100 px-2 py-0.5 text-[10px] font-semibold text-teal-800">
                              {t('voice.usedContextBadge')}
                            </span>
                          )}
                          <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-800">
                            {t('voice.queryAnswerBadge')}
                          </span>
                        </div>
                      </div>

                      {result.query_result.amount_paise != null && (
                        <div className="text-2xl font-bold text-[#064E3B] tabular-nums">
                          {formatCurrency(result.query_result.amount_paise)}
                        </div>
                      )}

                      {result.query_result.comparison && (
                        <div className="space-y-2 rounded-xl border border-emerald-100 bg-emerald-50/50 p-3 text-xs">
                          <div className="font-semibold text-[#064E3B]">
                            {result.query_result.comparison.metric_label}
                          </div>
                          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                            <div>
                              <div className="text-[#475569]">
                                {result.query_result.comparison.first_period_label}
                              </div>
                              <div className="font-bold text-[#0F172A] tabular-nums">
                                {formatCurrency(result.query_result.comparison.first_amount_paise)}
                              </div>
                              <div className="text-[10px] text-[#64748B]">
                                {result.query_result.comparison.first_start_date} –{' '}
                                {result.query_result.comparison.first_end_date}
                              </div>
                            </div>
                            <div>
                              <div className="text-[#475569]">
                                {result.query_result.comparison.second_period_label}
                              </div>
                              <div className="font-bold text-[#0F172A] tabular-nums">
                                {formatCurrency(result.query_result.comparison.second_amount_paise)}
                              </div>
                              <div className="text-[10px] text-[#64748B]">
                                {result.query_result.comparison.second_start_date} –{' '}
                                {result.query_result.comparison.second_end_date}
                              </div>
                            </div>
                            <div>
                              <div className="text-[#475569]">{t('voice.comparisonDifference')}</div>
                              <div className="font-bold text-[#064E3B] tabular-nums">
                                {formatCurrency(Math.abs(result.query_result.comparison.difference_paise))}
                                {result.query_result.comparison.percentage_change_display && (
                                  <span className="ml-1 text-[11px] font-semibold">
                                    ({result.query_result.comparison.percentage_change_display})
                                  </span>
                                )}
                              </div>
                            </div>
                          </div>
                          {result.query_result.comparison.comparison_note && (
                            <div className="text-[11px] text-amber-800">
                              {result.query_result.comparison.comparison_note}
                            </div>
                          )}
                        </div>
                      )}

                      {result.query_result.date_summary && (
                        <div className="grid grid-cols-2 gap-2 rounded-xl bg-slate-50 p-3 text-xs sm:grid-cols-4">
                          <div>
                            <div className="text-[#475569]">{t('voice.grossCredit')}</div>
                            <div className="font-semibold text-[#0F172A] tabular-nums">
                              {formatCurrency(result.query_result.date_summary.gross_credit_paise)}
                            </div>
                          </div>
                          <div>
                            <div className="text-[#475569]">{t('voice.netCredit')}</div>
                            <div className="font-bold text-amber-700 tabular-nums">
                              {formatCurrency(result.query_result.date_summary.net_credit_paise)}
                            </div>
                          </div>
                          <div>
                            <div className="text-[#475569]">{t('voice.grossRepaid')}</div>
                            <div className="font-semibold text-[#0F172A] tabular-nums">
                              {formatCurrency(result.query_result.date_summary.gross_payment_paise)}
                            </div>
                          </div>
                          <div>
                            <div className="text-[#475569]">{t('voice.netRepaid')}</div>
                            <div className="font-bold text-emerald-700 tabular-nums">
                              {formatCurrency(result.query_result.date_summary.net_payment_paise)}
                            </div>
                          </div>
                        </div>
                      )}

                      {result.query_result.customers.length > 0 && (
                        <div className="space-y-1.5">
                          <div className="divide-y divide-slate-100 rounded-xl border border-slate-100">
                            {result.query_result.customers.map((c) => (
                              <div
                                key={c.customer_id}
                                className="flex items-center justify-between gap-2 px-3 py-2 text-xs"
                              >
                                <div className="min-w-0">
                                  <div className="flex items-center gap-1.5 font-semibold text-[#0F172A]">
                                    <span className="truncate">{c.name}</span>
                                    {c.is_archived && (
                                      <span className="rounded bg-slate-200 px-1 py-0.5 text-[10px]">
                                        {t('common.archived')}
                                      </span>
                                    )}
                                  </div>
                                  {c.note && <div className="text-[11px] text-[#64748B]">{c.note}</div>}
                                </div>
                                <div className="flex shrink-0 items-center gap-2">
                                  <span className="font-bold text-[#064E3B] tabular-nums">
                                    {formatCurrency(c.balance_paise)}
                                  </span>
                                  {onOpenCustomerProfile && (
                                    <Button
                                      type="button"
                                      variant="ghost"
                                      size="sm"
                                      onClick={() => onOpenCustomerProfile(c.customer_id)}
                                    >
                                      {t('voice.openCustomerProfile')}
                                    </Button>
                                  )}
                                </div>
                              </div>
                            ))}
                          </div>
                          {result.query_result.total_matches > result.query_result.displayed_count && (
                            <div className="text-[11px] text-[#64748B]">
                              {t('voice.totalMatchesLabel', {
                                shown: result.query_result.displayed_count,
                                total: result.query_result.total_matches,
                              })}
                            </div>
                          )}
                        </div>
                      )}

                      {result.query_result.guidance_steps.length > 0 && (
                        <ol className="list-decimal space-y-1 pl-4 text-xs text-[#0F172A]">
                          {result.query_result.guidance_steps.map((step, idx) => (
                            <li key={idx}>{step}</li>
                          ))}
                        </ol>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Suggested Financial Questions */}
            <div className="border-t border-slate-100 bg-slate-50/70 px-4 py-2.5">
              <div className="mb-1.5 text-[11px] font-semibold text-[#475569]">
                {t('voice.suggestedQuestionsTitle')}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {[
                  'Who owes me the most money?',
                  'How much did I collect today?',
                  'Total outstanding balance',
                  'Show customers with more than 500 rupees pending',
                ].map((q) => (
                  <button
                    key={q}
                    type="button"
                    disabled={busy || cancelling}
                    onClick={() => {
                      setTranscript(q);
                      void runParse(q);
                    }}
                    className="rounded-full border border-emerald-200 bg-white px-2.5 py-1 text-[11px] font-medium text-[#064E3B] hover:bg-emerald-50 disabled:opacity-50"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>

            {/* Typed Command Input Dock */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const route = routeTypedConfirmationInput(transcript, result);
                if (route.action === 'CONFIRM') {
                  setTranscript('');
                  void handleConfirm();
                } else if (route.action === 'CANCEL') {
                  setTranscript('');
                  void handleCancel();
                } else if (route.action === 'UNCLEAR') {
                  setError(t('voice.confirmUnclear'));
                } else {
                  void runParse(transcript);
                }
              }}
              className="border-t border-slate-200 bg-white p-4"
            >
              <label htmlFor="voice-command-input" className="mb-1.5 block text-xs font-semibold text-[#475569]">
                {t('voice.commandInputLabel')}
              </label>
              <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  id="voice-command-input"
                  type="text"
                  value={transcript}
                  onChange={(e) => setTranscript(e.target.value)}
                  placeholder={t('voice.commandPlaceholder')}
                  className="min-h-[46px] flex-1 rounded-xl border border-slate-300 bg-[#F8FAF9] px-3.5 text-sm text-[#0F172A] placeholder:text-slate-400 focus:bg-white"
                />
                <Button type="submit" loading={busy || cancelling} disabled={busy || cancelling || !transcript.trim()}>
                  <Send className="h-4 w-4" />
                  {t('voice.runCommand')}
                </Button>
                {speechAvailable && uiState === 'Recognition error' && (
                  <Button type="button" variant="outline" disabled={cancelling} onClick={() => void handleToggleMic()}>
                    <Mic className="h-4 w-4" />
                    {t('voice.retryMic')}
                  </Button>
                )}
              </div>
              <p className="mt-2 text-[11px] text-[#475569]">
                {result ? t('voice.editTranscriptHint') : t('voice.speechScopeNotice')}
              </p>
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
                  {t('voice.supportedCommands')}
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
                        {groupTitles[group.title] ?? group.title}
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
              <h2 className="text-base font-semibold text-[#0F172A]">{t('voice.exampleCommands')}</h2>
            </div>
            <p className="mt-1 text-xs text-[#475569]">
              {t('voice.exampleHint', { shopName })}
            </p>
            <div className="mt-4 space-y-4">
              {COMMAND_GROUPS.map((group) => (
                <div key={group.title}>
                  <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#475569]">
                    {groupTitles[group.title] ?? group.title}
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
              <h2 className="text-base font-semibold text-[#0F172A]">{t('voice.safetyTitle')}</h2>
            </div>
            <ul className="mt-3 space-y-2 text-xs text-[#475569]">
              <li>{t('voice.safetyRule1')}</li>
              <li>{t('voice.safetyRule2')}</li>
              <li>{t('voice.safetyRule3')}</li>
            </ul>
          </Card>
        </aside>
      </div>
    </div>
  );
}
