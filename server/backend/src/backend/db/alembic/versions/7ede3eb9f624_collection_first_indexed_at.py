"""Remember when a collection's first search for its episodes finished

A collection counted as indexed only while the operation of its first index was kept and had succeeded, so one whose
first index failed or was cancelled never counted, also after a later check listed it. A collection now keeps the
moment its first search finished, whichever search that was.

An existing collection has been indexed when that operation succeeded, or when it has episodes: a later check listed
them.

Revision ID: 7ede3eb9f624
Revises: 53ccf2a15914
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "7ede3eb9f624"
down_revision = "53ccf2a15914"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("collections", sa.Column(
        "first_indexed_at", sa.DateTime(timezone=True), nullable=True,
        comment="When the first search for the Collection's episodes finished; empty until then",
    ))
    op.execute(sa.text("""
        UPDATE collections SET first_indexed_at = created_at
        WHERE EXISTS (SELECT 1 FROM media_items_episode WHERE media_items_episode.collection_id = collections.id)
           OR EXISTS (
               SELECT 1 FROM task_operations
               WHERE task_operations.kind = 'collection.index' AND task_operations.resource_type = 'collection'
                 AND task_operations.resource_id = collections.id
                 AND task_operations.status IN ('SUCCEEDED', 'PARTIAL')
           )
    """))


def downgrade() -> None:
    with op.batch_alter_table("collections") as batch:
        batch.drop_column("first_indexed_at")
