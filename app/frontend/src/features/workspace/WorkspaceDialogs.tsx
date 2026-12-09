import {useState} from 'react';
import {ApiError} from '../../api/client';
import {copyText} from '../../components/clipboard';
import {Dialog} from '../../components/Dialog';
import type {Workspace} from '../../api/types';

interface RenameWorkspaceDialogProps {
  workspace: Workspace;
  onClose: () => void;
  onRename: (name: string) => Promise<void>;
}

export function RenameWorkspaceDialog({workspace, onClose, onRename}: RenameWorkspaceDialogProps) {
  const [name, setName] = useState(workspace.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async () => {
    const value = name.trim();
    if (!value) {
      setError('名称不能为空');
      return;
    }
    setBusy(true);
    setError('');
    try {
      await onRename(value);
      onClose();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : '重命名失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="重命名工作区"
      busy={busy}
      error={error}
      onClose={onClose}
      footer={
        <button type="button" className="dialog-button is-primary" onClick={() => void submit()} disabled={busy || !name.trim()} aria-busy={busy}>
          {busy ? '保存中…' : '保存'}
        </button>
      }
    >
      <label className="dialog-field">
        <span>名称</span>
        <input
          value={name}
          maxLength={120}
          autoFocus
          onChange={event => setName(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter') {
              event.preventDefault();
              void submit();
            }
          }}
          disabled={busy}
        />
      </label>
      <p className="dialog-hint">目录 {workspace.root_path} 保持不变。</p>
    </Dialog>
  );
}

interface DeleteWorkspaceDialogProps {
  workspace: Workspace;
  onClose: () => void;
  onDelete: () => Promise<void>;
}

export function DeleteWorkspaceDialog({workspace, onClose, onDelete}: DeleteWorkspaceDialogProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async () => {
    setBusy(true);
    setError('');
    try {
      await onDelete();
      onClose();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : '删除工作区失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="永久删除工作区"
      busy={busy}
      error={error}
      onClose={onClose}
      footer={
        <button
          type="button"
          className="dialog-button is-danger"
          onClick={() => void submit()}
          disabled={busy}
          aria-busy={busy}
        >
          {busy ? '删除中…' : '永久删除'}
        </button>
      }
    >
      <ul className="dialog-list">
        <li>该工作区下的所有会话及运行记录将被永久删除，不可恢复。</li>
        <li>工作区目录 {workspace.root_path} 本身不会被删除，其中的文件全部保留。</li>
      </ul>
    </Dialog>
  );
}

interface WorkspacePathDialogProps {
  workspace: Workspace;
  initialError?: string;
  onClose: () => void;
  onReveal: () => Promise<void>;
}

/** 打开系统目录失败时保留完整路径与复制能力，不把系统 opener 错误吞掉。 */
export function WorkspacePathDialog({workspace, initialError, onClose, onReveal}: WorkspacePathDialogProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(initialError ?? '');
  const [opened, setOpened] = useState(false);
  const [copied, setCopied] = useState(false);

  const reveal = async () => {
    setBusy(true);
    setError('');
    setOpened(false);
    try {
      await onReveal();
      setOpened(true);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : '无法打开系统文件管理器');
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    if (await copyText(workspace.root_path)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    }
  };

  return (
    <Dialog
      title="工作区目录"
      description={<p>调用系统文件管理器打开该目录；如果系统不支持，可复制下面的路径。</p>}
      busy={busy}
      error={error}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="dialog-button" onClick={() => void copy()}>
            {copied ? '已复制' : '复制路径'}
          </button>
          <button type="button" className="dialog-button is-primary" data-autofocus onClick={() => void reveal()} disabled={busy} aria-busy={busy}>
            {busy ? '打开中…' : '打开目录'}
          </button>
        </>
      }
    >
      <p className="dialog-path">{workspace.root_path}</p>
      {opened && <p className="dialog-hint" role="status">已请求系统文件管理器打开该目录。</p>}
    </Dialog>
  );
}