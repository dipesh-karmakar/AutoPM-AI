"""Add per-user Jira connections and the last fetched tickets."""

import sqlalchemy as sa
from alembic import op

revision = "20270101_10"
down_revision = "20270101_09"
branch_labels = None
depends_on = None


def upgrade():
    if "jira_connections" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "jira_connections",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("site_url", sa.String(255), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("encrypted_token", sa.Text(), nullable=False),
        sa.Column("issues", sa.JSON(), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), nullable=True),
    )


def downgrade():
    op.drop_table("jira_connections")
