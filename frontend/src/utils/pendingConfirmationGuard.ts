import { R3ApiError } from '../services/r3Api';
import type { R3VoiceParseResult } from '../types/r3';

export interface CancelResult {
  cancelled: boolean;
  client_tx_id: string;
  message: string;
}

export interface InvalidationOutcome {
  ok: boolean;
  error: string | null;
}

export function hasExecutablePending(pending: R3VoiceParseResult | null): boolean {
  return Boolean(
    pending &&
      pending.can_commit &&
      pending.confirmation_token &&
      pending.client_tx_id,
  );
}

/**
 * Coordinates single-flight server-side cancellation of a pending confirmation token.
 * Rapid calls for the same `client_tx_id` share one in-flight request; HTTP 409,
 * network errors, and non-R3ApiError exceptions fail closed (`ok: false`) so a
 * replacement command cannot silently discard an unacknowledged token.
 */
export class PendingInvalidationController {
  private inflightKey: string | null = null;
  private inflightPromise: Promise<InvalidationOutcome> | null = null;

  isCancelling(): boolean {
    return this.inflightPromise !== null;
  }

  async cancelPending(
    pending: R3VoiceParseResult | null,
    expectedShopId: number,
    cancelFn: (clientTxId: string, confirmationToken: string) => Promise<CancelResult>,
    mapErrorFn: (status: number | undefined, rawDetail?: string) => string,
  ): Promise<InvalidationOutcome> {
    if (!hasExecutablePending(pending) || !pending) {
      return { ok: true, error: null };
    }
    if (pending.shop_id !== expectedShopId) {
      return {
        ok: false,
        error: mapErrorFn(409, 'Active shop context switched'),
      };
    }

    const txId = pending.client_tx_id!;
    const token = pending.confirmation_token!;

    if (this.inflightPromise && this.inflightKey === txId) {
      return this.inflightPromise;
    }

    const task = (async (): Promise<InvalidationOutcome> => {
      try {
        const res = await cancelFn(txId, token);
        if (res && res.cancelled) {
          return { ok: true, error: null };
        }
        return { ok: false, error: mapErrorFn(undefined) };
      } catch (err) {
        if (err instanceof R3ApiError) {
          return { ok: false, error: mapErrorFn(err.status, err.detail) };
        }
        const msg = err instanceof Error ? err.message : undefined;
        return { ok: false, error: mapErrorFn(undefined, msg) };
      } finally {
        if (this.inflightKey === txId) {
          this.inflightKey = null;
          this.inflightPromise = null;
        }
      }
    })();

    this.inflightKey = txId;
    this.inflightPromise = task;
    return task;
  }
}
