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
  createLiveSwApiClient,
  resolveAdapterBoundary,
} from '@/lib/api-client';
import {
  type AuthSessionResponse,
  type CapabilitiesResponse,
  type ClassifiedApiError,
} from '@/lib/contracts';
import {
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
  sessionRole: 'learner' | 'admin';
  sessionLoading: boolean;
  capabilities: CapabilitiesResponse | null;
  capabilitiesError: ClassifiedApiError | null;
  refreshCapabilities: () => Promise<void>;
  refreshSession: () => Promise<void>;
  handleLoginSuccess: (auth: AuthSessionResponse, roleHint?: 'learner' | 'admin') => void;
  handleLogout: () => Promise<void>;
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
    fixtureEngineRef.current = new StatefulFixtureEngine(storageRef.current ?? undefined);
  }

  const apiClient = useMemo<SwApiV1Client>(() => {
    if (boundary.mode === 'fixture' && fixtureEngineRef.current) {
      return fixtureEngineRef.current.createClient();
    }
    return createLiveSwApiClient({
      baseUrl: boundary.baseUrl,
      fetchFn: (input, init) => fetch(input, init),
    });
  }, [boundary.baseUrl, boundary.mode]);

  const [locale, setLocaleState] = useState<UiLocale>('vi');
  const [theme, setThemeState] = useState<ThemeChoice>('system');
  const [fixtureScenario, setFixtureScenarioState] =
    useState<FixtureScenario>('standard');

  const [session, setSession] = useState<AuthSessionResponse | null>(null);
  const [sessionRole, setSessionRole] = useState<'learner' | 'admin'>('learner');
  const [sessionLoading, setSessionLoading] = useState<boolean>(true);
  const [capabilities, setCapabilities] = useState<CapabilitiesResponse | null>(null);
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
    setSessionLoading(true);
    const res = await apiClient.getCurrentSession();
    if (res.ok) {
      setSession(res.data);
      if (fixtureEngineRef.current) {
        setSessionRole(fixtureEngineRef.current.getActiveRole() ?? 'learner');
      } else {
        setSessionRole(
          res.data.user.email.toLowerCase().startsWith('admin') ? 'admin' : 'learner',
        );
      }
    } else {
      setSession(null);
      setSessionRole('learner');
    }
    setSessionLoading(false);
  }, [apiClient]);

  const setFixtureScenario = useCallback(
    (next: FixtureScenario) => {
      if (!fixtureEngineRef.current) return;
      fixtureEngineRef.current.setScenario(next);
      setFixtureScenarioState(next);
      void refreshCapabilities();
      void refreshSession();
    },
    [refreshCapabilities, refreshSession],
  );

  const handleLoginSuccess = useCallback(
    (auth: AuthSessionResponse, roleHint?: 'learner' | 'admin') => {
      setSession(auth);
      if (roleHint) {
        setSessionRole(roleHint);
      } else if (fixtureEngineRef.current) {
        setSessionRole(fixtureEngineRef.current.getActiveRole() ?? 'learner');
      } else {
        setSessionRole(
          auth.user.email.toLowerCase().startsWith('admin') ? 'admin' : 'learner',
        );
      }
      void refreshCapabilities();
      announcePolite(`Signed in as ${auth.user.display_name}`);
    },
    [announcePolite, refreshCapabilities],
  );

  const handleLogout = useCallback(async () => {
    const outgoingUserId = session?.user.user_id;
    await apiClient.logout();
    // Strict session isolation: wipe local drafts, history, prefs, and idempotency keys on logout!
    draftStore.wipeOnLogout(outgoingUserId);
    setSession(null);
    setSessionRole('learner');
    await refreshCapabilities();
    announcePolite(
      locale === 'vi'
        ? 'Đã đăng xuất và xóa bản nháp cục bộ của phiên.'
        : 'Signed out and cleared local session drafts.',
    );
  }, [announcePolite, apiClient, draftStore, locale, refreshCapabilities, session]);

  useEffect(() => {
    // Hydrate saved UI locale & theme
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
      const qsScenario = params.get('fixture_scenario') as FixtureScenario | null;
      if (qsScenario && fixtureEngineRef.current) {
        fixtureEngineRef.current.setScenario(qsScenario);
        setFixtureScenarioState(qsScenario);
      }
    }

    void refreshCapabilities();
    void refreshSession();
  }, [applyThemeToDom, boundary.mode, refreshCapabilities, refreshSession]);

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
