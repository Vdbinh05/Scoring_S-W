import { SECURE_OPERATION_MESSAGE_VI, withOperationLock } from '@/services/operation-lock';
import { createStrongUuid, sha256BytesSync, sha256Utf8Sync } from '@/services/security-utils';
import type {
  SwApiResult,
  SwApiV2Adapter,
  UploadSpeakingAudioParamsV2,
  UploadVisualAssetParamsV2,
} from '@/services/sw-api-v2-client';

interface UploadIntent {
  readonly scope: string;
  // A file chooser can explicitly replace an artifact already attached in this view.
  readonly replaceArtifactId?: string;
}

interface UploadReceipt {
  readonly key: string;
  readonly artifactId: string | null;
}

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

function uploadBlocked(code: string, message: string): Extract<SwApiResult<never>, { ok: false }> {
  return {
    ok: false,
    error: {
      code,
      category: 'capability_disabled',
      httpStatus: null,
      rawMessage: message,
      userTitleVi: 'Chưa tải được tệp',
      userMessageVi: message,
      recoveryHintVi: 'Giữ tệp gốc để có thể thử lại.',
      retryable: true,
      retryAfterSeconds: null,
      requestId: null,
      details: [],
    },
  };
}

function saveReceipt(storage: Storage, key: string, receipt: UploadReceipt): void {
  const serialized = JSON.stringify(receipt);
  storage.setItem(key, serialized);
  if (storage.getItem(key) !== serialized) throw new Error('Upload receipt read-back failed');
}

async function upload<T>(params: {
  adapter: SwApiV2Adapter;
  ownerNamespace: string;
  operation: string;
  intent: UploadIntent;
  file: Blob;
  metadata: object;
  send: (key: string) => Promise<SwApiResult<T>>;
  read: (id: string) => Promise<SwApiResult<T>>;
  artifactId: (data: T) => string;
}): Promise<SwApiResult<T>> {
  const epoch = params.adapter.getAuthEpoch();
  const staleSession = () => uploadBlocked('stale_session', 'Phiên đăng nhập đã thay đổi. Mở lại bài làm để tiếp tục.');
  let bytes: ArrayBuffer;
  try {
    bytes = await params.file.arrayBuffer();
  } catch {
    return uploadBlocked('file_read_failed', 'Không đọc được tệp trên thiết bị.');
  }
  const fingerprint = sha256Utf8Sync(JSON.stringify({
    file: sha256BytesSync(new Uint8Array(bytes)),
    type: params.file.type,
    metadata: params.metadata,
  }));
  const ownerKey = params.ownerNamespace + ':upload:';
  const operationSuffix = params.operation + ':' + fingerprint;
  const legacyKey = ownerKey + 'v1:' + operationSuffix;
  const key = ownerKey + 'v2:' + sha256Utf8Sync(params.intent.scope) + ':' + operationSuffix;
  return withOperationLock<SwApiResult<T>>(ownerKey + operationSuffix, async () => {
    if (epoch !== params.adapter.getAuthEpoch()) return staleSession();
    let storage: Storage;
    let receipt: UploadReceipt;
    let reconcile = false;
    const storageBlocked = () =>
      uploadBlocked('storage_unavailable', 'Chưa thể lưu thông tin tải tệp trên thiết bị.');
    try {
      storage = window.localStorage;
      const existing = storage.getItem(key);
      // Preserve keys written by FE-24, which did not include a scoped intent.
      const legacy = existing === null ? storage.getItem(legacyKey) : null;
      reconcile = existing !== null || legacy !== null;
      receipt = existing === null
        ? { key: legacy ?? createStrongUuid(), artifactId: null }
        : JSON.parse(existing) as UploadReceipt;
      if (!receipt || !UUID_V4.test(receipt.key)
        || (receipt.artifactId !== null && (typeof receipt.artifactId !== 'string' || !receipt.artifactId))) {
        return uploadBlocked('receipt_invalid', 'Thông tin tải tệp trước đó không đọc được.');
      }
      if (params.intent.replaceArtifactId && receipt.artifactId === params.intent.replaceArtifactId) {
        receipt = { key: createStrongUuid(), artifactId: null };
        reconcile = false;
      }
      saveReceipt(storage, key, receipt);
      if (legacy !== null) storage.removeItem(legacyKey);
    } catch {
      return storageBlocked();
    }

    const verifyArtifact = async (artifactId: string): Promise<SwApiResult<T>> => {
      const artifact = await params.read(artifactId);
      if (epoch !== params.adapter.getAuthEpoch()) return staleSession();
      if (!artifact.ok && artifact.error.httpStatus === 404) {
        return uploadBlocked('artifact_missing', 'Tệp đã tải trước đây không còn trên máy chủ. Hãy chọn tệp thay thế hoặc thu lại.');
      }
      if (artifact.ok && params.artifactId(artifact.data) !== artifactId) {
        return uploadBlocked('artifact_mismatch', 'Máy chủ trả về tệp khác với tệp đã tải.');
      }
      return artifact;
    };

    if (receipt.artifactId) return verifyArtifact(receipt.artifactId);
    const result = await params.send(receipt.key);
    if (epoch !== params.adapter.getAuthEpoch()) return staleSession();
    if (!result.ok) {
      if (result.error.category === 'network_timeout' || result.error.category === 'idempotency_in_progress') {
        return uploadBlocked('upload_outcome_unknown', 'Chưa xác nhận được tệp đã tải. Giữ nguyên tệp và thử lại để kiểm tra lượt tải này.');
      }
      return result;
    }
    const artifactId = params.artifactId(result.data);
    try {
      saveReceipt(storage, key, { ...receipt, artifactId });
    } catch {
      return storageBlocked();
    }
    return reconcile ? verifyArtifact(artifactId) : result;
  }, (reason) => uploadBlocked(reason === 'busy' ? 'upload_busy' : 'upload_lock_unavailable',
    reason === 'busy' ? 'Tệp đang được tải ở một thẻ khác.' : SECURE_OPERATION_MESSAGE_VI,
  ));
}

export function uploadSpeakingAudio(
  adapter: SwApiV2Adapter,
  ownerNamespace: string,
  intent: UploadIntent,
  params: Omit<UploadSpeakingAudioParamsV2, 'idempotencyKey'>,
) {
  const { file, ...metadata } = params;
  const profileOverride = metadata.profileOverride ?? adapter.getActiveProfile();
  const frozen = { ...metadata, profileOverride };
  return upload({
    adapter, ownerNamespace, operation: 'audio', intent, file, metadata: frozen,
    send: (idempotencyKey) => adapter.uploadSpeakingAudioArtifact({ file, ...frozen, idempotencyKey }),
    read: (id) => adapter.getSpeakingAudioArtifact(id, profileOverride),
    artifactId: (artifact) => artifact.audio_artifact_id,
  });
}

export function uploadWritingVisual(
  adapter: SwApiV2Adapter,
  ownerNamespace: string,
  intent: UploadIntent,
  params: Omit<UploadVisualAssetParamsV2, 'idempotencyKey'>,
) {
  const { file, ...metadata } = params;
  return upload({
    adapter, ownerNamespace, operation: 'visual', intent, file, metadata,
    send: (idempotencyKey) => adapter.uploadVisualAsset({ file, ...metadata, idempotencyKey }),
    read: (id) => adapter.getVisualAsset(id),
    artifactId: (asset) => asset.visual_asset_id,
  });
}
