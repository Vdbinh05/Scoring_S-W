'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { AtelierDialog } from '@/components/lumiband/AtelierDialog';
import { LumiIcon } from '@/components/lumiband/LumiIcons';
import { MimiMascot } from '@/components/lumiband/MimiMascot';
import type {
  CapabilitiesV2Response,
  LoginRequest,
  UpdateUserPreferencesRequest,
  UserPreferencesDTO,
  UserSummaryV2,
} from '@/contracts/v2/sw-api-v2.types';
import {
  LUMIBAND_SPEAKING_CATALOG,
  LUMIBAND_WRITING_CATALOG,
} from '@/domain/catalog-data';
import {
  type ResolvedLumiBandRuntimeConfig,
  type ResolvedV2Profile,
  resolveLumiBandRuntimeConfig,
  type ValidLumiBandRuntimeConfig,
} from '@/domain/env-config';
import {
  ScopedAudioBlobRepository,
  SessionTimerEngine,
} from '@/services/media-and-timers';
import { createStrongUuid } from '@/services/security-utils';
import {
  LiveSwApiV2Client,
  type SwApiResult,
  type SwApiV2Adapter,
} from '@/services/sw-api-v2-client';
import type { FixtureSwApiV2Adapter } from '@/services/v2-fixture-adapter';
import { V2AssessmentOrchestrator } from '@/services/v2-job-orchestrator';
import {
  buildOwnerNamespace,
  DEMO_SANDBOX_ACTOR_ID,
  DirtyWorkspaceRegistry,
  GUEST_LOCAL_ACTOR_ID,
  LumiBandWorkspaceStore,
  type PersistedPipelineRecord,
  type RegisteredWorkspaceEntry,
  triggerTxtBackupDownload,
} from '@/services/workspace-store';

const LIVE_SESSION_EVENT_KEY = 'lumiband:live:session-changed';

function announceLiveSessionChange(adapter: SwApiV2Adapter): void {
  if (adapter.adapterKind !== 'live') return;
  try {
    localStorage.setItem(LIVE_SESSION_EVENT_KEY, createStrongUuid());
  } catch {
    // Other tabs still check the server on their next authenticated request.
  }
}

export type AuthModeState =
  | 'checking'
  | 'anonymous'
  | 'authenticated'
  | 'demo_sandbox';

export interface ToastItem {
  readonly id: string;
  readonly message: string;
  readonly tone: 'default' | 'success' | 'warning' | 'danger';
}

export interface LumiBandContextValue {
  readonly config: ValidLumiBandRuntimeConfig;
  readonly adapter: SwApiV2Adapter;
  readonly fixtureAdapter: FixtureSwApiV2Adapter | null;
  readonly workspaceStore: LumiBandWorkspaceStore;
  readonly audioRepo: ScopedAudioBlobRepository;
  readonly timerEngine: SessionTimerEngine;
  readonly dirtyRegistry: DirtyWorkspaceRegistry;
  readonly orchestrator: V2AssessmentOrchestrator;

  readonly authState: AuthModeState;
  readonly user: UserSummaryV2 | null;
  readonly preferences: UserPreferencesDTO;
  readonly capabilities: CapabilitiesV2Response | null;
  readonly ownerNamespace: string;
  readonly legacyActorId: string;

  readonly theme: 'light' | 'dark';
  readonly setTheme: (next: 'light' | 'dark') => void;
  readonly reduceMotion: boolean;
  readonly setReduceMotion: (next: boolean) => void;
  readonly focusMode: boolean;
  readonly setFocusMode: (next: boolean) => void;
  readonly sidebarCollapsed: boolean;
  readonly setSidebarCollapsed: (next: boolean) => void;
  readonly targetBand: number;
  readonly setTargetBand: (band: number) => void;

  readonly activePipelines: ReadonlyArray<PersistedPipelineRecord>;
  readonly refreshPipelines: () => void;
  readonly refreshCapabilities: () => Promise<void>;

  readonly enterDemoSandbox: (targetHref?: string) => void;
  readonly loginWithCredentials: (
    payload: LoginRequest,
  ) => Promise<SwApiResult<{ user: UserSummaryV2 }>>;
  readonly updateUserPreferences: (
    patch: UpdateUserPreferencesRequest,
  ) => Promise<SwApiResult<UserPreferencesDTO>>;
  readonly setApiProfilePreference: (profile: ResolvedV2Profile) => void;

  readonly guardedNavigate: (href: string) => void;
  readonly requestIntentionalLogout: () => void;
  readonly pushToast: (
    message: string,
    tone?: ToastItem['tone'],
  ) => void;
  readonly dismissToast: (id: string) => void;
  readonly openIllustrativeSample: (skill: 'speaking' | 'writing') => void;
}

const DEFAULT_PREFERENCES: UserPreferencesDTO = {
  preferred_locale: 'vi',
  default_cloud_text_consent: false,
  default_cloud_image_consent: false,
  default_cloud_audio_consent: false,
  updated_at: null,
};

const LumiBandContext = createContext<LumiBandContextValue | null>(null);

export function useLumiBand(): LumiBandContextValue {
  const ctx = useContext(LumiBandContext);
  if (!ctx) {
    throw new Error('useLumiBand must be used inside <LumiBandProvider>');
  }
  return ctx;
}

export function sanitizeInternalNextHref(raw: string | null | undefined): string {
  if (!raw || typeof raw !== 'string') return '/home';
  const trimmed = raw.trim();
  if (!trimmed.startsWith('/') || trimmed.startsWith('//')) {
    return '/home';
  }
  if (trimmed === '/login' || trimmed === '/register') {
    return '/home';
  }
  return trimmed;
}

export function LumiBandProvider({
  children,
}: {
  readonly children: React.ReactNode;
}) {
  const runtimeConfig: ResolvedLumiBandRuntimeConfig = useMemo(
    () => resolveLumiBandRuntimeConfig(),
    [],
  );

  if (!runtimeConfig.ok) {
    return (
      <div className="page-main">
        <div className="container">
          <div
            className="card stack-md"
            style={{
              maxWidth: 680,
              margin: '48px auto',
              borderColor: 'var(--status-danger-border)',
            }}
            role="alert"
            data-testid="runtime-config-fail-closed"
          >
            <div className="flex-between">
              <span className="badge badge-danger">
                Cấu hình môi trường bị khóa an toàn ({runtimeConfig.errorCode})
              </span>
              <MimiMascot pose="error" animated={false} />
            </div>
            <h1>Không thể khởi động do cấu hình môi trường không hợp lệ</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              {runtimeConfig.messageVi}
            </p>
            <p className="field-hint">{runtimeConfig.messageEn}</p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <ValidLumiBandRuntimeProvider config={runtimeConfig}>
      {children}
    </ValidLumiBandRuntimeProvider>
  );
}

function ValidLumiBandRuntimeProvider({
  config,
  children,
}: {
  readonly config: ValidLumiBandRuntimeConfig;
  readonly children: React.ReactNode;
}) {
  const router = useRouter();
  const pathname = usePathname();

  const workspaceStore = useMemo(() => new LumiBandWorkspaceStore(), []);
  const audioRepo = useMemo(() => new ScopedAudioBlobRepository(), []);
  const timerEngine = useMemo(() => new SessionTimerEngine(), []);
  const dirtyRegistry = useMemo(() => new DirtyWorkspaceRegistry(), []);

  const [authState, setAuthState] = useState<AuthModeState>('checking');
  const [user, setUser] = useState<UserSummaryV2 | null>(null);
  const [expiresAt, setExpiresAt] = useState<string | null>(null);
  const currentOwnerRef = useRef<string | null>(null);
  const interruptionBackups = useRef(new Map<string, Map<string, {
    title: string; fileName: string; content: string;
    audio?: { blob: Blob; fileName: string };
  }>>());
  const [backupRevision, setBackupRevision] = useState(0);

  const preserveInterruptedWork = useCallback(() => {
    const owner = currentOwnerRef.current;
    if (!owner) return;
    const blocking = dirtyRegistry.getBlockingWorkspaces(owner);
    if (!blocking.length) return;
    const backups = interruptionBackups.current.get(owner) ?? new Map();
    for (const entry of blocking) {
      const text = entry.exportBackupTxt();
      backups.set(entry.workspaceId, { ...text, title: entry.titleVi, audio: entry.exportBackupAudio?.() });
      if (!entry.hasActiveRecording) void entry.flushSave().catch(() => undefined);
    }
    interruptionBackups.current.set(owner, backups);
    setBackupRevision((prev) => prev + 1);
  }, [dirtyRegistry]);
  const [preferences, setPreferences] =
    useState<UserPreferencesDTO>(DEFAULT_PREFERENCES);
  const [capabilities, setCapabilities] =
    useState<CapabilitiesV2Response | null>(null);

  const [theme, setThemeState] = useState<'light' | 'dark'>('light');
  const [reduceMotion, setReduceMotionState] = useState(false);
  const [focusMode, setFocusModeState] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [targetBand, setTargetBandState] = useState<number>(7.0);
  const [toasts, setToasts] = useState<ReadonlyArray<ToastItem>>([]);
  const [activePipelines, setActivePipelines] = useState<
    ReadonlyArray<PersistedPipelineRecord>
  >([]);

  const [guardModal, setGuardModal] = useState<{
    readonly kind: 'navigate' | 'logout';
    readonly targetHref: string | null;
    readonly blockingEntries: ReadonlyArray<RegisteredWorkspaceEntry>;
    readonly saveErrorMsg: string | null;
  } | null>(null);

  const [sampleModalSkill, setSampleModalSkill] = useState<
    'speaking' | 'writing' | null
  >(null);

  const handleForcedSessionExpired = useCallback(() => {
    preserveInterruptedWork();
    setUser(null);
    setExpiresAt(null);
    setPreferences(DEFAULT_PREFERENCES);
    setGuardModal(null);
    setToasts([]);
    setAuthState('anonymous');
  }, [preserveInterruptedWork]);

  const { adapter, fixtureAdapter } = useMemo(() => {
    if (
      (process.env.NODE_ENV !== 'production' ||
        process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1') &&
      config.apiMode === 'fixture'
    ) {
      // Excluded by Next.js/Webpack DCE from release production bundles!
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const { FixtureSwApiV2Adapter: FixCls } = require('@/services/v2-fixture-adapter') as {
        FixtureSwApiV2Adapter: new (p: ResolvedV2Profile) => FixtureSwApiV2Adapter;
      };
      const fix = new FixCls(config.apiProfile);
      return { adapter: fix as SwApiV2Adapter, fixtureAdapter: fix };
    }
    const live = new LiveSwApiV2Client({
      baseUrl: config.baseUrl,
      apiVersion: config.apiVersion,
      initialProfile: config.apiProfile,
      onUnauthorizedSessionExpired: handleForcedSessionExpired,
    });
    return { adapter: live as SwApiV2Adapter, fixtureAdapter: null };
  }, [config, handleForcedSessionExpired]);

  useEffect(() => {
    if (adapter.adapterKind !== 'live') return;
    let mounted = true;
    const resync = (event: StorageEvent) => {
      if (event.key !== LIVE_SESSION_EVENT_KEY) return;
      preserveInterruptedWork();
      const epoch = adapter.bumpAuthEpochAndAbortAll();
      setExpiresAt(null);
      setAuthState('checking');
      setUser(null);
      setPreferences(DEFAULT_PREFERENCES);
      setGuardModal(null);
      setToasts([]);
      void adapter.getCurrentSession().then((result) => {
        if (!mounted || adapter.getAuthEpoch() !== epoch) return;
        if (result.ok) {
          setUser(result.data.user);
          setPreferences(result.data.preferences);
          setExpiresAt(result.data.expires_at);
        }
        setAuthState(result.ok ? 'authenticated' : 'anonymous');
      });
    };
    window.addEventListener('storage', resync);
    return () => {
      mounted = false;
      window.removeEventListener('storage', resync);
    };
  }, [adapter, preserveInterruptedWork]);

  useEffect(() => {
    if (authState !== 'authenticated' || adapter.adapterKind !== 'live' || !expiresAt) return;
    const deadline = Date.parse(expiresAt);
    if (!Number.isFinite(deadline)) return;
    const epoch = adapter.getAuthEpoch();
    let timeout: ReturnType<typeof setTimeout>;
    const check = () => {
      if (epoch !== adapter.getAuthEpoch()) return;
      const remaining = deadline - Date.now();
      if (remaining > 0) {
        timeout = setTimeout(check, Math.min(remaining, 86_400_000));
        return;
      }
      adapter.bumpAuthEpochAndAbortAll();
      handleForcedSessionExpired();
    };
    check();
    return () => clearTimeout(timeout);
  }, [adapter, authState, expiresAt, handleForcedSessionExpired]);

  const orchestrator = useMemo(
    () =>
      new V2AssessmentOrchestrator({
        adapter,
        store: workspaceStore,
      }),
    [adapter, workspaceStore],
  );

  const isDemoSandbox =
    authState === 'demo_sandbox' || user?.user_id === DEMO_SANDBOX_ACTOR_ID;

  const ownerNamespace = useMemo(
    () =>
      buildOwnerNamespace({
        apiMode: config.apiMode,
        actorId: user?.user_id ?? GUEST_LOCAL_ACTOR_ID,
        isDemoSandbox,
      }),
    [config.apiMode, user?.user_id, isDemoSandbox],
  );

  currentOwnerRef.current = user ? ownerNamespace : null;
  const existingBackups = useMemo(
    () => authState === 'authenticated' ? interruptionBackups.current.get(ownerNamespace) : undefined,
    [authState, ownerNamespace, backupRevision],
  );

  const legacyActorId = useMemo(() => {
    if (isDemoSandbox) return DEMO_SANDBOX_ACTOR_ID;
    return user?.user_id ?? GUEST_LOCAL_ACTOR_ID;
  }, [isDemoSandbox, user?.user_id]);

  const refreshPipelines = useCallback(() => {
    setActivePipelines(workspaceStore.listPipelines(ownerNamespace));
  }, [workspaceStore, ownerNamespace]);

  const refreshCapabilities = useCallback(async () => {
    const capRes = await adapter.getCapabilities();
    if (capRes.ok) {
      setCapabilities(capRes.data);
    }
  }, [adapter]);

  useEffect(() => {
    let cancelled = false;
    async function bootstrapSession() {
      const epoch = adapter.getAuthEpoch();
      const [capRes, meRes] = await Promise.all([
        adapter.getCapabilities(),
        adapter.getCurrentSession(),
      ]);
      if (cancelled || epoch !== adapter.getAuthEpoch()) return;
      if (capRes.ok) {
        setCapabilities(capRes.data);
      }
      if (meRes.ok) {
        setUser(meRes.data.user);
        setPreferences(meRes.data.preferences);
        setExpiresAt(meRes.data.expires_at);
        setAuthState(
          meRes.data.user.user_id === DEMO_SANDBOX_ACTOR_ID
            ? 'demo_sandbox'
            : 'authenticated',
        );
      } else {
        setUser(null);
        setAuthState('anonymous');
      }
    }
    void bootstrapSession();
    return () => {
      cancelled = true;
    };
  }, [adapter]);

  // Load owner-scoped target band & pipelines whenever ownerNamespace changes
  useEffect(() => {
    const goal = workspaceStore.loadOnboardingGoal(ownerNamespace);
    setTargetBandState(goal.targetBand);
    refreshPipelines();
  }, [workspaceStore, ownerNamespace, refreshPipelines]);

  // Sync theme, reduce-motion, and focus mode to document root/body
  useEffect(() => {
    if (typeof document === 'undefined') return;
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  useEffect(() => {
    if (typeof document === 'undefined') return;
    document.body.classList.toggle('reduce-motion', reduceMotion);
  }, [reduceMotion]);

  useEffect(() => {
    if (typeof document === 'undefined') return;
    document.body.classList.toggle('is-focus-mode', focusMode);
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && focusMode) {
        setFocusModeState(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [focusMode]);

  // Browser beforeunload guard ONLY when dirty workspaces exist (V2-04, V21-03)
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const onBeforeUnload = (ev: BeforeUnloadEvent) => {
      if (dirtyRegistry.getBlockingWorkspaces(ownerNamespace).length > 0) {
        ev.preventDefault();
        ev.returnValue = '';
      }
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirtyRegistry, ownerNamespace]);

  // Browser Back/Forward popstate guard without infinite loops (§13.1)
  const lastCommittedUrlRef = useRef<string>('/');
  const suppressPopstateOnceRef = useRef(false);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    lastCommittedUrlRef.current = `${window.location.pathname}${window.location.search}`;
  }, [pathname]);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const onPopState = () => {
      if (suppressPopstateOnceRef.current) {
        suppressPopstateOnceRef.current = false;
        return;
      }
      const blocking = dirtyRegistry.getBlockingWorkspaces(ownerNamespace);
      if (blocking.length === 0) {
        lastCommittedUrlRef.current = `${window.location.pathname}${window.location.search}`;
        return;
      }
      const destinationUrl = `${window.location.pathname}${window.location.search}`;
      if (destinationUrl === lastCommittedUrlRef.current) return;

      suppressPopstateOnceRef.current = true;
      window.history.pushState(null, '', lastCommittedUrlRef.current);
      setGuardModal({
        kind: 'navigate',
        targetHref: destinationUrl,
        blockingEntries: blocking,
        saveErrorMsg: null,
      });
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, [dirtyRegistry, ownerNamespace]);

  const pushToast = useCallback(
    (message: string, tone: ToastItem['tone'] = 'default') => {
      const id = createStrongUuid();
      setToasts((prev) => [...prev.slice(-3), { id, message, tone }]);
    },
    [],
  );

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const setTheme = useCallback((next: 'light' | 'dark') => {
    setThemeState(next);
  }, []);

  const setReduceMotion = useCallback((next: boolean) => {
    setReduceMotionState(next);
  }, []);

  const setFocusMode = useCallback((next: boolean) => {
    setFocusModeState(next);
  }, []);

  const setTargetBand = useCallback(
    (band: number) => {
      setTargetBandState(band);
      const cur = workspaceStore.loadOnboardingGoal(ownerNamespace);
      workspaceStore.saveOnboardingGoal(ownerNamespace, {
        ...cur,
        targetBand: band,
      });
    },
    [workspaceStore, ownerNamespace],
  );

  const enterDemoSandbox = useCallback(
    (targetHref = '/home') => {
      if (!fixtureAdapter) {
        pushToast(
          'Chế độ Demo chỉ bật trong môi trường kiểm thử tách biệt; vui lòng đăng nhập bằng tài khoản học viên.',
          'warning',
        );
        router.push('/login');
        return;
      }
      timerEngine.clearOwner(ownerNamespace);
      dirtyRegistry.clearOwner(ownerNamespace);
      const session = fixtureAdapter.enterDemoSandbox();
      setUser(session.user);
      setPreferences(session.preferences);
      setAuthState('demo_sandbox');
      router.push(sanitizeInternalNextHref(targetHref));
    },
    [
      fixtureAdapter,
      timerEngine,
      dirtyRegistry,
      ownerNamespace,
      pushToast,
      router,
    ],
  );

  const loginWithCredentials = useCallback(
    async (
      payload: LoginRequest,
    ): Promise<SwApiResult<{ user: UserSummaryV2 }>> => {
      const res = await adapter.login(payload);
      if (!res.ok) {
        return res;
      }
      timerEngine.clearOwner(ownerNamespace);
      dirtyRegistry.clearOwner(ownerNamespace);
      setUser(res.data.user);
      setPreferences(res.data.preferences);
      setExpiresAt(res.data.expires_at);
      setAuthState('authenticated');
      announceLiveSessionChange(adapter);
      void refreshCapabilities();
      return {
        ok: true,
        status: res.status,
        data: { user: res.data.user },
      };
    },
    [
      adapter,
      timerEngine,
      dirtyRegistry,
      ownerNamespace,
      refreshCapabilities,
    ],
  );

  const updateUserPreferences = useCallback(
    async (
      patch: UpdateUserPreferencesRequest,
    ): Promise<SwApiResult<UserPreferencesDTO>> => {
      const res = await adapter.updatePreferences(patch);
      if (res.ok) {
        setPreferences(res.data);
      }
      return res;
    },
    [adapter],
  );

  const setApiProfilePreference = useCallback(
    (profile: ResolvedV2Profile) => {
      adapter.setActiveProfile(profile);
    },
    [adapter],
  );

  const executeImmediateLogout = useCallback(async () => {
    const prevOwner = ownerNamespace;
    const result = await adapter.logout();
    if (!result.ok && result.error.code === 'stale_auth_epoch') return;
    if (!result.ok && result.error.category !== 'unauthorized') {
      pushToast('Chưa xác nhận đăng xuất. Hãy kiểm tra kết nối rồi thử lại.', 'danger');
      return;
    }
    announceLiveSessionChange(adapter);
    timerEngine.clearOwner(prevOwner);
    dirtyRegistry.clearOwner(prevOwner);
    setFocusModeState(false);
    setUser(null);
    setPreferences(DEFAULT_PREFERENCES);
    setExpiresAt(null);
    setAuthState('anonymous');
    setGuardModal(null);
    router.replace('/login');
  }, [adapter, ownerNamespace, timerEngine, dirtyRegistry, pushToast, router]);

  const guardedNavigate = useCallback(
    (href: string) => {
      const currentFull =
        typeof window !== 'undefined'
          ? `${window.location.pathname}${window.location.search}`
          : pathname;
      if (href === currentFull) return;

      const blocking = dirtyRegistry.getBlockingWorkspaces(ownerNamespace);
      if (blocking.length === 0) {
        router.push(href);
        return;
      }
      setGuardModal({
        kind: 'navigate',
        targetHref: href,
        blockingEntries: blocking,
        saveErrorMsg: null,
      });
    },
    [dirtyRegistry, ownerNamespace, pathname, router],
  );

  const requestIntentionalLogout = useCallback(() => {
    const blocking = dirtyRegistry.getBlockingWorkspaces(ownerNamespace);
    if (blocking.length === 0) {
      void executeImmediateLogout();
      return;
    }
    setGuardModal({
      kind: 'logout',
      targetHref: '/login',
      blockingEntries: blocking,
      saveErrorMsg: null,
    });
  }, [dirtyRegistry, ownerNamespace, executeImmediateLogout]);

  const handleGuardSaveAndProceed = useCallback(async () => {
    if (!guardModal) return;
    for (const entry of dirtyRegistry.getBlockingWorkspaces(ownerNamespace)) {
      if (entry.hasActiveRecording) {
        setGuardModal({
          ...guardModal,
          saveErrorMsg:
            'Đang có phiên thu âm Micro trực tiếp chưa bấm Dừng. Vui lòng dừng thu âm hoặc chọn Bỏ nháp để rời trang.',
        });
        return;
      }
      const res = await entry.flushSave();
      if (!res.ok) {
        // V2-05 & V21-02: Never masquerade save failure as saved! Keep user safe on page and offer .txt backup.
        setGuardModal({
          ...guardModal,
          saveErrorMsg:
            'Không thể lưu bền vững vào bộ nhớ trình duyệt (bộ nhớ đầy hoặc xung đột tab). Hãy bấm "Tải bản sao lưu .txt" trước khi rời trang!',
        });
        return;
      }
    }

    const nextTarget = guardModal.targetHref;
    const isLogout = guardModal.kind === 'logout';
    dirtyRegistry.clearOwner(ownerNamespace);
    setGuardModal(null);
    if (isLogout) {
      await executeImmediateLogout();
    } else if (nextTarget) {
      router.push(nextTarget);
    }
  }, [
    guardModal,
    dirtyRegistry,
    ownerNamespace,
    executeImmediateLogout,
    router,
  ]);

  const handleGuardExportBackups = useCallback(() => {
    if (!guardModal) return;
    for (const entry of guardModal.blockingEntries) {
      const backup = entry.exportBackupTxt();
      triggerTxtBackupDownload(backup.fileName, backup.content);
    }
    pushToast('Đã tải tệp sao lưu .txt về máy tính của bạn.', 'success');
  }, [guardModal, pushToast]);

  const handleGuardDiscardAndProceed = useCallback(async () => {
    if (!guardModal) return;
    const nextTarget = guardModal.targetHref;
    const isLogout = guardModal.kind === 'logout';
    dirtyRegistry.clearOwner(ownerNamespace);
    setGuardModal(null);
    if (isLogout) {
      await executeImmediateLogout();
    } else if (nextTarget) {
      router.push(nextTarget);
    }
  }, [
    guardModal,
    dirtyRegistry,
    ownerNamespace,
    executeImmediateLogout,
    router,
  ]);

  const openIllustrativeSample = useCallback((skill: 'speaking' | 'writing') => {
    setSampleModalSkill(skill);
  }, []);

  const contextValue: LumiBandContextValue = useMemo(
    () => ({
      config,
      adapter,
      fixtureAdapter,
      workspaceStore,
      audioRepo,
      timerEngine,
      dirtyRegistry,
      orchestrator,
      authState,
      user,
      preferences,
      capabilities,
      ownerNamespace,
      legacyActorId,
      theme,
      setTheme,
      reduceMotion,
      setReduceMotion,
      focusMode,
      setFocusMode,
      sidebarCollapsed,
      setSidebarCollapsed,
      targetBand,
      setTargetBand,
      activePipelines,
      refreshPipelines,
      refreshCapabilities,
      enterDemoSandbox,
      loginWithCredentials,
      updateUserPreferences,
      setApiProfilePreference,
      guardedNavigate,
      requestIntentionalLogout,
      pushToast,
      dismissToast,
      openIllustrativeSample,
    }),
    [
      config,
      adapter,
      fixtureAdapter,
      workspaceStore,
      audioRepo,
      timerEngine,
      dirtyRegistry,
      orchestrator,
      authState,
      user,
      preferences,
      capabilities,
      ownerNamespace,
      legacyActorId,
      theme,
      setTheme,
      reduceMotion,
      setReduceMotion,
      focusMode,
      setFocusMode,
      sidebarCollapsed,
      targetBand,
      setTargetBand,
      activePipelines,
      refreshPipelines,
      refreshCapabilities,
      enterDemoSandbox,
      loginWithCredentials,
      updateUserPreferences,
      setApiProfilePreference,
      guardedNavigate,
      requestIntentionalLogout,
      pushToast,
      dismissToast,
      openIllustrativeSample,
    ],
  );

  const spkSample = LUMIBAND_SPEAKING_CATALOG[0];
  const wrtSample = LUMIBAND_WRITING_CATALOG[0];

  return (
    <LumiBandContext.Provider value={contextValue}>
      <a href="#main-content" className="skip-link">
        Chuyển thẳng tới nội dung chính
      </a>

      {existingBackups?.size ? (
        <div className="banner banner-warning" role="status" data-testid="interrupted-work-backup">
          <div>
            <strong>Phiên trước đã gián đoạn.</strong>
            <p>Bạn có thể tải bản sao tạm của phần việc còn mở trước khi tiếp tục.</p>
            {Array.from(existingBackups.entries()).map(([id, backup]) => (
              <div key={id}>
                <button type="button" className="btn btn-secondary btn-sm"
                  onClick={() => triggerTxtBackupDownload(backup.fileName, backup.content)}>
                  Tải bản sao {backup.title}
                </button>
                {backup.audio ? <button type="button" className="btn btn-secondary btn-sm" onClick={() => {
                  const audio = backup.audio!;
                  const url = URL.createObjectURL(audio.blob);
                  const link = document.createElement('a');
                  link.href = url;
                  link.download = audio.fileName;
                  link.click();
                  setTimeout(() => URL.revokeObjectURL(url), 1_000);
                }}>Tải bản sao âm thanh</button> : null}
              </div>
            ))}
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => {
              interruptionBackups.current.delete(ownerNamespace);
              setBackupRevision((prev) => prev + 1);
            }}>Đóng thông báo và xóa bản sao tạm</button>
          </div>
        </div>
      ) : null}
      <React.Fragment key={ownerNamespace}>{children}</React.Fragment>

      {/* Persistent Dismissible Toast Stack (Modern Web Guidance persistent-toast-notifications) */}
      {toasts.length > 0 ? (
        <div
          className="toast-stack"
          role="region"
          aria-label="Thông báo trạng thái"
        >
          {toasts.map((t) => (
            <div
              key={t.id}
              className={`toast${t.tone !== 'default' ? ` toast-${t.tone}` : ''}`}
              role={t.tone === 'danger' ? 'alert' : 'status'}
            >
              <span>{t.message}</span>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ color: '#FFFFFF', minHeight: 30, padding: '2px 8px' }}
                onClick={() => dismissToast(t.id)}
                aria-label="Đóng thông báo"
              >
                <LumiIcon name="close" size="sm" />
              </button>
            </div>
          ))}
        </div>
      ) : null}

      {/* Unified Dirty-Workspace Navigation & Intentional Logout Protection Modal (V2-04, V21-02, V21-03) */}
      <AtelierDialog
        open={guardModal !== null}
        title={
          guardModal?.kind === 'logout'
            ? 'Bảo vệ bài làm trước khi đăng xuất'
            : 'Bạn đang có bài làm chưa lưu ổn định'
        }
        onClose={() => setGuardModal(null)}
        testId="dirty-workspace-guard-dialog"
      >
        {guardModal ? (
          <div className="stack-md">
            <div className="mimi-companion">
              <MimiMascot pose="thinking" animated={false} />
              <div className="mimi-companion-body stack-xs">
                <strong>
                  Đang mở:{' '}
                  {guardModal.blockingEntries.map((e) => e.titleVi).join(', ')}
                </strong>
                <p className="field-hint">
                  Hệ thống chặn chuyển trang hoặc đăng xuất ngầm để bạn không mất
                  nháp, bản thu đang dở hoặc phiên bản xung đột giữa các tab.
                </p>
              </div>
            </div>

            {guardModal.saveErrorMsg ? (
              <div className="banner banner-danger" role="alert">
                <div>{guardModal.saveErrorMsg}</div>
              </div>
            ) : null}

            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: 10,
                justifyContent: 'flex-end',
              }}
            >
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => setGuardModal(null)}
                data-testid="guard-stay-button"
              >
                Ở lại làm tiếp
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={handleGuardExportBackups}
                data-testid="guard-download-backup-button"
              >
                <LumiIcon name="download" size="sm" />
                <span>Tải bản sao lưu .txt</span>
              </button>
              <button
                type="button"
                className="btn btn-danger"
                onClick={() => void handleGuardDiscardAndProceed()}
                data-testid="guard-discard-button"
              >
                {guardModal.kind === 'logout'
                  ? 'Bỏ nháp & Đăng xuất'
                  : 'Rời trang không lưu'}
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void handleGuardSaveAndProceed()}
                data-testid="guard-save-proceed-button"
              >
                <LumiIcon name="save" size="sm" />
                <span>
                  {guardModal.kind === 'logout'
                    ? 'Lưu nháp & Đăng xuất'
                    : 'Lưu nháp & Chuyển trang'}
                </span>
              </button>
            </div>
          </div>
        ) : null}
      </AtelierDialog>

      {/* Isolated Illustrative Sample Report Modal (Never mixes into real history or metrics!) */}
      <AtelierDialog
        open={sampleModalSkill !== null}
        title={
          sampleModalSkill === 'speaking'
            ? 'Báo cáo mẫu minh họa Speaking (Dữ liệu mẫu tách biệt)'
            : 'Báo cáo mẫu minh họa Writing (Dữ liệu mẫu tách biệt)'
        }
        onClose={() => setSampleModalSkill(null)}
        variant="wide"
        testId="illustrative-sample-dialog"
      >
        {sampleModalSkill === 'speaking' ? (
          <div className="stack-md">
            <div className="banner banner-info">
              <div>
                <strong>Nguồn gốc minh bạch:</strong> Đây là báo cáo mẫu cố định
                để bạn hình dung cách đọc 4 tiêu chí trước khi thu âm; dữ liệu
                mẫu này không bao giờ ghi vào Nhật ký hay Tiến độ thật của bạn.
              </div>
            </div>
            <div className="flex-between">
              <div className="stack-xs">
                <span className="badge badge-speaking">
                  {spkSample.partLabel} · {spkSample.title}
                </span>
                <p className="field-hint">{spkSample.prompt}</p>
              </div>
              <div
                className="band-pill-xl"
                style={{ background: 'var(--speaking-accent)' }}
              >
                <span className="band-num">
                  {spkSample.illustrativeSample.overallBand.toFixed(1)}
                </span>
                <span className="band-lbl">Mẫu minh họa</span>
              </div>
            </div>
            <div className="grid-2">
              <div className="card card-paper stack-xs">
                <strong>
                  FC: {spkSample.illustrativeSample.fc.toFixed(1)}
                </strong>
                <p className="field-hint">
                  {spkSample.illustrativeSample.fcNote}
                </p>
              </div>
              <div className="card card-paper stack-xs">
                <strong>
                  LR: {spkSample.illustrativeSample.lr.toFixed(1)}
                </strong>
                <p className="field-hint">
                  {spkSample.illustrativeSample.lrNote}
                </p>
              </div>
              <div className="card card-paper stack-xs">
                <strong>
                  GRA: {spkSample.illustrativeSample.gra.toFixed(1)}
                </strong>
                <p className="field-hint">
                  {spkSample.illustrativeSample.graNote}
                </p>
              </div>
              <div className="card card-paper stack-xs">
                <strong>P: {spkSample.illustrativeSample.p.toFixed(1)}</strong>
                <p className="field-hint">
                  {spkSample.illustrativeSample.pNote}
                </p>
              </div>
            </div>
            <div className="annotated-reader">
              {spkSample.illustrativeSample.transcript}
            </div>
          </div>
        ) : sampleModalSkill === 'writing' ? (
          <div className="stack-md">
            <div className="banner banner-info">
              <div>
                <strong>Nguồn gốc minh bạch:</strong> Đây là báo cáo mẫu cố định
                để tham khảo cách trình bày 4 tiêu chí; không bao giờ tính vào
                lịch sử nộp bài hay điểm thống kê cá nhân.
              </div>
            </div>
            <div className="flex-between">
              <div className="stack-xs">
                <span className="badge badge-writing">
                  {wrtSample.categoryLabel} · {wrtSample.title}
                </span>
                <p className="field-hint">{wrtSample.prompt}</p>
              </div>
              <div
                className="band-pill-xl"
                style={{ background: 'var(--writing-accent)' }}
              >
                <span className="band-num">
                  {wrtSample.illustrativeSample.overallBand.toFixed(1)}
                </span>
                <span className="band-lbl">Mẫu minh họa</span>
              </div>
            </div>
            <div className="grid-2">
              <div className="card card-paper stack-xs">
                <strong>
                  {wrtSample.illustrativeSample.firstCritCode}:{' '}
                  {wrtSample.illustrativeSample.c1.toFixed(1)}
                </strong>
                <p className="field-hint">
                  {wrtSample.illustrativeSample.c1Note}
                </p>
              </div>
              <div className="card card-paper stack-xs">
                <strong>
                  CC: {wrtSample.illustrativeSample.cc.toFixed(1)}
                </strong>
                <p className="field-hint">
                  {wrtSample.illustrativeSample.ccNote}
                </p>
              </div>
              <div className="card card-paper stack-xs">
                <strong>
                  LR: {wrtSample.illustrativeSample.lr.toFixed(1)}
                </strong>
                <p className="field-hint">
                  {wrtSample.illustrativeSample.lrNote}
                </p>
              </div>
              <div className="card card-paper stack-xs">
                <strong>
                  GRA: {wrtSample.illustrativeSample.gra.toFixed(1)}
                </strong>
                <p className="field-hint">
                  {wrtSample.illustrativeSample.graNote}
                </p>
              </div>
            </div>
            <div className="annotated-reader">
              {wrtSample.sampleReferenceEssay}
            </div>
          </div>
        ) : null}
      </AtelierDialog>
    </LumiBandContext.Provider>
  );
}

export interface GuardedLinkProps
  extends Omit<React.AnchorHTMLAttributes<HTMLAnchorElement>, 'href'> {
  readonly href: string;
  readonly children: React.ReactNode;
}

export function GuardedLink({
  href,
  onClick,
  children,
  ...rest
}: GuardedLinkProps) {
  const { guardedNavigate } = useLumiBand();
  return (
    <Link
      href={href}
      onClick={(e) => {
        onClick?.(e);
        if (
          e.defaultPrevented ||
          e.button !== 0 ||
          e.metaKey ||
          e.ctrlKey ||
          e.shiftKey ||
          e.altKey
        ) {
          return;
        }
        e.preventDefault();
        guardedNavigate(href);
      }}
      {...rest}
    >
      {children}
    </Link>
  );
}
