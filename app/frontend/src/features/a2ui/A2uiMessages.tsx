import {useEffect, useMemo, useRef, useState} from 'react';
import {A2uiSurface, type ReactCatalogComponent} from '@a2ui/react';
import type {SurfaceModel} from '@a2ui/web_core';
import {createWorkbenchProcessor} from './catalog';
import type {A2uiRecord} from '../../api/types';

interface Props {
  conversationId: string;
  messages: readonly A2uiRecord[];
  onAction: (action: unknown) => void;
  /** 快照 reset 时递增，强制销毁旧 processor/surface，禁止旧 delta 拼回。 */
  resetKey?: number;
}

export function A2uiMessages({conversationId, messages, onAction, resetKey = 0}: Props) {
  // processor 生命周期只跟会话走，但回调必须读取最新闭包，避免 busy/切换后的旧状态被绕过。
  const onActionRef = useRef(onAction);
  onActionRef.current = onAction;
  const processor = useMemo(
    () => createWorkbenchProcessor(action => onActionRef.current(action)),
    [conversationId, resetKey],
  );
  const [surfaces, setSurfaces] = useState<Array<SurfaceModel<ReactCatalogComponent>>>([]);
  const [errors, setErrors] = useState<string[]>([]);
  const processed = useRef(0);

  useEffect(() => {
    processed.current = 0;
    setErrors([]);
    setSurfaces([]);
    const sync = () => setSurfaces(Array.from(processor.model.surfacesMap.values()));
    const created = processor.onSurfaceCreated(sync);
    const deleted = processor.onSurfaceDeleted(sync);
    sync();
    return () => {
      created.unsubscribe();
      deleted.unsubscribe();
    };
  }, [processor]);

  useEffect(() => {
    const pending = messages.slice(processed.current).filter(item => {
      const createSurface = item.payload.createSurface as {surfaceId?: string} | undefined;
      return !createSurface?.surfaceId || !processor.model.surfacesMap.has(createSurface.surfaceId);
    });
    if (pending.length) {
      const nextErrors = processor.processMessagesWithErrors(pending.map(item => item.payload));
      // 单条 surface 失败只进入错误摘要，不阻断其他合法 surface；后续合法批次会清空摘要。
      setErrors(nextErrors.map(item => item.error.message));
    }
    processed.current = messages.length;
  }, [messages, processor]);

  return (
    <div className="a2ui-surfaces">
      {surfaces.map(surface => <A2uiSurface key={surface.id} surface={surface} />)}
      {errors.length > 0 && (
        <div className="a2ui-error" role="alert">
          A2UI 部分内容已降级：{errors.join('；')}
        </div>
      )}
    </div>
  );
}