import {cleanup, fireEvent, render, screen} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {Dialog} from './Dialog';

afterEach(cleanup);

function renderDialog(onClose = vi.fn()) {
  return render(
    <Dialog
      title="测试弹窗"
      description={<p>弹窗说明</p>}
      onClose={onClose}
      footer={<button type="button" data-autofocus>确认</button>}
    >
      <label>
        <span>名称</span>
        <input aria-label="名称" />
      </label>
    </Dialog>,
  );
}

describe('Dialog', () => {
  it('renders in document.body and isolates background scrolling', () => {
    renderDialog();
    const dialog = screen.getByRole('dialog', {name: '测试弹窗'});
    expect(dialog.parentElement?.parentElement).toBe(document.body);
    expect(document.body.style.overflow).toBe('hidden');
    expect(screen.getByRole('button', {name: '确认'})).toHaveFocus();
  });

  it('closes on Escape and restores focus and scroll on unmount', () => {
    const trigger = document.createElement('button');
    trigger.textContent = '打开';
    document.body.appendChild(trigger);
    trigger.focus();
    const onClose = vi.fn();
    const view = renderDialog(onClose);

    fireEvent.keyDown(document, {key: 'Escape'});
    expect(onClose).toHaveBeenCalledTimes(1);

    view.unmount();
    expect(document.body.style.overflow).toBe('');
    expect(trigger).toHaveFocus();
    trigger.remove();
  });

  it('traps Tab inside the dialog', () => {
    renderDialog();
    const input = screen.getByLabelText('名称');
    const confirm = screen.getByRole('button', {name: '确认'});
    confirm.focus();
    fireEvent.keyDown(document, {key: 'Tab'});
    expect(input).toHaveFocus();
    fireEvent.keyDown(document, {key: 'Tab', shiftKey: true});
    expect(confirm).toHaveFocus();
  });
});