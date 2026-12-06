import {StrictMode, useState} from 'react';
import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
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

const actionMessage: A2uiRecord = {
  id: 'a2ui-action',
  conversation_id: 'conversation-1',
  run_id: 'run-1',
  surface_id: 'action-surface',
  created_at: '2026-01-01T00:00:00Z',
  payload: {
    version: '1.0',
    createSurface: {
      surfaceId: 'action-surface',
      catalogId: 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json',
      components: [
        {id: 'root', component: 'Column', children: ['button']},
        {
          id: 'button',
          component: 'Button',
          child: 'label',
          action: {event: {name: 'workbench.action'}},
        },
        {id: 'label', component: 'Text', text: '执行操作'},
      ],
    },
  },
};

/** 模拟 App：busy 更新后仍由同一个 processor 触发旧按钮。 */
function BusyHarness() {
  const [busy, setBusy] = useState(false);
  const [accepted, setAccepted] = useState(0);
  const [blocked, setBlocked] = useState(0);
  return (
    <>
      <A2uiMessages
        conversationId="conversation-1"
        messages={[actionMessage]}
        onAction={() => {
          if (busy) {
            setBlocked(value => value + 1);
            return;
          }
          setBusy(true);
          setAccepted(value => value + 1);
        }}
      />
      <output data-testid="busy-state">{accepted}:{String(busy)}:{blocked}</output>
    </>
  );
}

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

  it('calls the latest onAction after a rerender without rebuilding the processor', async () => {
    const first = vi.fn();
    const second = vi.fn();
    const {rerender} = render(
      <A2uiMessages conversationId="conversation-1" messages={[actionMessage]} onAction={first} />,
    );
    const button = await screen.findByRole('button', {name: '执行操作'});
    rerender(
      <A2uiMessages conversationId="conversation-1" messages={[actionMessage]} onAction={second} />,
    );
    fireEvent.click(button);

    await waitFor(() => expect(second).toHaveBeenCalledTimes(1));
    expect(first).not.toHaveBeenCalled();
  });

  it('does not let a stale busy closure accept a second A2UI action', async () => {
    render(<BusyHarness />);
    const button = await screen.findByRole('button', {name: '执行操作'});
    fireEvent.click(button);
    await waitFor(() => expect(screen.getByTestId('busy-state')).toHaveTextContent('1:true:0'));
    fireEvent.click(button);
    await waitFor(() => expect(screen.getByTestId('busy-state')).toHaveTextContent('1:true:1'));
  });

  it('keeps valid surfaces visible and clears the error after a later valid message', async () => {
    const invalid: A2uiRecord = {
      id: 'a2ui-invalid',
      conversation_id: 'conversation-1',
      run_id: 'run-1',
      surface_id: 'broken',
      created_at: '2026-01-01T00:00:00Z',
      payload: {
        version: '1.0',
        createSurface: {
          surfaceId: 'broken',
          catalogId: 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json',
          components: [{id: 'root', component: 'Script'}],
        },
      },
    };
    const later: A2uiRecord = {
      id: 'a2ui-later',
      conversation_id: 'conversation-1',
      run_id: 'run-1',
      surface_id: 'later-metrics',
      created_at: '2026-01-01T00:00:01Z',
      payload: {
        version: '1.0',
        createSurface: {
          surfaceId: 'later-metrics',
          catalogId: 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json',
          components: [
            {id: 'root', component: 'Column', children: ['metrics']},
            {
              id: 'metrics',
              component: 'WorkbenchTable',
              '@catalogId': WORKBENCH_CATALOG_ID,
              caption: 'Later telemetry',
              columns: ['阶段', '状态'],
              rows: [['推理', '完成']],
            },
          ],
        },
      },
    };

    const {rerender} = render(
      <A2uiMessages
        conversationId="conversation-1"
        messages={[message, invalid]}
        onAction={() => undefined}
      />,
    );
    expect(await screen.findByRole('table', {name: 'Run telemetry'})).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('A2UI 部分内容已降级');

    rerender(
      <A2uiMessages
        conversationId="conversation-1"
        messages={[message, invalid, later]}
        onAction={() => undefined}
      />,
    );
    expect(await screen.findByRole('table', {name: 'Later telemetry'})).toBeInTheDocument();
    expect(screen.getByRole('table', {name: 'Run telemetry'})).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  });
});