import { AlertCircle, CheckCircle2, Loader2, Mic, ShieldCheck } from 'lucide-react';
import type { VoiceState } from '../types/api';

interface VoiceStatusBadgeProps {
  state: VoiceState;
}

const STATE_STYLES: Record<
  VoiceState,
  { bg: string; text: string; border: string; label: string }
> = {
  Idle: {
    bg: 'bg-stone-100',
    text: 'text-stone-700',
    border: 'border-stone-300',
    label: 'Idle',
  },
  Listening: {
    bg: 'bg-rose-100',
    text: 'text-rose-800',
    border: 'border-rose-300',
    label: 'Listening',
  },
  Processing: {
    bg: 'bg-amber-100',
    text: 'text-amber-800',
    border: 'border-amber-300',
    label: 'Processing',
  },
  Confirming: {
    bg: 'bg-sky-100',
    text: 'text-sky-800',
    border: 'border-sky-300',
    label: 'Confirming',
  },
  Success: {
    bg: 'bg-emerald-100',
    text: 'text-emerald-800',
    border: 'border-emerald-300',
    label: 'Success',
  },
  Error: {
    bg: 'bg-red-100',
    text: 'text-red-800',
    border: 'border-red-300',
    label: 'Error',
  },
};

export function VoiceStatusBadge({ state }: VoiceStatusBadgeProps) {
  const style = STATE_STYLES[state];

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold ${style.bg} ${style.text} ${style.border}`}
      aria-live="polite"
    >
      {state === 'Listening' && <Mic className="h-3.5 w-3.5 animate-pulse" />}
      {state === 'Processing' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
      {state === 'Confirming' && <ShieldCheck className="h-3.5 w-3.5" />}
      {state === 'Success' && <CheckCircle2 className="h-3.5 w-3.5" />}
      {state === 'Error' && <AlertCircle className="h-3.5 w-3.5" />}
      {state === 'Idle' && <span className="h-2 w-2 rounded-full bg-stone-500" />}
      <span>{style.label}</span>
    </span>
  );
}
