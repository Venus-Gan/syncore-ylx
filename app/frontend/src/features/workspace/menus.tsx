import {useEffect, useRef, type ReactNode} from 'react';

export interface MenuItem {
  id: string;
  label: string;
  disabled?: boolean;
  reason?: string;
  danger?: boolean;
  onSelect: () => void;
}

interface ActionMenuProps {
  label: string;
  items: MenuItem[];
  onClose: () => void;
}

/** 行内 ⋯ 菜单：点击外部或 Escape 关闭；禁用项显示原因而不是隐藏。 */
export function ActionMenu({label, items, onClose}: ActionMenuProps) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      if (!ref.current?.contains(event.target as Node)) onClose();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    ref.current?.querySelector<HTMLButtonElement>('button:not([disabled])')?.focus();
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [onClose]);

  return (
    <div ref={ref} className="action-menu" role="menu" aria-label={label} onKeyDown={event => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose();
      }
    }}>
      {items.map(item => (
        <button
          key={item.id}
          type="button"
          role="menuitem"
          className={item.danger ? 'action-menu-item is-danger' : 'action-menu-item'}
          disabled={item.disabled}
          title={item.disabled ? item.reason : undefined}
          onClick={() => {
            onClose();
            item.onSelect();
          }}
        >
          <span>{item.label}</span>
          {item.disabled && item.reason && <small className="action-menu-reason">{item.reason}</small>}
        </button>
      ))}
    </div>
  );
}

interface InlineNameEditorProps {
  label: string;
  initialValue: string;
  busy: boolean;
  onSubmit: (value: string) => void;
  onCancel: () => void;
}

/** 行内重命名：Enter 提交、Escape 取消，失焦不提交，避免误触。 */
export function InlineNameEditor({
  label,
  initialValue,
  busy,
  onSubmit,
  onCancel,
}: InlineNameEditorProps) {
  const submit = (node: HTMLFormElement) => {
    const value = new FormData(node).get('name');
    const text = typeof value === 'string' ? value.trim() : '';
    if (text && text !== initialValue) onSubmit(text);
    else onCancel();
  };
  const trailing: ReactNode = busy ? <span className="inline-note">保存中…</span> : null;
  return (
    <form
      className="inline-rename"
      onSubmit={event => {
        event.preventDefault();
        submit(event.currentTarget);
      }}
      onKeyDown={event => {
        if (event.key === 'Escape') {
          event.preventDefault();
          onCancel();
        }
      }}
    >
      <input
        className="inline-rename-input"
        name="name"
        defaultValue={initialValue}
        aria-label={label}
        maxLength={200}
        disabled={busy}
        autoFocus
      />
      {trailing}
      <button type="submit" className="inline-rename-save" disabled={busy}>保存</button>
      <button type="button" className="inline-rename-cancel" onClick={onCancel} disabled={busy}>取消</button>
    </form>
  );
}