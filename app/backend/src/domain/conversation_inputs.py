"""会话输入的投递依据。自动领取绑定成功 Attempt，人工确认绑定具体队首。"""

from dataclasses import dataclass
from typing import Literal

STEER_UNAVAILABLE = "steer_unavailable"

# cancelling 仍占用会话，但不再接受后续输入。
QUEUE_ADMISSION_STATUSES = frozenset({"pending", "running", "waiting_for_approval"})


@dataclass(frozen=True, slots=True)
class ConversationInputCommand:
    operation_id: str
    kind: Literal["queue", "steer"]
    message: str
    target_run_id: str
    target_attempt_id: str
    expected_run_seq: int
    source: Literal["web", "desktop", "headless", "automation"]


@dataclass(frozen=True, slots=True)
class CompletedAttempt:
    run_id: str
    attempt_id: str


@dataclass(frozen=True, slots=True)
class ConfirmInput:
    input_id: str


@dataclass(frozen=True, slots=True)
class RunControlCommand:
    operation_id: str
    kind: Literal["interrupt", "cancel", "retry"]
    target_run_id: str
    target_attempt_id: str
    expected_run_seq: int | None
    source: str
