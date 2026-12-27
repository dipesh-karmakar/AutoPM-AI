"""Record the source filename for imported WBS drafts."""

from alembic import op
import sqlalchemy as sa


revision = "20261227_05"
down_revision = "20261227_04"


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("wbs_drafts")}
    if "import_filename" not in columns:
        op.add_column("wbs_drafts", sa.Column("import_filename", sa.String(255), nullable=True))


def downgrade():
    op.drop_column("wbs_drafts", "import_filename")
