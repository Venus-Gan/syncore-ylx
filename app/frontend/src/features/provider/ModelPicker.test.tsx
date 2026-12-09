import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {ModelPicker} from './ModelPicker';
import type {Provider} from '../../api/types';

const provider: Provider = {
  id: 'moss',
  name: 'moss',
  protocol: 'anthropic-messages',
  base_url: 'https://example.test',
  models_path: null,
  default_headers: {},
  enabled: true,
  secret_ref: 'provider/moss/api_key',
  secret_configured: true,
  models: [
    {
      id: 'deepseek-flash',
      display_name: 'DeepSeek Flash',
      context_window: 0,
      max_output_tokens: 0,
      application_context_window: 0,
      application_max_output_tokens: 0,
      input_modalities: [],
      thinking: null,
      metadata_source: 'discovered',
      fetched_at: null,
    },
    {
      id: 'kimi-k3.1-pro',
      display_name: 'Kimi K3.1 Pro',
      context_window: 0,
      max_output_tokens: 0,
      application_context_window: 0,
      application_max_output_tokens: 0,
      input_modalities: [],
      thinking: true,
      metadata_source: 'manual',
      fetched_at: null,
    },
  ],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

afterEach(cleanup);

function renderPicker(overrides: Partial<Parameters<typeof ModelPicker>[0]> = {}) {
  const onSelect = vi.fn(async () => undefined);
  const onThinking = vi.fn(async () => undefined);
  const onReasoningLevel = vi.fn(async () => undefined);
  const onOpenSettings = vi.fn();
  render(
    <ModelPicker
      providers={[provider]}
      providerId="moss"
      model="deepseek-flash"
      thinking={null}
      busy={false}
      onSelect={onSelect}
      onThinking={onThinking}
      reasoningLevel={null}
      onReasoningLevel={onReasoningLevel}
      onOpenSettings={onOpenSettings}
      {...overrides}
    />,
  );
  return {onSelect, onThinking, onReasoningLevel, onOpenSettings};
}

describe('ModelPicker', () => {
  it('lists global provider models and selects one', async () => {
    const {onSelect} = renderPicker();
    fireEvent.click(screen.getByRole('button', {name: /moss/}));
    expect(screen.getByText('DeepSeek Flash')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /Kimi K3.1 Pro/}));
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith('moss', 'kimi-k3.1-pro'));
  });

  it('switches thinking between auto, on and off', async () => {
    const {onThinking} = renderPicker();
    fireEvent.click(screen.getByRole('button', {name: /moss/}));
    fireEvent.click(screen.getByRole('button', {name: '开启'}));
    await waitFor(() => expect(onThinking).toHaveBeenCalledWith(true));
    fireEvent.click(screen.getByRole('button', {name: '关闭'}));
    await waitFor(() => expect(onThinking).toHaveBeenCalledWith(false));
  });

  it('selects a reasoning level supported by the current model', async () => {
    const reasoningProvider: Provider = {
      ...provider,
      models: [
        {
          ...provider.models![0],
          reasoning_levels: ['low', 'high'],
          default_reasoning_level: 'low',
        },
      ],
    };
    const {onReasoningLevel} = renderPicker({providers: [reasoningProvider]});

    fireEvent.click(screen.getByRole('button', {name: /moss/}));
    const selector = screen.getByRole('combobox', {name: 'Reasoning 档位'});
    expect(selector).toHaveValue('low');
    fireEvent.change(selector, {target: {value: 'high'}});

    await waitFor(() => expect(onReasoningLevel).toHaveBeenCalledWith('high'));
  });

  it('opens provider settings when no model is configured', () => {
    const {onOpenSettings} = renderPicker({providers: [], providerId: null, model: ''});
    fireEvent.click(screen.getByRole('button', {name: '未选择模型'}));
    fireEvent.click(screen.getByRole('button', {name: '配置模型服务'}));
    expect(onOpenSettings).toHaveBeenCalled();
  });

  it('supports Escape to close the panel', () => {
    renderPicker();
    fireEvent.click(screen.getByRole('button', {name: /moss/}));
    expect(screen.getByRole('dialog', {name: '选择模型'})).toBeInTheDocument();
    fireEvent.keyDown(document, {key: 'Escape'});
    expect(screen.queryByRole('dialog', {name: '选择模型'})).not.toBeInTheDocument();
  });
});