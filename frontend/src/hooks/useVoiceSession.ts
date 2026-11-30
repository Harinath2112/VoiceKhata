import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../services/api';
import {
  isSpeechRecognitionSupported,
  speakText,
  startSpeechRecognition,
  stopSpeaking,
  type SpeechRecognitionLike,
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
  formatPaiseInr,
  formatPaiseNumber,
  generateClientTxId,
  getLocalizedVoiceStrings,
  rupeesStrToPaise,
} from '../utils/format';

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

const CONFIRM_WORDS = new Set([
  // English & Romanized
  'yes',
  'yeah',
  'yep',
  'yup',
  'ok',
  'okay',
  'confirm',
  'confirmed',
  'sure',
  'correct',
  'right',
  'haan',
  'ha',
  'han',
  'theek',
  'thik',
  'avunu',
  'avuni',
  'aunu',
  'auni',
  'avunuu',
  'sare',
  'sari',
  // Devanagari (hi-IN Chrome SpeechRecognition)
  'यस',
  'येस',
  'यश',
  'हाँ',
  'हां',
  'हा',
  'हँ',
  'जी',
  'ठीक',
  'ओके',
  'कन्फर्म',
  'कंफर्म',
  // Telugu script (te-IN Chrome SpeechRecognition)
  'యెస్',
  'ఎస్',
  'ఏస్',
  'అవును',
  'అవుని',
  'అవునూ',
  'ఆవును',
  'సరే',
  'సరి',
  'ఓకే',
  'కన్ఫర్మ్',
  'హా',
]);

const CANCEL_WORDS = new Set([
  // English & Romanized
  'no',
  'cancel',
  'nope',
  'nah',
  'nahi',
  'nahin',
  'na',
  'vaddu',
  'oddu',
  'vaddhu',
  'raddhu',
  'raddu',
  'stop',
  // Devanagari
  'नो',
  'नहीं',
  'नही',
  'ना',
  'कैंसल',
  'रद्द',
  'मत',
  // Telugu script
  'నో',
  'వద్దు',
  'వద్దూ',
  'ఒద్దు',
  'కాదు',
  'రద్దు',
  'క్యాన్సిల్',
]);

const POLITE_FILLERS = new Set([
  'please',
  'pls',
  'ji',
  'garu',
  'sir',
  'madam',
  'hai',
  'karo',
  'kardo',
  'cheyyi',
  'chey',
  'save',
  'delete',
  'remove',
  'जी',
  'है',
  'करो',
  'సర్',
  'గారు',
  'ప్లీజ్',
  'చెయ్యి',
]);

export type ConfirmationVoiceIntent = 'confirm' | 'cancel' | 'unknown';

export function classifyConfirmationSpeech(raw: string): ConfirmationVoiceIntent {
  const cleaned = raw
    .trim()
    .toLowerCase()
    .replace(/[.,!?;:'"()।]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();

  if (!cleaned) return 'unknown';

  const tokens = cleaned.split(' ');
  if (tokens.length > 4) return 'unknown';

  let hasConfirm = false;
  let hasCancel = false;
  for (const tok of tokens) {
    if (CONFIRM_WORDS.has(tok)) {
      hasConfirm = true;
    } else if (CANCEL_WORDS.has(tok)) {
      hasCancel = true;
    } else if (POLITE_FILLERS.has(tok)) {
      continue;
    } else {
      return 'unknown';
    }
  }

  if (hasCancel && !hasConfirm) return 'cancel';
  if (hasConfirm && !hasCancel) return 'confirm';
  return 'unknown';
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
  const [isListeningForConfirmation, setIsListeningForConfirmation] = useState<boolean>(false);
  const [confirmationHint, setConfirmationHint] = useState<string | null>(null);

  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const confirmTimerRef = useRef<number | null>(null);
  const languageRef = useRef<SupportedLanguage>(language);
  const ttsEnabledRef = useRef<boolean>(ttsEnabled);
  const voiceStateRef = useRef<VoiceState>(voiceState);
  const draftRef = useRef<EditableDraft | null>(draft);
  const parseResultRef = useRef<VoiceParseResponse | null>(parseResult);
  const transcriptRef = useRef<string>(transcript);
  const confirmLockRef = useRef<boolean>(false);
  const startedFromMicRef = useRef<boolean>(false);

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

  const clearConfirmTimer = useCallback(() => {
    if (confirmTimerRef.current !== null) {
      window.clearTimeout(confirmTimerRef.current);
      confirmTimerRef.current = null;
    }
  }, []);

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

  const stopMicIfActive = useCallback(() => {
    clearConfirmTimer();
    if (recognitionRef.current) {
      try {
        recognitionRef.current.abort();
      } catch {
        // Ignore
      }
      recognitionRef.current = null;
    }
    setIsListeningForConfirmation(false);
  }, [clearConfirmTimer]);

  useEffect(() => {
    return () => {
      stopMicIfActive();
      stopSpeaking();
    };
  }, [stopMicIfActive]);

  const cancelDraft = useCallback(() => {
    stopMicIfActive();
    stopSpeaking();
    confirmLockRef.current = false;
    startedFromMicRef.current = false;
    setDraft(null);
    draftRef.current = null;
    setParseResult(null);
    parseResultRef.current = null;
    setInterimTranscript('');
    setErrorMessage(null);
    setConfirmationHint(null);
    setCommittedTx(null);
    setCreatedCustomer(null);
    setDeletedCustomer(null);
    setVoiceState('Idle');
    voiceStateRef.current = 'Idle';
    setAssistantMessage(getLocalizedVoiceStrings(languageRef.current).cancelled);
  }, [stopMicIfActive]);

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
      stopMicIfActive();
      stopSpeaking();
      setIsSubmitting(true);
      setErrorMessage(null);
      setConfirmationHint(null);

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
      stopMicIfActive();
      stopSpeaking();
      setIsSubmitting(true);
      setErrorMessage(null);
      setConfirmationHint(null);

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
    stopMicIfActive();
    stopSpeaking();
    setIsSubmitting(true);
    setErrorMessage(null);
    setConfirmationHint(null);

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
  }, [maybeSpeak, onDataChanged, stopMicIfActive]);

  const handleConfirmationSpeech = useCallback(
    (spokenText: string) => {
      if (voiceStateRef.current !== 'Confirming' || !draftRef.current || confirmLockRef.current) {
        return;
      }
      const intent = classifyConfirmationSpeech(spokenText);
      if (intent === 'cancel') {
        cancelDraft();
        maybeSpeak(getLocalizedVoiceStrings(languageRef.current).cancelled);
        return;
      }
      if (intent === 'confirm') {
        const d = draftRef.current;
        if (d.conflictUnresolved) {
          setConfirmationHint(
            `Heard "${spokenText}", but this command has conflicting details. Choose Credit/Payment and amount below first.`,
          );
          return;
        }
        if (d.actionKind === 'DELETE_CUSTOMER' && d.customerId === null) {
          setConfirmationHint(
            `Heard "${spokenText}", but please pick the exact customer to remove first.`,
          );
          return;
        }
        if (d.actionKind === 'CREATE_CUSTOMER' && !d.customerName.trim()) {
          setConfirmationHint(
            `Heard "${spokenText}", but customer name is missing. Enter it below first.`,
          );
          return;
        }
        if (d.actionKind === 'TRANSACTION') {
          if (parseResultRef.current?.needs_disambiguation && d.customerId === null) {
            setConfirmationHint(
              `Heard "${spokenText}", but please pick the exact customer above before confirming.`,
            );
            return;
          }
          if (rupeesStrToPaise(d.amountRupees) === null || !d.customerName.trim()) {
            setConfirmationHint(
              `Heard "${spokenText}", but customer name or valid amount is missing. Complete fields below first.`,
            );
            return;
          }
        }
        void confirmDraft();
        return;
      }

      setConfirmationHint(
        `Heard "${spokenText}" — not a clear confirmation. Say "Yes / Haan / Avunu", "Cancel / Vaddu", or tap a button.`,
      );
    },
    [cancelDraft, confirmDraft, maybeSpeak],
  );

  const startConfirmationListening = useCallback(() => {
    if (
      voiceStateRef.current !== 'Confirming' ||
      !draftRef.current ||
      confirmLockRef.current ||
      !isSpeechRecognitionSupported()
    ) {
      return;
    }

    stopMicIfActive();
    stopSpeaking();
    setInterimTranscript('');
    setConfirmationHint(
      'Listening for confirmation: say "Yes / Haan / Avunu / Sare" to Confirm, or "No / Cancel / Vaddu" to Cancel.',
    );
    setIsListeningForConfirmation(true);

    recognitionRef.current = startSpeechRecognition({
      language: languageRef.current,
      onInterim: (interim) => {
        if (voiceStateRef.current === 'Confirming') {
          setInterimTranscript(interim);
        }
      },
      onFinal: (finalText) => {
        recognitionRef.current = null;
        setIsListeningForConfirmation(false);
        setInterimTranscript('');
        handleConfirmationSpeech(finalText);
      },
      onError: () => {
        recognitionRef.current = null;
        setIsListeningForConfirmation(false);
        if (voiceStateRef.current === 'Confirming' && draftRef.current) {
          setConfirmationHint(
            'Voice confirmation paused. Tap Confirm, Cancel, or "Listen Yes / No".',
          );
        }
      },
      onEnd: (lastInterim) => {
        recognitionRef.current = null;
        setIsListeningForConfirmation(false);
        setInterimTranscript('');
        if (lastInterim && voiceStateRef.current === 'Confirming' && draftRef.current) {
          const fallbackIntent = classifyConfirmationSpeech(lastInterim);
          if (fallbackIntent !== 'unknown') {
            handleConfirmationSpeech(lastInterim);
            return;
          }
          setConfirmationHint(
            `Heard "${lastInterim}" — tap Confirm/Cancel or "Listen Yes / No" to try again.`,
          );
        }
      },
    });
  }, [handleConfirmationSpeech, stopMicIfActive]);

  const stopConfirmationListening = useCallback(() => {
    stopMicIfActive();
    setConfirmationHint(
      'Voice confirmation paused. Tap Confirm, Cancel, or "Listen Yes / No".',
    );
  }, [stopMicIfActive]);

  const scheduleConfirmationListening = useCallback(() => {
    clearConfirmTimer();
    confirmTimerRef.current = window.setTimeout(() => {
      confirmTimerRef.current = null;
      if (voiceStateRef.current === 'Confirming' && draftRef.current && !confirmLockRef.current) {
        startConfirmationListening();
      }
    }, 180);
  }, [clearConfirmTimer, startConfirmationListening]);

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

      if (!startedFromMic && voiceStateRef.current === 'Confirming' && draftRef.current) {
        const directIntent = classifyConfirmationSpeech(cleaned);
        if (directIntent === 'confirm' || directIntent === 'cancel') {
          handleConfirmationSpeech(cleaned);
          return;
        }
      }

      startedFromMicRef.current = startedFromMic;
      setTranscript(cleaned);
      transcriptRef.current = cleaned;
      setInterimTranscript('');
      setErrorMessage(null);
      setConfirmationHint(null);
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
          maybeSpeak(result.tts_prompt, undefined, () => {
            if (readyForVoiceConfirm) {
              scheduleConfirmationListening();
            }
          });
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
          maybeSpeak(result.tts_prompt, undefined, () => {
            if (readyForVoiceConfirm) {
              scheduleConfirmationListening();
            }
          });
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

        maybeSpeak(result.tts_prompt, undefined, () => {
          if (readyForVoiceConfirm) {
            scheduleConfirmationListening();
          }
        });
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
    [handleConfirmationSpeech, maybeSpeak, scheduleConfirmationListening],
  );

  const startListening = useCallback(() => {
    stopMicIfActive();
    stopSpeaking();
    confirmLockRef.current = false;
    startedFromMicRef.current = true;
    setErrorMessage(null);
    setConfirmationHint(null);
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

    recognitionRef.current = startSpeechRecognition({
      language: languageRef.current,
      onInterim: (interim) => {
        setInterimTranscript(interim);
      },
      onFinal: (finalText) => {
        recognitionRef.current = null;
        void processTranscript(finalText, true);
      },
      onError: (friendlyError) => {
        recognitionRef.current = null;
        setVoiceState('Error');
        voiceStateRef.current = 'Error';
        setErrorMessage(friendlyError);
        setAssistantMessage(friendlyError);
      },
      onEnd: (lastInterim) => {
        recognitionRef.current = null;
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
  }, [processTranscript, stopMicIfActive]);

  const stopListening = useCallback(() => {
    if (recognitionRef.current) {
      try {
        recognitionRef.current.stop();
      } catch {
        stopMicIfActive();
      }
    }
  }, [stopMicIfActive]);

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
          if (startedFromMicRef.current) {
            maybeSpeak(prompt, undefined, () => {
              scheduleConfirmationListening();
            });
          }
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
          if (startedFromMicRef.current && !d.conflictUnresolved) {
            maybeSpeak(prompt, undefined, () => {
              scheduleConfirmationListening();
            });
          }
        }
      }
    },
    [maybeSpeak, scheduleConfirmationListening],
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
      stopMicIfActive();
      stopSpeaking();
      confirmLockRef.current = false;
      startedFromMicRef.current = false;
      setParseResult(null);
      parseResultRef.current = null;
      setCommittedTx(null);
      setCreatedCustomer(null);
      setDeletedCustomer(null);
      setErrorMessage(null);
      setConfirmationHint(null);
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
    [stopMicIfActive],
  );

  const openManualDraft = useCallback(() => {
    openPrefilledDraft({});
  }, [openPrefilledDraft]);

  const resetToIdle = useCallback(() => {
    stopMicIfActive();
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
    setConfirmationHint(null);
    setInterimTranscript('');
    setVoiceState('Idle');
    voiceStateRef.current = 'Idle';
    setAssistantMessage(getLocalizedVoiceStrings(languageRef.current).ready);
  }, [stopMicIfActive]);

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
    confirmationHint,
    setTtsEnabled,
    startListening,
    stopListening,
    startConfirmationListening,
    stopConfirmationListening,
    processTranscript: (text: string) => processTranscript(text, false),
    cancelDraft,
    selectCandidateCustomer,
    updateDraft,
    openManualDraft,
    openPrefilledDraft,
    confirmDraft,
    resetToIdle,
    replayPrompt: () => maybeSpeak(assistantMessage),
  };
}
