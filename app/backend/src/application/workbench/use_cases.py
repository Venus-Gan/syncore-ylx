from __future__ import annotations

from application.conversations.ports import ConversationReader, ConversationWriter
from application.profiles.ports import ProfileReader
from application.providers.ports import ProviderCatalog
from application.views import ArchiveView, BootstrapView
from application.workspaces.ports import WorkspaceReader


class BootstrapQueries:
    """启动入口：组合各资源读模型；默认会话创建属于既有行为。"""

    def __init__(
        self,
        workspaces: WorkspaceReader,
        profiles: ProfileReader,
        conversations: ConversationReader,
        conversation_writer: ConversationWriter,
        providers: ProviderCatalog,
        runtime: str,
    ):
        self.workspaces = workspaces
        self.profiles = profiles
        self.conversations = conversations
        self.conversation_writer = conversation_writer
        self.providers = providers
        self.runtime = runtime

    def load(self) -> BootstrapView:
        workspaces = self.workspaces.list()
        current_workspace_id = self.workspaces.current_id()
        profiles = self.profiles.list()
        conversations = self.conversations.list()
        current_conversation = next(
            (item for item in conversations if item.workspace_id == current_workspace_id),
            None,
        )
        if current_conversation is None:
            current_conversation = self.conversation_writer.create(current_workspace_id, "新的会话")
            conversations = self.conversations.list()
        snapshot = self.conversations.snapshot(current_conversation.id)
        return BootstrapView(
            workspaces=workspaces,
            providers=self.providers.list(),
            current_workspace_id=current_workspace_id,
            profiles=profiles,
            conversations=conversations,
            snapshot=snapshot,
            runtime=self.runtime,
            model=snapshot.profile.model,
        )


class ArchiveQueries:
    """归档页：已归档 Workspace 与活跃 Workspace 内已归档 Conversation。"""

    def __init__(self, workspaces: WorkspaceReader, conversations: ConversationReader):
        self.workspaces = workspaces
        self.conversations = conversations

    def load(self) -> ArchiveView:
        return ArchiveView(
            workspaces=self.workspaces.list(archived=True),
            conversations=self.conversations.list(archived=True),
        )
