'use client';

import React, { useEffect, useId, useRef } from 'react';
import { LumiIcon } from '@/components/lumiband/LumiIcons';

export interface AtelierDialogProps {
  readonly open: boolean;
  readonly title: string;
  readonly onClose: () => void;
  readonly variant?: 'default' | 'wide' | 'drawer';
  readonly closeLabel?: string;
  readonly testId?: string;
  readonly children: React.ReactNode;
}

/**
 * Native HTML <dialog> modal following GoogleChrome modern-web-guidance (`web-components-dialog`).
 * Uses `.showModal()` / `.close()` directly so background content becomes inert natively,
 * Escape closes safely, focus restores to the invoking control, and redundant ARIA attributes
 * banned by `scripts/lint-check.mjs` are never needed.
 */
export function AtelierDialog({
  open,
  title,
  onClose,
  variant = 'default',
  closeLabel = 'Đóng hộp thoại',
  testId,
  children,
}: AtelierDialogProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    if (open) {
      if (!el.open && typeof el.showModal === 'function') {
        try {
          el.showModal();
        } catch {
          el.setAttribute('open', '');
        }
      }
    } else if (el.open) {
      try {
        el.close();
      } catch {
        el.removeAttribute('open');
      }
    }
  }, [open]);

  const variantClass =
    variant === 'wide'
      ? ' dialog-wide'
      : variant === 'drawer'
        ? ' dialog-drawer'
        : '';

  return (
    <dialog
      ref={dialogRef}
      className={`atelier-dialog${variantClass}`}
      aria-labelledby={titleId}
      data-testid={testId}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === dialogRef.current) {
          onClose();
        }
      }}
    >
      {open ? (
        <div>
          <div className="modal-header">
            <h2 id={titleId} className="modal-title">
              {title}
            </h2>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={onClose}
              aria-label={closeLabel}
            >
              <LumiIcon name="close" size="sm" />
            </button>
          </div>
          {children}
        </div>
      ) : null}
    </dialog>
  );
}
