import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../services/api';
import {
  isSpeechRecognitionSupported,
  speakText,
  startSpeechRecognition,
  stopSpeaking,
  type RecognitionHandle,
  type SpeechDiagnosticInfo,
} from '../services/speech';
import type {
  CandidateCustomer,
  CustomerOut,
  DeleteCustomerOut,
  SupportedLanguage,
  TransactionOut,
  TransactionType,
  VoiceParseResponse,
  VoiceState,
} from '../types/api';
import {
  classifyConfirmationAlternatives,
  classifyConfirmationSpeech,
  type RecognitionAlternativeInput,
} from '../utils/confirmationClassifier';
import {
  ConfirmationLifecycleController,
  DEFAULT_CONFIRM_MAX_ATTEMPTS,
  type ConfirmationSnapshot,
} from '../utils/confirmationLifecycle';
import {
  formatPaiseInr,
  formatPaiseNumber,
  generateClientTxId,
  getLocalizedVoiceStrings,
  rupeesStrToPaise,
} from '../utils/format';

export { classifyConfirmationSpeech, classifyConfirmationAlternatives };

export type DraftActionKind = 'TRANSACTION' | 'DELETE_CUSTOMER' | 'CREATE_CUSTOMER';

export interface EditableDraft {
  actionKind: DraftActionKind;
  txType: TransactionType;
  customerId: number | null;
  customerName: string;
  customerPhone: string;
  currentBalancePaise: number | null;
  isNewCustomer: boolean;
  amountRupees: string;
  note: string;
  clientTxId: string;
  conflictUnresolved?: boolean;
}

export interface UseVoiceSessionOptions {
  language: SupportedLanguage;
  onDataChanged?: () => void;
}

export interface VoiceSessionDiagnostics {
  initialRecognitionLang: SupportedLanguage;
  initialTranscript: string;
  initialAlternatives: RecognitionAlternativeInput[];
  parsedIntent: string | null;
  parsedCustomer: string | null;
  parsedAmount: string | null;
  tts: SpeechDiagnosticInfo | null;
  cancellationSpeechStatus: string;
}

function buildLocalizedConfirmPrompt(
  lang: SupportedLanguage,
  customerName: string,
  txType: TransactionType,
  amountRupees: string,
  currentBalancePaise: number | null,
  isNewCustomer: boolean,
): string {
  const amtPaise = rupeesStrToPaise(amountRupees);
  const amtDisp = amtPaise !== null ? formatPaiseInr(amtPaise) : `₹${amountRupees}`;

  if (isNewCustomer) {
    if (lang === 'hi-IN') {
      return txType === 'CREDIT'
        ? `नया ग्राहक ${customerName}, ${amountRupees} रुपये उधार। पुष्टि करने के लिए हाँ और रद्द करने के लिए नहीं कहें।`
        : `नया ग्राहक ${customerName}, ${amountRupees} रुपये जमा। पुष्टि करने के लिए हाँ और रद्द करने के लिए नहीं कहें।`;
    }
    if (lang === 'te-IN') {
      return txType === 'CREDIT'
        ? `కొత్త కస్టమర్ ${customerName}, ${amountRupees} రూపాయలు బాకీ. నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి.`
        : `కొత్త కస్టమర్ ${customerName}, ${amountRupees} రూపాయలు చెల్లింపు. నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి.`;
    }
    return txType === 'CREDIT'
      ? `New customer ${customerName}, ${amtDisp} credit. Say Okay to confirm or No to cancel.`
      : `New customer ${customerName}, ${amtDisp} payment. Say Okay to confirm or No to cancel.`;
  }

  if (currentBalancePaise !== null && amtPaise !== null) {
    const curNum = formatPaiseNumber(currentBalancePaise);
    const curDisp = formatPaiseInr(currentBalancePaise);
    const projPaise =
      txType === 'CREDIT' ? currentBalancePaise + amtPaise : currentBalancePaise - amtPaise;
    const projNum = formatPaiseNumber(projPaise);
    const projDisp = formatPaiseInr(projPaise);

    if (lang === 'hi-IN') {
      return txType === 'CREDIT'
        ? `${customerName} के खाते में वर्तमान बकाया ${curNum} रुपये है। ${amountRupees} रुपये जोड़ने पर कुल बकाया ${projNum} रुपये होगा। पुष्टि करने के लिए हाँ और रद्द करने के लिए नहीं कहें।`
        : `${customerName} के खाते में वर्तमान बकाया ${curNum} रुपये है। ${amountRupees} रुपये जमा करने पर शेष बकाया ${projNum} रुपये रहेगा। पुष्टि करने के लिए हाँ और रद्द करने के लिए नहीं कहें।`;
    }
    if (lang === 'te-IN') {
      return txType === 'CREDIT'
        ? `${customerName} ఖాతాలో ప్రస్తుతం ${curNum} రూపాయలు బాకీ ఉంది. మరో ${amountRupees} రూపాయలు జత చేస్తే మొత్తం ${projNum} రూపాయలు అవుతుంది. నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి.`
        : `${customerName} ఖాతాలో ప్రస్తుతం ${curNum} రూపాయలు బాకీ ఉంది. ${amountRupees} రూపాయలు చెల్లింపు నమోదు చేస్తే మిగిలిన బాకీ ${projNum} రూపాయలు అవుతుంది. నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి.`;
    }
    return txType === 'CREDIT'
      ? `${customerName} owes ${curDisp}. Add ${amtDisp}, new balance ${projDisp}. Say Okay to confirm or No to cancel.`
      : `${customerName} owes ${curDisp}. Record payment ${amtDisp}, new balance ${projDisp}. Say Okay to confirm or No to cancel.`;
  }

  return `Confirm ${amtDisp} ${txType === 'CREDIT' ? 'credit' : 'payment'} for ${customerName}. Say Okay to confirm or No to cancel.`;
}

function buildLocalizedSuccessPrompt(
  lang: SupportedLanguage,
  saved: TransactionOut,
): string {
  const amtNum = formatPaiseNumber(saved.amount_paise);
  const balNum = formatPaiseNumber(saved.balance_after_paise);

  if (saved.duplicate_prevented) {
    if (lang === 'hi-IN') {
      return `${saved.customer_name} के लिए ${amtNum} रुपये की एंट्री पहले से दर्ज है। दोहरी एंट्री रोकी गई।`;
    }
    if (lang === 'te-IN') {
      return `${saved.customer_name} కోసం ${amtNum} రూపాయల ఎంట్రీ ఇప్పటికే నమోదైంది. డూప్లికేట్ నిరోధించబడింది.`;
    }
    return `Already recorded ${saved.amount_display} for ${saved.customer_name}. Duplicate prevented.`;
  }

  if (lang === 'hi-IN') {
    return `लेनदेन सफलतापूर्वक दर्ज हो गया है। ${saved.customer_name} का नया बकाया ${balNum} रुपये है।`;
  }
  if (lang === 'te-IN') {
    return `లావాదేవీ విజయవంతంగా నమోదు చేశాను. ${saved.customer_name} కొత్త బాకీ ${balNum} రూపాయలు.`;
  }

  const actionLabel =
    saved.tx_type === 'CREDIT' ? 'credit added for' : 'payment recorded from';
  return `Transaction recorded successfully. ${saved.amount_display} ${actionLabel} ${saved.customer_name}. Updated balance is ${saved.balance_after_display}.`;
}

function isDevBuild(): boolean {
  try {
    return Boolean((import.meta as unknown as { env?: { DEV?: boolean } }).env?.DEV);
  } catch {
    return false;
  }
}

function loadInitialDiagnosticMode(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    const params = new URLSearchParams(window.location.search);
    if (params.get('voiceDebug') === '1') return true;
    return window.localStorage.getItem('voicekhata_voice_debug') === '1';
  } catch {
    return false;
  }
}

export function useVoiceSession({
  language,
  onDataChanged,
}: UseVoiceSessionOptions) {
  const [voiceState, setVoiceState] = useState<VoiceState>('Idle');
  const [transcript, setTranscript] = useState<string>('');
  const [interimTranscript, setInterimTranscript] = useState<string>('');
  const [assistantMessage, setAssistantMessage] = useState<string>(() =>
    getLocalizedVoiceStrings(language).ready,
  );
  const [parseResult, setParseResult] = useState<VoiceParseResponse | null>(null);
  const [draft, setDraft] = useState<EditableDraft | null>(null);
  const [committedTx, setCommittedTx] = useState<TransactionOut | null>(null);
  const [createdCustomer, setCreatedCustomer] = useState<CustomerOut | null>(null);
  const [deletedCustomer, setDeletedCustomer] = useState<DeleteCustomerOut | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [ttsEnabled, setTtsEnabled] = useState<boolean>(true);
  const [diagnosticMode, setDiagnosticMode] = useState<boolean>(loadInitialDiagnosticMode);
  const [recentOutcome, setRecentOutcome] = useState<'cancelled' | null>(null);
  const [voiceDiagnostics, setVoiceDiagnostics] = useState<VoiceSessionDiagnostics>({
    initialRecognitionLang: language,
    initialTranscript: '',
    initialAlternatives: [],
    parsedIntent: null,
    parsedCustomer: null,
    parsedAmount: null,
    tts: null,
    cancellationSpeechStatus: 'idle',
  });
  const [confirmationState, setConfirmationState] = useState<ConfirmationSnapshot>({
    stage: 'idle',
    micStatus: 'idle',
    attempt: 0,
    maxAttempts: DEFAULT_CONFIRM_MAX_ATTEMPTS,
    primaryLanguage: language,
    activeLanguage: language,
    usingEnglishFallback: false,
    recognizedTranscript: null,
    decision: null,
    reason: null,
    lastError: null,
    hint: null,
    retriesExhausted: false,
  });

  const commandRecognitionRef = useRef<RecognitionHandle | null>(null);
  const languageRef = useRef<SupportedLanguage>(language);
  const prevLanguageRef = useRef<SupportedLanguage>(language);
  const ttsEnabledRef = useRef<boolean>(ttsEnabled);
  const voiceStateRef = useRef<VoiceState>(voiceState);
  const draftRef = useRef<EditableDraft | null>(draft);
  const parseResultRef = useRef<VoiceParseResponse | null>(parseResult);
  const transcriptRef = useRef<string>(transcript);
  const confirmLockRef = useRef<boolean>(false);
  const startedFromMicRef = useRef<boolean>(false);

  const confirmDraftFnRef = useRef<() => Promise<void>>(async () => {});
  const cancelDraftFnRef = useRef<(speakCancel?: boolean) => void>(() => {});
  const confirmationControllerRef = useRef<ConfirmationLifecycleController | null>(null);

  const maybeSpeak = useCallback(
    (
      text: string,
      langOverride?: SupportedLanguage,
      onComplete?: () => void,
      onSpeechDiag?: (diag: SpeechDiagnosticInfo) => void,
    ) => {
      const targetLang = langOverride ?? languageRef.current;
      if (ttsEnabledRef.current && text.trim()) {
        speakText(text, targetLang, {
          onComplete,
          onDiagnostic: (diag) => {
            setVoiceDiagnostics((prev) => ({ ...prev, tts: diag }));
            if (loadInitialDiagnosticMode()) {
              console.info('[VoiceKhata TTS]', diag);
            }
            onSpeechDiag?.(diag);
          },
        });
      } else {
        onComplete?.();
      }
    },
    [],
  );

  // Lazy-init dedicated ConfirmationLifecycleController without stale closures
  if (confirmationControllerRef.current === null) {
    confirmationControllerRef.current = new ConfirmationLifecycleController({
      speak: (text, lang, onComplete) => maybeSpeak(text, lang, onComplete),
      stopSpeak: stopSpeaking,
      startMic: (callbacks) =>
        startSpeechRecognition({
          ...callbacks,
          mode: 'confirmation',
        }),
      canUseMic: isSpeechRecognitionSupported,
      confirmLockRef,
      getSessionState: () => voiceStateRef.current,
      canAcceptConfirmation: () =>
        voiceStateRef.current === 'Confirming' && draftRef.current !== null,
      onCommit: () => confirmDraftFnRef.current(),
      onCancel: (speakCancel) => cancelDraftFnRef.current(speakCancel),
      onChange: (snap) => setConfirmationState(snap),
      isDev: isDevBuild(),
    });
  }

  const stopCommandMicIfActive = useCallback(() => {
    if (commandRecognitionRef.current) {
      try {
        commandRecognitionRef.current.abort();
      } catch {
        // Ignore
      }
      commandRecognitionRef.current = null;
    }
  }, []);

  const stopAllMicAndSpeech = useCallback(() => {
    stopCommandMicIfActive();
    confirmationControllerRef.current?.reset();
    stopSpeaking();
  }, [stopCommandMicIfActive]);

  useEffect(() => {
    languageRef.current = language;
    const isSwitch = prevLanguageRef.current !== language;
    prevLanguageRef.current = language;

    if (isSwitch) {
      stopAllMicAndSpeech();
      confirmLockRef.current = false;
      startedFromMicRef.current = false;
      setDraft(null);
      draftRef.current = null;
      setParseResult(null);
      parseResultRef.current = null;
      setCommittedTx(null);
      setCreatedCustomer(null);
      setDeletedCustomer(null);
      setInterimTranscript('');
      setErrorMessage(null);
      setRecentOutcome(null);
      setVoiceState('Idle');
      voiceStateRef.current = 'Idle';
      setAssistantMessage(getLocalizedVoiceStrings(language).ready);
      setVoiceDiagnostics({
        initialRecognitionLang: language,
        initialTranscript: '',
        initialAlternatives: [],
        parsedIntent: null,
        parsedCustomer: null,
        parsedAmount: null,
        tts: null,
        cancellationSpeechStatus: 'idle',
      });
    } else if (voiceStateRef.current === 'Idle') {
      setAssistantMessage(getLocalizedVoiceStrings(language).ready);
    }
  }, [language, stopAllMicAndSpeech]);

  useEffect(() => {
    voiceStateRef.current = voiceState;
  }, [voiceState]);

  useEffect(() => {
    draftRef.current = draft;
  }, [draft]);

  useEffect(() => {
    parseResultRef.current = parseResult;
  }, [parseResult]);

  useEffect(() => {
    transcriptRef.current = transcript;
  }, [transcript]);

  useEffect(() => {
    ttsEnabledRef.current = ttsEnabled;
    if (!ttsEnabled) {
      stopSpeaking();
    }
  }, [ttsEnabled]);

  useEffect(() => {
    return () => {
      stopCommandMicIfActive();
      confirmationControllerRef.current?.reset();
      stopSpeaking();
    };
  }, [stopCommandMicIfActive]);

  const cancelDraft = useCallback(
    (speakCancelMsg = true) => {
      stopCommandMicIfActive();
      confirmationControllerRef.current?.markCancelled();
      confirmLockRef.current = false;
      startedFromMicRef.current = false;
      setDraft(null);
      draftRef.current = null;
      setParseResult(null);
      parseResultRef.current = null;
      setInterimTranscript('');
      setErrorMessage(null);
      setCommittedTx(null);
      setCreatedCustomer(null);
      setDeletedCustomer(null);
      setRecentOutcome('cancelled');
      setVoiceState('Idle');
      voiceStateRef.current = 'Idle';
      const cancelMsg = getLocalizedVoiceStrings(languageRef.current).cancelled;
      setAssistantMessage(cancelMsg);
      if (speakCancelMsg) {
        setVoiceDiagnostics((prev) => ({
          ...prev,
          cancellationSpeechStatus: ttsEnabledRef.current ? 'speaking' : 'muted',
        }));
        // Let speakText handle safe cancellation queue yielding so Chromium speaks the
        // full localized cancellation phrase cleanly without interruption.
        maybeSpeak(
          cancelMsg,
          languageRef.current,
          undefined,
          (diag) => {
            setVoiceDiagnostics((prev) => ({
              ...prev,
              tts: diag,
              cancellationSpeechStatus: diag.status,
            }));
          },
        );
      } else {
        stopSpeaking();
      }
    },
    [maybeSpeak, stopCommandMicIfActive],
  );

  cancelDraftFnRef.current = cancelDraft;

  const confirmDraft = useCallback(async () => {
    const activeDraft = draftRef.current;
    const strings = getLocalizedVoiceStrings(languageRef.current);
    if (voiceStateRef.current !== 'Confirming' || !activeDraft) {
      return;
    }
    if (confirmLockRef.current) {
      return;
    }

    if (activeDraft.actionKind === 'DELETE_CUSTOMER') {
      if (activeDraft.customerId === null) {
        setErrorMessage(strings.pickExactCustomer);
        return;
      }

      confirmLockRef.current = true;
      stopCommandMicIfActive();
      stopSpeaking();
      confirmationControllerRef.current?.markSaved();
      setIsSubmitting(true);
      setErrorMessage(null);

      try {
        const deleted = await api.deleteCustomer(activeDraft.customerId);
        setDeletedCustomer(deleted);
        setCreatedCustomer(null);
        setCommittedTx(null);
        setDraft(null);
        draftRef.current = null;
        startedFromMicRef.current = false;
        setVoiceState('Success');
        voiceStateRef.current = 'Success';
        const msg =
          languageRef.current === 'hi-IN'
            ? `ग्राहक ${deleted.deleted_name} को खाते से हटाया गया।`
            : languageRef.current === 'te-IN'
              ? `కస్టమర్ ${deleted.deleted_name} ను ఖాతా నుండి తొలగించాము.`
              : `Removed customer ${deleted.deleted_name} from VoiceKhata.`;
        setAssistantMessage(msg);
        maybeSpeak(msg);
        onDataChanged?.();
      } catch (err) {
        const msg =
          err instanceof ApiError ? err.detail : 'Failed to remove customer. Please retry.';
        setErrorMessage(msg);
        setVoiceState('Error');
        voiceStateRef.current = 'Error';
      } finally {
        confirmLockRef.current = false;
        setIsSubmitting(false);
      }
      return;
    }

    if (activeDraft.actionKind === 'CREATE_CUSTOMER') {
      const cleanName = activeDraft.customerName.trim();
      if (!cleanName) {
        setErrorMessage(strings.missingCustomer);
        return;
      }

      confirmLockRef.current = true;
      stopCommandMicIfActive();
      stopSpeaking();
      confirmationControllerRef.current?.markSaved();
      setIsSubmitting(true);
      setErrorMessage(null);

      try {
        const created = await api.createCustomer({
          name: cleanName,
          phone: activeDraft.customerPhone.trim() || null,
          preferred_language: languageRef.current,
          reminder_consent: true,
        });
        setCreatedCustomer(created);
        setDeletedCustomer(null);
        setCommittedTx(null);
        setDraft(null);
        draftRef.current = null;
        startedFromMicRef.current = false;
        setVoiceState('Success');
        voiceStateRef.current = 'Success';
        const msg =
          languageRef.current === 'hi-IN'
            ? `नया ग्राहक ${created.name} जोड़ा गया।`
            : languageRef.current === 'te-IN'
              ? `కొత్త కస్టమర్ ${created.name} ఖాతా సృష్టించబడింది.`
              : `Added new customer ${created.name} to VoiceKhata.`;
        setAssistantMessage(msg);
        maybeSpeak(msg);
        onDataChanged?.();
      } catch (err) {
        const msg =
          err instanceof ApiError ? err.detail : 'Failed to create customer. Please retry.';
        setErrorMessage(msg);
        setVoiceState('Error');
        voiceStateRef.current = 'Error';
      } finally {
        confirmLockRef.current = false;
        setIsSubmitting(false);
      }
      return;
    }

    // Standard TRANSACTION commit
    if (activeDraft.conflictUnresolved) {
      setErrorMessage(
        'Please resolve the conflicting command by selecting Credit or Payment and entering a single amount first.',
      );
      return;
    }
    const cleanName = activeDraft.customerName.trim();
    const cleanAmount = activeDraft.amountRupees.trim();
    if (activeDraft.customerId === null && !cleanName) {
      setErrorMessage(strings.missingCustomer);
      return;
    }
    if (rupeesStrToPaise(cleanAmount) === null) {
      setErrorMessage(strings.invalidAmount);
      return;
    }
    if (parseResultRef.current?.needs_disambiguation && activeDraft.customerId === null) {
      setErrorMessage(strings.pickExactCustomer);
      return;
    }

    confirmLockRef.current = true;
    stopCommandMicIfActive();
    stopSpeaking();
    confirmationControllerRef.current?.markSaved();
    setIsSubmitting(true);
    setErrorMessage(null);

    try {
      const saved = await api.commitTransaction({
        client_tx_id: activeDraft.clientTxId,
        customer_id: activeDraft.customerId,
        customer_name: activeDraft.customerId === null ? cleanName : undefined,
        preferred_language: languageRef.current,
        tx_type: activeDraft.txType,
        amount_rupees: cleanAmount,
        note: activeDraft.note.trim(),
        source: parseResultRef.current ? 'voice' : 'manual',
        raw_transcript: parseResultRef.current ? transcriptRef.current : null,
        language_hint: languageRef.current,
      });

      setCommittedTx(saved);
      setCreatedCustomer(null);
      setDeletedCustomer(null);
      setDraft(null);
      draftRef.current = null;
      startedFromMicRef.current = false;
      setVoiceState('Success');
      voiceStateRef.current = 'Success';

      const successMsg = buildLocalizedSuccessPrompt(languageRef.current, saved);
      setAssistantMessage(successMsg);
      maybeSpeak(successMsg);
      onDataChanged?.();
    } catch (err) {
      const msg =
        err instanceof ApiError ? err.detail : 'Failed to save transaction. Please retry.';
      setErrorMessage(msg);
      setVoiceState('Error');
      voiceStateRef.current = 'Error';
    } finally {
      confirmLockRef.current = false;
      setIsSubmitting(false);
    }
  }, [maybeSpeak, onDataChanged, stopCommandMicIfActive]);

  confirmDraftFnRef.current = confirmDraft;

  const startConfirmationListening = useCallback((langOverride?: SupportedLanguage) => {
    if (
      voiceStateRef.current !== 'Confirming' ||
      !draftRef.current ||
      confirmLockRef.current ||
      !isSpeechRecognitionSupported()
    ) {
      return;
    }
    stopCommandMicIfActive();
    stopSpeaking();
    confirmationControllerRef.current?.startManualListen(languageRef.current, langOverride);
  }, [stopCommandMicIfActive]);

  const stopConfirmationListening = useCallback(() => {
    confirmationControllerRef.current?.stopListening();
  }, []);

  const processTranscript = useCallback(
    async (rawText: string, startedFromMic = false) => {
      const cleaned = rawText.trim();
      const strings = getLocalizedVoiceStrings(languageRef.current);
      if (!cleaned) {
        setVoiceState('Error');
        voiceStateRef.current = 'Error';
        setErrorMessage(strings.didNotCatch);
        return;
      }

      // Allow typed "Yes / Haan / Avunu / No / Cancel" in fallback input during Confirming
      if (!startedFromMic && voiceStateRef.current === 'Confirming' && draftRef.current) {
        const directDecision = classifyConfirmationAlternatives([{ transcript: cleaned }]);
        if (directDecision.classification === 'CONFIRM') {
          void confirmDraft();
          return;
        }
        if (directDecision.classification === 'CANCEL') {
          cancelDraft(true);
          return;
        }
      }

      stopCommandMicIfActive();
      confirmationControllerRef.current?.reset();
      startedFromMicRef.current = startedFromMic;
      setTranscript(cleaned);
      transcriptRef.current = cleaned;
      setInterimTranscript('');
      setErrorMessage(null);
      setRecentOutcome(null);
      setCommittedTx(null);
      setCreatedCustomer(null);
      setDeletedCustomer(null);
      setVoiceState('Processing');
      voiceStateRef.current = 'Processing';
      setAssistantMessage(strings.processing);

      try {
        const result = await api.parseVoiceTranscript(cleaned, languageRef.current);
        setParseResult(result);
        parseResultRef.current = result;
        setVoiceDiagnostics((prev) => ({
          ...prev,
          initialRecognitionLang: languageRef.current,
          initialTranscript: prev.initialTranscript || cleaned,
          parsedIntent: result.intent,
          parsedCustomer: result.parsed.customer_name ?? null,
          parsedAmount: result.parsed.amount_display ?? result.parsed.amount_rupees ?? null,
        }));

        if (result.intent === 'CANCEL') {
          startedFromMicRef.current = false;
          setDraft(null);
          draftRef.current = null;
          setVoiceState('Idle');
          voiceStateRef.current = 'Idle';
          setAssistantMessage(result.tts_prompt);
          maybeSpeak(result.tts_prompt);
          return;
        }

        if (
          result.intent === 'BALANCE_QUERY' ||
          result.intent === 'TRANSACTION_HISTORY' ||
          result.intent === 'SHOP_SUMMARY' ||
          result.intent === 'REMINDER_QUERY'
        ) {
          startedFromMicRef.current = false;
          setDraft(null);
          draftRef.current = null;
          setVoiceState('Confirming');
          voiceStateRef.current = 'Confirming';
          setAssistantMessage(result.tts_prompt);
          maybeSpeak(result.tts_prompt);
          return;
        }

        if (result.intent === 'DELETE_CUSTOMER') {
          const delDraft: EditableDraft = {
            actionKind: 'DELETE_CUSTOMER',
            txType: 'CREDIT',
            customerId: result.parsed.matched_customer_id,
            customerName: result.parsed.customer_name ?? '',
            customerPhone: '',
            currentBalancePaise: result.parsed.current_balance_paise,
            isNewCustomer: false,
            amountRupees: '',
            note: '',
            clientTxId: result.suggested_client_tx_id || generateClientTxId('del'),
          };
          setDraft(delDraft);
          draftRef.current = delDraft;
          setVoiceState('Confirming');
          voiceStateRef.current = 'Confirming';
          setAssistantMessage(result.tts_prompt);

          const readyForVoiceConfirm =
            startedFromMic && !result.needs_disambiguation && delDraft.customerId !== null;
          confirmationControllerRef.current?.begin(
            result.tts_prompt,
            languageRef.current,
            readyForVoiceConfirm,
          );
          return;
        }

        if (result.intent === 'CREATE_CUSTOMER') {
          const createDraft: EditableDraft = {
            actionKind: 'CREATE_CUSTOMER',
            txType: 'CREDIT',
            customerId: result.parsed.matched_customer_id,
            customerName: result.parsed.customer_name ?? '',
            customerPhone: result.parsed.customer_phone ?? '',
            currentBalancePaise: result.parsed.current_balance_paise,
            isNewCustomer: result.parsed.is_new_customer,
            amountRupees: '',
            note: '',
            clientTxId: result.suggested_client_tx_id || generateClientTxId('newc'),
          };
          setDraft(createDraft);
          draftRef.current = createDraft;
          setVoiceState('Confirming');
          voiceStateRef.current = 'Confirming';
          setAssistantMessage(result.tts_prompt);

          const readyForVoiceConfirm =
            startedFromMic &&
            Boolean(createDraft.customerName.trim()) &&
            createDraft.customerId === null;
          confirmationControllerRef.current?.begin(
            result.tts_prompt,
            languageRef.current,
            readyForVoiceConfirm,
          );
          return;
        }

        // CREDIT, PAYMENT, or UNKNOWN -> Transaction draft
        const nextDraft: EditableDraft = {
          actionKind: 'TRANSACTION',
          txType: result.parsed.tx_type ?? 'CREDIT',
          customerId: result.parsed.matched_customer_id,
          customerName: result.parsed.customer_name ?? '',
          customerPhone: result.parsed.customer_phone ?? '',
          currentBalancePaise: result.parsed.current_balance_paise,
          isNewCustomer: result.parsed.is_new_customer,
          amountRupees: result.parsed.amount_rupees ?? '',
          note: result.parsed.note ?? '',
          clientTxId: result.suggested_client_tx_id || generateClientTxId('vtx'),
          conflictUnresolved: result.intent === 'UNKNOWN',
        };
        setDraft(nextDraft);
        draftRef.current = nextDraft;
        setVoiceState('Confirming');
        voiceStateRef.current = 'Confirming';
        setAssistantMessage(result.tts_prompt);

        const readyForVoiceConfirm =
          startedFromMic &&
          result.intent !== 'UNKNOWN' &&
          !result.needs_disambiguation &&
          Boolean(nextDraft.customerName.trim()) &&
          Boolean(nextDraft.amountRupees.trim());

        confirmationControllerRef.current?.begin(
          result.tts_prompt,
          languageRef.current,
          readyForVoiceConfirm,
        );
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.detail
            : 'Failed to connect to VoiceKhata backend. Please retry.';
        setVoiceState('Error');
        voiceStateRef.current = 'Error';
        setErrorMessage(msg);
        setAssistantMessage(msg);
      }
    },
    [cancelDraft, confirmDraft, maybeSpeak, stopCommandMicIfActive],
  );

  const startListening = useCallback(() => {
    stopAllMicAndSpeech();
    confirmLockRef.current = false;
    startedFromMicRef.current = true;
    setErrorMessage(null);
    setRecentOutcome(null);
    setCommittedTx(null);
    setCreatedCustomer(null);
    setDeletedCustomer(null);
    setParseResult(null);
    parseResultRef.current = null;
    setDraft(null);
    draftRef.current = null;
    setInterimTranscript('');

    if (!isSpeechRecognitionSupported()) {
      setVoiceState('Error');
      voiceStateRef.current = 'Error';
      const msg =
        'Browser speech recognition is unavailable here. Use the text box or sample phrases below.';
      setErrorMessage(msg);
      setAssistantMessage(msg);
      return;
    }

    const activeLang = languageRef.current;
    const strings = getLocalizedVoiceStrings(activeLang);
    setVoiceState('Listening');
    voiceStateRef.current = 'Listening';
    setAssistantMessage(strings.listening);
    setVoiceDiagnostics((prev) => ({
      ...prev,
      initialRecognitionLang: activeLang,
      initialTranscript: '',
      initialAlternatives: [],
      parsedIntent: null,
      parsedCustomer: null,
      parsedAmount: null,
      cancellationSpeechStatus: 'idle',
    }));

    commandRecognitionRef.current = startSpeechRecognition({
      mode: 'command',
      language: activeLang,
      onInterim: (interim) => {
        setInterimTranscript(interim);
      },
      onFinal: (finalRes) => {
        commandRecognitionRef.current = null;
        setVoiceDiagnostics((prev) => ({
          ...prev,
          initialRecognitionLang: activeLang,
          initialTranscript: finalRes.primaryTranscript,
          initialAlternatives: finalRes.alternatives,
        }));
        void processTranscript(finalRes.primaryTranscript, true);
      },
      onError: (friendlyError) => {
        commandRecognitionRef.current = null;
        setVoiceState('Error');
        voiceStateRef.current = 'Error';
        setErrorMessage(friendlyError);
        setAssistantMessage(friendlyError);
      },
      onEnd: (lastInterim) => {
        commandRecognitionRef.current = null;
        if (lastInterim && voiceStateRef.current === 'Listening') {
          void processTranscript(lastInterim, true);
          return;
        }
        setVoiceState((prev) => {
          if (prev === 'Listening') {
            const msg = getLocalizedVoiceStrings(languageRef.current).didNotCatch;
            voiceStateRef.current = 'Error';
            setErrorMessage(msg);
            setAssistantMessage(msg);
            return 'Error';
          }
          return prev;
        });
      },
    });
  }, [processTranscript, stopAllMicAndSpeech]);

  const stopListening = useCallback(() => {
    if (commandRecognitionRef.current) {
      try {
        commandRecognitionRef.current.stop();
      } catch {
        stopCommandMicIfActive();
      }
    }
  }, [stopCommandMicIfActive]);

  const selectCandidateCustomer = useCallback(
    (customer: CustomerOut | CandidateCustomer) => {
      let currentDraft: EditableDraft | null = null;
      setDraft((prev) => {
        if (!prev) return prev;
        const updated: EditableDraft = {
          ...prev,
          customerId: customer.id,
          customerName: customer.name,
          currentBalancePaise: customer.balance_paise,
          isNewCustomer: false,
        };
        draftRef.current = updated;
        currentDraft = updated;
        return updated;
      });
      setParseResult((prev) => {
        if (!prev) return prev;
        const updated = {
          ...prev,
          needs_disambiguation: false,
          parsed: {
            ...prev.parsed,
            matched_customer_id: customer.id,
            customer_name: customer.name,
            current_balance_paise: customer.balance_paise,
            current_balance_display: customer.balance_display,
            is_new_customer: false,
          },
        };
        parseResultRef.current = updated;
        return updated;
      });
      setErrorMessage(null);

      if (currentDraft) {
        const d = currentDraft as EditableDraft;
        if (d.actionKind === 'DELETE_CUSTOMER') {
          const prompt = `Confirm removing customer ${customer.name} (current balance ${customer.balance_display})?`;
          setAssistantMessage(prompt);
          confirmationControllerRef.current?.begin(
            prompt,
            languageRef.current,
            startedFromMicRef.current,
          );
        } else if (d.actionKind === 'TRANSACTION' && d.amountRupees.trim()) {
          const prompt = buildLocalizedConfirmPrompt(
            languageRef.current,
            customer.name,
            d.txType,
            d.amountRupees,
            customer.balance_paise,
            false,
          );
          setAssistantMessage(prompt);
          confirmationControllerRef.current?.begin(
            prompt,
            languageRef.current,
            startedFromMicRef.current && !d.conflictUnresolved,
          );
        }
      }
    },
    [],
  );

  const updateDraft = useCallback((patch: Partial<EditableDraft>) => {
    setDraft((prev) => {
      if (!prev) return prev;
      const updated: EditableDraft = {
        ...prev,
        ...patch,
        conflictUnresolved:
          patch.txType !== undefined || patch.amountRupees !== undefined
            ? false
            : prev.conflictUnresolved,
      };
      draftRef.current = updated;
      return updated;
    });
    setErrorMessage(null);
  }, []);

  const openPrefilledDraft = useCallback(
    (preset: {
      txType?: TransactionType;
      customerId?: number | null;
      customerName?: string;
      currentBalancePaise?: number | null;
      amountRupees?: string;
      note?: string;
    }) => {
      stopAllMicAndSpeech();
      confirmLockRef.current = false;
      startedFromMicRef.current = false;
      setParseResult(null);
      parseResultRef.current = null;
      setCommittedTx(null);
      setCreatedCustomer(null);
      setDeletedCustomer(null);
      setErrorMessage(null);
      const nextDraft: EditableDraft = {
        actionKind: 'TRANSACTION',
        txType: preset.txType ?? 'CREDIT',
        customerId: preset.customerId ?? null,
        customerName: preset.customerName ?? '',
        customerPhone: '',
        currentBalancePaise:
          preset.currentBalancePaise !== undefined
            ? preset.currentBalancePaise
            : preset.customerId === null
              ? 0
              : null,
        isNewCustomer: preset.customerId === null && Boolean(preset.customerName),
        amountRupees: preset.amountRupees ?? '',
        note: preset.note ?? '',
        clientTxId: generateClientTxId('mtx'),
        conflictUnresolved: false,
      };
      setDraft(nextDraft);
      draftRef.current = nextDraft;
      setVoiceState('Confirming');
      voiceStateRef.current = 'Confirming';
      setAssistantMessage(
        nextDraft.customerName
          ? `Review ${nextDraft.txType === 'PAYMENT' ? 'payment' : 'credit'} entry for ${nextDraft.customerName} and confirm.`
          : 'Fill in the entry details and confirm to save.',
      );
    },
    [stopAllMicAndSpeech],
  );

  const openManualDraft = useCallback(() => {
    openPrefilledDraft({});
  }, [openPrefilledDraft]);

  const resetToIdle = useCallback(() => {
    stopAllMicAndSpeech();
    confirmLockRef.current = false;
    startedFromMicRef.current = false;
    setDraft(null);
    draftRef.current = null;
    setParseResult(null);
    parseResultRef.current = null;
    setCommittedTx(null);
    setCreatedCustomer(null);
    setDeletedCustomer(null);
    setErrorMessage(null);
    setInterimTranscript('');
    setRecentOutcome(null);
    setVoiceState('Idle');
    voiceStateRef.current = 'Idle';
    setAssistantMessage(getLocalizedVoiceStrings(languageRef.current).ready);
  }, [stopAllMicAndSpeech]);

  const toggleDiagnosticMode = useCallback(() => {
    setDiagnosticMode((prev) => {
      const next = !prev;
      try {
        if (next) {
          window.localStorage.setItem('voicekhata_voice_debug', '1');
        } else {
          window.localStorage.removeItem('voicekhata_voice_debug');
        }
      } catch {
        // Ignore storage restrictions
      }
      confirmationControllerRef.current?.setDiagnosticsEnabled(next);
      return next;
    });
  }, []);

  useEffect(() => {
    confirmationControllerRef.current?.setDiagnosticsEnabled(diagnosticMode);
  }, [diagnosticMode]);

  const isListeningForConfirmation = confirmationState.stage === 'listening';

  return {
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
    diagnosticMode,
    recentOutcome,
    voiceDiagnostics,
    isListeningForConfirmation,
    confirmationState,
    confirmationHint: confirmationState.hint,
    setTtsEnabled,
    toggleDiagnosticMode,
    startListening,
    stopListening,
    startConfirmationListening,
    stopConfirmationListening,
    processTranscript: (text: string) => processTranscript(text, false),
    cancelDraft: () => cancelDraft(true),
    selectCandidateCustomer,
    updateDraft,
    openManualDraft,
    openPrefilledDraft,
    confirmDraft,
    resetToIdle,
    replayPrompt: () => maybeSpeak(assistantMessage),
  };
}
