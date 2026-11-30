import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../services/api';
import {
  isSpeechRecognitionSupported,
  speakText,
  startSpeechRecognition,
  stopSpeaking,
  type RecognitionHandle,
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
        ? `${customerName} खातों में नहीं मिले। क्या नया ग्राहक जोड़कर ${amountRupees} रुपये उधार दर्ज करें?`
        : `${customerName} खातों में नहीं मिले। क्या नया ग्राहक जोड़कर ${amountRupees} रुपये जमा दर्ज करें?`;
    }
    if (lang === 'te-IN') {
      return txType === 'CREDIT'
        ? `${customerName} ఖాతాలో లేరు. కొత్త కస్టమర్‌ను చేర్చి ${amountRupees} రూపాయలు జత చేయాలా?`
        : `${customerName} ఖాతాలో లేరు. కొత్త కస్టమర్‌ను చేర్చి ${amountRupees} రూపాయలు చెల్లింపు నమోదు చేయాలా?`;
    }
    return txType === 'CREDIT'
      ? `I couldn't find ${customerName}. Shall I create a new customer account and record ${amtDisp} as credit?`
      : `I couldn't find ${customerName}. Shall I create a new customer account and record ${amtDisp} as payment?`;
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
        ? `${customerName} का मौजूदा बकाया ${curNum} रुपये है। क्या ${amountRupees} रुपये जोड़ें, जिससे कुल ${projNum} रुपये हो जाएगा?`
        : `${customerName} का मौजूदा बकाया ${curNum} रुपये है। क्या ${amountRupees} रुपये जमा दर्ज करें, जिससे शेष ${projNum} रुपये रहेगा?`;
    }
    if (lang === 'te-IN') {
      return txType === 'CREDIT'
        ? `${customerName} ప్రస్తుత బాకీ ${curNum} రూపాయలు. ${amountRupees} రూపాయలు జత చేసి మొత్తం ${projNum} రూపాయలు చేయాలా?`
        : `${customerName} ప్రస్తుత బాకీ ${curNum} రూపాయలు. ${amountRupees} రూపాయలు చెల్లింపు నమోదు చేసి, మిగిలిన బాకీ ${projNum} రూపాయలుగా చేయాలా?`;
    }
    return txType === 'CREDIT'
      ? `${customerName} currently owes ${curDisp}. Shall I add ${amtDisp}, making the total ${projDisp}?`
      : `${customerName} currently owes ${curDisp}. Shall I record a payment of ${amtDisp}, leaving a balance of ${projDisp}?`;
  }

  return `Confirm recording ${amtDisp} ${txType === 'CREDIT' ? 'credit' : 'payment'} for ${customerName}?`;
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
    const verb = saved.tx_type === 'CREDIT' ? 'उधार जोड़े गए' : 'जमा दर्ज किए गए';
    return `लेनदेन दर्ज हो गया। ${saved.customer_name} के खाते में ${amtNum} रुपये ${verb}। नया बकाया ${balNum} रुपये है।`;
  }
  if (lang === 'te-IN') {
    const verb = saved.tx_type === 'CREDIT' ? 'ఖాతాలో జత చేయబడ్డాయి' : 'చెల్లింపు నమోదైంది';
    return `లావాదేవీ నమోదైంది. ${saved.customer_name} ఖాతాలో ${amtNum} రూపాయలు ${verb}. కొత్త బాకీ ${balNum} రూపాయలు.`;
  }

  const actionLabel =
    saved.tx_type === 'CREDIT' ? 'credit added for' : 'payment recorded from';
  return `Transaction recorded. ${saved.amount_display} ${actionLabel} ${saved.customer_name}. Updated balance is ${saved.balance_after_display}.`;
}

function isDevBuild(): boolean {
  try {
    return Boolean((import.meta as unknown as { env?: { DEV?: boolean } }).env?.DEV);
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
  const [confirmationState, setConfirmationState] = useState<ConfirmationSnapshot>({
    stage: 'idle',
    attempt: 0,
    maxAttempts: DEFAULT_CONFIRM_MAX_ATTEMPTS,
    primaryLanguage: language,
    activeLanguage: language,
    usingEnglishFallback: false,
    recognizedTranscript: null,
    decision: null,
    hint: null,
    retriesExhausted: false,
  });

  const commandRecognitionRef = useRef<RecognitionHandle | null>(null);
  const languageRef = useRef<SupportedLanguage>(language);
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
    (text: string, langOverride?: SupportedLanguage, onComplete?: () => void) => {
      if (ttsEnabledRef.current && text.trim()) {
        speakText(text, langOverride ?? languageRef.current, onComplete);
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

  useEffect(() => {
    languageRef.current = language;
    if (voiceStateRef.current === 'Idle') {
      setAssistantMessage(getLocalizedVoiceStrings(language).ready);
    }
  }, [language]);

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
    return () => {
      stopCommandMicIfActive();
      confirmationControllerRef.current?.reset();
      stopSpeaking();
    };
  }, [stopCommandMicIfActive]);

  const cancelDraft = useCallback(
    (speakCancelMsg = false) => {
      stopCommandMicIfActive();
      stopSpeaking();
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
      setVoiceState('Idle');
      voiceStateRef.current = 'Idle';
      const cancelMsg = getLocalizedVoiceStrings(languageRef.current).cancelled;
      setAssistantMessage(cancelMsg);
      if (speakCancelMsg) {
        maybeSpeak(cancelMsg);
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

    const strings = getLocalizedVoiceStrings(languageRef.current);
    setVoiceState('Listening');
    voiceStateRef.current = 'Listening';
    setAssistantMessage(strings.listening);

    commandRecognitionRef.current = startSpeechRecognition({
      mode: 'command',
      language: languageRef.current,
      onInterim: (interim) => {
        setInterimTranscript(interim);
      },
      onFinal: (finalRes) => {
        commandRecognitionRef.current = null;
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
    setVoiceState('Idle');
    voiceStateRef.current = 'Idle';
    setAssistantMessage(getLocalizedVoiceStrings(languageRef.current).ready);
  }, [stopAllMicAndSpeech]);

  const isListeningForConfirmation =
    confirmationState.stage === 'starting_mic' || confirmationState.stage === 'listening';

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
    isListeningForConfirmation,
    confirmationState,
    confirmationHint: confirmationState.hint,
    setTtsEnabled,
    startListening,
    stopListening,
    startConfirmationListening,
    stopConfirmationListening,
    processTranscript: (text: string) => processTranscript(text, false),
    cancelDraft: () => cancelDraft(false),
    selectCandidateCustomer,
    updateDraft,
    openManualDraft,
    openPrefilledDraft,
    confirmDraft,
    resetToIdle,
    replayPrompt: () => maybeSpeak(assistantMessage),
  };
}
