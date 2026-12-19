"""Keep the chapters each video has at its Site, and what each downloaded file holds, so a refresh can update it.

Revision ID: 5cbc956a5e2c
Revises: f84458809710
Create Date: 2026-12-18

A Site can give a video chapters, a new title or a new picture after VODLoft downloaded it. Each video keeps the
chapters its Site has, and is marked when its files may hold older information than VODLoft has now. Each download
keeps the Site's chapters and the picture its media was written with, so the update only writes what changed.

Refresh info now writes new metadata into files, so the collection action "Write metadata into files" and its task are
gone: their operations and runs are removed.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "5cbc956a5e2c"
down_revision = "f84458809710"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media_items", sa.Column(
        "site_chapters", sa.JSON(), nullable=True,
        comment="The video's chapters at its Site, as VODLoft last looked it up; None when it does not know them",
    ))
    op.add_column("media_items", sa.Column(
        "files_outdated", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="Its downloaded files may hold older information than VODLoft has now, until they are updated",
    ))
    op.add_column("media_downloads", sa.Column(
        "site_chapters", sa.JSON(), nullable=True,
        comment="The chapters the video had at its Site when the media's chapters were written; None when unknown",
    ))
    op.add_column("media_downloads", sa.Column(
        "artwork_source", sa.String(), nullable=True,
        comment='The picture the artwork in and beside the media was made from, "none" when it has none; None when unknown',
    ))
    _remove_rewrite_action()


def _remove_rewrite_action() -> None:
    """Remove the operations of the collection action "Write metadata into files" and the runs of its task."""
    bind = op.get_bind()
    operations = "SELECT id FROM task_operations WHERE kind = 'collection.rewrite_metadata'"
    runs = (
        "SELECT task_runs.id FROM task_runs JOIN task_definitions ON task_definitions.id = task_runs.definition_id "
        "WHERE task_definitions.key = 'rewrite_collection_profile_metadata'"
    )
    for statement in (
        f"DELETE FROM task_operation_runs WHERE operation_id IN ({operations}) OR task_run_id IN ({runs})",
        f"DELETE FROM task_operation_targets WHERE operation_id IN ({operations})",
        f"UPDATE task_operation_dependencies SET child_operation_id = NULL WHERE child_operation_id IN ({operations})",
        f"DELETE FROM task_operation_dependencies WHERE parent_operation_id IN ({operations})",
        "DELETE FROM task_operations WHERE kind = 'collection.rewrite_metadata'",
        f"DELETE FROM task_runs WHERE id IN ({runs})",
        "DELETE FROM task_schedules WHERE definition_id IN "
        "(SELECT id FROM task_definitions WHERE key = 'rewrite_collection_profile_metadata')",
        "DELETE FROM task_definitions WHERE key = 'rewrite_collection_profile_metadata'",
    ):
        bind.execute(sa.text(statement))


def downgrade() -> None:
    with op.batch_alter_table("media_downloads") as batch:
        batch.drop_column("artwork_source")
        batch.drop_column("site_chapters")
    with op.batch_alter_table("media_items") as batch:
        batch.drop_column("files_outdated")
        batch.drop_column("site_chapters")
