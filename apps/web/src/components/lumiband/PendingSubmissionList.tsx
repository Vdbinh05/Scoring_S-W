'use client';

import { useState } from 'react';
import { useLumiBand } from '@/components/lumiband/LumiBandProvider';
import type { PersistedPipelineRecord } from '@/services/workspace-store';

export function PendingSubmissionList({ skill, onRefresh }: {
  skill: 'speaking' | 'writing';
  onRefresh: () => Promise<void>;
}) {
  const { orchestrator, ownerNamespace, activePipelines, refreshPipelines } = useLumiBand();
  const [busy, setBusy] = useState<string | null>(null);
  const [feedback, setFeedback] = useState('');
  const pending = activePipelines.filter((record) =>
    record.ownerNamespace === ownerNamespace
    && record.kind.startsWith(skill)
    && !record.terminalResultIds.length
    && !record.steps.some((step) => step.jobState === 'cancelled' || step.jobState === 'rejected'),
  );

  async function resume(pipeline: PersistedPipelineRecord, retryJobId?: string) {
    setBusy(pipeline.pipelineId);
    setFeedback('');
    try {
      const result = await orchestrator.resumePersistedPipeline({ pipeline, ownerNamespace, retryJobId });
      setFeedback(result.ok ? 'Đã cập nhật kết quả.'
        : result.userMessageVi + ' ' + result.recoveryHintVi);
      refreshPipelines();
      await onRefresh();
    } finally {
      setBusy(null);
    }
  }

  if (!pending.length && !feedback) return null;
  return (
    <section className="card stack-sm" aria-label="Lượt nộp đang chờ">
      {pending.length > 0 ? <strong>Lượt nộp đang chờ</strong> : null}
      {pending.map((pipeline) => {
        const retry = pipeline.steps.find((step) => step.jobId
          && (step.jobState === 'failed' || step.jobState === 'deferred' || step.retryIdempotencyKey));
        return (
          <div key={pipeline.pipelineId} className="card card-paper stack-xs">
            <strong>{pipeline.titleSnapshot}</strong>
            <button type="button" className={'btn btn-sm btn-' + skill}
              disabled={busy !== null} onClick={() => void resume(pipeline, retry?.jobId ?? undefined)}>
              {busy === pipeline.pipelineId ? 'Đang kiểm tra' : retry ? 'Thử chấm lại' : 'Tiếp tục lượt nộp'}
            </button>
          </div>
        );
      })}
      {feedback ? <p role="status">{feedback}</p> : null}
    </section>
  );
}
