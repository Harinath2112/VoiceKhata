export type ConfirmationClass = 'CONFIRM' | 'CANCEL' | 'AMBIGUOUS' | 'UNKNOWN';

export interface RecognitionAlternativeInput {
  transcript: string;
  confidence?: number;
}

export interface EvaluatedAlternative {
  transcript: string;
  normalized: string;
  confidence: number | null;
  classification: ConfirmationClass;
}

export interface ConfirmationDecision {
  classification: ConfirmationClass;
  matchedPhrase: string | null;
  primaryTranscript: string;
  normalizedTranscript: string;
  evaluatedAlternatives: EvaluatedAlternative[];
  reason: string;
}

const CONFIRM_WORDS = new Set<string>([
  // English
  'yes',
  'yeah',
  'yep',
  'yup',
  'okay',
  'ok',
  'sure',
  'confirm',
  'confirmed',
  // Telugu & Tenglish (Romanized + Telugu script)
  'avunu',
  'avuni',
  'aunu',
  'avunandi',
  'sare',
  'sari',
  'అవును',
  'అవునండి',
  'అవుని',
  'సరే',
  'సరి',
  'ఓకే',
  'ఒకే',
  'యెస్',
  'ఎస్',
  // Hindi & Hinglish (Romanized + Devanagari)
  'haan',
  'han',
  'haa',
  'haanji',
  'hanji',
  'kardo',
  'हाँ',
  'हां',
  'हाँजी',
  'हांजी',
  'ओके',
  'यस',
  'येस',
  // Tamil & Tamil-English
  'aam',
  'aama',
  'aamaa',
  'sari',
  'seri',
  'ஆம்',
  'ஆமாம்',
  'சரி',
  // Kannada & Kannada-English
  'howdu',
  'haudu',
  'houdu',
  'ಹೌದು',
  'ಸರಿ',
]);

const CONFIRM_PHRASES: readonly string[][] = [
  // English multi-word
  ['yes', 'please'],
  ['yes', 'confirm'],
  ['go', 'ahead'],
  ['okay', 'confirm'],
  ['ok', 'confirm'],
  ['ok', 'please'],
  ['okay', 'please'],
  // Telugu & Tenglish multi-word
  ['okay', 'cheyyi'],
  ['ok', 'cheyyi'],
  ['avunu', 'cheyyi'],
  ['avuni', 'cheyyi'],
  ['avunu', 'add', 'cheyyi'],
  ['yes', 'cheyyi'],
  // Hindi & Hinglish multi-word
  ['haan', 'ji'],
  ['han', 'ji'],
  ['haa', 'ji'],
  ['ji', 'haan'],
  ['ji', 'han'],
  ['haan', 'karo'],
  ['kar', 'do'],
  ['कर', 'दो'],
  ['okay', 'karo'],
  ['ok', 'karo'],
  ['theek', 'hai'],
  ['thik', 'hai'],
  ['हाँ', 'जी'],
  ['हां', 'जी'],
  ['जी', 'हाँ'],
  ['जी', 'हां'],
  ['ठीक', 'है'],
  // Tamil
  ['ஆம்', 'சரி'],
  // Kannada
  ['ಹೌದು', 'ಸರಿ'],
];

const STRONG_CANCEL_PHRASES: readonly string[][] = [
  ['dont', 'add'],
  ['dont', 'add', 'it'],
  ['do', 'not', 'add'],
  ['do', 'not', 'add', 'it'],
  ['do', 'not', 'confirm'],
  ['dont', 'confirm'],
  ['not', 'now'],
  ['mat', 'karo'],
  ['radd', 'karo'],
  ['cancel', 'karo'],
  ['cancel', 'cheyi'],
  ['cancel', 'cheyyi'],
  ['cancel', 'it'],
  ['cancel', 'please'],
  ['मत', 'करो'],
  ['रद्द', 'करो'],
  ['कैंसल', 'करो'],
  ['ரத்து', 'செய்'],
  ['ரத்து', 'செய்யவும்'],
  ['ರದ್ದು', 'ಮಾಡಿ'],
  ['ரத்து', 'செய்'],
  ['ರದ್ದು', 'ಮಾಡಿ'],
  ['raddu', 'maadi'],
  ['raddu', 'sei'],
  ['raththu', 'sei'],
  ['రద్దు', 'చేయి'],
];

const STRONG_CANCEL_WORDS = new Set<string>([
  'cancel',
  'stop',
  'dont',
  'cheyyaku',
  'radd',
  'raddhu',
  'raddu',
  'చేయకు',
  'రద్దు',
  'క్యాన్సిల్',
  'कैंसल',
  'रद्द',
  'ரத்து',
  'ರದ್ದು',
]);

const CANCEL_WORDS = new Set<string>([
  ...STRONG_CANCEL_WORDS,
  // English
  'no',
  'nope',
  'nah',
  // Telugu & Tenglish
  'vaddu',
  'vaddhu',
  'oddu',
  'kaadu',
  'kadu',
  'నో',
  'వద్దు',
  'వద్దూ',
  'ఒద్దు',
  'కాదు',
  // Hindi & Hinglish
  'nahi',
  'nahin',
  'mat',
  'नो',
  'नहीं',
  'नही',
  'मत',
  // Tamil & Tamil-English
  'vendaam',
  'vendam',
  'venaam',
  'வேண்டாம்',
  'இல்லை',
  // Kannada & Kannada-English
  'beda',
  'bedaa',
  'ಬೇಡ',
  'ಇಲ್ಲ',
]);

// Polite/action modifiers permitted alongside an explicit CONFIRM word/phrase (never standalone).
const SAFE_CONFIRM_MODIFIERS = new Set<string>([
  'please',
  'pls',
  'ji',
  'garu',
  'andi',
  'sir',
  'karo',
  'kardo',
  'cheyyi',
  'chey',
  'add',
  'जी',
  'करो',
  'గారు',
  'అండి',
  'ప్లీజ్',
  'చెయ్యి',
  'సర్',
  'pannunga',
  'maadi',
  'ಮಾಡಿ',
]);

export function normalizeConfirmationText(raw: string): string {
  return raw
    .normalize('NFKC')
    .toLowerCase()
    .replace(/\bdon['’]t\b/g, 'dont')
    .replace(/[.,!?;:"'’`()[\]{}।॥|/\\\-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function findPhrasePositions(tokens: string[], phrases: readonly string[][]): {
  matchedIndices: Set<number>;
  matchedTexts: string[];
} {
  const matchedIndices = new Set<number>();
  const matchedTexts: string[] = [];

  for (const phrase of phrases) {
    const len = phrase.length;
    if (len === 0 || tokens.length < len) continue;
    for (let i = 0; i <= tokens.length - len; i += 1) {
      let ok = true;
      for (let j = 0; j < len; j += 1) {
        if (tokens[i + j] !== phrase[j]) {
          ok = false;
          break;
        }
      }
      if (ok) {
        matchedTexts.push(phrase.join(' '));
        for (let j = 0; j < len; j += 1) {
          matchedIndices.add(i + j);
        }
      }
    }
  }

  return { matchedIndices, matchedTexts };
}

/**
 * Strictly classify a single normalized transcript string without unsafe substring or
 * unconstrained fuzzy matching.
 */
export function classifySingleTranscript(raw: string): ConfirmationClass {
  const normalized = normalizeConfirmationText(raw);
  if (!normalized) {
    return 'UNKNOWN';
  }

  const tokens = normalized.split(' ');
  // Long conversational utterances must never confirm automatically.
  if (tokens.length > 6) {
    return 'UNKNOWN';
  }

  const strongCancelMatch = findPhrasePositions(tokens, STRONG_CANCEL_PHRASES);
  const confirmPhraseMatch = findPhrasePositions(tokens, CONFIRM_PHRASES);

  let hasStrongCancel = strongCancelMatch.matchedTexts.length > 0;
  let hasAnyCancel = hasStrongCancel;
  let hasAnyConfirm = confirmPhraseMatch.matchedTexts.length > 0;

  for (const tok of tokens) {
    if (STRONG_CANCEL_WORDS.has(tok)) {
      hasStrongCancel = true;
      hasAnyCancel = true;
    } else if (CANCEL_WORDS.has(tok)) {
      hasAnyCancel = true;
    }
    if (CONFIRM_WORDS.has(tok)) {
      hasAnyConfirm = true;
    }
  }

  // Never prioritize an affirmative keyword over a clear cancellation or conflicting polarity.
  if (hasStrongCancel) {
    return 'CANCEL';
  }
  if (hasAnyCancel && hasAnyConfirm) {
    return 'AMBIGUOUS';
  }
  if (hasAnyCancel) {
    return tokens.length <= 5 ? 'CANCEL' : 'UNKNOWN';
  }

  if (!hasAnyConfirm) {
    return 'UNKNOWN';
  }

  // Every token in a confirming response must belong to matched confirm phrases, confirm words,
  // or explicit polite/action modifiers — preventing accidental commits from background chatter.
  for (let i = 0; i < tokens.length; i += 1) {
    if (confirmPhraseMatch.matchedIndices.has(i)) {
      continue;
    }
    const tok = tokens[i];
    if (CONFIRM_WORDS.has(tok) || SAFE_CONFIRM_MODIFIERS.has(tok)) {
      continue;
    }
    return 'UNKNOWN';
  }

  return 'CONFIRM';
}

function normalizeConfidence(value: number | undefined): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) {
    return null;
  }
  return Math.min(1, value);
}

/**
 * Evaluate primary transcript plus browser recognition alternatives (`maxAlternatives`).
 *
 * Rules:
 * - Prefer reliable primary recognition results (`index === 0`).
 * - Disagreement across alternatives between CONFIRM and CANCEL yields AMBIGUOUS.
 * - Alternatives can resolve an unrecognized primary result only with consistent evidence
 *   (>= 2 confirming alternatives, or 1 high-confidence >= 0.65 confirming alternative).
 * - Never confirm solely from a single low-confidence alternative.
 */
export function classifyConfirmationAlternatives(
  alternatives: RecognitionAlternativeInput[],
): ConfirmationDecision {
  const cleanAlts = alternatives
    .map((alt) => ({
      transcript: alt.transcript?.trim() ?? '',
      confidence: normalizeConfidence(alt.confidence),
    }))
    .filter((alt) => alt.transcript.length > 0);

  if (cleanAlts.length === 0) {
    return {
      classification: 'UNKNOWN',
      matchedPhrase: null,
      primaryTranscript: '',
      normalizedTranscript: '',
      evaluatedAlternatives: [],
      reason: 'empty_transcript',
    };
  }

  const evaluated: EvaluatedAlternative[] = cleanAlts.map((alt) => ({
    transcript: alt.transcript,
    normalized: normalizeConfirmationText(alt.transcript),
    confidence: alt.confidence,
    classification: classifySingleTranscript(alt.transcript),
  }));

  const primary = evaluated[0];
  const confirmAlts = evaluated.filter((a) => a.classification === 'CONFIRM');
  const cancelAlts = evaluated.filter((a) => a.classification === 'CANCEL');
  const ambiguousAlts = evaluated.filter((a) => a.classification === 'AMBIGUOUS');

  if (ambiguousAlts.length > 0 && confirmAlts.length === 0 && cancelAlts.length === 0) {
    return {
      classification: 'AMBIGUOUS',
      matchedPhrase: ambiguousAlts[0].normalized,
      primaryTranscript: primary.transcript,
      normalizedTranscript: primary.normalized,
      evaluatedAlternatives: evaluated,
      reason: 'ambiguous_polarity_in_utterance',
    };
  }

  // If alternatives actively disagree between confirmation and cancellation, ask again.
  if (confirmAlts.length > 0 && cancelAlts.length > 0) {
    return {
      classification: 'AMBIGUOUS',
      matchedPhrase: null,
      primaryTranscript: primary.transcript,
      normalizedTranscript: primary.normalized,
      evaluatedAlternatives: evaluated,
      reason: 'conflicting_alternatives_confirm_and_cancel',
    };
  }

  if (primary.classification === 'AMBIGUOUS') {
    return {
      classification: 'AMBIGUOUS',
      matchedPhrase: primary.normalized,
      primaryTranscript: primary.transcript,
      normalizedTranscript: primary.normalized,
      evaluatedAlternatives: evaluated,
      reason: 'primary_ambiguous',
    };
  }

  if (primary.classification === 'CANCEL') {
    return {
      classification: 'CANCEL',
      matchedPhrase: primary.normalized,
      primaryTranscript: primary.transcript,
      normalizedTranscript: primary.normalized,
      evaluatedAlternatives: evaluated,
      reason: 'primary_cancel',
    };
  }

  if (primary.classification === 'CONFIRM') {
    // Reject explicitly reported very-low-confidence (< 0.20) single primary hits unless
    // corroborated by a second alternative. When browsers omit confidence (null/0) or return
    // typical short-word confidence (>= 0.20) for an exact primary match with zero conflict,
    // accept cleanly.
    if (primary.confidence !== null && primary.confidence < 0.2 && confirmAlts.length < 2) {
      return {
        classification: 'UNKNOWN',
        matchedPhrase: null,
        primaryTranscript: primary.transcript,
        normalizedTranscript: primary.normalized,
        evaluatedAlternatives: evaluated,
        reason: 'low_confidence_primary_uncorroborated',
      };
    }
    return {
      classification: 'CONFIRM',
      matchedPhrase: primary.normalized,
      primaryTranscript: primary.transcript,
      normalizedTranscript: primary.normalized,
      evaluatedAlternatives: evaluated,
      reason:
        primary.confidence === null
          ? 'primary_confirm_unavailable_confidence'
          : 'primary_confirm',
    };
  }

  // Primary was UNKNOWN: resolve via secondary alternatives only with consistent evidence.
  if (cancelAlts.length >= 2 || cancelAlts.some((a) => a.confidence !== null && a.confidence >= 0.55)) {
    return {
      classification: 'CANCEL',
      matchedPhrase: cancelAlts[0].normalized,
      primaryTranscript: primary.transcript,
      normalizedTranscript: primary.normalized,
      evaluatedAlternatives: evaluated,
      reason: 'corroborated_alternative_cancel',
    };
  }

  if (confirmAlts.length >= 2) {
    return {
      classification: 'CONFIRM',
      matchedPhrase: confirmAlts[0].normalized,
      primaryTranscript: primary.transcript,
      normalizedTranscript: primary.normalized,
      evaluatedAlternatives: evaluated,
      reason: 'multi_alternative_confirm_consensus',
    };
  }

  const strongConfirmAlt = confirmAlts.find((a) => a.confidence !== null && a.confidence >= 0.65);
  if (strongConfirmAlt) {
    return {
      classification: 'CONFIRM',
      matchedPhrase: strongConfirmAlt.normalized,
      primaryTranscript: primary.transcript,
      normalizedTranscript: primary.normalized,
      evaluatedAlternatives: evaluated,
      reason: 'high_confidence_alternative_confirm',
    };
  }

  return {
    classification: 'UNKNOWN',
    matchedPhrase: null,
    primaryTranscript: primary.transcript,
    normalizedTranscript: primary.normalized,
    evaluatedAlternatives: evaluated,
    reason: confirmAlts.length === 1 ? 'insufficient_single_alternative_confidence' : 'unrecognized',
  };
}

export function classifyConfirmationSpeech(raw: string): 'confirm' | 'cancel' | 'unknown' {
  const res = classifySingleTranscript(raw);
  if (res === 'CONFIRM') return 'confirm';
  if (res === 'CANCEL') return 'cancel';
  return 'unknown';
}
