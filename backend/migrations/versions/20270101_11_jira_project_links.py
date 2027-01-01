"""Link each project to a Jira project."""

import sqlalchemy as sa
from alembic import op

revision = "20270101_11"
down_revision = "20270101_10"
branch_labels = None
depends_on = None


def upgrade():
    if "jira_project_links" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "jira_project_links",
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("project_key", sa.String(50), nullable=False),
    )


def downgrade():
    op.drop_table("jira_project_links")
