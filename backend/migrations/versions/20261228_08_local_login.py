"""Add password sign-in and access tokens."""

import sqlalchemy as sa
from alembic import op

revision = "20261228_08"
down_revision = "20261228_07"
branch_labels = None
depends_on = None


def upgrade():
    tables = sa.inspect(op.get_bind()).get_table_names()
    if "user_credentials" not in tables:
        op.create_table(
            "user_credentials",
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("email", sa.String(255), nullable=False, unique=True),
            sa.Column("password_hash", sa.String(255), nullable=False),
            sa.Column("is_admin", sa.Boolean(), nullable=False),
        )
    if "access_tokens" not in tables:
        op.create_table(
            "access_tokens",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("name", sa.String(100), nullable=False),
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_access_tokens_user_id", "access_tokens", ["user_id"])


def downgrade():
    op.drop_table("access_tokens")
    op.drop_table("user_credentials")
