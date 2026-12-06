import {useId, useRef, type ReactNode} from 'react';
import {createPortal} from 'react-dom';
import {useModalA11y} from './useModalA11y';

interface DialogProps {
  title: string;
  description?: ReactNode;
  busy?: boolean;
  error?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}

/**
 * 挂在 document.body 上的轻量模态框。
 * 侧栏的 backdrop-filter 会建立新的包含块，因此不能把 fixed 弹窗留在 Sidebar 内部。
 */
export function Dialog({title, description, busy, error, onClose, children, footer}: DialogProps) {
  const titleId = useId();
  const descriptionId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  useModalA11y(panelRef, onClose, {busy});

  return createPortal(
    <div className="dialog-backdrop" role="presentation">
      <div
        className="dialog-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
        ref={panelRef}
      >
        <h2 className="dialog-title" id={titleId}>{title}</h2>
        {description && <div className="dialog-description" id={descriptionId}>{description}</div>}
        {children}
        {error && <p className="dialog-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button type="button" className="dialog-button" onClick={onClose} disabled={busy}>取消</button>
          {footer}
        </div>
      </div>
    </div>,
    document.body,
  );
}
