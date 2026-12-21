"""0034：新增逐调用副作用账本 side_effects。"""

import sqlalchemy as sa
from alembic import op

revision = "0034_h4_side_effect_ledger"
down_revision = "0033_h3_change_set_patch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "side_effects",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("run_id", sa.String(length=32), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "attempt_id",
            sa.String(length=32),
            sa.ForeignKey("run_attempts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "invocation_id",
            sa.String(length=32),
            sa.ForeignKey("agent_invocations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("conversation_id", sa.String(length=32), sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("tool_call_id", sa.String(length=128), nullable=False),
        sa.Column("tool", sa.String(length=32), nullable=False, server_default="shell"),
        sa.Column("action_hash", sa.String(length=64), nullable=False),
        sa.Column("action_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("scope_kind", sa.String(length=32), nullable=False),
        sa.Column("scope_id", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="accepted"),
        sa.Column("accepted_at", sa.String(length=40), nullable=False),
        sa.Column("started_at", sa.String(length=40), nullable=True),
        sa.Column("ended_at", sa.String(length=40), nullable=True),
        sa.Column("result_summary", sa.JSON(), nullable=True),
        sa.Column("config_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("runtime_revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("unknown_reason", sa.String(length=200), nullable=True),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.Column("settlement", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.String(length=40), nullable=False),
        sa.Column("updated_at", sa.String(length=40), nullable=False),
        sa.UniqueConstraint("run_id", "attempt_id", "tool_call_id", name="uq_side_effect_call"),
    )
    op.create_index("ix_side_effects_run_id", "side_effects", ["run_id"])
    op.create_index("ix_side_effects_attempt_id", "side_effects", ["attempt_id"])
    op.create_index("ix_side_effects_invocation_id", "side_effects", ["invocation_id"])
    op.create_index("ix_side_effects_conversation_id", "side_effects", ["conversation_id"])
    op.create_index("ix_side_effects_status", "side_effects", ["status"])
    op.create_index("ix_side_effects_open_run", "side_effects", ["run_id", "status"])


def downgrade() -> None:
    if op.get_bind().exec_driver_sql("SELECT 1 FROM side_effects LIMIT 1").first():
        raise RuntimeError("0034_downgrade_requires_review: 旧版本无法保留逐调用副作用账本")
    op.drop_index("ix_side_effects_open_run", table_name="side_effects")
    op.drop_index("ix_side_effects_status", table_name="side_effects")
    op.drop_index("ix_side_effects_conversation_id", table_name="side_effects")
    op.drop_index("ix_side_effects_invocation_id", table_name="side_effects")
    op.drop_index("ix_side_effects_attempt_id", table_name="side_effects")
    op.drop_index("ix_side_effects_run_id", table_name="side_effects")
    op.drop_table("side_effects")
