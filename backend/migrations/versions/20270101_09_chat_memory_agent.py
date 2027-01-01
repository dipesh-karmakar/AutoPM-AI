"""Add saved chat memory and agent actions awaiting approval."""

import sqlalchemy as sa
from alembic import op

revision = "20270101_09"
down_revision = "20261228_08"
branch_labels = None
depends_on = None


def owner_columns():
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    ]


def upgrade():
    tables = sa.inspect(op.get_bind()).get_table_names()
    if "chat_turns" not in tables:
        op.create_table(
            "chat_turns", *owner_columns(),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("question", sa.Text(), nullable=False),
            sa.Column("answer", sa.Text(), nullable=False),
            sa.Column("sources", sa.JSON(), nullable=False),
            sa.Column("citation_status", sa.String(16), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_chat_turns_user_id", "chat_turns", ["user_id"])
        op.create_index("ix_chat_turns_project_id", "chat_turns", ["project_id"])
    if "agent_actions" not in tables:
        op.create_table(
            "agent_actions", *owner_columns(),
            sa.Column("tool", sa.String(64), nullable=False),
            sa.Column("arguments", sa.JSON(), nullable=False),
            sa.Column("summary", sa.Text(), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("result", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_agent_actions_user_id", "agent_actions", ["user_id"])
        op.create_index("ix_agent_actions_project_id", "agent_actions", ["project_id"])


def downgrade():
    op.drop_table("agent_actions")
    op.drop_table("chat_turns")
