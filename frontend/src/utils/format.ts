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
