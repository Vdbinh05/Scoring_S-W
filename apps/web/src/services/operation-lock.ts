import { sha256Utf8Sync } from '@/services/security-utils';

const activeOperations = new Set<string>();

export type OperationLockFailure = 'busy' | 'unsupported';

export const SECURE_OPERATION_MESSAGE_VI =
  'Để gửi bài an toàn, hãy mở LumiBand qua HTTPS hoặc localhost bằng trình duyệt hỗ trợ đồng bộ giữa các thẻ.';

export async function withOperationLock<T>(
  scope: string,
  run: () => Promise<T>,
  unavailable: (reason: OperationLockFailure) => T,
): Promise<T> {
  const key = 'lumiband:operation:' + sha256Utf8Sync(scope);
  if (activeOperations.has(key)) return unavailable('busy');
  activeOperations.add(key);
  let entered = false;
  try {
    if (typeof window === 'undefined') {
      entered = true;
      return await run();
    }
    if (!window.isSecureContext || !navigator.locks) return unavailable('unsupported');
    return await navigator.locks.request(key, { ifAvailable: true }, (lock) => {
      if (!lock) return unavailable('busy');
      entered = true;
      return run();
    });
  } catch (error) {
    if (entered) throw error;
    return unavailable('unsupported');
  } finally {
    activeOperations.delete(key);
  }
}
