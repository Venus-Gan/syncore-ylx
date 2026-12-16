"""0037：持久 Queue 与 Steer 最终回执。"""

import sqlalchemy as sa
from alembic import op

revision = "0037_h4_persistent_queue"
down_revision = "0036_h4_shell_approval_attempt"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "queued_inputs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(32), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("operation_id", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("target_run_id", sa.String(32), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column(
            "target_attempt_id", sa.String(32), sa.ForeignKey("run_attempts.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("ready_after_attempt_id", sa.String(32), sa.ForeignKey("run_attempts.id"), nullable=False),
        sa.Column("expected_run_seq", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("consumed_run_id", sa.String(32), sa.ForeignKey("runs.id"), nullable=True),
        sa.Column("claimed_at", sa.String(40), nullable=True),
        sa.Column("consumed_at", sa.String(40), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("conversation_id", "operation_id", name="uq_queued_input_operation"),
        sa.UniqueConstraint("conversation_id", "sequence", name="uq_queued_input_sequence"),
    )
    op.create_index("ix_queued_inputs_fifo", "queued_inputs", ["conversation_id", "status", "sequence"])
    op.create_index("ix_queued_inputs_conversation_id", "queued_inputs", ["conversation_id"])
    op.create_index("ix_queued_inputs_target_run_id", "queued_inputs", ["target_run_id"])
    op.create_index("ix_queued_inputs_target_attempt_id", "queued_inputs", ["target_attempt_id"])
    op.create_index("ix_queued_inputs_status", "queued_inputs", ["status"])


def downgrade() -> None:
    if op.get_bind().exec_driver_sql("SELECT 1 FROM queued_inputs LIMIT 1").first():
        raise RuntimeError("0037_downgrade_requires_review: 旧版本无法保留 Queue 与 Steer 回执")
    op.drop_table("queued_inputs")
