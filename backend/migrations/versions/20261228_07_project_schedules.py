"""Store imported, read-only project schedule versions."""

from alembic import op
import sqlalchemy as sa


revision = "20261228_07"
down_revision = "20261228_06"


def upgrade():
    if not sa.inspect(op.get_bind()).has_table("project_schedules"):
        op.create_table(
            "project_schedules",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id"), nullable=False, index=True),
            sa.Column("import_filename", sa.String(255), nullable=False),
            sa.Column("currency", sa.String(32), nullable=True),
            sa.Column("tasks", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    op.drop_table("project_schedules")
