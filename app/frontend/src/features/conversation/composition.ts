import type {Conversation} from '../../api/types';

/** 主执行者切换只改变 primary，不能顺带清空仍活跃的参与者草稿。 */
export function activeCompositionParticipantIds(conversation: Conversation): string[] {
  return (conversation.participants ?? [])
    .filter(item => !item.workspace_expert_archived_at)
    .map(item => item.workspace_expert_id);
}
