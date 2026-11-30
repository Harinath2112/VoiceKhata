import type { SupportedLanguage } from '../types/api';
import type { RecognitionAlternativeInput } from '../utils/confirmationClassifier';

export interface SpeechRecognitionAlternativeLike {
  transcript: string;
  confidence?: number;
}

export interface SpeechRecognitionResultLike {
  isFinal: boolean;
  length: number;
  [index: number]: SpeechRecognitionAlternativeLike;
}

export interface SpeechRecognitionResultListLike {
  length: number;
  [index: number]: SpeechRecognitionResultLike;
}

export interface SpeechRecognitionEventLike extends Event {
  resultIndex: number;
  results: SpeechRecognitionResultListLike;
}

export interface SpeechRecognitionErrorEventLike extends Event {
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
  onstart?: (() => void) | null;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
}

export type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;

export type RecognitionMode = 'command' | 'confirmation';

export interface RecognitionFinalResult {
  primaryTranscript: string;
  alternatives: RecognitionAlternativeInput[];
}

export interface RecognitionCallbacks {
  mode?: RecognitionMode;
  language: SupportedLanguage;
  onStart?: () => void;
  onInterim?: (text: string) => void;
  onFinal: (result: RecognitionFinalResult) => void;
  onError: (friendlyMessage: string, errorCode?: string) => void;
  onEnd: (lastInterim: string) => void;
  timeoutMs?: number;
}

export interface RecognitionHandle {
  stop: () => void;
  abort: () => void;
}

function getSpeechRecognitionConstructor(): SpeechRecognitionConstructor | null {
  if (typeof window === 'undefined') {
    return null;
  }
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

export function extractAlternativesFromEvent(
  event: SpeechRecognitionEventLike,
  isConfirmationMode: boolean,
): {
  interim: string;
  finalPrimary: string;
  alternatives: RecognitionAlternativeInput[];
} {
  let interim = '';
  const finalPrimaryParts: string[] = [];
  const collectedAlts: RecognitionAlternativeInput[] = [];

  const startIndex = Math.max(0, event.resultIndex ?? 0);
  for (let i = startIndex; i < event.results.length; i += 1) {
    const result = event.results[i];
    if (!result || result.length === 0) continue;

    const primaryText = result[0]?.transcript ?? '';
    if (result.isFinal) {
      if (primaryText.trim()) {
        finalPrimaryParts.push(primaryText.trim());
      }
      if (isConfirmationMode) {
        for (let k = 0; k < result.length; k += 1) {
          const alt = result[k];
          const text = alt?.transcript?.trim() ?? '';
          if (text) {
            collectedAlts.push({
              transcript: text,
              confidence: alt.confidence,
            });
          }
        }
      } else if (primaryText.trim()) {
        collectedAlts.push({
          transcript: primaryText.trim(),
          confidence: result[0]?.confidence,
        });
      }
    } else if (!isConfirmationMode) {
      interim += primaryText;
    }
  }

  return {
    interim: interim.trim(),
    finalPrimary: finalPrimaryParts.join(' ').trim(),
    alternatives: collectedAlts,
  };
}

/**
 * Start Web Speech recognition using either:
 * - command mode (`continuous: false, interimResults: true, maxAlternatives: 3`)
 * - dedicated confirmation mode (`continuous: false, interimResults: false, maxAlternatives: 5`)
 *
 * Accepts an optional constructor override for automated testing.
 */
export function startSpeechRecognition(
  callbacks: RecognitionCallbacks,
  ctorOverride?: SpeechRecognitionConstructor | null,
): RecognitionHandle | null {
  const Ctor = ctorOverride !== undefined ? ctorOverride : getSpeechRecognitionConstructor();
  if (!Ctor) {
    callbacks.onError(
      'Voice mic is not supported in this browser. Please type your command below or use Chrome/Edge.',
      'unsupported',
    );
    return null;
  }

  const mode: RecognitionMode = callbacks.mode ?? 'command';
  const isConfirmation = mode === 'confirmation';
  const recognition = new Ctor();
  recognition.lang = callbacks.language;
  recognition.continuous = false;
  recognition.interimResults = !isConfirmation;
  recognition.maxAlternatives = isConfirmation ? 5 : 3;

  let deliveredFinal = false;
  let disposed = false;
  let lastInterim = '';
  let timeoutTimer: ReturnType<typeof setTimeout> | null = null;

  const clearTimer = () => {
    if (timeoutTimer !== null) {
      globalThis.clearTimeout(timeoutTimer);
      timeoutTimer = null;
    }
  };

  const cleanupHandlers = () => {
    clearTimer();
    recognition.onstart = null;
    recognition.onresult = null;
    recognition.onerror = null;
    recognition.onend = null;
  };

  const armTimeout = () => {
    clearTimer();
    const limit = callbacks.timeoutMs ?? (isConfirmation ? 8000 : 12000);
    timeoutTimer = globalThis.setTimeout(() => {
      if (disposed || deliveredFinal) return;
      disposed = true;
      cleanupHandlers();
      try {
        recognition.abort();
      } catch {
        // Ignore
      }
      callbacks.onError('Listening timed out. Tap to speak again.', 'timeout');
    }, limit);
  };

  recognition.onstart = () => {
    if (disposed) return;
    armTimeout();
    callbacks.onStart?.();
  };

  recognition.onresult = (event: SpeechRecognitionEventLike) => {
    if (disposed || deliveredFinal) return;
    const { interim, finalPrimary, alternatives } = extractAlternativesFromEvent(
      event,
      isConfirmation,
    );

    if (interim && !isConfirmation) {
      lastInterim = interim;
      callbacks.onInterim?.(interim);
    }

    if (finalPrimary || alternatives.length > 0) {
      const resolvedPrimary = finalPrimary || alternatives[0]?.transcript || '';
      if (!resolvedPrimary) return;
      deliveredFinal = true;
      lastInterim = '';
      cleanupHandlers();
      callbacks.onFinal({
        primaryTranscript: resolvedPrimary,
        alternatives:
          alternatives.length > 0 ? alternatives : [{ transcript: resolvedPrimary }],
      });
    }
  };

  recognition.onerror = (event: SpeechRecognitionErrorEventLike) => {
    if (disposed) return;
    const code = event.error;
    disposed = true;
    cleanupHandlers();

    if (code === 'not-allowed' || code === 'service-not-allowed') {
      callbacks.onError(
        'Microphone permission denied. Allow mic access or type/tap buttons below.',
        code,
      );
    } else if (code === 'no-speech') {
      callbacks.onError('No speech heard. Please speak clearly.', code);
    } else if (code === 'network') {
      callbacks.onError(
        'Browser speech service needs internet access. Use the buttons or type below.',
        code,
      );
    } else if (code === 'aborted') {
      // Cancelled intentionally by user/lifecycle cleanup
    } else {
      callbacks.onError(`Mic error (${code}). Please retry or tap a button.`, code);
    }
  };

  recognition.onend = () => {
    clearTimer();
    if (disposed || deliveredFinal) {
      cleanupHandlers();
      return;
    }
    disposed = true;
    cleanupHandlers();
    callbacks.onEnd(lastInterim);
  };

  try {
    armTimeout();
    recognition.start();
    return {
      stop: () => {
        if (disposed) return;
        try {
          recognition.stop();
        } catch {
          disposed = true;
          cleanupHandlers();
        }
      },
      abort: () => {
        if (disposed) return;
        disposed = true;
        cleanupHandlers();
        try {
          recognition.abort();
        } catch {
          // Ignore
        }
      },
    };
  } catch {
    disposed = true;
    cleanupHandlers();
    callbacks.onError('Could not start microphone. Please try again or tap Confirm/Cancel.', 'start-failed');
    return null;
  }
}

let speechSessionEpoch = 0;
let activeFallbackTimer: ReturnType<typeof setTimeout> | null = null;

function clearActiveSpeechTimer(): void {
  if (activeFallbackTimer !== null) {
    globalThis.clearTimeout(activeFallbackTimer);
    activeFallbackTimer = null;
  }
}

export function speakText(
  text: string,
  language: SupportedLanguage,
  onComplete?: () => void,
): void {
  speechSessionEpoch += 1;
  const currentEpoch = speechSessionEpoch;
  clearActiveSpeechTimer();

  if (!isSpeechSynthesisSupported() || !text.trim()) {
    onComplete?.();
    return;
  }

  let finished = false;
  const done = () => {
    if (finished || currentEpoch !== speechSessionEpoch) return;
    finished = true;
    clearActiveSpeechTimer();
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

    const fallbackDelayMs = Math.min(9500, Math.max(2500, text.length * 85));
    activeFallbackTimer = globalThis.setTimeout(done, fallbackDelayMs);

    utterance.onend = () => {
      if (currentEpoch !== speechSessionEpoch) return;
      done();
    };
    utterance.onerror = () => {
      if (currentEpoch !== speechSessionEpoch) return;
      done();
    };
    window.speechSynthesis.speak(utterance);
  } catch {
    done();
  }
}

export function stopSpeaking(): void {
  speechSessionEpoch += 1;
  clearActiveSpeechTimer();
  if (!isSpeechSynthesisSupported()) {
    return;
  }
  try {
    window.speechSynthesis.cancel();
  } catch {
    // Ignore
  }
}
