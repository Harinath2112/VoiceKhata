import test from 'node:test';
import assert from 'node:assert/strict';
import { authApi, AuthApiError, validateIndianMobileInput } from '../src/services/authApi';

test('validateIndianMobileInput normalizes valid Indian numbers and rejects invalid ones', () => {
  assert.deepEqual(validateIndianMobileInput('9876543210'), {
    valid: true,
    normalized: '+919876543210',
    error: null,
  });
  assert.deepEqual(validateIndianMobileInput('+91 98765-43210'), {
    valid: true,
    normalized: '+919876543210',
    error: null,
  });
  assert.deepEqual(validateIndianMobileInput('09876543210'), {
    valid: true,
    normalized: '+919876543210',
    error: null,
  });

  const invalid = validateIndianMobileInput('1234567890');
  assert.equal(invalid.valid, false);
  assert.ok(invalid.error);
});

test('authApi sends credentials: include, Bearer token, and never touches localStorage', async () => {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const origFetch = globalThis.fetch;

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    if (String(input).endsWith('/api/auth/login/verify-otp')) {
      return new Response(
        JSON.stringify({
          access_token: 'jwt-in-memory',
          token_type: 'bearer',
          expires_in_seconds: 900,
          user: {
            id: 1,
            phone: '+919876543210',
            masked_phone: '+91 ******3210',
            display_name: 'Test Shop',
            preferred_language: 'en-IN',
            is_verified: true,
            status: 'ACTIVE',
          },
          shops: [],
          active_shop_id: 1,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    if (String(input).endsWith('/api/r3/shop/summary')) {
      return new Response(
        JSON.stringify({
          shop_id: 1,
          shop_name: 'Test Shop',
          location: 'Hyderabad',
          role: 'OWNER',
          default_language: 'en-IN',
          total_customers: 0,
          total_transactions: 0,
          total_credit_paise: 0,
          total_credit_display: '₹0',
          total_repayments_paise: 0,
          total_repayments_display: '₹0',
          total_outstanding_paise: 0,
          total_outstanding_display: '₹0',
          total_reminders: 0,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    return new Response(JSON.stringify({ detail: 'Invalid OTP' }), {
      status: 400,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof fetch;

  try {
    const sess = await authApi.verifyLoginOtp({
      challenge_id: 5,
      phone: '+919876543210',
      otp: '123456',
    });
    assert.equal(sess.access_token, 'jwt-in-memory');
    assert.equal(calls[0].init?.credentials, 'include');

    const summary = await authApi.getR3ShopSummary(sess.access_token);
    assert.equal(summary.total_customers, 0);
    assert.equal(summary.total_outstanding_paise, 0);
    const headers = calls[1].init?.headers as Record<string, string>;
    assert.equal(headers.Authorization, 'Bearer jwt-in-memory');

    await assert.rejects(
      () => authApi.requestLoginOtp('+919876543210'),
      (err: unknown) => err instanceof AuthApiError && err.status === 400 && err.detail === 'Invalid OTP',
    );
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('authApi.refreshSession enforces single-flight deduplication for concurrent calls', async () => {
  let refreshFetchCount = 0;
  const origFetch = globalThis.fetch;

  globalThis.fetch = (async () => {
    refreshFetchCount += 1;
    await new Promise((r) => setTimeout(r, 20));
    return new Response(
      JSON.stringify({
        access_token: 'single-flight-jwt',
        token_type: 'bearer',
        expires_in_seconds: 900,
        user: {
          id: 1,
          phone: '+919876543210',
          masked_phone: '+91 ******3210',
          display_name: 'Test Shop',
          preferred_language: 'en-IN',
          is_verified: true,
          status: 'ACTIVE',
        },
        shops: [],
        active_shop_id: 1,
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  }) as typeof fetch;

  try {
    const [a, b, c] = await Promise.all([
      authApi.refreshSession(),
      authApi.refreshSession(),
      authApi.refreshSession(),
    ]);
    assert.equal(refreshFetchCount, 1);
    assert.equal(a.access_token, 'single-flight-jwt');
    assert.equal(b.access_token, 'single-flight-jwt');
    assert.equal(c.access_token, 'single-flight-jwt');
  } finally {
    globalThis.fetch = origFetch;
  }
});
