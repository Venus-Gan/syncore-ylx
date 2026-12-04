import {useEffect, useRef, useState} from 'react';
import {ApiError} from '../../api/client';
import {copyText} from '../../components/clipboard';
import {Dialog} from '../../components/Dialog';
import type {Workspace} from '../../api/types';

interface CreateWorkspaceDialogProps {
  defaultModel: string;
  onClose: () => void;
  onCreate: (rootPath: string, name: string | undefined) => Promise<void>;
}

export function CreateWorkspaceDialog({defaultModel, onClose, onCreate}: CreateWorkspaceDialogProps) {
  const [rootPath, setRootPath] = useState('');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const pathRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    pathRef.current?.focus();
  }, []);

  const submit = async () => {
    const path = rootPath.trim();
    if (!path) {
      setError('请输入本机绝对路径');
      return;
    }
    setBusy(true);
    setError('');
    try {
      await onCreate(path, name.trim() || undefined);
      onClose();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : '创建工作区失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="新建工作区"
      description={<p>输入本机绝对路径，不存在时创建。目录本身不会被修改。</p>}
      busy={busy}
      error={error}
      onClose={onClose}
      footer={
        <button type="button" className="dialog-button is-primary" onClick={() => void submit()} disabled={busy} aria-busy={busy}>
          {busy ? '创建中…' : '创建'}
        </button>
      }
    >
      <label className="dialog-field">
        <span>绝对路径</span>
        <input
          ref={pathRef}
          value={rootPath}
          placeholder="/home/you/projects/example"
          onChange={event => setRootPath(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter') {
              event.preventDefault();
              void submit();
            }
          }}
          disabled={busy}
        />
      </label>
      <label className="dialog-field">
        <span>名称（可选）</span>
        <input
          value={name}
          maxLength={120}
          placeholder="留空则使用目录名"
          onChange={event => setName(event.target.value)}
          disabled={busy}
        />
      </label>
      <p className="dialog-hint">将创建默认专家并使用默认模型 {defaultModel}。</p>
    </Dialog>
  );
}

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
  conversationCount: number;
  onClose: () => void;
  onDelete: (deleteAgentHome: boolean) => Promise<void>;
}

export function DeleteWorkspaceDialog({
  workspace,
  conversationCount,
  onClose,
  onDelete,
}: DeleteWorkspaceDialogProps) {
  const [confirmation, setConfirmation] = useState('');
  const [deleteAgentHome, setDeleteAgentHome] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const confirmed = confirmation.trim() === workspace.name;

  const submit = async () => {
    if (!confirmed) return;
    setBusy(true);
    setError('');
    try {
      await onDelete(deleteAgentHome);
      onClose();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : '删除工作区失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="删除工作区"
      busy={busy}
      error={error}
      onClose={onClose}
      footer={
        <button
          type="button"
          className="dialog-button is-danger"
          onClick={() => void submit()}
          disabled={busy || !confirmed}
          aria-busy={busy}
        >
          {busy ? '删除中…' : '删除工作区'}
        </button>
      }
    >
      <ul className="dialog-list">
        <li>{conversationCount} 条会话及其消息、运行记录将一并删除，不可恢复。</li>
        <li>工作区目录 {workspace.root_path} 本身不会被删除，其中的文件全部保留。</li>
        <li>默认专家的 Agent Home 目录默认保留。</li>
      </ul>
      <label className="dialog-checkbox">
        <input
          type="checkbox"
          checked={deleteAgentHome}
          onChange={event => setDeleteAgentHome(event.target.checked)}
          disabled={busy}
        />
        <span>同时删除 Agent Home 目录（其中已生成的文件一并删除）</span>
      </label>
      <label className="dialog-field">
        <span>输入「{workspace.name}」以确认</span>
        <input
          value={confirmation}
          autoFocus
          onChange={event => setConfirmation(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && confirmed) {
              event.preventDefault();
              void submit();
            }
          }}
          disabled={busy}
        />
      </label>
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
