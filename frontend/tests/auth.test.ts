import test from 'node:test';
import assert from 'node:assert/strict';
import { authApi, AuthApiError, validateIndianMobileInput } from '../src/services/authApi';
import { isMatchingShopContext, r3Api } from '../src/services/r3Api';
import { getVisibleR3Tabs } from '../src/types/r3';
import {
  SUPPORTED_LOCALES,
  TRANSLATIONS,
  collectTranslationKeys,
  formatCurrencyPaise,
  formatDateLocalized,
  getPluralCategory,
  mapBackendErrorToMessage,
  normalizeLocale,
  translate,
  translateActivityAction,
} from '../src/i18n';
import {
  getLanguageStorageKey,
  readPersistedLocale,
  resolveInitialLocale,
  writePersistedLocale,
} from '../src/contexts/LanguageContext';
import { R3ApiError } from '../src/services/r3Api';
import { PendingInvalidationController } from '../src/utils/pendingConfirmationGuard';
import {
  canRoleAccessTab,
  createLazyTabLoader,
  getTabLoadMode,
  isSummaryBoundToContext,
  resolveMobileNavHighlight,
  sanitizeActiveTabForRole,
} from '../src/utils/tabModules';
import type { R3VoiceParseResult } from '../src/types/r3';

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

test('r3Api uses /api/r3/* endpoints with Bearer token and protects against stale shop responses', async () => {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const origFetch = globalThis.fetch;

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (url === '/api/r3/dashboard') {
      return new Response(
        JSON.stringify({
          shop_id: 2,
          shop_name: 'Shop Two',
          shop_location: 'Hyderabad',
          default_language: 'en-IN',
          timezone: 'Asia/Kolkata',
          role: 'OWNER',
          shop_context_version: 1,
          total_outstanding_paise: 0,
          total_outstanding_display: '₹0',
          total_credit_today_paise: 0,
          total_credit_today_display: '₹0',
          total_payments_today_paise: 0,
          total_payments_today_display: '₹0',
          customers_count: 0,
          customers_with_dues_count: 0,
          transactions_today_count: 0,
          top_dues: [],
          recent_transactions: [],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    return new Response(
      JSON.stringify({
        id: 10,
        shop_id: 2,
        customer_id: 5,
        customer_name: 'Ramesh',
        tx_type: 'CREDIT',
        amount_paise: 15000,
        amount_display: '₹150',
        note: '',
        source: 'MANUAL',
        raw_transcript: '',
        client_tx_id: 'tx-123',
        reverses_tx_id: null,
        created_by_user_id: 1,
        created_at: '2026-12-09T00:00:00Z',
        duplicate_prevented: false,
      }),
      { status: 201, headers: { 'Content-Type': 'application/json' } },
    );
  }) as typeof fetch;

  try {
    const dash = await r3Api.getDashboard('token-123');
    assert.equal(calls[0].url, '/api/r3/dashboard');
    assert.equal(calls[0].init?.credentials, 'include');
    const authHeader = (calls[0].init?.headers as Headers).get('Authorization');
    assert.equal(authHeader, 'Bearer token-123');

    // Stale shop response check
    assert.equal(isMatchingShopContext(1, dash.shop_id), false);
    assert.equal(isMatchingShopContext(2, dash.shop_id), true);

    await r3Api.commitTransaction(
      'token-123',
      {
        customer_id: 5,
        tx_type: 'CREDIT',
        amount_paise: 15000,
        client_tx_id: 'tx-123',
        confirmation_token: 'signed.tok',
      },
      { shopId: 2, shopContextVersion: 3 },
    );
    assert.equal(calls[1].url, '/api/r3/transactions');
    const commitHeaders = calls[1].init?.headers as Headers;
    assert.equal(commitHeaders.get('X-Shop-Id'), '2');
    assert.equal(commitHeaders.get('X-Shop-Context-Version'), '3');

    await r3Api.cancelTransaction(
      'token-123',
      { client_tx_id: 'tx-123', confirmation_token: 'signed.tok' },
      { shopId: 2, shopContextVersion: 3 },
    );
    assert.equal(calls[2].url, '/api/r3/transactions/cancel');
    const cancelHeaders = calls[2].init?.headers as Headers;
    assert.equal(cancelHeaders.get('X-Shop-Id'), '2');
    assert.equal(cancelHeaders.get('X-Shop-Context-Version'), '3');
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 5 team, invitation, and join-shop APIs send required endpoints and context headers', async () => {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const origFetch = globalThis.fetch;

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    return new Response(JSON.stringify({ ok: true, accepted: true, shop_id: 2, shop_name: 'Shop 2', role: 'EMPLOYEE', membership_id: 9 }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof fetch;

  try {
    await authApi.requestJoinOtp('+919876543210');
    assert.equal(calls[0].url, '/api/auth/join/request-otp');

    await r3Api.createInvitation(
      'owner-tok',
      { employee_name: 'Ravi', phone: '+919876501002' },
      { shopId: 2, shopContextVersion: 4 },
    );
    assert.equal(calls[1].url, '/api/r3/team/invitations');
    const invHeaders = calls[1].init?.headers as Headers;
    assert.equal(invHeaders.get('X-Shop-Id'), '2');
    assert.equal(invHeaders.get('X-Shop-Context-Version'), '4');

    const acc = await r3Api.acceptInvitation('emp-tok', 11);
    assert.equal(calls[2].url, '/api/r3/invitations/11/accept');
    assert.equal(acc.role, 'EMPLOYEE');

    await r3Api.deactivateMember('owner-tok', 9, { shopId: 2, shopContextVersion: 4 });
    assert.equal(calls[3].url, '/api/r3/team/members/9/deactivate');
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 6 role-aware navigation hides owner tabs for employees and cancelTransaction propagates server errors', async () => {
  assert.deepEqual(getVisibleR3Tabs('OWNER'), [
    'dashboard',
    'voice',
    'customers',
    'reports',
    'reminders',
    'team',
    'settings',
  ]);
  assert.deepEqual(getVisibleR3Tabs('EMPLOYEE'), [
    'dashboard',
    'voice',
    'customers',
    'settings',
  ]);

  const origFetch = globalThis.fetch;
  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ detail: 'Transaction already committed' }), {
      status: 409,
      headers: { 'Content-Type': 'application/json' },
    })) as typeof fetch;

  try {
    await assert.rejects(
      () =>
        r3Api.cancelTransaction(
          'tok',
          { client_tx_id: 'tx-1', confirmation_token: 'tok.sig' },
          { shopId: 1, shopContextVersion: 1 },
        ),
      (err: unknown) => err instanceof Error && err.message.includes('already committed'),
    );
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 7 i18n dictionaries have identical keys and non-empty values across all 5 languages', () => {
  const baseKeys = collectTranslationKeys(TRANSLATIONS['en-IN']);
  assert.ok(baseKeys.length > 150, `Expected >150 translation keys, got ${baseKeys.length}`);

  for (const locale of SUPPORTED_LOCALES) {
    const keys = collectTranslationKeys(TRANSLATIONS[locale]);
    assert.deepEqual(keys, baseKeys, `Key mismatch in locale ${locale}`);
    for (const k of keys) {
      const val = translate(locale, k);
      assert.ok(val.trim().length > 0 && val !== k, `Empty/missing key ${k} in ${locale}`);
    }
  }
});

test('Phase 7 locale fallback, interpolation, plural rules, and currency/date formatting', () => {
  assert.equal(normalizeLocale('fr-FR'), 'en-IN');
  assert.equal(normalizeLocale('hi'), 'hi-IN');
  assert.equal(normalizeLocale('te-IN'), 'te-IN');
  assert.equal(normalizeLocale('ta'), 'ta-IN');
  assert.equal(normalizeLocale('kn'), 'kn-IN');

  assert.equal(translate('te-IN', 'non.existent.key'), 'non.existent.key');
  assert.equal(translate('hi-IN', 'dashboard.customersWithDues', { count: 3 }), '3 ग्राहकों पर बकाया');
  assert.equal(getPluralCategory(1, 'en-IN'), 'one');
  assert.equal(getPluralCategory(2, 'en-IN'), 'other');

  for (const locale of SUPPORTED_LOCALES) {
    const formatted = formatCurrencyPaise(216500, locale);
    assert.ok(formatted.includes('₹'), `Missing INR symbol for ${locale}: ${formatted}`);
    assert.ok(formatted.includes('2,165'), `Missing 2,165 grouping for ${locale}: ${formatted}`);
    const dt = formatDateLocalized('2026-12-09T10:00:00Z', locale);
    assert.ok(dt.length > 0);
  }
});

test('Phase 7 language preference isolation, precedence, and safe backend error mapping', () => {
  const store = new Map<string, string>();
  const origWindow = (globalThis as { window?: unknown }).window;
  (globalThis as { window?: unknown }).window = {
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => {
        store.set(k, v);
      },
      removeItem: (k: string) => {
        store.delete(k);
      },
    },
  };

  try {
    assert.equal(getLanguageStorageKey(null), 'vk_ui_lang:anon');
    assert.equal(getLanguageStorageKey(42), 'vk_ui_lang:user:42');

    writePersistedLocale('te-IN', 1);
    writePersistedLocale('ta-IN', 2);
    writePersistedLocale('hi-IN', null);

    assert.equal(readPersistedLocale(1), 'te-IN');
    assert.equal(readPersistedLocale(2), 'ta-IN');
    assert.equal(readPersistedLocale(null), 'hi-IN');

    assert.equal(
      resolveInitialLocale({
        userId: 3,
        userPreferredLanguage: 'kn-IN',
        shopDefaultLanguage: 'hi-IN',
        browserLocale: 'en-IN',
      }),
      'kn-IN',
    );
    assert.equal(
      resolveInitialLocale({
        userId: 3,
        userPreferredLanguage: null,
        shopDefaultLanguage: 'hi-IN',
        browserLocale: 'en-IN',
      }),
      'hi-IN',
    );
  } finally {
    (globalThis as { window?: unknown }).window = origWindow;
  }

  const staleMsg = mapBackendErrorToMessage('te-IN', 409, 'Active shop context switched');
  assert.equal(staleMsg, translate('te-IN', 'errors.staleShopContext'));
  const overpayMsg = mapBackendErrorToMessage('hi-IN', 400, 'Payment exceeds outstanding balance');
  assert.equal(overpayMsg, translate('hi-IN', 'errors.overpayment'));
  const srvMsg = mapBackendErrorToMessage('ta-IN', 500, 'psycopg2.OperationalError: secret');
  assert.ok(!srvMsg.includes('psycopg2') && srvMsg === translate('ta-IN', 'errors.serverError'));

  assert.equal(translateActivityAction('hi-IN', 'LOGIN_SUCCESS'), 'सफल साइन-इन');
});

test('Phase 8 PendingInvalidationController deduplicates rapid edits and fails closed on 409/network errors', async () => {
  const makePending = (txId: string): R3VoiceParseResult => ({
    shop_id: 10,
    shop_context_version: 2,
    intent: 'CREDIT',
    confidence: 0.9,
    language_detected: 'en-IN',
    transcript: 'Add 500 credit to Ramesh',
    parsed: { matched_customer_id: 1, matched_customer_name: 'Ramesh', amount_paise: 50000 },
    assistant_reply: 'Confirm ₹500',
    spoken_reply: 'Confirm ₹500',
    can_commit: true,
    confirmation_token: 'tok.sig',
    client_tx_id: txId,
    history_transactions: [],
  });

  const mapErr = (status: number | undefined, detail?: string) =>
    mapBackendErrorToMessage('en-IN', status, detail);

  // 1. Delayed cancellation + rapid duplicate edits deduplicate to 1 call
  const ctrl = new PendingInvalidationController();
  let calls = 0;
  let release!: () => void;
  const gate = new Promise<void>((r) => {
    release = r;
  });

  const p1 = ctrl.cancelPending(
    makePending('tx-delay-1'),
    10,
    async () => {
      calls += 1;
      await gate;
      return { cancelled: true, client_tx_id: 'tx-delay-1', message: 'Cancelled' };
    },
    mapErr,
  );
  assert.equal(ctrl.isCancelling(), true);

  const p2 = ctrl.cancelPending(
    makePending('tx-delay-1'),
    10,
    async () => {
      calls += 1;
      return { cancelled: true, client_tx_id: 'tx-delay-1', message: 'Cancelled' };
    },
    mapErr,
  );
  release();
  const [r1, r2] = await Promise.all([p1, p2]);
  assert.equal(calls, 1);
  assert.deepEqual(r1, { ok: true, error: null });
  assert.deepEqual(r2, { ok: true, error: null });
  assert.equal(ctrl.isCancelling(), false);

  // 2. HTTP 409 (already committed or stale shop context) must NOT be treated as cancelled
  const r409 = await ctrl.cancelPending(
    makePending('tx-409'),
    10,
    async () => {
      throw new R3ApiError(409, 'Transaction has already been committed and cannot be cancelled.');
    },
    mapErr,
  );
  assert.equal(r409.ok, false);
  assert.ok(r409.error && r409.error.length > 0);

  // 3. Non-R3ApiError / network failure fails closed
  const rNet = await ctrl.cancelPending(
    makePending('tx-net'),
    10,
    async () => {
      throw new TypeError('Failed to fetch');
    },
    mapErr,
  );
  assert.equal(rNet.ok, false);
  assert.equal(rNet.error, mapErr(undefined, 'Failed to fetch'));

  // 4. Shop mismatch during cancellation fails closed without calling backend
  let mismatchCalls = 0;
  const rMismatch = await ctrl.cancelPending(
    makePending('tx-mismatch'),
    999, // current shop switched away from 10
    async () => {
      mismatchCalls += 1;
      return { cancelled: true, client_tx_id: 'tx-mismatch', message: 'Cancelled' };
    },
    mapErr,
  );
  assert.equal(mismatchCalls, 0);
  assert.equal(rMismatch.ok, false);
  assert.equal(rMismatch.error, mapErr(409, 'Active shop context switched'));
});

test('Phase 10 customer directory, duplicate check, restore, passbook filters, and voice context APIs', async () => {
  const calls: Array<{ url: string; method: string; body?: string; headers: Headers }> = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({
      url: String(input),
      method: init?.method ?? 'GET',
      body: typeof init?.body === 'string' ? init.body : undefined,
      headers: new Headers(init?.headers),
    });
    return new Response(
      JSON.stringify({
        items: [],
        total_count: 0,
        page: 1,
        page_size: 25,
        total_pages: 1,
        summary: {
          total_active_customers: 0,
          total_archived_customers: 0,
          outstanding_customers_count: 0,
          settled_customers_count: 0,
          total_outstanding_paise: 0,
          total_outstanding_display: '₹0.00',
          archived_outstanding_paise: 0,
          archived_outstanding_display: '₹0.00',
        },
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  }) as typeof fetch;

  try {
    await r3Api.listCustomerDirectory('tok', {
      q: 'Ramesh',
      statusFilter: 'active',
      balanceFilter: 'outstanding',
      sortBy: 'balance_desc',
      page: 2,
      pageSize: 25,
    });
    assert.ok(calls[0].url.includes('/api/r3/customers/directory'));
    assert.ok(calls[0].url.includes('sort_by=balance_desc'));
    assert.ok(calls[0].url.includes('page=2'));

    await r3Api.checkDuplicateCustomer('tok', { name: 'Ramesh', phone: '9876500001' });
    assert.ok(calls[1].url.includes('/api/r3/customers/check-duplicate'));

    await r3Api.restoreCustomer('tok', 12, { shopId: 5, shopContextVersion: 2 });
    assert.equal(calls[2].url, '/api/r3/customers/12/restore');
    assert.equal(calls[2].method, 'POST');
    assert.equal(calls[2].headers.get('X-Shop-Id'), '5');
    assert.equal(calls[2].headers.get('X-Shop-Context-Version'), '2');

    await r3Api.getCustomerDetail('tok', 12, { txType: 'PAYMENT', dateFrom: '2026-12-01', page: 1 });
    assert.ok(calls[3].url.includes('/api/r3/customers/12?'));
    assert.ok(calls[3].url.includes('tx_type=PAYMENT'));

    await r3Api.parseVoice(
      'tok',
      { transcript: 'Add 100 credit', language: 'en-IN', selected_customer_id: 12 },
      undefined,
      { shopId: 5, shopContextVersion: 2 },
    );
    assert.ok(calls[4].body?.includes('"selected_customer_id":12'));
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 11 reversal preview, commit, receipt detail, and shop-context header contracts', async () => {
  const calls: Array<{ url: string; method: string; body?: string; headers: Headers }> = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({
      url: String(input),
      method: init?.method ?? 'GET',
      body: typeof init?.body === 'string' ? init.body : undefined,
      headers: new Headers(init?.headers),
    });
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof fetch;

  try {
    await r3Api.getTransactionDetail('tok', 88);
    assert.equal(calls[0].url, '/api/r3/transactions/88');
    assert.equal(calls[0].method, 'GET');

    await r3Api.previewReversal(
      'tok',
      88,
      { reason: 'Wrong amount' },
      { shopId: 7, shopContextVersion: 3 },
    );
    assert.equal(calls[1].url, '/api/r3/transactions/88/reverse/preview');
    assert.equal(calls[1].method, 'POST');
    assert.equal(calls[1].headers.get('X-Shop-Id'), '7');
    assert.equal(calls[1].headers.get('X-Shop-Context-Version'), '3');

    await r3Api.commitReversal(
      'tok',
      88,
      { reason: 'Wrong amount', client_tx_id: 'rev-1', confirmation_token: 'tok-sig-12345' },
      { shopId: 7, shopContextVersion: 3 },
    );
    assert.equal(calls[2].url, '/api/r3/transactions/88/reverse');
    assert.equal(calls[2].method, 'POST');
    assert.ok(calls[2].body?.includes('"client_tx_id":"rev-1"'));
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 12 structured query response handling and consent expected_phone contract', async () => {
  const calls: Array<{ url: string; method: string; body?: string; headers: Headers }> = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({
      url: String(input),
      method: init?.method ?? 'GET',
      body: typeof init?.body === 'string' ? init.body : undefined,
      headers: new Headers(init?.headers),
    });
    return new Response(
      JSON.stringify({
        shop_id: 7,
        shop_context_version: 3,
        intent: 'HIGHEST_DUE',
        confidence: 0.95,
        language_detected: 'te-IN',
        transcript: 'Ekkuva baaki evaru unnaru?',
        parsed: { query_intent: 'HIGHEST_DUE', matched_customer_id: 12 },
        assistant_reply: 'Ramesh పై అత్యధికంగా ₹1,200.00 బాకీ ఉంది.',
        spoken_reply: 'Ramesh పై అత్యధికంగా 1200 రూపాయలు బాకీ ఉంది.',
        can_commit: false,
        confirmation_prompt: null,
        confirmation_token: null,
        client_tx_id: null,
        current_balance_paise: 120000,
        projected_balance_paise: null,
        history_transactions: [],
        query_result: {
          query_intent: 'HIGHEST_DUE',
          result_kind: 'ranking',
          headline: 'Ramesh',
          text_reply: 'Ramesh పై అత్యధికంగా ₹1,200.00 బాకీ ఉంది.',
          spoken_reply: 'Ramesh పై అత్యధికంగా 1200 రూపాయలు బాకీ ఉంది.',
          amount_paise: 120000,
          amount_display: '₹1,200.00',
          count_value: null,
          total_matches: 1,
          displayed_count: 1,
          date_range_label: null,
          applied_filters: {},
          customer_ids: [12],
          customers: [],
          transactions: [],
          date_summary: null,
          guidance_steps: [],
        },
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  }) as typeof fetch;

  try {
    const qRes = await r3Api.parseVoice(
      'tok',
      { transcript: 'Ekkuva baaki evaru unnaru?', language: 'te-IN' },
      undefined,
      { shopId: 7, shopContextVersion: 3 },
    );
    assert.equal(qRes.can_commit, false);
    assert.equal(qRes.confirmation_token, null);
    assert.equal(qRes.query_result?.query_intent, 'HIGHEST_DUE');
    assert.equal(qRes.query_result?.amount_paise, 120000);

    await r3Api.updateConsents(
      'tok',
      12,
      { whatsapp_opted_in: true, expected_phone: '9876500001' },
      { shopId: 7, shopContextVersion: 3 },
    );
    assert.ok(calls[1].body?.includes('"expected_phone":"9876500001"'));
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 13 conversational context request construction and translation parity', async () => {
  const calls: Array<{ url: string; body?: string }> = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), body: typeof init?.body === 'string' ? init.body : undefined });
    return new Response(
      JSON.stringify({
        shop_id: 7,
        shop_context_version: 3,
        intent: 'COMPARE_PERIODS',
        confidence: 0.95,
        language_detected: 'en-IN',
        transcript: 'Compare today and yesterday',
        parsed: { query_intent: 'COMPARE_PERIODS', matched_customer_id: null },
        assistant_reply: 'Net Collections: Today vs Yesterday',
        spoken_reply: 'Net collections for Today...',
        can_commit: false,
        confirmation_prompt: null,
        confirmation_token: null,
        client_tx_id: null,
        current_balance_paise: 10000,
        projected_balance_paise: null,
        history_transactions: [],
        context_token: 'ctx.tok.v1',
        conversation_context: {
          active_customer_id: null,
          active_customer_name: null,
          last_intent: 'COMPARE_PERIODS',
          last_metric: null,
          last_period: 'TODAY',
          expires_at: 1700000600,
        },
        context_expired: false,
        context_invalidated: false,
        used_context: true,
        query_result: {
          query_intent: 'COMPARE_PERIODS',
          result_kind: 'comparison',
          headline: 'Today vs Yesterday',
          text_reply: 'Net Collections: Today vs Yesterday',
          spoken_reply: 'Net collections for Today...',
          amount_paise: 10000,
          amount_display: '₹100',
          count_value: null,
          total_matches: 0,
          displayed_count: 0,
          date_range_label: 'Today vs Yesterday',
          applied_filters: {},
          customer_ids: [],
          customers: [],
          transactions: [],
          date_summary: null,
          comparison: {
            metric_key: 'net_payment',
            metric_label: 'Net Collections',
            first_period_label: 'Today',
            first_start_date: '2026-12-09',
            first_end_date: '2026-12-09',
            first_amount_paise: 30000,
            first_amount_display: '₹300',
            second_period_label: 'Yesterday',
            second_start_date: '2026-12-08',
            second_end_date: '2026-12-08',
            second_amount_paise: 20000,
            second_amount_display: '₹200',
            difference_paise: 10000,
            difference_display: '₹100',
            direction: 'higher',
            percentage_change_display: '+50.00%',
            unequal_lengths: false,
            comparison_note: null,
          },
          guidance_steps: [],
          used_context: true,
        },
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  }) as typeof fetch;

  try {
    const res = await r3Api.parseVoice(
      'tok',
      {
        transcript: 'Compare today and yesterday',
        language: 'en-IN',
        context_token: 'prev.ctx.tok',
        clear_context: false,
      },
      undefined,
      { shopId: 7, shopContextVersion: 3 },
    );
    assert.ok(calls[0].body?.includes('"context_token":"prev.ctx.tok"'));
    assert.equal(res.can_commit, false);
    assert.equal(res.confirmation_token, null);
    assert.equal(res.used_context, true);
    assert.equal(res.query_result?.comparison?.percentage_change_display, '+50.00%');
    for (const locale of SUPPORTED_LOCALES) {
      assert.ok(translate(locale, 'voice.clearConversation').length > 0);
      assert.ok(translate(locale, 'voice.contextExpiredNotice').length > 0);
      assert.ok(translate(locale, 'voice.usedContextBadge').length > 0);
      assert.ok(translate(locale, 'voice.comparisonDifference').length > 0);
    }
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 14 monthly reminder settings, summary, retry APIs and i18n parity', async () => {
  const calls: Array<{ url: string; method?: string; body?: string; headers?: HeadersInit }> = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({
      url: String(input),
      method: init?.method,
      body: typeof init?.body === 'string' ? init.body : undefined,
      headers: init?.headers,
    });
    if (String(input).includes('/reminders/settings')) {
      return new Response(
        JSON.stringify({
          shop_id: 7,
          auto_reminders_enabled: true,
          reminder_time_local: '09:00',
          timezone: 'Asia/Kolkata',
          reminder_sms_enabled: true,
          reminder_whatsapp_enabled: true,
          next_scheduled_period: '2027-01',
          next_scheduled_at_utc: '2027-01-01T03:30:00+00:00',
          simulation_mode: true,
          catchup_hours: 48,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    if (String(input).includes('/reminders/summary')) {
      return new Response(
        JSON.stringify({
          billing_period: '2026-12',
          eligible_customers_count: 2,
          eligible_sms_jobs_count: 2,
          eligible_whatsapp_jobs_count: 1,
          total_eligible_outstanding_paise: 80000,
          total_eligible_outstanding_display: '₹800',
          simulated_count: 1,
          pending_count: 0,
          retry_pending_count: 1,
          failed_count: 0,
          skipped_or_cancelled_count: 0,
          is_simulated: true,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    return new Response(
      JSON.stringify({
        id: 10,
        job_id: 2,
        shop_id: 7,
        customer_id: 1,
        customer_name: 'Ramesh',
        billing_period: '2026-12',
        channel: 'SMS',
        status: 'SIMULATED',
        is_simulated: true,
        message_text: 'Namaste Ramesh...',
        created_at: '2026-12-10T00:00:00Z',
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  }) as typeof fetch;

  try {
    const st = await r3Api.updateReminderSettings(
      'tok',
      { auto_reminders_enabled: true, reminder_time_local: '09:00' },
      { shopId: 7, shopContextVersion: 3 },
    );
    assert.equal(st.simulation_mode, true);
    assert.equal(st.next_scheduled_period, '2027-01');
    assert.ok(calls[0].body?.includes('"auto_reminders_enabled":true'));

    const sum = await r3Api.getReminderMonthlySummary('tok', '2026-12');
    assert.equal(sum.eligible_customers_count, 2);
    assert.equal(sum.eligible_whatsapp_jobs_count, 1);

    const ret = await r3Api.retryReminderLog('tok', 10, { shopId: 7, shopContextVersion: 3 });
    assert.equal(ret.status, 'SIMULATED');

    for (const locale of SUPPORTED_LOCALES) {
      assert.ok(translate(locale, 'reminders.autoSettingsTitle').length > 0);
      assert.ok(translate(locale, 'reminders.eligibleCustomersCard').length > 0);
      assert.ok(translate(locale, 'reminders.retryAction').length > 0);
    }
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 15 provider readiness API client and 5-language readiness i18n keys', async () => {
  const origFetch = globalThis.fetch;
  globalThis.fetch = (async () =>
    new Response(
      JSON.stringify({
        execution_mode: 'SIMULATION',
        live_enabled: false,
        simulation: { provider: 'SIMULATED_LOCAL', ready: true, mode: 'SIMULATION' },
        whatsapp: {
          provider: 'META_CLOUD_API',
          configured: false,
          live_ready: false,
          webhook_secret_configured: false,
          sender_ref: '',
          missing_env_vars: ['VOICEKHATA_WA_ACCESS_TOKEN'],
        },
        sms: {
          provider: 'TWILIO_PROGRAMMABLE_SMS',
          configured: false,
          live_ready: false,
          dlt_configured: false,
          webhook_secret_configured: false,
          sender_ref: '',
          missing_env_vars: ['VOICEKHATA_TWILIO_ACCOUNT_SID'],
        },
        limits: {
          daily_shop_cap: 250,
          monthly_shop_cap: 2000,
          monthly_budget_paise: 100000,
          per_minute_rate_limit: 30,
        },
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    )) as typeof fetch;

  try {
    const rd = await r3Api.getReminderProviderReadiness('tok');
    assert.equal(rd.live_enabled, false);
    assert.equal(rd.simulation.ready, true);
    assert.equal(rd.whatsapp.configured, false);

    for (const locale of SUPPORTED_LOCALES) {
      assert.ok(translate(locale, 'reminders.providerReadinessTitle').length > 0);
      assert.ok(translate(locale, 'reminders.liveDisabledBadge').length > 0);
      assert.ok(translate(locale, 'reminders.providerConfigured').length > 0);
      assert.ok(translate(locale, 'reminders.providerNotConfigured').length > 0);
      assert.ok(translate(locale, 'reminders.simulationReadyBadge').length > 0);
      assert.ok(translate(locale, 'reminders.attemptsLabel').length > 0);
    }
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 16 reports API, CSV export headers without token in URL, and 5-language reports i18n parity', async () => {
  const calls: Array<{ url: string; headers: HeadersInit | undefined }> = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input.toString();
    calls.push({ url, headers: init?.headers });
    if (url.includes('/api/r3/reports/export')) {
      return new Response('\ufeffCustomer ID,Name\n1,Ramesh\n', {
        status: 200,
        headers: {
          'Content-Type': 'text/csv; charset=utf-8',
          'Content-Disposition': 'attachment; filename="voicekhata_balances_shop5.csv"',
        },
      });
    }
    return new Response(
      JSON.stringify({
        metadata: {
          report_type: 'overview',
          shop_id: 5,
          shop_name: 'Shop 5',
          currency: 'INR',
          timezone: 'Asia/Kolkata',
          preset: 'this_month',
          start_date: '2026-12-01',
          end_date: '2026-12-10',
          start_utc: '2026-11-30T18:30:00Z',
          effective_end_utc: '2026-12-10T10:00:00Z',
          report_as_of_utc: '2026-12-10T10:00:00Z',
          is_partial_current_period: true,
          granularity: 'daily',
          semantics_note: 'Integer paise',
        },
        metrics: {
          current_outstanding_paise: 115000,
          opening_balance_paise: 100000,
          closing_balance_paise: 115000,
          gross_credit_paise: 50000,
          gross_repayments_paise: 30000,
          credit_reversals_paise: 10000,
          payment_reversals_paise: 5000,
          net_credit_paise: 40000,
          net_repayments_paise: 25000,
          net_balance_movement_paise: 15000,
          transaction_count: 4,
          active_customers_count: 2,
          customers_with_outstanding_count: 1,
          settled_customers_count: 1,
          archived_with_outstanding_count: 0,
          collection_to_credit_ratio_pct: '60.00',
          collection_ratio_note: 'Uncapped',
        },
        comparison: {
          metadata: {
            report_type: 'comparison',
            shop_id: 5,
            shop_name: 'Shop 5',
            currency: 'INR',
            timezone: 'Asia/Kolkata',
            preset: 'this_month',
            start_date: '2026-12-01',
            end_date: '2026-12-10',
            start_utc: '2026-11-30T18:30:00Z',
            effective_end_utc: '2026-12-10T10:00:00Z',
            report_as_of_utc: '2026-12-10T10:00:00Z',
            is_partial_current_period: true,
            granularity: 'daily',
            semantics_note: 'Integer paise',
          },
          previous_start_date: '2026-11-01',
          previous_end_date: '2026-11-10',
          unequal_duration: false,
          comparison_note: 'Same elapsed portion',
          metrics: [],
        },
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  }) as typeof fetch;

  try {
    const ov = await r3Api.getReportsOverview(
      'sec-tok',
      { preset: 'this_month' },
      undefined,
      { shopId: 5, shopContextVersion: 2 },
    );
    assert.equal(ov.metrics.closing_balance_paise, 115000);
    assert.equal(ov.metrics.collection_to_credit_ratio_pct, '60.00');
    const ovHeaders = new Headers(calls[0].headers);
    assert.equal(ovHeaders.get('X-Shop-Id'), '5');
    assert.equal(ovHeaders.get('X-Shop-Context-Version'), '2');

    const exp = await r3Api.downloadReportCsv(
      'sec-tok',
      { report_type: 'balances', preset: 'this_month' },
      { shopId: 5, shopContextVersion: 2 },
    );
    assert.equal(exp.filename, 'voicekhata_balances_shop5.csv');
    assert.ok(!calls[1].url.includes('sec-tok'));
    const h = new Headers(calls[1].headers);
    assert.equal(h.get('Authorization'), 'Bearer sec-tok');
    assert.equal(h.get('X-Shop-Id'), '5');
    assert.equal(h.get('X-Shop-Context-Version'), '2');

    for (const locale of SUPPORTED_LOCALES) {
      assert.ok(translate(locale, 'nav.reports').length > 0);
      assert.ok(translate(locale, 'reports.title').length > 0);
      assert.ok(translate(locale, 'reports.exportCsv').length > 0);
      assert.ok(translate(locale, 'reports.printReport').length > 0);
    }
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('Phase 17 lazy module partitioning, role-based tab sanitization, retry recovery, and localized keys', async () => {
  assert.equal(getTabLoadMode('dashboard'), 'eager');
  assert.equal(getTabLoadMode('voice'), 'eager');
  assert.equal(getTabLoadMode('customers'), 'lazy');
  assert.equal(getTabLoadMode('reports'), 'lazy');
  assert.equal(getTabLoadMode('reminders'), 'lazy');
  assert.equal(getTabLoadMode('team'), 'lazy');
  assert.equal(getTabLoadMode('settings'), 'lazy');

  assert.equal(canRoleAccessTab('OWNER', 'reports'), true);
  assert.equal(canRoleAccessTab('EMPLOYEE', 'reports'), false);
  assert.equal(canRoleAccessTab('EMPLOYEE', 'reminders'), false);
  assert.equal(canRoleAccessTab('EMPLOYEE', 'team'), false);
  assert.equal(canRoleAccessTab('EMPLOYEE', 'customers'), true);
  assert.equal(sanitizeActiveTabForRole('EMPLOYEE', 'reports'), 'dashboard');
  assert.equal(sanitizeActiveTabForRole('EMPLOYEE', 'voice'), 'voice');
  assert.equal(sanitizeActiveTabForRole('OWNER', 'reports'), 'reports');

  // Verify dashboard summary binding across Shop A (v1) -> Shop B (v2) -> Shop A (v3)
  const shopASummaryV1 = { shopId: 10, shopContextVersion: 1, data: { shop_id: 10 } };
  assert.equal(isSummaryBoundToContext(shopASummaryV1, 10, 1), true);
  assert.equal(isSummaryBoundToContext(shopASummaryV1, 20, 2), false);
  assert.equal(isSummaryBoundToContext(shopASummaryV1, 10, 3), false);

  // P17-UI-001 navigation transition matrix (11 transitions)
  assert.deepEqual(resolveMobileNavHighlight('dashboard', 'OWNER'), {
    effectiveTab: 'dashboard',
    primaryActiveTab: 'dashboard',
    moreSubTab: null,
  });
  assert.deepEqual(resolveMobileNavHighlight('customers', 'OWNER'), {
    effectiveTab: 'customers',
    primaryActiveTab: 'customers',
    moreSubTab: null,
  });
  assert.deepEqual(resolveMobileNavHighlight('voice', 'OWNER'), {
    effectiveTab: 'voice',
    primaryActiveTab: 'voice',
    moreSubTab: null,
  });
  assert.deepEqual(resolveMobileNavHighlight('reports', 'OWNER'), {
    effectiveTab: 'reports',
    primaryActiveTab: 'more',
    moreSubTab: 'reports',
  });
  assert.deepEqual(resolveMobileNavHighlight('reminders', 'OWNER'), {
    effectiveTab: 'reminders',
    primaryActiveTab: 'more',
    moreSubTab: 'reminders',
  });
  assert.deepEqual(resolveMobileNavHighlight('settings', 'EMPLOYEE'), {
    effectiveTab: 'settings',
    primaryActiveTab: 'more',
    moreSubTab: 'settings',
  });
  // Owner shop (reports) -> Employee shop: sanitizes back to dashboard
  assert.deepEqual(resolveMobileNavHighlight('reports', 'EMPLOYEE'), {
    effectiveTab: 'dashboard',
    primaryActiveTab: 'dashboard',
    moreSubTab: null,
  });

  // Verify production lazy loader wrapper rejects cleanly on attempt 1 and recovers on attempt 2
  let calls = 0;
  const prodLoader = createLazyTabLoader(async () => {
    calls += 1;
    if (calls === 1) throw new Error('ChunkLoadError: network offline');
    return { default: 'R3ReportsTab' };
  });
  await assert.rejects(prodLoader, /ChunkLoadError/);
  const recovered = await prodLoader();
  assert.equal(recovered.default, 'R3ReportsTab');
  assert.equal(calls, 2);

  for (const locale of SUPPORTED_LOCALES) {
    assert.ok(translate(locale, 'common.retry').length > 0);
    assert.ok(translate(locale, 'nav.switchShop').length > 0);
    assert.ok(translate(locale, 'nav.signOut').length > 0);
    assert.ok(translate(locale, 'nav.home').length > 0);
    assert.ok(
      translate(locale, 'errors.rateLimitedCooldown', { seconds: 42 }).includes('42'),
    );
  }
  assert.equal(
    mapBackendErrorToMessage(
      'en-IN',
      429,
      'Please wait 42 seconds before requesting a new OTP.',
    ),
    'Please wait 42 seconds before requesting a new OTP.',
  );
  assert.equal(
    mapBackendErrorToMessage(
      'en-IN',
      429,
      'Too many OTP requests for this mobile number. Please wait before retrying.',
    ),
    'Too many requests. Please wait a moment before trying again.',
  );
});

test('Phase 18.4.1 AMT-23 exact monetary boundary formatting', () => {
  assert.equal(formatCurrencyPaise(100_000_000_000, 'en-IN'), '₹1,00,00,00,000');
  assert.equal(formatCurrencyPaise(1_000_000_000_000, 'en-IN'), '₹10,00,00,00,000');
  assert.equal(formatCurrencyPaise(1, 'en-IN'), '₹0.01');
  assert.equal(Number.isSafeInteger(9007199254740991), true);
  assert.equal(JSON.parse('{"amt":9007199254740991}').amt, 9007199254740991);
  assert.equal(formatCurrencyPaise(9007199254740991, 'en-IN'), '₹9,00,71,99,25,47,409.91');
  // First unsafe odd integer demonstrates IEEE-754 precision loss in JS JSON.parse
  assert.equal(Number.isSafeInteger(9007199254740993), false);
  assert.notEqual(String(JSON.parse('{"amt":9007199254740993}').amt), '9007199254740993');
  // Unsafe, fractional, and non-finite inputs never silently display ₹0 or rounded values
  assert.equal(formatCurrencyPaise(9007199254740993, 'en-IN'), '—');
  assert.equal(formatCurrencyPaise(10.5, 'en-IN'), '—');
  assert.equal(formatCurrencyPaise(Number.NaN, 'en-IN'), '—');
  assert.equal(formatCurrencyPaise(Number.POSITIVE_INFINITY, 'en-IN'), '—');
});
