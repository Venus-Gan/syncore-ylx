import {StrictMode} from 'react';
import {cleanup, render, screen} from '@testing-library/react';
import {afterEach, describe, expect, it} from 'vitest';
import {A2uiMessages} from './A2uiMessages';
import {WORKBENCH_CATALOG_ID} from './catalog';
import type {A2uiRecord} from '../../api/types';

const message: A2uiRecord = {
  id: 'a2ui-1',
  conversation_id: 'conversation-1',
  run_id: 'run-1',
  surface_id: 'strict-mode-metrics',
  created_at: '2026-01-01T00:00:00Z',
  payload: {
    version: '1.0',
    createSurface: {
      surfaceId: 'strict-mode-metrics',
      catalogId: 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json',
      components: [
        {id: 'root', component: 'Column', children: ['metrics']},
        {
          id: 'metrics',
          component: 'WorkbenchTable',
          '@catalogId': WORKBENCH_CATALOG_ID,
          caption: 'Run telemetry',
          columns: ['阶段', '状态'],
          rows: [['推理', '完成']],
        },
      ],
    },
  },
};

afterEach(() => cleanup());

describe('A2uiMessages', () => {
  it('is idempotent when effects run twice in StrictMode', async () => {
    render(
      <StrictMode>
        <A2uiMessages conversationId="conversation-1" messages={[message]} onAction={() => undefined} />
      </StrictMode>,
    );
    expect(await screen.findByRole('table', {name: 'Run telemetry'})).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
