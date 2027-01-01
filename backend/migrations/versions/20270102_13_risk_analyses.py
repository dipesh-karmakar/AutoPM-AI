"""Add stored AI risk analyses."""

import sqlalchemy as sa
from alembic import op

revision = "20270102_13"
down_revision = "20270102_12"
branch_labels = None
depends_on = None


def upgrade():
    if "project_risk_analyses" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "project_risk_analyses",
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("operation_id", sa.String(36), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    op.drop_table("project_risk_analyses")
