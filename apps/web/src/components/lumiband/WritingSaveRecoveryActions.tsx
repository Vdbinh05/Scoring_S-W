'use client';

import { triggerTxtBackupDownload } from '@/services/workspace-store';

export function WritingSaveRecoveryActions({ fileName, draft, busy, retry, dismiss }: {
  fileName: string;
  draft: string;
  busy: boolean;
  retry: () => Promise<void>;
  dismiss: () => void;
}) {
  return (
    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
      <button type="button" className="btn btn-writing btn-sm" disabled={busy} onClick={() => void retry()}>
        Thử lưu lại và nộp
      </button>
      <button type="button" className="btn btn-secondary btn-sm"
        onClick={() => triggerTxtBackupDownload(fileName, draft)}>
        Tải bản sao .txt
      </button>
      <button type="button" className="btn btn-ghost btn-sm" onClick={dismiss}>
        Đóng và giữ bản nháp
      </button>
    </div>
  );
}
