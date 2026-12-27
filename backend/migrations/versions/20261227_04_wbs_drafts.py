# @file      20261227_04_wbs_drafts.py
# @brief     Adds versioned project WBS drafts.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

from alembic import op
import sqlalchemy as sa


revision = "20261227_04"
down_revision = "20261227_03"


def upgrade():
    if sa.inspect(op.get_bind()).has_table("wbs_drafts"):
        return
    op.create_table(
        "wbs_drafts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id"), nullable=False, index=True),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("documents", sa.JSON(), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("items", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    op.drop_table("wbs_drafts")
