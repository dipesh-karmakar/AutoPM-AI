"""Add project risk register."""

import sqlalchemy as sa
from alembic import op

revision = "20270102_12"
down_revision = "20270101_11"
branch_labels = None
depends_on = None


def upgrade():
    if "project_risks" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "project_risks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("owner", sa.String(255), nullable=False),
        sa.Column("mitigation", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("area", sa.String(255), nullable=False),
        sa.Column("issue_key", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_project_risks_project_id", "project_risks", ["project_id"])


def downgrade():
    op.drop_index("ix_project_risks_project_id", table_name="project_risks")
    op.drop_table("project_risks")
