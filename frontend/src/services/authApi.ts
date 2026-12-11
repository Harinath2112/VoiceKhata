import type {
  AuthCapabilitiesOut,
  AuthSessionOut,
  EmptyShopSummaryOut,
  OtpRequestOut,
  R3Language,
  RecoveryCodesOut,
  ShopSummaryOut,
  StatusMessageOut,
  UserOut,
} from '../types/auth';

export class AuthApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'AuthApiError';
    this.status = status;
    this.detail = detail;
  }
}

export function validateIndianMobileInput(raw: string): {
  valid: boolean;
  normalized: string;
  error: string | null;
} {
  let digits = raw.trim().replace(/[\s\-().]+/g, '');
  if (digits.startsWith('+')) {
    digits = digits.slice(1);
  }
  if (digits.startsWith('91') && digits.length === 12) {
    digits = digits.slice(2);
  } else if (digits.startsWith('0') && digits.length === 11) {
    digits = digits.slice(1);
  }
  if (!/^[6-9]\d{9}$/.test(digits)) {
    return {
      valid: false,
      normalized: '',
      error: 'Enter a valid 10-digit Indian mobile number starting with 6, 7, 8, or 9.',
    };
  }
  return { valid: true, normalized: `+91${digits}`, error: null };
}

export function normalizePasswordInput(raw: string): string {
  return typeof raw.normalize === 'function' ? raw.normalize('NFKC') : raw;
}

export function getUnicodeCodePointLength(text: string): number {
  return Array.from(normalizePasswordInput(text)).length;
}

export function validatePasswordInput(
  password: string,
  confirmPassword?: string,
): { valid: boolean; code: string | null } {
  const norm = normalizePasswordInput(password);
  const cpLen = Array.from(norm).length;
  if (cpLen < 15) {
    return { valid: false, code: 'PASSWORD_TOO_SHORT' };
  }
  if (cpLen > 128) {
    return { valid: false, code: 'PASSWORD_TOO_LONG' };
  }
  if (confirmPassword !== undefined && norm !== normalizePasswordInput(confirmPassword)) {
    return { valid: false, code: 'PASSWORD_CONFIRMATION_MISMATCH' };
  }
  return { valid: true, code: null };
}

async function authRequest<T>(
  path: string,
  init?: RequestInit,
  accessToken?: string | null,
): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(init?.headers as Record<string, string> | undefined),
  };
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }

  const response = await fetch(path, {
    credentials: 'include',
    ...init,
    headers,
  });

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const data = (await response.json()) as { detail?: unknown };
      if (typeof data?.detail === 'string') {
        detail = data.detail;
      } else if (Array.isArray(data?.detail)) {
        detail = data.detail
          .map((item) =>
            typeof item === 'object' && item && 'msg' in item
              ? String((item as { msg: unknown }).msg)
              : JSON.stringify(item),
          )
          .join('; ');
      }
    } catch {
      // Ignore non-JSON bodies
    }
    throw new AuthApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

let inflightRefreshPromise: Promise<AuthSessionOut> | null = null;

async function runLockedRefresh(): Promise<AuthSessionOut> {
  const execute = () => authRequest<AuthSessionOut>('/api/auth/refresh', { method: 'POST' });
  if (
    typeof navigator !== 'undefined' &&
    navigator.locks &&
    typeof navigator.locks.request === 'function'
  ) {
    return navigator.locks.request('voicekhata_refresh_lock', execute);
  }
  return execute();
}

export const authApi = {
  requestRegistrationOtp(payload: {
    shop_name: string;
    location: string;
    phone: string;
    preferred_language: R3Language;
    terms_accepted: boolean;
  }): Promise<OtpRequestOut> {
    return authRequest<OtpRequestOut>('/api/auth/register/request-otp', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  verifyRegistrationOtp(payload: {
    challenge_id: number;
    phone: string;
    otp: string;
  }): Promise<AuthSessionOut> {
    return authRequest<AuthSessionOut>('/api/auth/register/verify-otp', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  requestLoginOtp(phone: string): Promise<OtpRequestOut> {
    return authRequest<OtpRequestOut>('/api/auth/login/request-otp', {
      method: 'POST',
      body: JSON.stringify({ phone }),
    });
  },

  verifyLoginOtp(payload: {
    challenge_id: number;
    phone: string;
    otp: string;
  }): Promise<AuthSessionOut> {
    return authRequest<AuthSessionOut>('/api/auth/login/verify-otp', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  requestJoinOtp(phone: string): Promise<OtpRequestOut> {
    return authRequest<OtpRequestOut>('/api/auth/join/request-otp', {
      method: 'POST',
      body: JSON.stringify({ phone }),
    });
  },

  verifyJoinOtp(payload: {
    challenge_id: number;
    phone: string;
    otp: string;
  }): Promise<AuthSessionOut> {
    return authRequest<AuthSessionOut>('/api/auth/join/verify-otp', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  refreshSession(): Promise<AuthSessionOut> {
    if (!inflightRefreshPromise) {
      inflightRefreshPromise = runLockedRefresh().finally(() => {
        inflightRefreshPromise = null;
      });
    }
    return inflightRefreshPromise;
  },

  logout(): Promise<{ ok: boolean }> {
    return authRequest<{ ok: boolean }>('/api/auth/logout', { method: 'POST' });
  },

  getMe(accessToken: string): Promise<UserOut> {
    return authRequest<UserOut>('/api/auth/me', undefined, accessToken);
  },

  getShops(accessToken: string): Promise<ShopSummaryOut[]> {
    return authRequest<ShopSummaryOut[]>('/api/auth/shops', undefined, accessToken);
  },

  selectShop(shopId: number, accessToken: string): Promise<AuthSessionOut> {
    return authRequest<AuthSessionOut>(
      '/api/auth/select-shop',
      {
        method: 'POST',
        body: JSON.stringify({ shop_id: shopId }),
      },
      accessToken,
    );
  },

  getR3ShopSummary(accessToken: string): Promise<EmptyShopSummaryOut> {
    return authRequest<EmptyShopSummaryOut>('/api/r3/shop/summary', undefined, accessToken);
  },

  getCapabilities(): Promise<AuthCapabilitiesOut> {
    return authRequest<AuthCapabilitiesOut>('/api/auth/capabilities');
  },

  registerWithPassword(payload: {
    shop_name: string;
    location: string;
    phone: string;
    password: string;
    confirm_password: string;
    preferred_language: R3Language;
    registration_code: string;
    terms_accepted: boolean;
  }): Promise<AuthSessionOut> {
    return authRequest<AuthSessionOut>('/api/auth/register/password', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  joinWithPassword(payload: {
    phone: string;
    password: string;
    confirm_password: string;
    preferred_language: R3Language;
    invitation_id: number;
    invitation_secret: string;
    terms_accepted: boolean;
  }): Promise<AuthSessionOut> {
    return authRequest<AuthSessionOut>('/api/auth/join/password', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  loginWithPassword(payload: { phone: string; password: string }): Promise<AuthSessionOut> {
    return authRequest<AuthSessionOut>('/api/auth/login/password', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  changePassword(
    accessToken: string,
    payload: {
      current_password: string;
      new_password: string;
      confirm_password: string;
    },
  ): Promise<StatusMessageOut> {
    return authRequest<StatusMessageOut>(
      '/api/auth/password/change',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
      accessToken,
    );
  },

  regenerateRecoveryCodes(accessToken: string, current_password: string): Promise<RecoveryCodesOut> {
    return authRequest<RecoveryCodesOut>(
      '/api/auth/recovery-codes/regenerate',
      {
        method: 'POST',
        body: JSON.stringify({ current_password }),
      },
      accessToken,
    );
  },

  recoverPassword(payload: {
    phone: string;
    recovery_code: string;
    new_password: string;
    confirm_password: string;
  }): Promise<StatusMessageOut> {
    return authRequest<StatusMessageOut>('/api/auth/password/recover', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
};
