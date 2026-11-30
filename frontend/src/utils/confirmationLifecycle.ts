import type { SupportedLanguage } from '../types/api';
import {
  classifyConfirmationAlternatives,
  type ConfirmationDecision,
} from './confirmationClassifier';
import { getConfirmationRetryPrompt } from './format';
import type {
  RecognitionCallbacks,
  RecognitionFinalResult,
  RecognitionHandle,
} from '../services/speech';

export type ConfirmationStage =
  | 'idle'
  | 'speaking'
  | 'starting_mic'
  | 'listening'
  | 'processing'
  | 'recognized'
  | 'unclear'
  | 'saved'
  | 'cancelled';

export interface ConfirmationSnapshot {
  stage: ConfirmationStage;
  micStatus: string;
  attempt: number;
  maxAttempts: number;
  primaryLanguage: SupportedLanguage;
  activeLanguage: SupportedLanguage;
  usingEnglishFallback: boolean;
  recognizedTranscript: string | null;
  decision: ConfirmationDecision | null;
  reason: string | null;
  lastError: string | null;
  hint: string | null;
  retriesExhausted: boolean;
}

export interface DiagnosticLogPayload {
  language: SupportedLanguage;
  attempt: number;
  maxAttempts: number;
  primaryTranscript: string;
  alternatives: string[];
  confidences: Array<number | null>;
  normalizedTranscript: string;
  classification: string;
  action: string;
  sessionState: string;
  confirmLocked: boolean;
}

export interface ConfirmationLifecycleDeps {
  speak: (text: string, language: SupportedLanguage, onComplete?: () => void) => void;
  stopSpeak: () => void;
  startMic: (callbacks: RecognitionCallbacks) => RecognitionHandle | null;
  canUseMic: () => boolean;
  confirmLockRef: { current: boolean };
  getSessionState: () => string;
  canAcceptConfirmation?: () => boolean;
  onCommit: () => void | Promise<void>;
  onCancel: (speakCancelled: boolean) => void;
  onChange: (snapshot: ConfirmationSnapshot) => void;
  onDiagnosticLog?: (payload: DiagnosticLogPayload) => void;
  settleDelayMs?: number;
  maxAttempts?: number;
  isDev?: boolean;
}

export const DEFAULT_CONFIRM_SETTLE_DELAY_MS = 450;
export const DEFAULT_CONFIRM_MAX_ATTEMPTS = 3;

export function formatConfirmationDiagnostic(payload: DiagnosticLogPayload): string {
  const alts = payload.alternatives.length > 0 ? payload.alternatives.join(', ') : '(none)';
  const confs =
    payload.confidences.length > 0
      ? payload.confidences.map((c) => (c === null ? 'n/a' : c.toFixed(2))).join(', ')
      : 'n/a';
  return [
    '[VoiceKhata Confirmation]',
    `Language: ${payload.language} (Attempt ${payload.attempt}/${payload.maxAttempts})`,
    `Primary transcript: ${payload.primaryTranscript || '(empty)'}`,
    `Alternatives: ${alts}`,
    `Confidences: ${confs}`,
    `Normalized: ${payload.normalizedTranscript || '(empty)'}`,
    `Classification: ${payload.classification}`,
    `Action: ${payload.action}`,
    `Session state: ${payload.sessionState} | Confirm lock: ${String(payload.confirmLocked)}`,
  ].join('\n');
}

export class ConfirmationLifecycleController {
  private readonly deps: ConfirmationLifecycleDeps;
  private readonly settleDelayMs: number;
  private readonly maxAttempts: number;
  private readonly isDev: boolean;

  private epoch = 0;
  private micHandle: RecognitionHandle | null = null;
  private settleTimer: ReturnType<typeof setTimeout> | null = null;
  private diagnosticsEnabled: boolean;
  private state: ConfirmationSnapshot;

  constructor(deps: ConfirmationLifecycleDeps) {
    this.deps = deps;
    this.settleDelayMs = deps.settleDelayMs ?? DEFAULT_CONFIRM_SETTLE_DELAY_MS;
    this.maxAttempts = deps.maxAttempts ?? DEFAULT_CONFIRM_MAX_ATTEMPTS;
    this.isDev = deps.isDev ?? false;
    this.diagnosticsEnabled = this.isDev;
    this.state = {
      stage: 'idle',
      micStatus: 'idle',
      attempt: 0,
      maxAttempts: this.maxAttempts,
      primaryLanguage: 'en-IN',
      activeLanguage: 'en-IN',
      usingEnglishFallback: false,
      recognizedTranscript: null,
      decision: null,
      reason: null,
      lastError: null,
      hint: null,
      retriesExhausted: false,
    };
  }

  public setDiagnosticsEnabled(enabled: boolean): void {
    this.diagnosticsEnabled = enabled || this.isDev;
  }

  public getSnapshot(): ConfirmationSnapshot {
    return this.state;
  }

  private emit(patch: Partial<ConfirmationSnapshot>): void {
    this.state = { ...this.state, ...patch };
    this.deps.onChange(this.state);
  }

  private clearSettleTimer(): void {
    if (this.settleTimer !== null) {
      globalThis.clearTimeout(this.settleTimer);
      this.settleTimer = null;
    }
  }

  private abortActiveMic(): void {
    this.clearSettleTimer();
    if (this.micHandle) {
      try {
        this.micHandle.abort();
      } catch {
        // Ignore cleanup failures
      }
      this.micHandle = null;
    }
  }

  private logDiag(
    lang: SupportedLanguage,
    attempt: number,
    decision: ConfirmationDecision | null,
    primaryTranscript: string,
    action: string,
  ): void {
    if (!this.diagnosticsEnabled && !this.deps.onDiagnosticLog) return;
    const payload: DiagnosticLogPayload = {
      language: lang,
      attempt,
      maxAttempts: this.maxAttempts,
      primaryTranscript,
      alternatives: decision ? decision.evaluatedAlternatives.map((a) => a.transcript) : [],
      confidences: decision ? decision.evaluatedAlternatives.map((a) => a.confidence) : [],
      normalizedTranscript: decision?.normalizedTranscript ?? '',
      classification: decision?.classification ?? 'UNKNOWN',
      action,
      sessionState: this.deps.getSessionState(),
      confirmLocked: this.deps.confirmLockRef.current,
    };
    this.deps.onDiagnosticLog?.(payload);
    if (this.diagnosticsEnabled) {
      console.info(formatConfirmationDiagnostic(payload));
    }
  }

  private isSessionActive(expectedEpoch: number): boolean {
    if (expectedEpoch !== this.epoch) return false;
    if (this.deps.confirmLockRef.current) return false;
    if (this.deps.canAcceptConfirmation && !this.deps.canAcceptConfirmation()) return false;
    return true;
  }

  /**
   * 10-step confirmation start:
   * stop command mic -> speak prompt -> wait TTS completion -> settling delay -> start confirmation mic.
   */
  public begin(
    promptText: string,
    primaryLanguage: SupportedLanguage,
    autoListen: boolean,
  ): void {
    this.epoch += 1;
    const myEpoch = this.epoch;
    this.abortActiveMic();

    this.emit({
      stage: promptText.trim() ? 'speaking' : 'idle',
      micStatus: promptText.trim() ? 'speaking_tts' : 'idle',
      attempt: 0,
      maxAttempts: this.maxAttempts,
      primaryLanguage,
      activeLanguage: primaryLanguage,
      usingEnglishFallback: false,
      recognizedTranscript: null,
      decision: null,
      reason: null,
      lastError: null,
      hint: promptText.trim()
        ? 'Assistant speaking confirmation prompt...'
        : 'Confirm by voice or tap buttons below.',
      retriesExhausted: false,
    });

    this.deps.speak(promptText, primaryLanguage, () => {
      if (!this.isSessionActive(myEpoch)) return;
      if (!autoListen || !this.deps.canUseMic()) {
        this.emit({
          stage: 'idle',
          micStatus: 'idle',
          hint: 'Say Okay / Avunu / Haan to confirm or No / Vaddu / Nahi to cancel.',
        });
        return;
      }
      this.emit({
        micStatus: 'settling',
      });
      this.scheduleListen(myEpoch);
    });
  }

  /**
   * Manually trigger or restart confirmation listening (for instance via "Listen Yes / No"
   * or "Retry in English"). Resets retry exhaust lock cleanly while preserving draft.
   */
  public startManualListen(
    primaryLanguage: SupportedLanguage,
    languageOverride?: SupportedLanguage,
  ): void {
    if (!this.deps.canUseMic() || this.deps.confirmLockRef.current) return;
    if (this.deps.canAcceptConfirmation && !this.deps.canAcceptConfirmation()) return;

    this.epoch += 1;
    const myEpoch = this.epoch;
    this.abortActiveMic();
    this.deps.stopSpeak();

    this.emit({
      attempt: 0,
      primaryLanguage,
      activeLanguage: languageOverride ?? primaryLanguage,
      usingEnglishFallback: Boolean(languageOverride && languageOverride === 'en-IN' && primaryLanguage !== 'en-IN'),
      recognizedTranscript: null,
      decision: null,
      reason: null,
      lastError: null,
      retriesExhausted: false,
    });
    this.listenOnce(myEpoch, languageOverride);
  }

  public stopListening(): void {
    this.epoch += 1;
    this.abortActiveMic();
    this.emit({
      stage: 'idle',
      micStatus: 'paused',
      hint: 'Voice confirmation paused. Tap Confirm, Cancel, or "Listen Okay / No".',
    });
  }

  public markSaved(): void {
    this.epoch += 1;
    this.abortActiveMic();
    this.emit({ stage: 'saved', micStatus: 'stopped' });
  }

  public markCancelled(): void {
    this.epoch += 1;
    this.abortActiveMic();
    this.emit({ stage: 'cancelled', micStatus: 'stopped' });
  }

  public reset(): void {
    this.epoch += 1;
    this.abortActiveMic();
    this.emit({
      stage: 'idle',
      micStatus: 'idle',
      attempt: 0,
      recognizedTranscript: null,
      decision: null,
      reason: null,
      lastError: null,
      hint: null,
      usingEnglishFallback: false,
      retriesExhausted: false,
    });
  }

  private scheduleListen(myEpoch: number, languageOverride?: SupportedLanguage): void {
    this.clearSettleTimer();
    this.settleTimer = globalThis.setTimeout(() => {
      this.settleTimer = null;
      if (!this.isSessionActive(myEpoch)) return;
      this.listenOnce(myEpoch, languageOverride);
    }, this.settleDelayMs);
  }

  private listenOnce(myEpoch: number, languageOverride?: SupportedLanguage): void {
    if (!this.isSessionActive(myEpoch) || !this.deps.canUseMic()) return;
    const nextAttempt = this.state.attempt + 1;
    if (nextAttempt > this.maxAttempts) {
      this.emit({
        stage: 'unclear',
        retriesExhausted: true,
        hint: 'Automatic confirmation retries stopped. Tap Confirm, Cancel, or Try speaking again.',
      });
      return;
    }

    const primaryLang = this.state.primaryLanguage;
    // Do not silently switch recognition language during normal retries; only switch if
    // the user explicitly clicked the manual "Retry in English" button.
    const effectiveLang: SupportedLanguage = languageOverride ?? primaryLang;
    const usingFallback = effectiveLang === 'en-IN' && primaryLang !== 'en-IN';

    this.emit({
      stage: 'starting_mic',
      micStatus: 'starting',
      attempt: nextAttempt,
      activeLanguage: effectiveLang,
      usingEnglishFallback: usingFallback,
      lastError: null,
      hint: usingFallback
        ? `Preparing English confirmation mic (${nextAttempt}/${this.maxAttempts})...`
        : `Preparing microphone (${nextAttempt}/${this.maxAttempts})...`,
    });

    this.micHandle = this.deps.startMic({
      mode: 'confirmation',
      language: effectiveLang,
      onStart: () => {
        if (!this.isSessionActive(myEpoch)) return;
        this.emit({
          stage: 'listening',
          micStatus: 'listening',
          hint: usingFallback
            ? `Listening in English (${nextAttempt}/${this.maxAttempts}): say "Okay" or "No".`
            : effectiveLang === 'hi-IN'
              ? `पुष्टि सुन रहे हैं (${nextAttempt}/${this.maxAttempts}): "हाँ" या "नहीं" बोलें।`
              : effectiveLang === 'te-IN'
                ? `నిర్ధారణ వింటున్నాం (${nextAttempt}/${this.maxAttempts}): "అవును" లేదా "వద్దు" అని చెప్పండి.`
                : `Listening for confirmation (${nextAttempt}/${this.maxAttempts}): say "Okay" or "No".`,
        });
      },
      onAudioStart: () => {
        if (!this.isSessionActive(myEpoch)) return;
        this.emit({ micStatus: 'audio_active' });
      },
      onFinal: (result: RecognitionFinalResult) => {
        this.micHandle = null;
        if (!this.isSessionActive(myEpoch)) return;

        this.emit({
          stage: 'processing',
          micStatus: 'processing',
          recognizedTranscript: result.primaryTranscript,
        });

        const decision = classifyConfirmationAlternatives(result.alternatives);
        if (decision.classification === 'CONFIRM') {
          this.logDiag(
            effectiveLang,
            nextAttempt,
            decision,
            result.primaryTranscript,
            'Commit pending transaction',
          );
          this.epoch += 1;
          this.abortActiveMic();
          this.emit({
            stage: 'recognized',
            micStatus: 'stopped',
            recognizedTranscript: decision.primaryTranscript,
            decision,
            reason: decision.reason,
            lastError: null,
            hint: 'Confirmation recognized: Confirmed',
          });
          void this.deps.onCommit();
          return;
        }

        if (decision.classification === 'CANCEL') {
          this.logDiag(
            effectiveLang,
            nextAttempt,
            decision,
            result.primaryTranscript,
            'Cancel pending transaction cleanly',
          );
          this.epoch += 1;
          this.abortActiveMic();
          this.emit({
            stage: 'cancelled',
            micStatus: 'stopped',
            recognizedTranscript: decision.primaryTranscript,
            decision,
            reason: decision.reason,
            lastError: null,
            hint: 'Transaction cancelled',
          });
          this.deps.onCancel(true);
          return;
        }

        const actionLabel =
          decision.classification === 'AMBIGUOUS'
            ? 'Ambiguous polarity — request clarification retry'
            : 'Unrecognized transcript — request controlled retry';
        this.logDiag(effectiveLang, nextAttempt, decision, result.primaryTranscript, actionLabel);
        this.handleUnclearOrRetry(
          myEpoch,
          decision.primaryTranscript,
          decision,
          decision.reason,
          null,
        );
      },
      onError: (friendlyMessage, errorCode) => {
        this.micHandle = null;
        if (!this.isSessionActive(myEpoch)) return;

        const errLabel = errorCode ? `${errorCode}: ${friendlyMessage}` : friendlyMessage;
        this.logDiag(
          effectiveLang,
          nextAttempt,
          null,
          '',
          `Mic error (${errLabel})`,
        );

        const fatalHardwareOrNetwork =
          errorCode === 'not-allowed' ||
          errorCode === 'service-not-allowed' ||
          errorCode === 'network' ||
          errorCode === 'unsupported' ||
          errorCode === 'start-failed';

        if (fatalHardwareOrNetwork) {
          this.emit({
            stage: 'unclear',
            micStatus: 'error',
            reason: errorCode ?? 'mic_error',
            lastError: errLabel,
            retriesExhausted: true,
            hint: friendlyMessage,
          });
          return;
        }

        // Recoverable silence / no-speech / timeout -> never commit; controlled retry
        this.handleUnclearOrRetry(
          myEpoch,
          null,
          null,
          errorCode ?? 'no_speech_or_timeout',
          errLabel,
        );
      },
      onEnd: (lastInterim) => {
        this.micHandle = null;
        if (!this.isSessionActive(myEpoch)) return;

        // With interimResults=false, onEnd without onFinal indicates silence/empty recognition.
        this.logDiag(
          effectiveLang,
          nextAttempt,
          null,
          lastInterim,
          'Recognition ended without final result — controlled retry',
        );
        this.handleUnclearOrRetry(
          myEpoch,
          lastInterim.trim() || null,
          null,
          'ended_without_final_result',
          null,
        );
      },
    });
  }

  private handleUnclearOrRetry(
    myEpoch: number,
    spokenTranscript: string | null,
    decision: ConfirmationDecision | null,
    reason: string | null,
    lastError: string | null,
  ): void {
    if (!this.isSessionActive(myEpoch)) return;

    const currentAttempt = this.state.attempt;
    const primaryLang = this.state.primaryLanguage;

    if (currentAttempt < this.maxAttempts) {
      this.emit({
        stage: 'unclear',
        micStatus: 'retrying',
        recognizedTranscript: spokenTranscript,
        decision,
        reason,
        lastError,
        retriesExhausted: false,
        hint:
          primaryLang === 'hi-IN'
            ? 'उत्तर स्पष्ट नहीं है — कृपया "हाँ" या "नहीं" बोलें।'
            : primaryLang === 'te-IN'
              ? 'సమాధానం స్పష్టంగా లేదు — దయచేసి "అవును" లేదా "వద్దు" అని చెప్పండి.'
              : spokenTranscript
                ? 'Confirmation unclear — please say "Okay" or "No".'
                : 'Did not hear Okay or No clearly — retrying confirmation...',
      });

      const retryPrompt = getConfirmationRetryPrompt(primaryLang);
      this.deps.speak(retryPrompt, primaryLang, () => {
        if (!this.isSessionActive(myEpoch)) return;
        this.emit({ micStatus: 'settling' });
        this.scheduleListen(myEpoch);
      });
      return;
    }

    this.emit({
      stage: 'unclear',
      micStatus: 'stopped',
      recognizedTranscript: spokenTranscript,
      decision,
      reason,
      lastError,
      retriesExhausted: true,
      hint: 'Could not confirm automatically after 3 attempts. Tap Confirm, Cancel, or Try speaking again.',
    });
  }
}
