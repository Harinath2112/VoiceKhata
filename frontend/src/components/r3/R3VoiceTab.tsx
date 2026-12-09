import { useEffect, useRef, useState } from 'react';
import { Check, Mic, MicOff, Send, X } from 'lucide-react';
import { R3ApiError, r3Api } from '../../services/r3Api';
import {
  isSpeechRecognitionSupported,
  speakText,
  startSpeechRecognition,
  stopSpeaking,
} from '../../services/speech';
import type { R3Transaction, R3TxKind, R3VoiceParseResult } from '../../types/r3';

interface Props {
  accessToken: string;
  shopId: number;
  shopContextVersion: number;
  shopName: string;
  defaultLanguage: string;
  onDataChanged: () => void;
}

export function R3VoiceTab({
  accessToken,
  shopId,
  shopContextVersion,
  shopName,
  defaultLanguage,
  onDataChanged,
}: Props) {
  const [language, setLanguage] = useState<'en-IN' | 'hi-IN' | 'te-IN'>(
    defaultLanguage === 'hi-IN' || defaultLanguage === 'te-IN' ? defaultLanguage : 'en-IN',
  );
  const [transcript, setTranscript] = useState('');
  const [listening, setListening] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<R3VoiceParseResult | null>(null);
  const [committedTx, setCommittedTx] = useState<R3Transaction | null>(null);
  const [error, setError] = useState<string | null>(null);

  const micRef = useRef<{ stop: () => void; abort: () => void } | null>(null);
  const parseAbortRef = useRef<AbortController | null>(null);

  // Clear all voice state and stop mic/speech whenever shopId changes
  useEffect(() => {
    micRef.current?.abort();
    micRef.current = null;
    parseAbortRef.current?.abort();
    parseAbortRef.current = null;
    stopSpeaking();
    setListening(false);
    setTranscript('');
    setResult(null);
    setCommittedTx(null);
    setError(null);
  }, [shopId]);

  useEffect(() => {
    return () => {
      micRef.current?.abort();
      parseAbortRef.current?.abort();
      stopSpeaking();
    };
  }, []);

  const runParse = async (text: string) => {
    const clean = text.trim();
    if (!clean) return;
    parseAbortRef.current?.abort();
    const controller = new AbortController();
    parseAbortRef.current = controller;

    setBusy(true);
    setError(null);
    setCommittedTx(null);
    try {
      const res = await r3Api.parseVoice(
        accessToken,
        { transcript: clean, language },
        controller.signal,
        { shopId, shopContextVersion },
      );
      if (controller.signal.aborted || res.shop_id !== shopId) return;
      setResult(res);
      if (res.spoken_reply) {
        void speakText(res.spoken_reply, language);
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(err instanceof R3ApiError ? err.detail : 'Failed to parse voice command.');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };

  const handleToggleMic = () => {
    if (listening) {
      micRef.current?.stop();
      setListening(false);
      return;
    }
    if (!isSpeechRecognitionSupported()) {
      setError('Browser speech recognition is unavailable here. Type a command below.');
      return;
    }
    setError(null);
    setListening(true);
    micRef.current = startSpeechRecognition({
      mode: 'command',
      language,
      onInterim: (interim) => setTranscript(interim),
      onFinal: (finalRes) => {
        setListening(false);
        setTranscript(finalRes.primaryTranscript);
        void runParse(finalRes.primaryTranscript);
      },
      onError: (msg) => {
        setListening(false);
        setError(msg);
      },
      onEnd: () => {
        setListening(false);
      },
    });
  };

  const handleConfirm = async () => {
    if (
      !result ||
      !result.can_commit ||
      !result.confirmation_token ||
      !result.client_tx_id ||
      !result.parsed.matched_customer_id ||
      !result.parsed.amount_paise
    ) {
      return;
    }
    if (result.shop_id !== shopId) {
      setError('Shop changed. Please speak or submit your command again.');
      setResult(null);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const tx = await r3Api.commitTransaction(
        accessToken,
        {
          customer_id: result.parsed.matched_customer_id,
          tx_type: result.intent as R3TxKind,
          amount_paise: result.parsed.amount_paise,
          note: result.parsed.note ?? '',
          source: 'VOICE',
          raw_transcript: result.transcript,
          client_tx_id: result.client_tx_id,
          confirmation_token: result.confirmation_token,
        },
        { shopId, shopContextVersion },
      );
      setCommittedTx(tx);
      setResult(null);
      onDataChanged();
    } catch (err) {
      setError(err instanceof R3ApiError ? err.detail : 'Failed to confirm transaction.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-2xl space-y-5">
      <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-lg font-extrabold text-stone-900">Voice Assistant</h1>
            <p className="text-xs text-stone-500">Scoped to {shopName}</p>
          </div>
          <select
            value={language}
            onChange={(e) => setLanguage(e.target.value as 'en-IN' | 'hi-IN' | 'te-IN')}
            className="rounded-xl border border-stone-300 px-3 py-2 text-xs font-bold"
          >
            <option value="en-IN">English (India)</option>
            <option value="hi-IN">Hindi (हिन्दी)</option>
            <option value="te-IN">Telugu (తెలుగు)</option>
          </select>
        </div>

        <div className="mt-4 flex flex-col gap-3 sm:flex-row">
          <button
            type="button"
            onClick={handleToggleMic}
            className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl px-4 text-xs font-bold text-white ${
              listening ? 'bg-rose-600 hover:bg-rose-700' : 'bg-emerald-800 hover:bg-emerald-900'
            }`}
          >
            {listening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
            {listening ? 'Stop Mic' : 'Speak'}
          </button>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void runParse(transcript);
            }}
            className="flex flex-1 gap-2"
          >
            <input
              type="text"
              value={transcript}
              onChange={(e) => setTranscript(e.target.value)}
              placeholder='e.g. "Add 200 credit to Ramesh" or "How much total due?"'
              className="flex-1 rounded-xl border border-stone-300 px-3 py-2 text-sm"
            />
            <button
              type="submit"
              disabled={busy || !transcript.trim()}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl bg-stone-900 px-4 text-xs font-bold text-white hover:bg-stone-800 disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              Run
            </button>
          </form>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-800">
          {error}
        </div>
      )}

      {committedTx && (
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-950">
          <div className="font-extrabold">Transaction Recorded</div>
          <p className="mt-1">
            {committedTx.tx_type} of {committedTx.amount_display} for {committedTx.customer_name}.
          </p>
        </div>
      )}

      {result && (
        <div className="space-y-3 rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between text-[11px] font-bold uppercase text-stone-400">
            <span>Intent: {result.intent}</span>
            <span>Confidence: {Math.round(result.confidence * 100)}%</span>
          </div>
          <p className="text-sm font-semibold text-stone-900">{result.assistant_reply}</p>

          {result.can_commit && result.confirmation_token && (
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5">
              <div className="text-xs font-bold text-amber-950">
                {result.confirmation_prompt ?? 'Confirm this transaction?'}
              </div>
              <div className="mt-2.5 flex gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleConfirm()}
                  className="inline-flex items-center gap-1 rounded-lg bg-emerald-800 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-emerald-900 disabled:opacity-60"
                >
                  <Check className="h-3.5 w-3.5" />
                  Confirm
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={async () => {
                    if (!result?.client_tx_id || !result.confirmation_token) {
                      setResult(null);
                      return;
                    }
                    setBusy(true);
                    setError(null);
                    try {
                      const res = await r3Api.cancelTransaction(
                        accessToken,
                        {
                          client_tx_id: result.client_tx_id,
                          confirmation_token: result.confirmation_token,
                        },
                        { shopId, shopContextVersion },
                      );
                      if (res.cancelled) {
                        setResult({
                          ...result,
                          can_commit: false,
                          confirmation_token: null,
                          confirmation_prompt: null,
                          assistant_reply: 'Pending voice transaction cancelled.',
                        });
                      }
                    } catch (err) {
                      setError(
                        err instanceof R3ApiError
                          ? err.detail
                          : 'Failed to cancel pending voice transaction.',
                      );
                    } finally {
                      setBusy(false);
                    }
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-bold text-stone-700 disabled:opacity-60"
                >
                  <X className="h-3.5 w-3.5" />
                  Cancel
                </button>
              </div>
            </div>
          )}

          {result.history_transactions.length > 0 && (
            <ul className="divide-y divide-stone-100 border-t border-stone-100 pt-2">
              {result.history_transactions.map((tx) => (
                <li key={tx.id} className="flex items-center justify-between py-2 text-xs">
                  <span>
                    {tx.tx_type} • {new Date(tx.created_at).toLocaleDateString()}
                  </span>
                  <span className="font-bold">{tx.amount_display}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
