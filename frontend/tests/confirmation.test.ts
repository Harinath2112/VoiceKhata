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
  startSpeechRecognition,
  type RecognitionCallbacks,
  type RecognitionHandle,
  type SpeechRecognitionErrorEventLike,
  type SpeechRecognitionEventLike,
  type SpeechRecognitionLike,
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

  // Low confidence single primary must not confirm uncorroborated
  const weakPrimary = classifyConfirmationAlternatives([
    { transcript: 'yes', confidence: 0.18 },
  ]);
  assert.equal(weakPrimary.classification, 'UNKNOWN');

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

  // Attempt 3: automatic controlled English fallback (en-IN)
  h.spoken[2].finish();
  await wait(20);
  assert.equal(h.mics.length, 3);
  assert.equal(h.mics[2].callbacks.language, 'en-IN');
  assert.equal(h.controller.getSnapshot().usingEnglishFallback, true);
  h.mics[2].callbacks.onStart?.();
  h.mics[2].callbacks.onError('Listening timed out.', 'timeout');

  // Retries stop permanently at attempt 3 (no 4th TTS retry, no infinite loop)
  assert.equal(h.getCommitCount(), 0);
  assert.equal(h.spoken.length, 3);
  assert.equal(h.controller.getSnapshot().retriesExhausted, true);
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
