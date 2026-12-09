import type {
  AuthSessionOut,
  EmptyShopSummaryOut,
  OtpRequestOut,
  R3Language,
  ShopSummaryOut,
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
};
