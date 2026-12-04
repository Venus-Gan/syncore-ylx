import {useEffect, useId, useRef, type ReactNode} from 'react';

interface DialogProps {
  title: string;
  description?: ReactNode;
  busy?: boolean;
  error?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}

/** 轻量模态框：Escape 关闭、打开时聚焦首个可输入控件、背景点击不误关。 */
export function Dialog({title, description, busy, error, onClose, children, footer}: DialogProps) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const focusTarget = panelRef.current?.querySelector<HTMLElement>(
      'input:not([disabled]), textarea:not([disabled]), button[data-autofocus]:not([disabled])',
    );
    focusTarget?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [busy, onClose]);

  return (
    <div className="dialog-backdrop" role="presentation">
      <div className="dialog-panel" role="dialog" aria-modal="true" aria-labelledby={titleId} ref={panelRef}>
        <h2 className="dialog-title" id={titleId}>{title}</h2>
        {description && <div className="dialog-description">{description}</div>}
        {children}
        {error && <p className="dialog-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="dialog-button" onClick={onClose} disabled={busy}>取消</button>
          {footer}
        </div>
      </div>
    </div>
  );
}
