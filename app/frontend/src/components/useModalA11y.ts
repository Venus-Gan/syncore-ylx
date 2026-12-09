import {useEffect, useRef, type RefObject} from 'react';

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

interface ModalA11yOptions {
  busy?: boolean;
  active?: boolean;
}

/**
 * 模态层通用可访问性：滚动锁、初始焦点、Tab 焦点陷阱、Escape 关闭和焦点恢复。
 * 背景点击不关闭，避免表单填写中被误触丢失。
 */
export function useModalA11y(
  panelRef: RefObject<HTMLElement | null>,
  onClose: () => void,
  options: ModalA11yOptions = {},
) {
  const active = options.active ?? true;
  const latestRef = useRef({busy: options.busy ?? false, onClose});
  latestRef.current = {busy: options.busy ?? false, onClose};

  useEffect(() => {
    if (!active) return;
    const panel = panelRef.current;
    const previousActive = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const body = document.body;
    const previousOverflow = body.style.overflow;
    body.style.overflow = 'hidden';

    const focusables = () => Array.from(panel?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []);

    const initial =
      panel?.querySelector<HTMLElement>('[data-autofocus]:not([disabled])') ??
      panel?.querySelector<HTMLElement>('input:not([disabled]), textarea:not([disabled]), select:not([disabled])') ??
      focusables()[0] ??
      panel;
    initial?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (!latestRef.current.busy) {
          event.preventDefault();
          latestRef.current.onClose();
        }
        return;
      }
      if (event.key !== 'Tab' || !panel) return;
      const candidates = focusables();
      if (candidates.length === 0) {
        event.preventDefault();
        panel.focus();
        return;
      }
      const first = candidates[0];
      const last = candidates[candidates.length - 1];
      const active = document.activeElement;
      if (event.shiftKey && (active === first || !panel.contains(active))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (active === last || !panel.contains(active))) {
        event.preventDefault();
        first.focus();
      }
    };

    const onFocusIn = (event: FocusEvent) => {
      if (panel && event.target instanceof Node && !panel.contains(event.target)) {
        focusables()[0]?.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('focusin', onFocusIn);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('focusin', onFocusIn);
      body.style.overflow = previousOverflow;
      previousActive?.focus();
    };
  }, [panelRef, active]);
}