'use client';

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  type ApiAdapterMode,
  type SwApiV1Client,
  type UnauthorizedEventMeta,
  createLiveSwApiClient,
  resolveAdapterBoundary,
  shouldAcceptUnauthorizedForEpoch,
} from '@/lib/api-client';
import {
  type AuthSessionResponse,
  type CapabilitiesResponse,
  type ClassifiedApiError,
} from '@/lib/contracts';
import {
  type ExplicitStorageScope,
  IdempotencyCoordinator,
  IsolatedDraftStore,
  MemoryStorage,
  type StorageLike,
} from '@/lib/draft-idempotency';
import {
  type FixtureScenario,
  StatefulFixtureEngine,
} from '@/lib/fixture-engine';
import { localizeApiErrorMessage, type UiLocale } from '@/lib/i18n';

export type ThemeChoice = 'system' | 'light' | 'dark';
export type SessionRoleState = 'learner' | 'admin' | 'unverified';
export type SessionResetEvent =
  | { readonly kind: 'reset' }
  | { readonly kind: 'unauthorized'; readonly error: ClassifiedApiError };

const SYNC_CHANNEL_NAME = 'ielts_ai_lab:sync_v1';
const SYNC_STORAGE_KEY = 'ielts_ai_lab:v1:sync_pulse';

interface CrossTabSyncEvent {
  type: 'auth_changed' | 'consent_changed';
  tabId: string;
  ts: number;
}

interface LabContextValue {
  locale: UiLocale;
  setLocale: (next: UiLocale) => void;
  theme: ThemeChoice;
  setTheme: (next: ThemeChoice) => void;
  adapterMode: ApiAdapterMode;
  fixtureBlockedByProdGuard: boolean;
  apiClient: SwApiV1Client;
  fixtureEngine: StatefulFixtureEngine | null;
  fixtureScenario: FixtureScenario;
  setFixtureScenario: (next: FixtureScenario) => void;
  session: AuthSessionResponse | null;
  sessionRole: SessionRoleState;
  sessionLoading: boolean;
  activeStorageScope: ExplicitStorageScope;
  defaultCloudConsent: boolean;
  setDefaultCloudConsent: (next: boolean) => void;
  logoutPending: boolean;
  logoutError: ClassifiedApiError | null;
  sessionLocked: boolean;
  dismissLogoutError: () => void;
  subscribeSessionReset: (
    listener: (event: SessionResetEvent) => void,
  ) => () => void;
  capabilities: CapabilitiesResponse | null;
  capabilitiesError: ClassifiedApiError | null;
  refreshCapabilities: () => Promise<void>;
  refreshSession: () => Promise<void>;
  handleLoginSuccess: (
    auth: AuthSessionResponse,
    roleHint?: 'learner' | 'admin',
  ) => void;
  handleLogout: () => Promise<boolean>;
  draftStore: IsolatedDraftStore;
  idempotency: IdempotencyCoordinator;
  announcePolite: (msg: string) => void;
  announceAssertive: (msg: string) => void;
}

const LabContext = createContext<LabContextValue | null>(null);

function getSafeBrowserStorage(): StorageLike {
  if (typeof window === 'undefined') {
    return new MemoryStorage();
  }
  try {
    const ls = window.localStorage;
    const probeKey = '__ielts_ai_lab_probe__';
    ls.setItem(probeKey, '1');
    ls.removeItem(probeKey);
    return ls;
  } catch {
    return new MemoryStorage();
  }
}

export function LabProvider({ children }: { children: React.ReactNode }) {
  const boundary = useMemo(
    () =>
      resolveAdapterBoundary({
        nodeEnv: process.env.NODE_ENV ?? 'production',
        publicApiMode: process.env.NEXT_PUBLIC_API_MODE,
        publicApiBaseUrl: process.env.NEXT_PUBLIC_API_BASE_URL,
        enableFixtureE2eInProd: process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E,
      }),
    [],
  );

  const tabIdRef = useRef<string>('');
  if (!tabIdRef.current) {
    tabIdRef.current =
      typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `tab_${Math.random().toString(36).slice(2)}`;
  }

  const storageRef = useRef<StorageLike | null>(null);
  if (!storageRef.current) {
    storageRef.current = getSafeBrowserStorage();
  }

  const draftStore = useMemo(
    () => new IsolatedDraftStore({ storage: storageRef.current! }),
    [],
  );
  const idempotency = useMemo(
    () => new IdempotencyCoordinator({ storage: storageRef.current! }),
    [],
  );

  const fixtureEngineRef = useRef<StatefulFixtureEngine | null>(null);
  if (boundary.mode === 'fixture' && !fixtureEngineRef.current) {
    fixtureEngineRef.current = new StatefulFixtureEngine(
      storageRef.current ?? undefined,
    );
  }

  const sessionResetListenersRef = useRef<
    Set<(event: SessionResetEvent) => void>
  >(new Set());
  const subscribeSessionReset = useCallback(
    (listener: (event: SessionResetEvent) => void) => {
      sessionResetListenersRef.current.add(listener);
      return () => {
        sessionResetListenersRef.current.delete(listener);
      };
    },
    [],
  );

  const notifySessionReset = useCallback(
    (event: SessionResetEvent = { kind: 'reset' }) => {
      for (const listener of Array.from(sessionResetListenersRef.current)) {
        try {
          listener(event);
        } catch {
          // isolate listener error
        }
      }
    },
    [],
  );

  const authSessionEpochRef = useRef<number>(0);
  const refreshReqSeqRef = useRef<number>(0);
  const unauthorizedHandlerRef = useRef<
    (err: ClassifiedApiError, meta: UnauthorizedEventMeta) => void
  >(() => {});

  const apiClient = useMemo<SwApiV1Client>(() => {
    if (boundary.mode === 'fixture' && fixtureEngineRef.current) {
      return fixtureEngineRef.current.createClient();
    }
    return createLiveSwApiClient({
      baseUrl: boundary.baseUrl,
      fetchFn: (input, init) => fetch(input, init),
      onUnauthorized: (err, meta) => unauthorizedHandlerRef.current(err, meta),
    });
  }, [boundary.baseUrl, boundary.mode]);

  const [locale, setLocaleState] = useState<UiLocale>('vi');
  const [theme, setThemeState] = useState<ThemeChoice>('system');
  const [fixtureScenario, setFixtureScenarioState] =
    useState<FixtureScenario>('standard');

  const [session, setSession] = useState<AuthSessionResponse | null>(null);
  const sessionRef = useRef<AuthSessionResponse | null>(null);
  sessionRef.current = session;
  const [sessionRole, setSessionRole] = useState<SessionRoleState>(
    boundary.mode === 'fixture' ? 'learner' : 'unverified',
  );
  const [sessionLoading, setSessionLoading] = useState<boolean>(true);
  const [logoutPending, setLogoutPending] = useState<boolean>(false);
  const [logoutError, setLogoutError] = useState<ClassifiedApiError | null>(
    null,
  );
  const [consentRevision, setConsentRevision] = useState<number>(0);

  const [capabilities, setCapabilities] = useState<CapabilitiesResponse | null>(
    null,
  );
  const [capabilitiesError, setCapabilitiesError] =
    useState<ClassifiedApiError | null>(null);

  const [politeMsg, setPoliteMsg] = useState<string>('');
  const [assertiveMsg, setAssertiveMsg] = useState<string>('');
  const politeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const announcePolite = useCallback((msg: string) => {
    if (politeTimerRef.current) clearTimeout(politeTimerRef.current);
    setPoliteMsg('');
    politeTimerRef.current = setTimeout(() => {
      setPoliteMsg(msg);
    }, 60);
  }, []);

  const announceAssertive = useCallback((msg: string) => {
    setAssertiveMsg('');
    setTimeout(() => {
      setAssertiveMsg(msg);
    }, 40);
  }, []);

  const broadcastSyncEvent = useCallback(
    (type: CrossTabSyncEvent['type']) => {
      const payload: CrossTabSyncEvent = {
        type,
        tabId: tabIdRef.current,
        ts: Date.now(),
      };
      if (
        typeof window !== 'undefined' &&
        typeof BroadcastChannel !== 'undefined'
      ) {
        try {
          const ch = new BroadcastChannel(SYNC_CHANNEL_NAME);
          ch.postMessage(payload);
          ch.close();
        } catch {
          // ignore BroadcastChannel failures
        }
      }
      try {
        storageRef.current?.setItem(SYNC_STORAGE_KEY, JSON.stringify(payload));
      } catch {
        // ignore storage quota errors
      }
    },
    [],
  );

  // Wire live 401 unauthorized invalidation strictly scoped to the active auth session epoch (FE-04B-03 & L-02):
  // reject delayed 401s from prior sessions, while preserving active-epoch 401 expiry banner + local drafts.
  unauthorizedHandlerRef.current = (
    err: ClassifiedApiError,
    meta: UnauthorizedEventMeta,
  ) => {
    if (sessionRef.current === null) {
      if (meta.requestEpoch === authSessionEpochRef.current) {
        setSessionLoading(false);
        setLogoutPending(false);
        setLogoutError(null);
      }
      return;
    }
    if (
      !shouldAcceptUnauthorizedForEpoch({
        requestEpoch: meta.requestEpoch,
        providerSessionEpoch: authSessionEpochRef.current,
        clientAuthEpoch: apiClient.getAuthEpoch(),
        hasActiveSession: sessionRef.current !== null,
      })
    ) {
      return;
    }
    refreshReqSeqRef.current += 1;
    authSessionEpochRef.current = apiClient.advanceAuthEpoch(null);
    notifySessionReset({ kind: 'unauthorized', error: err });
    sessionRef.current = null;
    setSession(null);
    setSessionRole(fixtureEngineRef.current ? 'learner' : 'unverified');
    setSessionLoading(false);
    setLogoutPending(false);
    setLogoutError(null);
    setConsentRevision((r) => r + 1);
    broadcastSyncEvent('auth_changed');
    announceAssertive(localizeApiErrorMessage(err, localeRef.current));
  };

  const activeStorageScope = useMemo<ExplicitStorageScope>(
    () =>
      session
        ? { kind: 'user', userId: session.user.user_id }
        : { kind: 'guest' },
    [session],
  );

  const defaultCloudConsent = useMemo(() => {
    void consentRevision;
    return draftStore.loadCloudConsentPreference(activeStorageScope, {
      isHydrating: sessionLoading,
    });
  }, [activeStorageScope, consentRevision, draftStore, sessionLoading]);

  const setDefaultCloudConsent = useCallback(
    (next: boolean) => {
      if (sessionLoading) return;
      draftStore.saveCloudConsentPreference(activeStorageScope, next, {
        isHydrating: false,
      });
      setConsentRevision((r) => r + 1);
      broadcastSyncEvent('consent_changed');
    },
    [activeStorageScope, broadcastSyncEvent, draftStore, sessionLoading],
  );

  const applyThemeToDom = useCallback((choice: ThemeChoice) => {
    if (typeof document === 'undefined') return;
    const root = document.documentElement;
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (choice === 'system') {
      root.removeAttribute('data-theme');
      if (meta) meta.setAttribute('content', 'light dark');
    } else {
      root.setAttribute('data-theme', choice);
      if (meta) meta.setAttribute('content', choice);
    }
  }, []);

  const setLocale = useCallback((next: UiLocale) => {
    setLocaleState(next);
    if (typeof document !== 'undefined') {
      document.documentElement.lang = next;
    }
    try {
      storageRef.current?.setItem('ielts_ai_lab:ui_locale', next);
    } catch {
      // ignore
    }
  }, []);

  const setTheme = useCallback(
    (next: ThemeChoice) => {
      setThemeState(next);
      applyThemeToDom(next);
      try {
        if (next === 'system') {
          storageRef.current?.removeItem('color-scheme');
        } else {
          storageRef.current?.setItem('color-scheme', next);
        }
      } catch {
        // ignore
      }
    },
    [applyThemeToDom],
  );

  const localeRef = useRef<UiLocale>('vi');
  localeRef.current = locale;

  const refreshCapabilities = useCallback(async () => {
    const res = await apiClient.getCapabilities();
    if (res.ok) {
      setCapabilities(res.data);
      setCapabilitiesError(null);
    } else {
      setCapabilities(null);
      setCapabilitiesError(res.error);
      announceAssertive(localizeApiErrorMessage(res.error, localeRef.current));
    }
  }, [announceAssertive, apiClient]);

  const refreshSession = useCallback(async () => {
    const mySeq = ++refreshReqSeqRef.current;
    const epochAtStart = apiClient.getAuthEpoch();
    setSessionLoading(true);
    const res = await apiClient.getCurrentSession();
    if (
      mySeq !== refreshReqSeqRef.current ||
      epochAtStart !== apiClient.getAuthEpoch()
    ) {
      return;
    }
    authSessionEpochRef.current = apiClient.getAuthEpoch();
    if (res.ok) {
      const prev = sessionRef.current;
      if (prev && prev.user.user_id !== res.data.user.user_id) {
        authSessionEpochRef.current = apiClient.advanceAuthEpoch(
          res.data.csrf_token,
        );
        notifySessionReset();
      }
      sessionRef.current = res.data;
      setSession(res.data);
      if (fixtureEngineRef.current) {
        setSessionRole(fixtureEngineRef.current.getActiveRole() ?? 'learner');
      } else {
        // Never infer admin role from email prefix (INT-004)
        setSessionRole('unverified');
      }
    } else {
      if (sessionRef.current !== null) {
        authSessionEpochRef.current = apiClient.advanceAuthEpoch(null);
        notifySessionReset();
      }
      sessionRef.current = null;
      setSession(null);
      setSessionRole(fixtureEngineRef.current ? 'learner' : 'unverified');
    }
    setConsentRevision((r) => r + 1);
    setSessionLoading(false);
  }, [apiClient, notifySessionReset]);

  const setFixtureScenario = useCallback(
    (next: FixtureScenario) => {
      if (!fixtureEngineRef.current) return;
      if (fixtureEngineRef.current.getScenario() === next) {
        setFixtureScenarioState(next);
        return;
      }
      fixtureEngineRef.current.setScenario(next);
      setFixtureScenarioState(next);
      void refreshCapabilities();
      void refreshSession();
    },
    [refreshCapabilities, refreshSession],
  );

  const handleLoginSuccess = useCallback(
    (auth: AuthSessionResponse, roleHint?: 'learner' | 'admin') => {
      refreshReqSeqRef.current += 1;
      authSessionEpochRef.current = apiClient.advanceAuthEpoch(
        auth.csrf_token,
      );
      notifySessionReset();
      setLogoutPending(false);
      setLogoutError(null);
      sessionRef.current = auth;
      setSession(auth);
      if (fixtureEngineRef.current) {
        setSessionRole(
          roleHint ?? fixtureEngineRef.current.getActiveRole() ?? 'learner',
        );
      } else {
        // Live mode never trusts email heuristics; role remains unverified unless server proves admin
        setSessionRole('unverified');
      }
      setSessionLoading(false);
      setConsentRevision((r) => r + 1);
      broadcastSyncEvent('auth_changed');
      void refreshCapabilities();
      announcePolite(`Signed in as ${auth.user.display_name}`);
    },
    [
      announcePolite,
      apiClient,
      broadcastSyncEvent,
      notifySessionReset,
      refreshCapabilities,
    ],
  );

  const dismissLogoutError = useCallback(() => {
    setLogoutError(null);
  }, []);

  const handleLogout = useCallback(async (): Promise<boolean> => {
    const outgoingUserId =
      sessionRef.current?.user.user_id ?? session?.user.user_id ?? null;
    refreshReqSeqRef.current += 1;
    setLogoutPending(true);
    setLogoutError(null);
    // Immediately isolate active memory, cancel in-flight polls, and stop any active Speaking mic tracks!
    notifySessionReset();

    const logoutPromise = apiClient.logout();
    const logoutEpoch = apiClient.getAuthEpoch();
    authSessionEpochRef.current = logoutEpoch;
    const res = await logoutPromise;

    if (
      authSessionEpochRef.current !== logoutEpoch ||
      apiClient.getAuthEpoch() !== logoutEpoch
    ) {
      return false;
    }
    apiClient.clearCsrfToken();

    if (res.ok || res.error.category === 'unauthorized') {
      if (outgoingUserId) {
        draftStore.wipeOnLogout({ kind: 'user', userId: outgoingUserId });
      }
      sessionRef.current = null;
      setSession(null);
      setSessionRole(fixtureEngineRef.current ? 'learner' : 'unverified');
      setLogoutPending(false);
      setLogoutError(null);
      setConsentRevision((r) => r + 1);
      broadcastSyncEvent('auth_changed');
      await refreshCapabilities();
      announcePolite(
        locale === 'vi'
          ? 'Đã xác nhận đăng xuất từ máy chủ và xóa bản nháp cục bộ của phiên.'
          : 'Confirmed server sign-out and cleared local session drafts.',
      );
      return true;
    }

    // Honest failed-logout handling (INT-002):
    // Server did NOT confirm cookie revocation; keep workspace locked, surface retryable error, and preserve drafts!
    setLogoutPending(false);
    setLogoutError(res.error);
    announceAssertive(
      locale === 'vi'
        ? `Chưa xác nhận được đăng xuất trên máy chủ (${res.error.code}). Phiên làm việc đã được khóa tạm thời và bản nháp cục bộ vẫn được giữ an toàn; vui lòng bấm Thử đăng xuất lại.`
        : `Server sign-out was not confirmed (${res.error.code}). The workspace is locked and your local drafts remain preserved; please retry sign-out.`,
    );
    return false;
  }, [
    announceAssertive,
    announcePolite,
    apiClient,
    broadcastSyncEvent,
    draftStore,
    locale,
    notifySessionReset,
    refreshCapabilities,
    session,
  ]);

  useEffect(() => {
    const savedLocale = storageRef.current?.getItem('ielts_ai_lab:ui_locale');
    if (savedLocale === 'vi' || savedLocale === 'en') {
      setLocaleState(savedLocale);
      document.documentElement.lang = savedLocale;
    } else {
      document.documentElement.lang = 'vi';
    }
    const savedTheme = storageRef.current?.getItem('color-scheme');
    if (savedTheme === 'light' || savedTheme === 'dark') {
      setThemeState(savedTheme);
      applyThemeToDom(savedTheme);
    } else {
      applyThemeToDom('system');
    }

    if (fixtureEngineRef.current) {
      setFixtureScenarioState(fixtureEngineRef.current.getScenario());
    }
    if (boundary.mode === 'fixture' && typeof window !== 'undefined') {
      const params = new URLSearchParams(window.location.search);
      const qsScenario = params.get(
        'fixture_scenario',
      ) as FixtureScenario | null;
      if (qsScenario && fixtureEngineRef.current) {
        fixtureEngineRef.current.setScenario(qsScenario);
        setFixtureScenarioState(qsScenario);
      }
    }

    void refreshCapabilities();
    void refreshSession();
  }, [applyThemeToDom, boundary.mode, refreshCapabilities, refreshSession]);

  // Multi-tab auth/consent sync + BFCache pageshow re-verification (FE-001, FE-002, INT-002)
  useEffect(() => {
    if (typeof window === 'undefined') return;

    const handleSyncPayload = (payload: CrossTabSyncEvent | null) => {
      if (!payload || payload.tabId === tabIdRef.current) return;
      if (payload.type === 'consent_changed') {
        setConsentRevision((r) => r + 1);
      } else if (payload.type === 'auth_changed') {
        authSessionEpochRef.current = apiClient.advanceAuthEpoch(null);
        notifySessionReset();
        setLogoutError(null);
        setLogoutPending(false);
        void refreshSession();
        void refreshCapabilities();
      }
    };

    const onStorage = (ev: StorageEvent) => {
      if (ev.key === SYNC_STORAGE_KEY && ev.newValue) {
        try {
          handleSyncPayload(JSON.parse(ev.newValue) as CrossTabSyncEvent);
        } catch {
          // ignore malformed sync pulse
        }
        return;
      }
      if (ev.key && ev.key.startsWith('ielts_ai_lab:v1:consent:')) {
        setConsentRevision((r) => r + 1);
      }
    };

    const onPageShow = (ev: PageTransitionEvent) => {
      if (ev.persisted) {
        authSessionEpochRef.current = apiClient.advanceAuthEpoch(null);
        notifySessionReset();
        void refreshSession();
        void refreshCapabilities();
      }
    };

    window.addEventListener('storage', onStorage);
    window.addEventListener('pageshow', onPageShow);

    let channel: BroadcastChannel | null = null;
    if (typeof BroadcastChannel !== 'undefined') {
      try {
        channel = new BroadcastChannel(SYNC_CHANNEL_NAME);
        channel.onmessage = (ev: MessageEvent<CrossTabSyncEvent>) => {
          handleSyncPayload(ev.data ?? null);
        };
      } catch {
        channel = null;
      }
    }

    return () => {
      window.removeEventListener('storage', onStorage);
      window.removeEventListener('pageshow', onPageShow);
      if (channel) {
        try {
          channel.close();
        } catch {
          // ignore
        }
      }
    };
  }, [apiClient, notifySessionReset, refreshCapabilities, refreshSession]);

  const sessionLocked = logoutPending || logoutError !== null;

  const value = useMemo<LabContextValue>(
    () => ({
      locale,
      setLocale,
      theme,
      setTheme,
      adapterMode: boundary.mode,
      fixtureBlockedByProdGuard: boundary.fixtureBlockedByProdGuard,
      apiClient,
      fixtureEngine: fixtureEngineRef.current,
      fixtureScenario,
      setFixtureScenario,
      session,
      sessionRole,
      sessionLoading,
      activeStorageScope,
      defaultCloudConsent,
      setDefaultCloudConsent,
      logoutPending,
      logoutError,
      sessionLocked,
      dismissLogoutError,
      subscribeSessionReset,
      capabilities,
      capabilitiesError,
      refreshCapabilities,
      refreshSession,
      handleLoginSuccess,
      handleLogout,
      draftStore,
      idempotency,
      announcePolite,
      announceAssertive,
    }),
    [
      locale,
      setLocale,
      theme,
      setTheme,
      boundary.mode,
      boundary.fixtureBlockedByProdGuard,
      apiClient,
      fixtureScenario,
      setFixtureScenario,
      session,
      sessionRole,
      sessionLoading,
      activeStorageScope,
      defaultCloudConsent,
      setDefaultCloudConsent,
      logoutPending,
      logoutError,
      sessionLocked,
      dismissLogoutError,
      subscribeSessionReset,
      capabilities,
      capabilitiesError,
      refreshCapabilities,
      refreshSession,
      handleLoginSuccess,
      handleLogout,
      draftStore,
      idempotency,
      announcePolite,
      announceAssertive,
    ],
  );

  return (
    <LabContext.Provider value={value}>
      {children}
      <div
        aria-live="polite"
        aria-atomic="true"
        className="visually-hidden"
        data-testid="live-announcer-polite"
      >
        {politeMsg}
      </div>
      <div
        role="alert"
        aria-live="assertive"
        aria-atomic="true"
        className="visually-hidden"
        data-testid="live-announcer-assertive"
      >
        {assertiveMsg}
      </div>
    </LabContext.Provider>
  );
}

export function useLab(): LabContextValue {
  const ctx = useContext(LabContext);
  if (!ctx) {
    throw new Error('useLab must be used inside LabProvider');
  }
  return ctx;
}
