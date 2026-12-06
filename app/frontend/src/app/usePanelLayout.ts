import {useCallback, useEffect, useState} from 'react';

export const DEFAULT_PANEL_LAYOUT: PanelLayout = {
  left: 238,
  right: 292,
  leftCollapsed: false,
  rightCollapsed: false,
};

export interface PanelLayout {
  left: number;
  right: number;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
}

export const PANEL_LIMITS = {
  left: {min: 200, max: 360},
  right: {min: 240, max: 420},
  centerMin: 480,
} as const;

const STORAGE_KEY = 'syncore-workbench-layout';
const KEYBOARD_STEP = 16;

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, Math.round(value)));
}

function widthLimit(side: 'left' | 'right', otherWidth: number) {
  const config = PANEL_LIMITS[side];
  const viewport = typeof window === 'undefined' ? 1440 : window.innerWidth;
  const available = viewport - PANEL_LIMITS.centerMin - otherWidth;
  return clamp(available, config.min, config.max);
}

function loadLayout(): PanelLayout {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_PANEL_LAYOUT;
    const parsed = JSON.parse(raw) as Partial<PanelLayout>;
    const left = Number(parsed.left);
    const right = Number(parsed.right);
    return {
      left: Number.isFinite(left) ? left : DEFAULT_PANEL_LAYOUT.left,
      right: Number.isFinite(right) ? right : DEFAULT_PANEL_LAYOUT.right,
      leftCollapsed: parsed.leftCollapsed === true,
      rightCollapsed: parsed.rightCollapsed === true,
    };
  } catch {
    return DEFAULT_PANEL_LAYOUT;
  }
}

function normalize(layout: PanelLayout): PanelLayout {
  const leftMax = widthLimit('left', layout.rightCollapsed ? 0 : layout.right);
  const rightMax = widthLimit('right', layout.leftCollapsed ? 0 : layout.left);
  return {
    ...layout,
    left: clamp(layout.left, PANEL_LIMITS.left.min, leftMax),
    right: clamp(layout.right, PANEL_LIMITS.right.min, rightMax),
  };
}

/** 三栏宽度、收起状态和 localStorage 持久化；宽度始终为中心阅读区保留最小空间。 */
export function usePanelLayout() {
  const [layout, setLayout] = useState<PanelLayout>(() => normalize(loadLayout()));

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(layout));
    } catch {
      // 本地存储不可用时只保留当前会话内的布局。
    }
  }, [layout]);

  useEffect(() => {
    const onResize = () => setLayout(previous => normalize(previous));
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const setLeft = useCallback((value: number | ((current: number) => number)) => {
    setLayout(previous => {
      const next = typeof value === 'function' ? value(previous.left) : value;
      return normalize({...previous, left: clamp(next, PANEL_LIMITS.left.min, PANEL_LIMITS.left.max)});
    });
  }, []);

  const setRight = useCallback((value: number | ((current: number) => number)) => {
    setLayout(previous => {
      const next = typeof value === 'function' ? value(previous.right) : value;
      return normalize({...previous, right: clamp(next, PANEL_LIMITS.right.min, PANEL_LIMITS.right.max)});
    });
  }, []);

  const resetLeft = useCallback(
    () => setLayout(previous => normalize({...previous, left: DEFAULT_PANEL_LAYOUT.left})),
    [],
  );
  const resetRight = useCallback(
    () => setLayout(previous => normalize({...previous, right: DEFAULT_PANEL_LAYOUT.right})),
    [],
  );

  const toggleLeft = useCallback(
    () => setLayout(previous => ({...previous, leftCollapsed: !previous.leftCollapsed})),
    [],
  );
  const toggleRight = useCallback(
    () => setLayout(previous => ({...previous, rightCollapsed: !previous.rightCollapsed})),
    [],
  );

  return {
    layout,
    setLeft,
    setRight,
    resetLeft,
    resetRight,
    toggleLeft,
    toggleRight,
    keyboardStep: KEYBOARD_STEP,
  };
}
