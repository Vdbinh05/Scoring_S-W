/**
 * Fail-closed runtime environment configuration and API version/profile resolver.
 * Remediates NATIVE-01:
 * - Unknown NEXT_PUBLIC_API_MODE, NEXT_PUBLIC_API_VERSION, or NEXT_PUBLIC_API_PROFILE
 *   fails closed immediately instead of silently falling back to V1 or fixture mode.
 * - Production builds block fixture mode unless NEXT_PUBLIC_ENABLE_FIXTURE_E2E is explicitly set
 *   for an isolated Playwright test build.
 */

export type ResolvedApiMode = 'live' | 'fixture';
export type ResolvedApiVersion = 'v2' | 'v1';
export type ResolvedV2Profile = 'custom-practice-v1' | 'legacy-c21';

export const SW_API_EXTENDED_PROFILE_HEADER_NAME = 'X-SW-API-Profile' as const;
export const SW_API_EXTENDED_PROFILE_VALUE = 'custom-practice-v1' as const;

export interface LumiBandEnvInput {
  readonly NODE_ENV?: string;
  readonly NEXT_PUBLIC_API_MODE?: string;
  readonly NEXT_PUBLIC_API_VERSION?: string;
  readonly NEXT_PUBLIC_API_PROFILE?: string;
  readonly NEXT_PUBLIC_API_BASE_URL?: string;
  readonly NEXT_PUBLIC_ENABLE_FIXTURE_E2E?: string;
}

export interface ValidLumiBandRuntimeConfig {
  readonly ok: true;
  readonly apiMode: ResolvedApiMode;
  readonly apiVersion: 'v2';
  readonly apiProfile: ResolvedV2Profile;
  readonly baseUrl: string;
  readonly isDevOrTest: boolean;
}

export interface InvalidLumiBandRuntimeConfig {
  readonly ok: false;
  readonly errorCode:
    | 'INVALID_API_MODE'
    | 'INVALID_API_VERSION'
    | 'INVALID_API_PROFILE'
    | 'INVALID_API_BASE_URL';
  readonly messageVi: string;
  readonly messageEn: string;
  readonly offendingValue: string;
}

export type ResolvedLumiBandRuntimeConfig =
  | ValidLumiBandRuntimeConfig
  | InvalidLumiBandRuntimeConfig;

export function resolveLumiBandRuntimeConfig(
  env?: LumiBandEnvInput,
): ResolvedLumiBandRuntimeConfig {
  const source: LumiBandEnvInput = env ?? {
    NODE_ENV: process.env.NODE_ENV,
    NEXT_PUBLIC_API_MODE: process.env.NEXT_PUBLIC_API_MODE,
    NEXT_PUBLIC_API_VERSION: process.env.NEXT_PUBLIC_API_VERSION,
    NEXT_PUBLIC_API_PROFILE: process.env.NEXT_PUBLIC_API_PROFILE,
    NEXT_PUBLIC_API_BASE_URL: process.env.NEXT_PUBLIC_API_BASE_URL,
    NEXT_PUBLIC_ENABLE_FIXTURE_E2E: process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E,
  };

  const nodeEnv = (source.NODE_ENV ?? 'development').trim().toLowerCase();
  const isProd = nodeEnv === 'production';
  const e2eOverride =
    source.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1';

  const rawMode = (source.NEXT_PUBLIC_API_MODE ?? '').trim().toLowerCase();
  if (rawMode !== '' && rawMode !== 'live' && rawMode !== 'fixture') {
    return {
      ok: false,
      errorCode: 'INVALID_API_MODE',
      offendingValue: source.NEXT_PUBLIC_API_MODE ?? '',
      messageVi: `Cấu hình NEXT_PUBLIC_API_MODE không hợp lệ (${source.NEXT_PUBLIC_API_MODE}). Chỉ chấp nhận "live" hoặc "fixture". Hệ thống đã khóa để không chuyển ngầm sang dữ liệu mẫu.`,
      messageEn: `Invalid NEXT_PUBLIC_API_MODE (${source.NEXT_PUBLIC_API_MODE}). Only "live" or "fixture" is accepted. Failing closed without fallback.`,
    };
  }

  const apiMode: ResolvedApiMode = rawMode === 'fixture' ? 'fixture' : 'live';
  if (apiMode === 'fixture' && isProd && !e2eOverride) {
    return {
      ok: false,
      errorCode: 'INVALID_API_MODE',
      offendingValue: rawMode,
      messageVi: 'Bản triển khai LumiBand cần kết nối máy chủ V2.',
      messageEn: 'Production LumiBand requires live mode. Fixture builds require the explicit test flag.',
    };
  }

  const rawVer = (source.NEXT_PUBLIC_API_VERSION ?? '').trim().toLowerCase();
  if (rawVer !== '' && rawVer !== 'v2') {
    return {
      ok: false,
      errorCode: 'INVALID_API_VERSION',
      offendingValue: source.NEXT_PUBLIC_API_VERSION ?? '',
      messageVi: 'LumiBand cần máy chủ API V2. Hãy kiểm tra cấu hình triển khai.',
      messageEn: 'LumiBand requires NEXT_PUBLIC_API_VERSION=v2.',
    };
  }

  const rawProfile = (source.NEXT_PUBLIC_API_PROFILE ?? '').trim();
  if (rawProfile !== '' && rawProfile !== 'custom-practice-v1'
    && (isProd || rawProfile !== 'legacy-c21')) {
    return {
      ok: false,
      errorCode: 'INVALID_API_PROFILE',
      offendingValue: rawProfile,
      messageVi: `Hồ sơ giao thức API không hợp lệ (${rawProfile}). Chỉ chấp nhận "custom-practice-v1" hoặc "legacy-c21".`,
      messageEn: `Unsupported NEXT_PUBLIC_API_PROFILE (${rawProfile}). Only "custom-practice-v1" or "legacy-c21" is accepted.`,
    };
  }
  const apiProfile: ResolvedV2Profile =
    rawProfile === 'legacy-c21' ? 'legacy-c21' : 'custom-practice-v1';

  const rawBase = (source.NEXT_PUBLIC_API_BASE_URL ?? '').trim();
  let baseUrl = '';
  if (rawBase !== '' && rawBase !== '/') {
    try {
      const parsed = new URL(rawBase);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return {
          ok: false,
          errorCode: 'INVALID_API_BASE_URL',
          offendingValue: rawBase,
          messageVi: 'Địa chỉ máy chủ API chỉ chấp nhận giao thức http hoặc https.',
          messageEn: 'NEXT_PUBLIC_API_BASE_URL must use http: or https: protocol.',
        };
      }
      baseUrl = rawBase.replace(/\/+$/, '');
    } catch {
      return {
        ok: false,
        errorCode: 'INVALID_API_BASE_URL',
        offendingValue: rawBase,
        messageVi: `Địa chỉ NEXT_PUBLIC_API_BASE_URL không đúng định dạng URL (${rawBase}).`,
        messageEn: `Malformed NEXT_PUBLIC_API_BASE_URL (${rawBase}).`,
      };
    }
  }

  return {
    ok: true,
    apiMode,
    apiVersion: 'v2',
    apiProfile,
    baseUrl,
    isDevOrTest: !isProd || e2eOverride,
  };
}
