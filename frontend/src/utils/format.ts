import type { SupportedLanguage } from '../types/api';

export interface LanguageOption {
  code: SupportedLanguage;
  label: string;
  nativeLabel: string;
  samplePrompts: string[];
}

export const LANGUAGE_OPTIONS: LanguageOption[] = [
  {
    code: 'en-IN',
    label: 'English',
    nativeLabel: 'EN',
    samplePrompts: [
      'Add 150 rupees to Suresh for milk',
      'Lakshmi paid 100 rupees',
      'Ramesh khata balance check',
    ],
  },
  {
    code: 'hi-IN',
    label: 'हिन्दी / Hinglish',
    nativeLabel: 'हिन्दी',
    samplePrompts: [
      'Suresh ke account mein 100 rupees add karo',
      'रमेश के खाते में 100 रुपये जोड़ो',
      'Suresh ne 200 jama kiye',
    ],
  },
  {
    code: 'te-IN',
    label: 'తెలుగు / Tenglish',
    nativeLabel: 'తెలుగు',
    samplePrompts: [
      'Ramesh khata lo 100 rupees add cheyyi',
      'రమేష్ ఖాతాలో 100 రూపాయలు యాడ్ చెయ్యి',
      'Lakshmi 100 rupees icchadu',
    ],
  },
];

export function getLanguageLabel(code: string): string {
  const found = LANGUAGE_OPTIONS.find((item) => item.code === code);
  return found ? found.label : code;
}

export function formatRelativeDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString('en-IN', {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function generateClientTxId(prefix = 'mtx'): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}-${crypto.randomUUID().slice(0, 16)}`;
  }
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export function getVoiceStateCopy(lang: SupportedLanguage): {
  tapToSpeak: string;
  listening: string;
  processing: string;
  confirming: string;
  success: string;
  error: string;
} {
  if (lang === 'hi-IN') {
    return {
      tapToSpeak: 'बोलने के लिए माइक दबाएं (Speak)',
      listening: 'सुन रहे हैं... अब बोलें',
      processing: 'समझ रहे हैं...',
      confirming: 'पुष्टि करें (Confirm Entry)',
      success: 'एंट्री सेव हो गई!',
      error: 'कृपया दोबारा बोलें या टाइप करें',
    };
  }
  if (lang === 'te-IN') {
    return {
      tapToSpeak: 'మాట్లాడటానికి మైక్ నొక్కండి (Speak)',
      listening: 'వింటున్నాం... ఇప్పుడు చెప్పండి',
      processing: 'పరిశీలిస్తున్నాం...',
      confirming: 'నిర్ధారించండి (Confirm Entry)',
      success: 'ఖాతాలో సేవ్ అయింది!',
      error: 'దయచేసి మళ్లీ చెప్పండి లేదా టైప్ చేయండి',
    };
  }
  return {
    tapToSpeak: 'Tap mic & speak command',
    listening: 'Listening... speak now',
    processing: 'Understanding voice entry...',
    confirming: 'Review & confirm before saving',
    success: 'Saved to khata ledger!',
    error: 'Please retry or edit manually',
  };
}

/**
 * Parse a decimal rupee string into exact integer paise without floating-point arithmetic.
 */
export function rupeesStrToPaise(input: string): number | null {
  const cleaned = input.trim();
  if (!/^\d+(?:\.\d{1,2})?$/.test(cleaned)) {
    return null;
  }
  const [rupeePart, paisePart = ''] = cleaned.split('.');
  const rupees = Number.parseInt(rupeePart, 10);
  const paise = Number.parseInt((paisePart + '00').slice(0, 2), 10);
  if (!Number.isFinite(rupees) || !Number.isFinite(paise)) {
    return null;
  }
  const total = rupees * 100 + paise;
  return total > 0 ? total : null;
}

function formatIndianGrouping(num: number): string {
  const s = String(num);
  if (s.length <= 3) return s;
  const lastThree = s.slice(-3);
  let rest = s.slice(0, -3);
  const groups: string[] = [];
  while (rest.length > 2) {
    groups.unshift(rest.slice(-2));
    rest = rest.slice(0, -2);
  }
  if (rest) groups.unshift(rest);
  return `${groups.join(',')},${lastThree}`;
}

export function formatPaiseInr(paise: number): string {
  const sign = paise < 0 ? '-' : '';
  const absPaise = Math.abs(Math.trunc(paise));
  const rupees = Math.floor(absPaise / 100);
  const rem = absPaise % 100;
  const grouped = formatIndianGrouping(rupees);
  if (rem === 0) return `${sign}₹${grouped}`;
  return `${sign}₹${grouped}.${String(rem).padStart(2, '0')}`;
}

export function formatPaiseNumber(paise: number): string {
  const sign = paise < 0 ? '-' : '';
  const absPaise = Math.abs(Math.trunc(paise));
  const rupees = Math.floor(absPaise / 100);
  const rem = absPaise % 100;
  if (rem === 0) return `${sign}${rupees}`;
  return `${sign}${rupees}.${String(rem).padStart(2, '0')}`;
}

export function getLocalizedVoiceStrings(lang: SupportedLanguage) {
  if (lang === 'hi-IN') {
    return {
      instruction: 'अपना लेनदेन बोलें। पुष्टि के लिए हाँ और रद्द करने के लिए नहीं कहें।',
      ready: 'तैयार हैं। अपना लेनदेन बोलें।',
      listening: 'आदेश सुन रहे हैं... कृपया साफ बोलें।',
      processing: 'आपका आदेश समझ रहे हैं...',
      cancelled: 'लेनदेन रद्द कर दिया गया है। खाते में कोई बदलाव नहीं किया गया है।',
      confirmHint: 'पुष्टि करने के लिए हाँ और रद्द करने के लिए नहीं कहें।',
      missingCustomer: 'कृपया मौजूदा ग्राहक चुनें या नया नाम दर्ज करें।',
      invalidAmount: 'कृपया ₹0 से अधिक सही राशि दर्ज करें।',
      pickExactCustomer: 'कृपया पुष्टि करने से पहले सही ग्राहक चुनें।',
      didNotCatch: 'आवाज़ समझ नहीं आई। कृपया माइक दबाकर दोबारा बोलें या नीचे टाइप करें।',
      retryListen: 'कृपया दोबारा बोलें।',
    };
  }
  if (lang === 'te-IN') {
    return {
      instruction: 'మీ లావాదేవీని చెప్పండి. నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి.',
      ready: 'సిద్ధంగా ఉంది. మీ లావాదేవీని చెప్పండి.',
      listening: 'ఆదేశాన్ని వింటున్నాం... దయచేసి స్పష్టంగా మాట్లాడండి.',
      processing: 'మీ ఆదేశాన్ని పరిశీలిస్తున్నాం...',
      cancelled: 'లావాదేవీని రద్దు చేశాను. ఖాతాలో ఎలాంటి మార్పులు చేయలేదు.',
      confirmHint: 'నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి.',
      missingCustomer: 'దయచేసి కస్టమర్‌ను ఎంచుకోండి లేదా పేరు నమోదు చేయండి.',
      invalidAmount: 'దయచేసి ₹0 కంటే ఎక్కువ సరైన మొత్తాన్ని నమోదు చేయండి.',
      pickExactCustomer: 'నిర్ధారించే ముందు దయచేసి సరైన కస్టమర్‌ను ఎంచుకోండి.',
      didNotCatch: 'మీ మాట సరిగా వినిపించలేదు. మైక్ నొక్కి మళ్లీ చెప్పండి లేదా టైప్ చేయండి.',
      retryListen: 'దయచేసి మళ్లీ చెప్పండి.',
    };
  }
  return {
    instruction: 'Speak your transaction. Say Okay to confirm or No to cancel.',
    ready: 'Ready. Speak your transaction in English, Hinglish, or Tenglish.',
    listening: 'Listening to command... Speak clearly into your microphone.',
    processing: 'Understanding your command...',
    cancelled: 'Transaction cancelled. No changes have been made.',
    confirmHint: 'Say Okay to confirm or No to cancel.',
    missingCustomer: 'Please select an existing customer or enter a customer name.',
    invalidAmount: 'Please enter a valid amount greater than ₹0.',
    pickExactCustomer: 'Please select the exact customer before confirming.',
    didNotCatch: 'Did not catch anything. Tap the mic to retry or type below.',
    retryListen: 'Please speak again.',
  };
}

export function getConfirmationRetryPrompt(lang: SupportedLanguage): string {
  if (lang === 'te-IN') {
    return 'మీ సమాధానం అర్థం కాలేదు. దయచేసి అవును లేదా వద్దు అని చెప్పండి.';
  }
  if (lang === 'hi-IN') {
    return 'आपका जवाब समझ नहीं आया। कृपया हाँ या नहीं कहें।';
  }
  return "I couldn't understand your confirmation. Please say Okay or No.";
}
