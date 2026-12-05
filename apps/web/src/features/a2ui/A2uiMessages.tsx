import {useEffect, useMemo, useRef, useState} from 'react';
import {A2uiSurface, type ReactCatalogComponent} from '@a2ui/react';
import type {SurfaceModel} from '@a2ui/web_core';
import {createWorkbenchProcessor} from './catalog';
import type {A2uiRecord} from '../../api/types';

interface Props {
  conversationId: string;
  messages: readonly A2uiRecord[];
  onAction: (action: unknown) => void;
}

export function A2uiMessages({conversationId, messages, onAction}: Props) {
  const processor = useMemo(() => createWorkbenchProcessor(onAction), [conversationId]);
  const [surfaces, setSurfaces] = useState<Array<SurfaceModel<ReactCatalogComponent>>>([]);
  const [error, setError] = useState('');
  const processed = useRef(0);

  useEffect(() => {
    processed.current = 0;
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
      const errors = processor.processMessagesWithErrors(pending.map(item => item.payload));
      setError(errors[0]?.error.message ?? '');
    }
    processed.current = messages.length;
  }, [messages, processor]);

  if (error) {
    return <div className="a2ui-error" role="alert">A2UI 已降级：{error}</div>;
  }
  return (
    <div className="a2ui-surfaces">
      {surfaces.map(surface => <A2uiSurface key={surface.id} surface={surface} />)}
    </div>
  );
}
