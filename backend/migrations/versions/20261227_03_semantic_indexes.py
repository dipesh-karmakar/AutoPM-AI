# @file      20261227_03_semantic_indexes.py
# @brief     Adds local semantic indexes for project documents.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

from alembic import op
import sqlalchemy as sa


revision = "20261227_03"
down_revision = "20261227_02"


def upgrade():
    # Development startup may already have created the table.
    if sa.inspect(op.get_bind()).has_table("document_semantic_indexes"):
        return
    op.create_table(
        "document_semantic_indexes",
        sa.Column("document_id", sa.String(36), sa.ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("document_checksum", sa.String(64), nullable=False),
        sa.Column("model_digest", sa.String(255), nullable=False),
        sa.Column("index_version", sa.Integer(), nullable=False),
        sa.Column("chunks", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("document_semantic_indexes")
