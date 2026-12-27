"""Store development-only project AI provider settings."""

from alembic import op
import sqlalchemy as sa


revision = "20261228_06"
down_revision = "20261227_05"


def upgrade():
    if "project_ai_providers" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "project_ai_providers",
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("provider", sa.String(32), primary_key=True),
            sa.Column("model", sa.String(180), nullable=False),
            sa.Column("api_key", sa.Text(), nullable=False),
        )


def downgrade():
    op.drop_table("project_ai_providers")
