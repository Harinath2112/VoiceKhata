import type { SupportedLanguage } from '../types/api';

interface SpeechRecognitionAlternativeLike {
  transcript: string;
  confidence: number;
}

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  length: number;
  [index: number]: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionResultListLike {
  length: number;
  [index: number]: SpeechRecognitionResultLike;
}

interface SpeechRecognitionEventLike extends Event {
  resultIndex: number;
  results: SpeechRecognitionResultListLike;
}

interface SpeechRecognitionErrorEventLike extends Event {
  error: string;
  message?: string;
}

export interface SpeechRecognitionLike extends EventTarget {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  start(): void;
  stop(): void;
  abort(): void;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
}

type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;

function getSpeechRecognitionConstructor(): SpeechRecognitionConstructor | null {
  const w = window as unknown as {
    SpeechRecognition?: SpeechRecognitionConstructor;
    webkitSpeechRecognition?: SpeechRecognitionConstructor;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export function isSpeechRecognitionSupported(): boolean {
  return typeof window !== 'undefined' && getSpeechRecognitionConstructor() !== null;
}

export function isSpeechSynthesisSupported(): boolean {
  return typeof window !== 'undefined' && 'speechSynthesis' in window;
}

export interface RecognitionCallbacks {
  language: SupportedLanguage;
  onInterim: (text: string) => void;
  onFinal: (text: string) => void;
  onError: (friendlyMessage: string) => void;
  onEnd: (lastInterim: string) => void;
}

export function startSpeechRecognition(
  callbacks: RecognitionCallbacks,
): SpeechRecognitionLike | null {
  const Ctor = getSpeechRecognitionConstructor();
  if (!Ctor) {
    callbacks.onError(
      'Voice mic is not supported in this browser. Please type your command below or use Chrome/Edge.',
    );
    return null;
  }

  const recognition = new Ctor();
  recognition.lang = callbacks.language;
  recognition.continuous = false;
  recognition.interimResults = true;
  recognition.maxAlternatives = 3;

  let deliveredFinal = false;
  let lastInterim = '';

  recognition.onresult = (event: SpeechRecognitionEventLike) => {
    let interim = '';
    let finalText = '';
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const result = event.results[i];
      const text = result[0]?.transcript ?? '';
      if (result.isFinal) {
        finalText += text;
      } else {
        interim += text;
      }
    }
    if (interim.trim()) {
      lastInterim = interim.trim();
      callbacks.onInterim(lastInterim);
    }
    if (finalText.trim()) {
      deliveredFinal = true;
      lastInterim = '';
      callbacks.onFinal(finalText.trim());
    }
  };

  recognition.onerror = (event: SpeechRecognitionErrorEventLike) => {
    const code = event.error;
    if (code === 'not-allowed' || code === 'service-not-allowed') {
      callbacks.onError(
        'Microphone permission denied. Allow mic access or type the entry manually below.',
      );
    } else if (code === 'no-speech') {
      callbacks.onError('No speech heard. Tap the mic and speak clearly, or type below.');
    } else if (code === 'network') {
      callbacks.onError(
        'Browser speech service needs internet access. You can still type commands offline below.',
      );
    } else if (code === 'aborted') {
      // Cancelled intentionally by user
    } else {
      callbacks.onError(`Mic error (${code}). Please type your command below or retry.`);
    }
  };

  recognition.onend = () => {
    if (!deliveredFinal) {
      callbacks.onEnd(lastInterim);
    }
  };

  try {
    recognition.start();
    return recognition;
  } catch {
    callbacks.onError('Could not start microphone. Please try again or type manually.');
    return null;
  }
}

export function speakText(
  text: string,
  language: SupportedLanguage,
  onComplete?: () => void,
): void {
  if (!isSpeechSynthesisSupported() || !text.trim()) {
    onComplete?.();
    return;
  }

  let finished = false;
  const done = () => {
    if (finished) return;
    finished = true;
    onComplete?.();
  };

  try {
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = language;
    utterance.rate = 0.98;
    const voices = window.speechSynthesis.getVoices();
    const matchingVoice =
      voices.find((v) => v.lang.toLowerCase() === language.toLowerCase()) ??
      voices.find((v) =>
        v.lang.toLowerCase().startsWith(language.split('-')[0].toLowerCase()),
      );
    if (matchingVoice) {
      utterance.voice = matchingVoice;
    }

    const fallbackTimer = window.setTimeout(done, Math.min(9000, Math.max(2500, text.length * 85)));
    utterance.onend = () => {
      window.clearTimeout(fallbackTimer);
      done();
    };
    utterance.onerror = () => {
      window.clearTimeout(fallbackTimer);
      done();
    };
    window.speechSynthesis.speak(utterance);
  } catch {
    done();
  }
}

export function stopSpeaking(): void {
  if (!isSpeechSynthesisSupported()) {
    return;
  }
  try {
    window.speechSynthesis.cancel();
  } catch {
    // Ignore
  }
}
