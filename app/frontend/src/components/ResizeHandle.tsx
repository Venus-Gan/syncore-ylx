import {ChevronLeft, ChevronRight} from 'lucide-react';
import {useRef, type KeyboardEvent, type PointerEvent} from 'react';

interface ResizeHandleProps {
  side: 'left' | 'right';
  width: number;
  min: number;
  max: number;
  step: number;
  label: string;
  controls: string;
  onResize: (width: number) => void;
  onReset: () => void;
}

/**
 * 分栏拖拽手柄：鼠标/触控拖动、方向键调整、双击复位。
 * 只调整相邻面板宽度，不改变 DOM 顺序，键盘与读屏都能识别其 separator 角色。
 */
export function ResizeHandle({
  side,
  width,
  min,
  max,
  step,
  label,
  controls,
  onResize,
  onReset,
}: ResizeHandleProps) {
  const drag = useRef<{pointerId: number; startX: number; startWidth: number} | null>(null);

  const finishDrag = (event?: PointerEvent<HTMLDivElement>) => {
    if (event && event.currentTarget.hasPointerCapture?.(event.pointerId)) {
      event.currentTarget.releasePointerCapture?.(event.pointerId);
    }
    drag.current = null;
    document.body.style.removeProperty('cursor');
    document.body.style.removeProperty('user-select');
  };

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    drag.current = {pointerId: event.pointerId, startX: event.clientX, startWidth: width};
    event.currentTarget.setPointerCapture?.(event.pointerId);
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
  };

  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const active = drag.current;
    if (!active || active.pointerId !== event.pointerId) return;
    const delta = side === 'left' ? event.clientX - active.startX : active.startX - event.clientX;
    onResize(active.startWidth + delta);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const grow = side === 'left' ? 'ArrowRight' : 'ArrowLeft';
    const shrink = side === 'left' ? 'ArrowLeft' : 'ArrowRight';
    if (event.key === grow) {
      event.preventDefault();
      onResize(width + step);
    } else if (event.key === shrink) {
      event.preventDefault();
      onResize(width - step);
    } else if (event.key === 'Home') {
      event.preventDefault();
      onResize(min);
    } else if (event.key === 'End') {
      event.preventDefault();
      onResize(max);
    }
  };

  return (
    <div
      className={'resize-handle resize-handle-' + side}
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-controls={controls}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={Math.round(width)}
      tabIndex={0}
      title={label + '：拖动调整，双击复位'}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
      onDoubleClick={onReset}
      onKeyDown={onKeyDown}
    >
      <span className="resize-grip" aria-hidden="true">
        {side === 'left' ? <ChevronLeft size={11} /> : <ChevronRight size={11} />}
      </span>
    </div>
  );
}