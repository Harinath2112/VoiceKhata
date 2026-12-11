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
  onaudiostart?: (() => void) | null;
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
  onAudioStart?: () => void;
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

export interface SpeechSynthesisVoiceLike {
  name: string;
  lang: string;
  localService?: boolean;
  default?: boolean;
}

export interface SpeechDiagnosticInfo {
  requestedLang: SupportedLanguage;
  selectedVoiceName: string | null;
  selectedVoiceLang: string | null;
  compatibleVoices: string[];
  voiceAvailable: boolean;
  playbackSource?: 'browser-tts' | 'backend-audio' | 'none';
  status: 'idle' | 'speaking' | 'spoken' | 'no_compatible_voice' | 'error' | 'unsupported';
  error: string | null;
}

export interface AudioElementLike {
  src: string;
  onended: (() => void) | null;
  onerror: ((ev?: unknown) => void) | null;
  play: () => Promise<void>;
  pause: () => void;
}

export type FetchTtsAudioFn = (
  text: string,
  language: SupportedLanguage,
  signal?: AbortSignal,
  authToken?: string,
) => Promise<Blob>;

export type CreateAudioPlayerFn = (url: string) => AudioElementLike;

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

/**
 * Strictly match compatible SpeechSynthesis voices for the requested language.
 * Never returns an English voice for Telugu or Hindi script.
 */
export function selectCompatibleSpeechVoice<T extends SpeechSynthesisVoiceLike>(
  voices: readonly T[],
  requestedLang: SupportedLanguage,
): {
  selected: T | null;
  compatibleVoices: T[];
} {
  const target = requestedLang.toLowerCase();
  const prefix = target.split('-')[0];

  const isNameMatch = (voice: T): boolean => {
    const low = (voice.name || '').toLowerCase();
    if (prefix === 'te') {
      return low.includes('telugu') || low.includes('తెలుగు');
    }
    if (prefix === 'hi') {
      return low.includes('hindi') || low.includes('हिन्दी') || low.includes('हिंदी');
    }
    if (prefix === 'ta') {
      return low.includes('tamil') || low.includes('தமிழ்');
    }
    if (prefix === 'kn') {
      return low.includes('kannada') || low.includes('ಕನ್ನಡ');
    }
    return false;
  };

  const exactMatches = voices.filter((v) => (v.lang || '').toLowerCase() === target);
  const prefixMatches = voices.filter((v) => {
    const langLow = (v.lang || '').toLowerCase();
    return (
      langLow !== target &&
      (langLow === prefix || langLow.startsWith(`${prefix}-`) || langLow.startsWith(`${prefix}_`) || isNameMatch(v))
    );
  });

  const compatibleVoices = [...exactMatches, ...prefixMatches];
  if (compatibleVoices.length === 0) {
    return { selected: null, compatibleVoices: [] };
  }

  // Prefer exact regional locale (e.g. te-IN / hi-IN / en-IN), then non-default or Google network voices cleanly
  const selected =
    exactMatches[0] ??
    compatibleVoices.find((v) => (v.lang || '').toLowerCase().startsWith(prefix)) ??
    compatibleVoices[0];

  return { selected, compatibleVoices };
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
      const limit = isConfirmationMode ? result.length : Math.min(result.length, 3);
      for (let k = 0; k < limit; k += 1) {
        const alt = result[k];
        const text = alt?.transcript?.trim() ?? '';
        if (text) {
          collectedAlts.push({
            transcript: text,
            confidence: alt.confidence,
          });
        }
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
 */
export function startSpeechRecognition(
  callbacks: RecognitionCallbacks,
  ctorOverride?: SpeechRecognitionConstructor | null,
): RecognitionHandle | null {
  if (isSpeechPlaying()) {
    callbacks.onError(
      'Assistant audio is currently playing. Wait or stop audio before speaking.',
      'speech-playing',
    );
    return null;
  }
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
    recognition.onaudiostart = null;
    recognition.onresult = null;
    recognition.onerror = null;
    recognition.onend = null;
  };

  const armTimeout = () => {
    clearTimer();
    const limit = callbacks.timeoutMs ?? (isConfirmation ? 12000 : 12000);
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

  recognition.onaudiostart = () => {
    if (disposed) return;
    callbacks.onAudioStart?.();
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
      try {
        recognition.stop();
      } catch {
        // Ignore if recognizer already stopped
      }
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
      // Cancelled intentionally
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
let activeSpeakQueueTimer: ReturnType<typeof setTimeout> | null = null;
let activeVoiceWaitTimer: ReturnType<typeof setTimeout> | null = null;
let activeUtterance: SpeechSynthesisUtterance | null = null;
let activeAudioPlayer: AudioElementLike | null = null;
let activeAudioObjectUrl: string | null = null;
let activeAudioAbortController: AbortController | null = null;
let voiceChangeCleanup: (() => void) | null = null;

function clearActiveSpeechTimers(): void {
  if (activeFallbackTimer !== null) {
    globalThis.clearTimeout(activeFallbackTimer);
    activeFallbackTimer = null;
  }
  if (activeSpeakQueueTimer !== null) {
    globalThis.clearTimeout(activeSpeakQueueTimer);
    activeSpeakQueueTimer = null;
  }
  if (activeVoiceWaitTimer !== null) {
    globalThis.clearTimeout(activeVoiceWaitTimer);
    activeVoiceWaitTimer = null;
  }
  if (voiceChangeCleanup) {
    voiceChangeCleanup();
    voiceChangeCleanup = null;
  }
}

function clearActiveAudioPlayback(): void {
  if (activeAudioAbortController) {
    try {
      activeAudioAbortController.abort();
    } catch {
      // Ignore abort failures
    }
    activeAudioAbortController = null;
  }
  if (activeAudioPlayer) {
    activeAudioPlayer.onended = null;
    activeAudioPlayer.onerror = null;
    try {
      activeAudioPlayer.pause();
      activeAudioPlayer.src = '';
    } catch {
      // Ignore pause cleanup errors
    }
    activeAudioPlayer = null;
  }
  if (activeAudioObjectUrl && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
    try {
      URL.revokeObjectURL(activeAudioObjectUrl);
    } catch {
      // Ignore revoke failures
    }
    activeAudioObjectUrl = null;
  }
}

function clearActiveSpeechUtterance(): void {
  if (activeUtterance) {
    activeUtterance.onend = null;
    activeUtterance.onerror = null;
    activeUtterance = null;
  }
}

export function isSpeechPlaying(): boolean {
  if (
    activeAudioPlayer !== null ||
    activeAudioAbortController !== null ||
    activeUtterance !== null
  ) {
    return true;
  }
  if (isSpeechSynthesisSupported()) {
    return Boolean(window.speechSynthesis.speaking || window.speechSynthesis.pending);
  }
  return false;
}

async function defaultFetchTtsAudio(
  text: string,
  language: SupportedLanguage,
  signal?: AbortSignal,
  authToken?: string,
): Promise<Blob> {
  const endpoint = authToken ? '/api/r3/tts' : '/api/tts';
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }
  const response = await fetch(endpoint, {
    method: 'POST',
    headers,
    credentials: 'include',
    body: JSON.stringify({ text, language }),
    signal,
  });
  if (!response.ok) {
    throw new Error(`TTS HTTP ${response.status}`);
  }
  return await response.blob();
}

function defaultCreateAudioPlayer(url: string): AudioElementLike {
  return new Audio(url) as unknown as AudioElementLike;
}

export interface SpeakTextOptions {
  authToken?: string;
  onComplete?: () => void;
  onDiagnostic?: (diag: SpeechDiagnosticInfo) => void;
  enableBackendFallback?: boolean;
  fetchAudioOverride?: FetchTtsAudioFn;
  createAudioOverride?: CreateAudioPlayerFn;
  synthOverride?: {
    getVoices: () => SpeechSynthesisVoiceLike[];
    speak: (utterance: SpeechSynthesisUtterance) => void;
    cancel: () => void;
    speaking?: boolean;
    pending?: boolean;
    addEventListener?: (event: string, cb: () => void) => void;
    removeEventListener?: (event: string, cb: () => void) => void;
  };
}

/**
 * Load voices cleanly (handling Chromium's asynchronous `voiceschanged` behavior),
 * pick ONLY a compatible voice for the requested language (never falling back to
 * an English voice for Telugu/Hindi script), fall back to local backend eSpeak NG
 * WAV synthesis when the browser/OS has no regional voice (e.g., Telugu on Windows),
 * and avoid Chromium's synchronous `cancel()` + `speak()` swallowing bug.
 */
export function speakText(
  text: string,
  language: SupportedLanguage,
  onCompleteOrOptions?: (() => void) | SpeakTextOptions,
): void {
  const opts: SpeakTextOptions =
    typeof onCompleteOrOptions === 'function'
      ? { onComplete: onCompleteOrOptions }
      : (onCompleteOrOptions ?? {});

  speechSessionEpoch += 1;
  const currentEpoch = speechSessionEpoch;
  clearActiveSpeechTimers();
  clearActiveSpeechUtterance();
  clearActiveAudioPlayback();

  const synth =
    opts.synthOverride ??
    (isSpeechSynthesisSupported() ? window.speechSynthesis : null);

  const canBackendAudio =
    opts.enableBackendFallback !== false &&
    (Boolean(opts.fetchAudioOverride && opts.createAudioOverride) ||
      (typeof Audio !== 'undefined' &&
        typeof fetch !== 'undefined' &&
        typeof URL !== 'undefined' &&
        typeof URL.createObjectURL === 'function'));

  if (!text.trim()) {
    opts.onDiagnostic?.({
      requestedLang: language,
      selectedVoiceName: null,
      selectedVoiceLang: null,
      compatibleVoices: [],
      voiceAvailable: Boolean(synth || canBackendAudio),
      playbackSource: 'none',
      status: synth || canBackendAudio ? 'idle' : 'unsupported',
      error: synth || canBackendAudio ? null : 'SpeechSynthesis is not supported in this browser.',
    });
    opts.onComplete?.();
    return;
  }

  let finished = false;
  const finish = (
    diagPatch: Omit<SpeechDiagnosticInfo, 'requestedLang'>,
  ) => {
    if (finished || currentEpoch !== speechSessionEpoch) return;
    finished = true;
    clearActiveSpeechTimers();
    clearActiveSpeechUtterance();
    clearActiveAudioPlayback();
    opts.onDiagnostic?.({
      requestedLang: language,
      ...diagPatch,
    });
    opts.onComplete?.();
  };

  const playBackendFallbackAudio = (fallbackReason: string): boolean => {
    if (!canBackendAudio || finished || currentEpoch !== speechSessionEpoch) {
      return false;
    }

    const fetchFn = opts.fetchAudioOverride ?? defaultFetchTtsAudio;
    const createPlayer = opts.createAudioOverride ?? defaultCreateAudioPlayer;
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    activeAudioAbortController = controller;

    opts.onDiagnostic?.({
      requestedLang: language,
      selectedVoiceName: 'eSpeak NG (Local Audio)',
      selectedVoiceLang: language,
      compatibleVoices: ['eSpeak NG (Local Audio)'],
      voiceAvailable: true,
      playbackSource: 'backend-audio',
      status: 'speaking',
      error: null,
    });

    const audioSafetyMs = Math.min(20000, Math.max(4500, text.length * 145));
    activeFallbackTimer = globalThis.setTimeout(() => {
      finish({
        selectedVoiceName: 'eSpeak NG (Local Audio)',
        selectedVoiceLang: language,
        compatibleVoices: ['eSpeak NG (Local Audio)'],
        voiceAvailable: true,
        playbackSource: 'backend-audio',
        status: 'spoken',
        error: null,
      });
    }, audioSafetyMs);

    void fetchFn(text, language, controller?.signal, opts.authToken)
      .then((blob) => {
        if (finished || currentEpoch !== speechSessionEpoch) return;
        const objectUrl =
          typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function'
            ? URL.createObjectURL(blob)
            : 'blob:voicekhata-tts';
        activeAudioObjectUrl = objectUrl === 'blob:voicekhata-tts' ? null : objectUrl;

        const player = createPlayer(objectUrl);
        activeAudioPlayer = player;

        player.onended = () => {
          finish({
            selectedVoiceName: 'eSpeak NG (Local Audio)',
            selectedVoiceLang: language,
            compatibleVoices: ['eSpeak NG (Local Audio)'],
            voiceAvailable: true,
            playbackSource: 'backend-audio',
            status: 'spoken',
            error: null,
          });
        };

        player.onerror = () => {
          finish({
            selectedVoiceName: null,
            selectedVoiceLang: null,
            compatibleVoices: [],
            voiceAvailable: false,
            playbackSource: 'none',
            status: 'error',
            error: `${fallbackReason} Local audio playback failed.`,
          });
        };

        return Promise.resolve(player.play()).catch((playErr: unknown) => {
          const msg = playErr instanceof Error ? playErr.message : 'Audio autoplay blocked';
          finish({
            selectedVoiceName: null,
            selectedVoiceLang: null,
            compatibleVoices: [],
            voiceAvailable: false,
            playbackSource: 'none',
            status: 'no_compatible_voice',
            error: `${fallbackReason} (${msg})`,
          });
        });
      })
      .catch((fetchErr: unknown) => {
        if (finished || currentEpoch !== speechSessionEpoch) return;
        const msg = fetchErr instanceof Error ? fetchErr.message : 'Local TTS request failed';
        finish({
          selectedVoiceName: null,
          selectedVoiceLang: null,
          compatibleVoices: [],
          voiceAvailable: false,
          playbackSource: 'none',
          status: 'no_compatible_voice',
          error: `${fallbackReason} (${msg})`,
        });
      });

    return true;
  };

  if (!synth) {
    if (!playBackendFallbackAudio('Browser SpeechSynthesis unavailable.')) {
      opts.onDiagnostic?.({
        requestedLang: language,
        selectedVoiceName: null,
        selectedVoiceLang: null,
        compatibleVoices: [],
        voiceAvailable: false,
        playbackSource: 'none',
        status: 'unsupported',
        error: 'SpeechSynthesis is not supported in this browser.',
      });
      opts.onComplete?.();
    }
    return;
  }

  let attemptedAudioOnNativeError = false;

  const speakWithResolvedVoices = (voices: readonly SpeechSynthesisVoiceLike[]) => {
    if (finished || currentEpoch !== speechSessionEpoch) return;

    const { selected, compatibleVoices } = selectCompatibleSpeechVoice(voices, language);
    const compatibleLabels = compatibleVoices.map((v) => `${v.name} (${v.lang})`);

    // Never silently read Telugu or Hindi Unicode text using an English/foreign voice.
    // Instead, invoke the free offline eSpeak NG audio endpoint when compatible voices are missing.
    if (compatibleVoices.length === 0 && language !== 'en-IN' && (voices.length > 0 || canBackendAudio)) {
      const langLabel = language === 'te-IN' ? 'Telugu (te-IN)' : 'Hindi (hi-IN)';
      const fallbackReason = `No compatible ${langLabel} TTS voice found in browser/OS.`;
      if (playBackendFallbackAudio(fallbackReason)) {
        return;
      }
      finish({
        selectedVoiceName: null,
        selectedVoiceLang: null,
        compatibleVoices: [],
        voiceAvailable: false,
        playbackSource: 'none',
        status: 'no_compatible_voice',
        error: `${fallbackReason} Text shown on screen.`,
      });
      return;
    }

    try {
      const UtteranceCtor =
        typeof SpeechSynthesisUtterance !== 'undefined'
          ? SpeechSynthesisUtterance
          : (class {
              text: string;
              lang = '';
              rate = 1;
              voice: SpeechSynthesisVoiceLike | null = null;
              onend: (() => void) | null = null;
              onerror: ((e?: unknown) => void) | null = null;
              constructor(t: string) {
                this.text = t;
              }
            } as unknown as typeof SpeechSynthesisUtterance);

      const utterance = new UtteranceCtor(text);
      activeUtterance = utterance;
      utterance.lang = selected?.lang || language;
      utterance.rate = 0.96;
      if (selected && 'voice' in utterance) {
        utterance.voice = selected as SpeechSynthesisVoice;
      }

      opts.onDiagnostic?.({
        requestedLang: language,
        selectedVoiceName: selected?.name ?? (voices.length === 0 ? 'browser-default' : null),
        selectedVoiceLang: selected?.lang ?? language,
        compatibleVoices: compatibleLabels,
        voiceAvailable: compatibleVoices.length > 0 || voices.length === 0,
        playbackSource: 'browser-tts',
        status: 'speaking',
        error: null,
      });

      const fallbackDelayMs = Math.min(14000, Math.max(3000, text.length * 115));
      activeFallbackTimer = globalThis.setTimeout(() => {
        finish({
          selectedVoiceName: selected?.name ?? null,
          selectedVoiceLang: selected?.lang ?? language,
          compatibleVoices: compatibleLabels,
          voiceAvailable: compatibleVoices.length > 0 || voices.length === 0,
          playbackSource: 'browser-tts',
          status: 'spoken',
          error: null,
        });
      }, fallbackDelayMs);

      utterance.onend = () => {
        if (currentEpoch !== speechSessionEpoch) return;
        finish({
          selectedVoiceName: selected?.name ?? null,
          selectedVoiceLang: selected?.lang ?? language,
          compatibleVoices: compatibleLabels,
          voiceAvailable: compatibleVoices.length > 0 || voices.length === 0,
          playbackSource: 'browser-tts',
          status: 'spoken',
          error: null,
        });
      };

      utterance.onerror = (ev) => {
        if (currentEpoch !== speechSessionEpoch || finished) return;
        const errText =
          typeof ev === 'object' && ev !== null && 'error' in ev
            ? String((ev as { error?: unknown }).error)
            : 'tts_error';
        if (!attemptedAudioOnNativeError && language !== 'en-IN') {
          attemptedAudioOnNativeError = true;
          clearActiveSpeechTimers();
          clearActiveSpeechUtterance();
          if (playBackendFallbackAudio(`Browser TTS failed (${errText}).`)) {
            return;
          }
        }
        finish({
          selectedVoiceName: selected?.name ?? null,
          selectedVoiceLang: selected?.lang ?? language,
          compatibleVoices: compatibleLabels,
          voiceAvailable: compatibleVoices.length > 0,
          playbackSource: 'none',
          status: 'error',
          error: errText,
        });
      };

      const startSpeak = () => {
        if (finished || currentEpoch !== speechSessionEpoch) return;
        synth.speak(utterance);
      };

      // Avoid Chromium's cancel()+speak() race: only cancel when something is actively playing/pending,
      // and yield 60ms before queuing the new utterance so cancellation speech isn't swallowed.
      if (synth.speaking || synth.pending) {
        synth.cancel();
        activeSpeakQueueTimer = globalThis.setTimeout(startSpeak, 60);
      } else {
        startSpeak();
      }
    } catch (err) {
      finish({
        selectedVoiceName: selected?.name ?? null,
        selectedVoiceLang: selected?.lang ?? language,
        compatibleVoices: compatibleLabels,
        voiceAvailable: false,
        playbackSource: 'none',
        status: 'error',
        error: err instanceof Error ? err.message : 'Speech synthesis failed.',
      });
    }
  };

  try {
    const initialVoices = synth.getVoices();
    if (initialVoices.length > 0) {
      speakWithResolvedVoices(initialVoices);
      return;
    }

    // Wait briefly for Chromium's async `voiceschanged` event before speaking
    const onVoicesReady = () => {
      if (currentEpoch !== speechSessionEpoch || finished) return;
      clearActiveSpeechTimers();
      speakWithResolvedVoices(synth.getVoices());
    };

    if (synth.addEventListener) {
      synth.addEventListener('voiceschanged', onVoicesReady);
      voiceChangeCleanup = () => {
        synth.removeEventListener?.('voiceschanged', onVoicesReady);
      };
    }

    activeVoiceWaitTimer = globalThis.setTimeout(() => {
      if (currentEpoch !== speechSessionEpoch || finished) return;
      if (voiceChangeCleanup) {
        voiceChangeCleanup();
        voiceChangeCleanup = null;
      }
      speakWithResolvedVoices(synth.getVoices());
    }, 280);
  } catch {
    speakWithResolvedVoices([]);
  }
}

export function stopSpeaking(): void {
  speechSessionEpoch += 1;
  clearActiveSpeechTimers();
  clearActiveSpeechUtterance();
  clearActiveAudioPlayback();
  if (!isSpeechSynthesisSupported()) {
    return;
  }
  try {
    window.speechSynthesis.cancel();
  } catch {
    // Ignore
  }
}
