import test from 'node:test';
import assert from 'node:assert/strict';
import {
  classifyConfirmationAlternatives,
  classifySingleTranscript,
  normalizeConfirmationText,
} from '../src/utils/confirmationClassifier';
import {
  ConfirmationLifecycleController,
  formatConfirmationDiagnostic,
  type ConfirmationSnapshot,
  type DiagnosticLogPayload,
} from '../src/utils/confirmationLifecycle';
import {
  isSpeechPlaying,
  selectCompatibleSpeechVoice,
  speakText,
  startSpeechRecognition,
  stopSpeaking,
  type AudioElementLike,
  type RecognitionCallbacks,
  type SpeechDiagnosticInfo,
  type SpeechRecognitionErrorEventLike,
  type SpeechRecognitionEventLike,
  type SpeechRecognitionLike,
  type SpeechSynthesisVoiceLike,
} from '../src/services/speech';
import type { SupportedLanguage } from '../src/types/api';

test('supports all English, Telugu/Tenglish, and Hindi/Hinglish affirmative phrases', () => {
  const positives = [
    // English
    'yes',
    'yeah',
    'yep',
    'yup',
    'okay',
    'ok',
    'confirm',
    'yes please',
    'yes confirm',
    'go ahead',
    'okay confirm',
    // Telugu & Tenglish
    'avunu',
    'avuni',
    'aunu',
    'avunandi',
    'sare',
    'sari',
    'okay cheyyi',
    'avunu cheyyi',
    'avunu add cheyyi',
    'yes cheyyi',
    'అవును',
    'అవునండి',
    'అవుని',
    'సరే',
    'ఓకే',
    'యెస్',
    'ఎస్',
    // Hindi & Hinglish
    'haan',
    'han',
    'haa',
    'haan ji',
    'ji haan',
    'haan karo',
    'okay karo',
    'theek hai',
    'thik hai',
    'हाँ',
    'हां',
    'हाँ जी',
    'जी हाँ',
    'ठीक है',
    'ओके',
    // Uppercase, punctuation, and whitespace variants
    '  YES!! ',
    '  Okay,   Confirm. ',
    'AVUNI!!!',
    '  Haan   ji। ',
    'సరే!!',
  ];

  for (const phrase of positives) {
    assert.equal(
      classifySingleTranscript(phrase),
      'CONFIRM',
      `Expected CONFIRM for "${phrase}" (normalized="${normalizeConfirmationText(phrase)}")`,
    );
  }
});

test('supports all English, Telugu/Tenglish, and Hindi/Hinglish cancellation phrases', () => {
  const negatives = [
    // English
    'no',
    'nope',
    'cancel',
    'stop',
    "don't",
    "don't add",
    'do not confirm',
    'not now',
    // Telugu
    'vaddu',
    'vaddhu',
    'kaadu',
    'kadu',
    'cheyyaku',
    'వద్దు',
    'కాదు',
    'చేయకు',
    // Hindi
    'nahi',
    'nahin',
    'mat karo',
    'cancel karo',
    'नहीं',
    'मत करो',
    // Punctuation / case variants
    ' NO!! ',
    "DON'T ADD.",
    'వద్దు!!',
    'नहीं।',
  ];

  for (const phrase of negatives) {
    assert.equal(
      classifySingleTranscript(phrase),
      'CANCEL',
      `Expected CANCEL for "${phrase}"`,
    );
  }
});

test('handles conflicting negative/affirmative responses safely (never CONFIRM)', () => {
  const mustCancel: string[] = [
    "Okay, don't add it.",
    'Yes, cancel it.',
    'I said no.',
    'Haan, mat karo.',
  ];
  for (const phrase of mustCancel) {
    assert.equal(
      classifySingleTranscript(phrase),
      'CANCEL',
      `Expected CANCEL for "${phrase}"`,
    );
  }

  const mustBeAmbiguous: string[] = [
    'Yes, no, wait.',
    'Avunu, vaddu.',
    'Haan, nahi.',
    'No, okay.',
  ];
  for (const phrase of mustBeAmbiguous) {
    assert.equal(
      classifySingleTranscript(phrase),
      'AMBIGUOUS',
      `Expected AMBIGUOUS for "${phrase}"`,
    );
  }
});

test('rejects background chatter and silence as UNKNOWN', () => {
  const background = [
    '',
    '   ',
    'how much is rice per kilo today',
    'yes I will come tomorrow evening with cash',
    'hello brother give two packets milk',
    'ramesh took groceries worth two hundred rupees',
    'random noise here',
  ];

  for (const phrase of background) {
    assert.equal(
      classifySingleTranscript(phrase),
      'UNKNOWN',
      `Expected UNKNOWN for "${phrase}"`,
    );
  }
});

test('evaluates multiple Web Speech alternatives safely without single low-confidence false confirms', () => {
  // Primary misheard ("Avni"), but two consistent alternatives agree ("Avunu", "Aunu")
  const consensus = classifyConfirmationAlternatives([
    { transcript: 'Avni', confidence: 0.4 },
    { transcript: 'Avunu', confidence: 0.35 },
    { transcript: 'Aunu', confidence: 0.32 },
  ]);
  assert.equal(consensus.classification, 'CONFIRM');
  assert.equal(consensus.reason, 'multi_alternative_confirm_consensus');

  // Primary unrecognized, single high-confidence alternative (>= 0.65)
  const strongAlt = classifyConfirmationAlternatives([
    { transcript: 'how many', confidence: 0.4 },
    { transcript: 'Avuni', confidence: 0.72 },
  ]);
  assert.equal(strongAlt.classification, 'CONFIRM');
  assert.equal(strongAlt.reason, 'high_confidence_alternative_confirm');

  // NEVER confirm merely because one low-confidence alternative contains "yes"
  const singleLowAlt = classifyConfirmationAlternatives([
    { transcript: 'unrecognized chatter', confidence: 0.8 },
    { transcript: 'yes', confidence: 0.2 },
  ]);
  assert.equal(singleLowAlt.classification, 'UNKNOWN');

  // Unavailable/missing confidence on a single alternative when primary is UNKNOWN
  const noConfAlt = classifyConfirmationAlternatives([
    { transcript: 'unrecognized' },
    { transcript: 'yes' },
  ]);
  assert.equal(noConfAlt.classification, 'UNKNOWN');

  // Low confidence single primary (< 0.20) must not confirm uncorroborated
  const weakPrimary = classifyConfirmationAlternatives([
    { transcript: 'yes', confidence: 0.18 },
  ]);
  assert.equal(weakPrimary.classification, 'UNKNOWN');
  assert.equal(weakPrimary.reason, 'low_confidence_primary_uncorroborated');

  // Exact primary short-word recognition with realistic browser score (0.25) succeeds
  const realisticPrimaryYes = classifyConfirmationAlternatives([
    { transcript: 'Yes', confidence: 0.25 },
  ]);
  assert.equal(realisticPrimaryYes.classification, 'CONFIRM');
  assert.equal(realisticPrimaryYes.reason, 'primary_confirm');

  // Unavailable or zero confidence on exact primary valid command succeeds
  for (const cmd of ['Yes', 'Avunu', 'Haan', 'అవును', 'हाँ']) {
    const undefConf = classifyConfirmationAlternatives([{ transcript: cmd }]);
    assert.equal(undefConf.classification, 'CONFIRM');
    assert.equal(undefConf.reason, 'primary_confirm_unavailable_confidence');

    const zeroConf = classifyConfirmationAlternatives([{ transcript: cmd, confidence: 0 }]);
    assert.equal(zeroConf.classification, 'CONFIRM');
    assert.equal(zeroConf.reason, 'primary_confirm_unavailable_confidence');
  }

  for (const cancelCmd of ['No', 'Vaddu', 'Nahi', 'వద్దు', 'नहीं']) {
    const cancelRes = classifyConfirmationAlternatives([{ transcript: cancelCmd }]);
    assert.equal(cancelRes.classification, 'CANCEL');
  }

  // Conflicting alternatives ("Avunu" vs "Vaddu") -> AMBIGUOUS
  const conflicting = classifyConfirmationAlternatives([
    { transcript: 'Avunu', confidence: 0.65 },
    { transcript: 'Vaddu', confidence: 0.6 },
  ]);
  assert.equal(conflicting.classification, 'AMBIGUOUS');
  assert.equal(conflicting.reason, 'conflicting_alternatives_confirm_and_cancel');
});

test('startSpeechRecognition configures confirmation mode with maxAlternatives=5, interimResults=false and extracts alternatives', () => {
  const createdInstances: MockWebSpeechRecognition[] = [];

  class MockWebSpeechRecognition extends EventTarget implements SpeechRecognitionLike {
    lang = '';
    continuous = true;
    interimResults = true;
    maxAlternatives = 1;
    started = false;
    aborted = false;
    onstart: (() => void) | null = null;
    onresult: ((event: SpeechRecognitionEventLike) => void) | null = null;
    onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null = null;
    onend: (() => void) | null = null;

    constructor() {
      super();
      createdInstances.push(this);
    }
    start() {
      this.started = true;
      this.onstart?.();
    }
    stop() {}
    abort() {
      this.aborted = true;
    }
  }

  let startedCalled = false;
  let capturedPrimary = '';
  let capturedAlts: Array<{ transcript: string; confidence?: number }> = [];

  const handle = startSpeechRecognition(
    {
      mode: 'confirmation',
      language: 'te-IN',
      timeoutMs: 5000,
      onStart: () => {
        startedCalled = true;
      },
      onFinal: (res) => {
        capturedPrimary = res.primaryTranscript;
        capturedAlts = res.alternatives;
      },
      onError: () => {},
      onEnd: () => {},
    },
    MockWebSpeechRecognition,
  );

  assert.ok(handle);
  assert.equal(createdInstances.length, 1);
  const inst = createdInstances[0];
  assert.equal(inst.lang, 'te-IN');
  assert.equal(inst.continuous, false);
  assert.equal(inst.interimResults, false);
  assert.equal(inst.maxAlternatives, 5);
  assert.equal(startedCalled, true);

  // Fire final result containing 3 alternatives
  const mockResult = {
    isFinal: true,
    length: 3,
    0: { transcript: 'Avni', confidence: 0.5 },
    1: { transcript: 'Avunu', confidence: 0.45 },
    2: { transcript: 'Aunu', confidence: 0.4 },
  };
  inst.onresult?.({
    resultIndex: 0,
    results: {
      length: 1,
      0: mockResult,
    },
  } as unknown as SpeechRecognitionEventLike);

  assert.equal(capturedPrimary, 'Avni');
  assert.equal(capturedAlts.length, 3);
  assert.equal(classifyConfirmationAlternatives(capturedAlts).classification, 'CONFIRM');

  handle.abort();
  assert.equal(inst.aborted, true);
});

interface MockMicSession {
  callbacks: RecognitionCallbacks;
  aborted: boolean;
}

function createHarness(opts?: { canUseMic?: boolean; maxAttempts?: number }) {
  const snapshots: ConfirmationSnapshot[] = [];
  const spoken: Array<{ text: string; lang: SupportedLanguage; finish: () => void }> = [];
  const mics: MockMicSession[] = [];
  const diagnostics: DiagnosticLogPayload[] = [];
  const confirmLockRef = { current: false };
  let commitCount = 0;
  let cancelCount = 0;
  let active = true;

  const controller = new ConfirmationLifecycleController({
    speak: (text, lang, onComplete) => {
      spoken.push({
        text,
        lang,
        finish: () => onComplete?.(),
      });
    },
    stopSpeak: () => {},
    startMic: (callbacks) => {
      const session: MockMicSession = { callbacks, aborted: false };
      mics.push(session);
      return {
        stop: () => {},
        abort: () => {
          session.aborted = true;
        },
      };
    },
    canUseMic: () => opts?.canUseMic ?? true,
    confirmLockRef,
    getSessionState: () => (active ? 'Confirming' : 'Idle'),
    canAcceptConfirmation: () => active,
    onCommit: () => {
      confirmLockRef.current = true;
      commitCount += 1;
    },
    onCancel: () => {
      cancelCount += 1;
      active = false;
    },
    onChange: (snap) => snapshots.push(snap),
    onDiagnosticLog: (payload) => diagnostics.push(payload),
    settleDelayMs: 5,
    maxAttempts: opts?.maxAttempts ?? 3,
    isDev: false,
  });

  return {
    controller,
    snapshots,
    spoken,
    mics,
    diagnostics,
    confirmLockRef,
    getCommitCount: () => commitCount,
    getCancelCount: () => cancelCount,
    setActive: (val: boolean) => {
      active = val;
    },
  };
}

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

test('lifecycle waits for TTS completion + settle delay before starting mic, and commits once on alternative consensus', async () => {
  const h = createHarness();
  h.controller.begin('Suresh owes 750. Add 100?', 'te-IN', true);

  // Mic MUST NOT start while TTS is still speaking
  assert.equal(h.mics.length, 0);
  assert.equal(h.controller.getSnapshot().stage, 'speaking');

  // Complete TTS
  h.spoken[0].finish();
  assert.equal(h.mics.length, 0);
  await wait(25);

  assert.equal(h.mics.length, 1);
  assert.equal(h.mics[0].callbacks.language, 'te-IN');
  assert.equal(h.controller.getSnapshot().stage, 'starting_mic');

  h.mics[0].callbacks.onStart?.();
  assert.equal(h.controller.getSnapshot().stage, 'listening');

  // Primary "Avni" + alternatives "Avunu", "Aunu"
  h.mics[0].callbacks.onFinal({
    primaryTranscript: 'Avni',
    alternatives: [
      { transcript: 'Avni', confidence: 0.45 },
      { transcript: 'Avunu', confidence: 0.4 },
      { transcript: 'Aunu', confidence: 0.35 },
    ],
  });

  assert.equal(h.getCommitCount(), 1);
  assert.equal(h.controller.getSnapshot().stage, 'recognized');
  assert.equal(h.diagnostics[0].classification, 'CONFIRM');
  assert.ok(formatConfirmationDiagnostic(h.diagnostics[0]).includes('[VoiceKhata Confirmation]'));

  // Duplicate / late callback after commit must NOT re-commit
  h.mics[0].callbacks.onFinal({
    primaryTranscript: 'Yes',
    alternatives: [{ transcript: 'Yes', confidence: 0.99 }],
  });
  assert.equal(h.getCommitCount(), 1);
});

test('lifecycle retries up to 3 attempts with localized prompts & English fallback on attempt 3, never infinite-looping', async () => {
  const h = createHarness({ maxAttempts: 3 });
  h.controller.begin('Confirm credit?', 'te-IN', true);

  // Attempt 1 (te-IN): finishes TTS -> starts mic
  h.spoken[0].finish();
  await wait(20);
  assert.equal(h.mics.length, 1);
  assert.equal(h.mics[0].callbacks.language, 'te-IN');
  h.mics[0].callbacks.onStart?.();

  // User says unrecognized background phrase
  h.mics[0].callbacks.onFinal({
    primaryTranscript: 'how much is sugar',
    alternatives: [{ transcript: 'how much is sugar', confidence: 0.8 }],
  });
  assert.equal(h.getCommitCount(), 0);
  assert.equal(h.controller.getSnapshot().stage, 'unclear');
  assert.equal(h.controller.getSnapshot().retriesExhausted, false);

  // Localized Telugu retry TTS was spoken
  assert.equal(h.spoken.length, 2);
  assert.equal(h.spoken[1].lang, 'te-IN');
  assert.ok(h.spoken[1].text.includes('అవును లేదా వద్దు'));

  // Attempt 2 (te-IN): silence / no-speech error -> should NEVER commit
  h.spoken[1].finish();
  await wait(20);
  assert.equal(h.mics.length, 2);
  assert.equal(h.mics[1].callbacks.language, 'te-IN');
  h.mics[1].callbacks.onStart?.();
  h.mics[1].callbacks.onError('No speech heard.', 'no-speech');
  assert.equal(h.getCommitCount(), 0);
  assert.equal(h.spoken.length, 3);

  // Attempt 3: stays strictly in selected primary language (te-IN) without silent switching
  h.spoken[2].finish();
  await wait(20);
  assert.equal(h.mics.length, 3);
  assert.equal(h.mics[2].callbacks.language, 'te-IN');
  assert.equal(h.controller.getSnapshot().usingEnglishFallback, false);
  h.mics[2].callbacks.onStart?.();
  h.mics[2].callbacks.onError('Listening timed out.', 'timeout');

  // Retries stop permanently at attempt 3 (no 4th TTS retry, no infinite loop)
  assert.equal(h.getCommitCount(), 0);
  assert.equal(h.spoken.length, 3);
  assert.equal(h.controller.getSnapshot().retriesExhausted, true);

  // Explicit manual Retry in English switches recognition language to en-IN
  h.controller.startManualListen('te-IN', 'en-IN');
  assert.equal(h.mics.length, 4);
  assert.equal(h.mics[3].callbacks.language, 'en-IN');
  assert.equal(h.controller.getSnapshot().usingEnglishFallback, true);
  h.mics[3].callbacks.onStart?.();
  h.mics[3].callbacks.onFinal({
    primaryTranscript: 'Okay',
    alternatives: [{ transcript: 'Okay', confidence: 0.9 }],
  });
  assert.equal(h.getCommitCount(), 1);
});

test('stale recognition callbacks after cancellation are completely ignored', async () => {
  const h = createHarness();
  h.controller.begin('Confirm 100?', 'hi-IN', true);
  h.spoken[0].finish();
  await wait(20);

  assert.equal(h.mics.length, 1);
  h.mics[0].callbacks.onStart?.();

  // User clicks Cancel before voice arrives
  h.setActive(false);
  h.controller.markCancelled();
  assert.equal(h.mics[0].aborted, true);

  // Late "Haan" recognition fires anyway -> MUST BE IGNORED
  h.mics[0].callbacks.onFinal({
    primaryTranscript: 'Haan',
    alternatives: [{ transcript: 'Haan', confidence: 0.99 }],
  });

  assert.equal(h.getCommitCount(), 0);
  assert.equal(h.getCancelCount(), 0);
});

test('TTS error / missing synthesis support still invokes confirmation mic gracefully', async () => {
  const h = createHarness();
  h.controller.begin('Confirm?', 'en-IN', true);
  // Simulate speakText error handler firing onComplete
  h.spoken[0].finish();
  await wait(20);

  assert.equal(h.mics.length, 1);
  h.mics[0].callbacks.onStart?.();
  h.mics[0].callbacks.onFinal({
    primaryTranscript: 'No, Vaddu',
    alternatives: [{ transcript: 'Vaddu', confidence: 0.9 }],
  });
  assert.equal(h.getCommitCount(), 0);
  assert.equal(h.getCancelCount(), 1);
});

test('startSpeechRecognition triggers timeout error on hanging mic and calls stop() cleanly after onFinal', async () => {
  let stopCount = 0;
  let aborted = false;
  let capturedErrorCode = '';

  class HangingRecognition extends EventTarget implements SpeechRecognitionLike {
    lang = '';
    continuous = true;
    interimResults = true;
    maxAlternatives = 1;
    onstart: (() => void) | null = null;
    onresult: ((event: SpeechRecognitionEventLike) => void) | null = null;
    onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null = null;
    onend: (() => void) | null = null;
    start() {
      this.onstart?.();
    }
    stop() {
      stopCount += 1;
    }
    abort() {
      aborted = true;
    }
  }

  startSpeechRecognition(
    {
      mode: 'confirmation',
      language: 'en-IN',
      timeoutMs: 25,
      onFinal: () => {},
      onError: (_msg, code) => {
        capturedErrorCode = code ?? '';
      },
      onEnd: () => {},
    },
    HangingRecognition,
  );

  await wait(45);
  assert.equal(capturedErrorCode, 'timeout');
  assert.equal(aborted, true);

  let stoppableInstance: HangingRecognition | null = null;
  class FinalRecognition extends HangingRecognition {
    constructor() {
      super();
      stoppableInstance = this;
    }
  }

  let gotFinal = '';
  startSpeechRecognition(
    {
      mode: 'command',
      language: 'en-IN',
      timeoutMs: 1000,
      onFinal: (res) => {
        gotFinal = res.primaryTranscript;
      },
      onError: () => {},
      onEnd: () => {},
    },
    FinalRecognition,
  );

  (stoppableInstance as FinalRecognition | null)?.onresult?.({
    resultIndex: 0,
    results: {
      length: 1,
      0: {
        isFinal: true,
        length: 1,
        0: { transcript: 'Suresh took 100 rupees', confidence: 0.9 },
      },
    },
  } as unknown as SpeechRecognitionEventLike);

  assert.equal(gotFinal, 'Suresh took 100 rupees');
  assert.equal(stopCount, 1);
});

test('silence (onEnd with empty transcript) never confirms and preserves diagnostic error/reason fields', async () => {
  const h = createHarness({ maxAttempts: 1 });
  h.controller.setDiagnosticsEnabled(true);
  h.controller.begin('Suresh owes ₹750. Say Yes to confirm or No to cancel.', 'hi-IN', true);
  h.spoken[0].finish();
  await wait(20);

  assert.equal(h.mics.length, 1);
  assert.equal(h.mics[0].callbacks.language, 'hi-IN');
  h.mics[0].callbacks.onStart?.();
  assert.equal(h.controller.getSnapshot().micStatus, 'listening');

  h.mics[0].callbacks.onAudioStart?.();
  assert.equal(h.controller.getSnapshot().micStatus, 'audio_active');

  // Empty silence ending
  h.mics[0].callbacks.onEnd('');
  assert.equal(h.getCommitCount(), 0);
  assert.equal(h.controller.getSnapshot().stage, 'unclear');
  assert.equal(h.controller.getSnapshot().reason, 'ended_without_final_result');
  assert.equal(h.controller.getSnapshot().retriesExhausted, true);
});

test('selectCompatibleSpeechVoice prefers regional voice and never selects English voice for Telugu or Hindi', () => {
  const sampleVoices: SpeechSynthesisVoiceLike[] = [
    { name: 'Microsoft Heera - English (India)', lang: 'en-IN' },
    { name: 'Microsoft Ravi - English (India)', lang: 'en-IN' },
    { name: 'Google हिन्दी', lang: 'hi-IN' },
    { name: 'Google తెలుగు', lang: 'te-IN' },
  ];

  const te = selectCompatibleSpeechVoice(sampleVoices, 'te-IN');
  assert.equal(te.selected?.name, 'Google తెలుగు');
  assert.equal(te.selected?.lang, 'te-IN');

  const hi = selectCompatibleSpeechVoice(sampleVoices, 'hi-IN');
  assert.equal(hi.selected?.name, 'Google हिन्दी');

  // Missing Telugu voice on Windows: must NOT silently pick Microsoft Heera (en-IN)
  const enOnly: SpeechSynthesisVoiceLike[] = [
    { name: 'Microsoft Heera - English (India)', lang: 'en-IN' },
    { name: 'Microsoft Hemant - Hindi (India)', lang: 'hi-IN' },
  ];
  const teMissing = selectCompatibleSpeechVoice(enOnly, 'te-IN');
  assert.equal(teMissing.selected, null);
  assert.equal(teMissing.compatibleVoices.length, 0);
});

test('speakText handles async voiceschanged loading, missing Telugu voice diagnostics, and safe cancel-to-speak transition', async () => {
  // Case 1: Async voiceschanged populates Telugu voice cleanly
  let voicesReady: SpeechSynthesisVoiceLike[] = [];
  const listeners = new Map<string, () => void>();
  const spokenUtterances: Array<{ text: string; lang: string; voiceName?: string }> = [];

  speakText('లావాదేవీని రద్దు చేశాను. ఖాతాలో ఎలాంటి మార్పులు చేయలేదు.', 'te-IN', {
    synthOverride: {
      getVoices: () => voicesReady,
      speak: (u) => {
        spokenUtterances.push({
          text: u.text,
          lang: u.lang,
          voiceName: (u.voice as SpeechSynthesisVoiceLike | null)?.name,
        });
        u.onend?.(new Event('end') as SpeechSynthesisEvent);
      },
      cancel: () => {},
      speaking: false,
      pending: false,
      addEventListener: (ev, cb) => listeners.set(ev, cb),
      removeEventListener: (ev) => listeners.delete(ev),
    },
  });

  voicesReady = [{ name: 'Google తెలుగు', lang: 'te-IN' }];
  listeners.get('voiceschanged')?.();
  await wait(10);

  assert.equal(spokenUtterances.length, 1);
  assert.equal(spokenUtterances[0].lang, 'te-IN');
  assert.equal(spokenUtterances[0].voiceName, 'Google తెలుగు');

  // Case 2: Missing Telugu voice reports diagnostic cleanly & calls onComplete without feeding Telugu text to English voice
  let completed = false;
  let diagStatus = '';
  const spokenWhenMissing: string[] = [];

  speakText('లావాదేవీని రద్దు చేశాను.', 'te-IN', {
    synthOverride: {
      getVoices: () => [{ name: 'Microsoft Heera', lang: 'en-IN' }],
      speak: (u) => spokenWhenMissing.push(u.text),
      cancel: () => {},
    },
    onDiagnostic: (d) => {
      diagStatus = d.status;
    },
    onComplete: () => {
      completed = true;
    },
  });

  assert.equal(diagStatus, 'no_compatible_voice');
  assert.equal(spokenWhenMissing.length, 0);
  assert.equal(completed, true);

  // Case 3: Interrupting active speech yields cleanly so cancellation message is spoken without swallow
  let cancelCalled = false;
  const queuedTexts: string[] = [];
  speakText('Transaction cancelled. No changes have been made.', 'en-IN', {
    synthOverride: {
      getVoices: () => [{ name: 'Microsoft Heera', lang: 'en-IN' }],
      speaking: true,
      pending: false,
      cancel: () => {
        cancelCalled = true;
      },
      speak: (u) => {
        queuedTexts.push(u.text);
        u.onend?.(new Event('end') as SpeechSynthesisEvent);
      },
    },
  });

  assert.equal(cancelCalled, true);
  assert.equal(queuedTexts.length, 0);
  await wait(80);
  assert.equal(queuedTexts.length, 1);
  assert.equal(queuedTexts[0], 'Transaction cancelled. No changes have been made.');
});

test('speakText falls back to local backend Telugu audio when browser lacks Telugu voices and completes lifecycle cleanly', async () => {
  const fetchCalls: Array<{ text: string; language: SupportedLanguage }> = [];
  const createdPlayers: Array<{
    player: AudioElementLike;
    playCount: number;
    pauseCount: number;
  }> = [];

  const createMockAudio = () => {
    const entry: {
      player: AudioElementLike;
      playCount: number;
      pauseCount: number;
    } = {
      playCount: 0,
      pauseCount: 0,
      player: {
        src: '',
        onended: null,
        onerror: null,
        play: async () => {
          entry.playCount += 1;
        },
        pause: () => {
          entry.pauseCount += 1;
        },
      },
    };
    createdPlayers.push(entry);
    return entry.player;
  };

  // Case A: Telugu confirmation question + cancellation announcement play via backend audio
  for (const teluguPhrase of [
    'Suresh ఖాతాలో ₹750 బాకీ నమోదు చేయాలా? దయచేసి Avunu లేదా Vaddu అని చెప్పండి.',
    'లావాదేవీని రద్దు చేశాను. ఖాతాలో ఎలాంటి మార్పులు చేయలేదు.',
  ]) {
    let completed = false;
    const diags: SpeechDiagnosticInfo[] = [];

    speakText(teluguPhrase, 'te-IN', {
      synthOverride: {
        getVoices: () => [{ name: 'Microsoft Heera - English (India)', lang: 'en-IN' }],
        speak: () => {
          throw new Error('Should not use English browser voice for Telugu.');
        },
        cancel: () => {},
      },
      fetchAudioOverride: async (text, language) => {
        fetchCalls.push({ text, language });
        return new Blob(['RIFFdemoWAVE'], { type: 'audio/wav' });
      },
      createAudioOverride: createMockAudio,
      onDiagnostic: (d) => diags.push(d),
      onComplete: () => {
        completed = true;
      },
    });

    await wait(15);
    assert.equal(createdPlayers.length > 0, true);
    const latest = createdPlayers[createdPlayers.length - 1];
    assert.equal(latest.playCount, 1);
    assert.equal(completed, false);

    latest.player.onended?.();
    assert.equal(completed, true);
    assert.equal(diags[diags.length - 1].status, 'spoken');
    assert.equal(diags[diags.length - 1].playbackSource, 'backend-audio');
    assert.equal(diags[diags.length - 1].voiceAvailable, true);
  }

  assert.equal(fetchCalls.length, 2);
  assert.equal(fetchCalls[0].language, 'te-IN');
  assert.equal(fetchCalls[1].text, 'లావాదేవీని రద్దు చేశాను. ఖాతాలో ఎలాంటి మార్పులు చేయలేదు.');

  // Case B: Autoplay rejection gracefully unlocks onComplete without blocking confirmation mic
  let blockedCompleted = false;
  let blockedStatus = '';
  speakText('నమోదు చేయాలా?', 'te-IN', {
    synthOverride: {
      getVoices: () => [{ name: 'Microsoft Heera', lang: 'en-IN' }],
      speak: () => {},
      cancel: () => {},
    },
    fetchAudioOverride: async () => new Blob(['RIFF'], { type: 'audio/wav' }),
    createAudioOverride: () => ({
      src: '',
      onended: null,
      onerror: null,
      play: async () => {
        throw new Error('NotAllowedError');
      },
      pause: () => {},
    }),
    onDiagnostic: (d) => {
      blockedStatus = d.status;
    },
    onComplete: () => {
      blockedCompleted = true;
    },
  });

  await wait(15);
  assert.equal(blockedCompleted, true);
  assert.equal(blockedStatus, 'no_compatible_voice');

  // Case C: stopSpeaking pauses active backend audio cleanly
  speakText('ధన్యవాదాలు.', 'te-IN', {
    synthOverride: {
      getVoices: () => [{ name: 'Microsoft Heera', lang: 'en-IN' }],
      speak: () => {},
      cancel: () => {},
    },
    fetchAudioOverride: async () => new Blob(['RIFF'], { type: 'audio/wav' }),
    createAudioOverride: createMockAudio,
  });
  await wait(15);
  const stoppable = createdPlayers[createdPlayers.length - 1];
  stopSpeaking();
  assert.equal(stoppable.pauseCount >= 1, true);
});

test('Phase 8 supports Tamil and Kannada positive, negative, and conflicting confirmations', () => {
  assert.equal(classifySingleTranscript('ஆம்'), 'CONFIRM');
  assert.equal(classifySingleTranscript('சரி'), 'CONFIRM');
  assert.equal(classifySingleTranscript('ಹೌದು'), 'CONFIRM');
  assert.equal(classifySingleTranscript('ಸರಿ'), 'CONFIRM');
  assert.equal(classifySingleTranscript('aam'), 'CONFIRM');
  assert.equal(classifySingleTranscript('howdu'), 'CONFIRM');

  assert.equal(classifySingleTranscript('வேண்டாம்'), 'CANCEL');
  assert.equal(classifySingleTranscript('ரத்து செய்'), 'CANCEL');
  assert.equal(classifySingleTranscript('ಬೇಡ'), 'CANCEL');
  assert.equal(classifySingleTranscript('ರದ್ದು ಮಾಡಿ'), 'CANCEL');
  assert.equal(classifySingleTranscript('vendaam'), 'CANCEL');
  assert.equal(classifySingleTranscript('beda'), 'CANCEL');

  assert.equal(classifySingleTranscript('ஆம் வேண்டாம்'), 'AMBIGUOUS');
  assert.equal(classifySingleTranscript('ಹೌದು ಬೇಡ'), 'AMBIGUOUS');
  assert.equal(classifySingleTranscript('ஆம் ரத்து செய்'), 'CANCEL');
  assert.equal(classifySingleTranscript('ಹೌದು ರದ್ದು ಮಾಡಿ'), 'CANCEL');
});

test('Phase 9 regional voice selection and authenticated backend TTS fallback for Tamil and Kannada', async () => {
  const taPick = selectCompatibleSpeechVoice(
    [
      { name: 'Microsoft Heera', lang: 'en-IN' },
      { name: 'Google தமிழ்', lang: 'ta-IN' },
    ],
    'ta-IN',
  );
  assert.equal(taPick.selected?.lang, 'ta-IN');

  const knNoVoice = selectCompatibleSpeechVoice(
    [{ name: 'Microsoft Heera', lang: 'en-IN' }],
    'kn-IN',
  );
  assert.equal(knNoVoice.selected, null);

  let seenAuthToken: string | undefined;
  let diagStatus = '';
  let completed = false;
  speakText('ರಮೇಶ್ ಖಾತೆಗೆ 500 ರೂಪಾಯಿ ಸಾಲ ಸೇರಿಸಬೇಕೇ?', 'kn-IN', {
    authToken: 'r3-secret-jwt',
    synthOverride: {
      getVoices: () => [{ name: 'Microsoft Heera', lang: 'en-IN' }],
      speak: () => {},
      cancel: () => {},
    },
    fetchAudioOverride: async (_text, _lang, _sig, authToken) => {
      seenAuthToken = authToken;
      return new Blob(['RIFF'], { type: 'audio/wav' });
    },
    createAudioOverride: () => ({
      src: '',
      onended: null,
      onerror: null,
      play: async () => {},
      pause: () => {},
    }),
    onDiagnostic: (d) => {
      diagStatus = d.status;
    },
    onComplete: () => {
      completed = true;
    },
  });

  await new Promise((r) => setTimeout(r, 20));
  assert.equal(seenAuthToken, 'r3-secret-jwt');
  assert.equal(diagStatus, 'speaking');
  stopSpeaking();
  assert.equal(completed, false);
});

test('Phase 9 bidirectional speech-mic coordination blocks mic while playing and invalidates callbacks on stop', async () => {
  let heldEnd: (() => void) | null = null;

  class StubRecognition {
    lang = 'ta-IN';
    continuous = false;
    interimResults = false;
    maxAlternatives = 1;
    onstart: (() => void) | null = null;
    onaudiostart: (() => void) | null = null;
    onresult: ((ev: unknown) => void) | null = null;
    onerror: ((ev: unknown) => void) | null = null;
    onend: (() => void) | null = null;
    start() {
      this.onstart?.();
    }
    stop() {
      this.onend?.();
    }
    abort() {
      this.onend?.();
    }
  }

  let completedCount = 0;
  speakText('ரமேஷ் கணக்கில் 500 ரூபாய் கடன் பதிவு செய்யவா?', 'ta-IN', {
    authToken: 'token-1',
    synthOverride: {
      speaking: false,
      pending: false,
      getVoices: () => [{ name: 'Microsoft Heera', lang: 'en-IN' }],
      cancel: () => {},
      speak: () => {},
    },
    fetchAudioOverride: async () => new Blob(['RIFF'], { type: 'audio/wav' }),
    createAudioOverride: () => {
      const el = {
        src: '',
        onended: null as (() => void) | null,
        onerror: null as (() => void) | null,
        play: async () => {
          heldEnd = () => {
            el.onended?.();
          };
        },
        pause: () => {},
      };
      return el;
    },
    onComplete: () => {
      completedCount += 1;
    },
  });

  await new Promise((r) => setTimeout(r, 25));
  assert.equal(isSpeechPlaying(), true);

  let micBlockedCode = '';
  const blockedHandle = startSpeechRecognition(
    {
      mode: 'confirmation',
      language: 'ta-IN',
      onFinal: () => {},
      onError: (_msg, code) => {
        micBlockedCode = code ?? '';
      },
    },
    StubRecognition as unknown as SpeechRecognitionConstructor,
  );
  assert.equal(blockedHandle, null);
  assert.equal(micBlockedCode, 'speech-playing');

  // Calling stopSpeaking() stops playback and invalidates obsolete onended callback
  stopSpeaking();
  assert.equal(isSpeechPlaying(), false);
  heldEnd?.();
  assert.equal(completedCount, 0);

  // Now mic can start cleanly
  const okHandle = startSpeechRecognition(
    {
      mode: 'command',
      language: 'ta-IN',
      onFinal: () => {},
      onError: () => {},
    },
    StubRecognition as unknown as SpeechRecognitionConstructor,
  );
  assert.ok(okHandle !== null);
  okHandle?.abort();
});

test('Phase 9 live confirmation vocabulary across all 5 languages and delayed/locked lifecycle safety', async () => {
  // All 5-language affirmative & negative phrases from Phase 9 confirmation spec
  const confirms = [
    'Yes',
    'Yeah',
    'Yep',
    'Okay',
    'OK',
    'Sure',
    'Confirm',
    'Yes please',
    'Go ahead',
    'Haan',
    'Haan ji',
    'Han',
    'Theek hai',
    'Kar do',
    'हाँ',
    'हाँ जी',
    'ठीक है',
    'Avunu',
    'Avuni',
    'Sare',
    'Sari',
    'అవును',
    'సరే',
    'Aam',
    'Aama',
    'Aamaa',
    'Seri',
    'ஆம்',
    'ஆமாம்',
    'சரி',
    'Haudu',
    'Howdu',
    'Houdu',
    'ಹೌದು',
    'ಸರಿ',
  ];
  for (const phrase of confirms) {
    assert.equal(classifySingleTranscript(phrase), 'CONFIRM', `Expected CONFIRM for ${phrase}`);
  }

  const cancels = [
    'No',
    'Nope',
    'Cancel',
    'Stop',
    "Don't add it",
    'Yes, cancel it',
    'Nahi',
    'Nahin',
    'Mat karo',
    'Radd karo',
    'नहीं',
    'मत करो',
    'Vaddu',
    'Vaddhu',
    'Cancel cheyi',
    'వద్దు',
    'రద్దు చేయి',
    'Vendaam',
    'Vendam',
    'Venaam',
    'Raththu sei',
    'வேண்டாம்',
    'ரத்து செய்',
    'Beda',
    'Bedaa',
    'Raddu maadi',
    'ಬೇಡ',
    'ರದ್ದು ಮಾಡಿ',
  ];
  for (const phrase of cancels) {
    assert.equal(classifySingleTranscript(phrase), 'CANCEL', `Expected CANCEL for ${phrase}`);
  }

  // Unrelated sentence containing an affirmative word must never auto-confirm
  assert.equal(classifySingleTranscript('Yes I was talking to someone else'), 'UNKNOWN');

  // Lifecycle: duplicate confirmation callbacks and stale/cancelled preview never double-commit
  let commits = 0;
  let acceptPreview = true;
  const confirmLockRef = { current: false };
  let activeCallbacks: RecognitionCallbacks | null = null;
  const ctrl = new ConfirmationLifecycleController({
    speak: (_text, _lang, onComplete) => {
      setTimeout(() => onComplete?.(), 5);
    },
    stopSpeak: () => {},
    startMic: (cb) => {
      activeCallbacks = cb;
      return { stop: () => {}, abort: () => {} };
    },
    canUseMic: () => true,
    confirmLockRef,
    getSessionState: () => 'Awaiting confirmation',
    canAcceptConfirmation: () => acceptPreview,
    onCommit: () => {
      commits += 1;
    },
    onCancel: () => {},
    onChange: () => {},
    settleDelayMs: 5,
  });

  ctrl.begin('Add 500 rupees credit to Ramesh?', 'en-IN', true);
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(activeCallbacks !== null);

  // Delayed final result with duplicate callback invocation commits exactly once
  activeCallbacks!.onFinal({
    primaryTranscript: 'Okay',
    alternatives: [{ transcript: 'Okay', confidence: 0.9 }],
  });
  activeCallbacks!.onFinal({
    primaryTranscript: 'Yes',
    alternatives: [{ transcript: 'Yes', confidence: 0.9 }],
  });
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(commits, 1);

  // Stale/cancelled preview refuses commit
  acceptPreview = false;
  confirmLockRef.current = false;
  ctrl.begin('Stale preview?', 'en-IN', true);
  await new Promise((r) => setTimeout(r, 30));
  activeCallbacks!.onFinal({
    primaryTranscript: 'Yes',
    alternatives: [{ transcript: 'Yes', confidence: 0.9 }],
  });
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(commits, 1);
});

test('Phase 18.6 selectCompatibleSpeechVoice matches Tamil/Kannada by localized name and never falls back to English', () => {
  const voices: SpeechSynthesisVoiceLike[] = [
    { name: 'Microsoft Ravi - English (India)', lang: 'en-IN', localService: true, default: true },
    { name: 'தமிழ் குரல்', lang: 'und', localService: false },
    { name: 'ಕನ್ನಡ ಧ್ವನಿ', lang: 'und', localService: false },
  ];
  const ta = selectCompatibleSpeechVoice(voices, 'ta-IN');
  assert.equal(ta.selected?.name, 'தமிழ் குரல்');
  const kn = selectCompatibleSpeechVoice(voices, 'kn-IN');
  assert.equal(kn.selected?.name, 'ಕನ್ನಡ ಧ್ವನಿ');
  const te = selectCompatibleSpeechVoice(voices, 'te-IN');
  assert.equal(te.selected, null);
});
