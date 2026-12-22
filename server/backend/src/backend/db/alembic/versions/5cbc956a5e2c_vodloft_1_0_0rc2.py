"""Upgrade the VODLoft 1.0.0rc1 schema to 1.0.0rc2.

Revision ID: 5cbc956a5e2c
Revises: 53ccf2a15914
Create Date: 2026-12-19

The single migration for 1.0.0rc2. It takes a 1.0.0rc1 database straight to 1.0.0rc2; each step's comment says what
it does. It keeps the revision of the last migration it replaces, so a test database that ran those is already
current. The steps run in the order those migrations did.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "5cbc956a5e2c"
down_revision = "53ccf2a15914"
branch_labels = None
depends_on = None


def upgrade() -> None:
    _upgrade_media_download_chapters()
    _upgrade_episode_left_collection()
    _upgrade_site_chapters()


def downgrade() -> None:
    _downgrade_site_chapters()
    _downgrade_episode_left_collection()
    _downgrade_media_download_chapters()


def _upgrade_media_download_chapters() -> None:
    # Keep the chapters each download holds, so feeds hand them to podcast apps without reading every file. A
    # background migration fills them in for the files VODLoft already downloaded.
    op.add_column("media_downloads", sa.Column(
        "chapters", sa.JSON(), nullable=True,
        comment="The chapters the downloaded media holds; None when that is not known yet",
    ))


def _downgrade_media_download_chapters() -> None:
    with op.batch_alter_table("media_downloads") as batch:
        batch.drop_column("chapters")


def _upgrade_episode_left_collection() -> None:
    # Tell a video that left its collection apart from one its Site no longer has. A downloaded video that left its
    # collection on its own, such as a second copy of a video or one the creator took out of a playlist, was marked
    # removed from its Site, which still has it. It gets a flag of its own. The episodes marked so far that are one of
    # these move to it: those the collection had from a playlist, and those whose video has another episode in the
    # collection that is not marked. A video that really is gone is marked again by the next refresh.
    op.add_column("media_items_episode", sa.Column(
        "left_collection", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment=(
            "Left the collection on its own, such as a second copy of a video or one a playlist no longer lists; "
            "downloaded files are kept until the Home page's question is answered"
        ),
    ))
    bind = op.get_bind()
    left = [row[0] for row in bind.execute(sa.text("""
        SELECT e.id FROM media_items_episode e JOIN media_items m ON m.id = e.id
        WHERE m.removed_from_source = :yes AND (
            e.from_link_season = :yes
            OR EXISTS (
                SELECT 1 FROM media_items_episode o JOIN media_items om ON om.id = o.id
                WHERE o.collection_id = e.collection_id AND o.source_slug = e.source_slug AND o.id <> e.id
                AND om.removed_from_source = :no
            )
        )
    """), {"yes": True, "no": False})]
    for start in range(0, len(left), 500):
        ids = left[start:start + 500]
        bind.execute(
            sa.text("UPDATE media_items_episode SET left_collection = :yes WHERE id IN :ids")
            .bindparams(sa.bindparam("ids", expanding=True)),
            {"yes": True, "ids": ids},
        )
        bind.execute(
            sa.text("UPDATE media_items SET removed_from_source = :no, retention_due_at = NULL WHERE id IN :ids")
            .bindparams(sa.bindparam("ids", expanding=True)),
            {"no": False, "ids": ids},
        )


def _downgrade_episode_left_collection() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("""
        UPDATE media_items SET removed_from_source = :yes
        WHERE id IN (SELECT id FROM media_items_episode WHERE left_collection = :yes)
    """), {"yes": True})
    with op.batch_alter_table("media_items_episode") as batch:
        batch.drop_column("left_collection")


def _upgrade_site_chapters() -> None:
    # Keep the chapters each video has at its Site, and what each downloaded file holds, so a refresh can update it.
    # A Site can give a video chapters, a new title or a new picture after VODLoft downloaded it. Each video keeps the
    # chapters its Site has, and is marked when its files may hold older information than VODLoft has now. Each
    # download keeps the Site's chapters and the picture its media was written with, so the update only writes what
    # changed.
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
    # Refresh info now writes new metadata into files, so the collection action "Write metadata into files" and its
    # task are gone: their operations and runs are removed.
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


def _downgrade_site_chapters() -> None:
    with op.batch_alter_table("media_downloads") as batch:
        batch.drop_column("artwork_source")
        batch.drop_column("site_chapters")
    with op.batch_alter_table("media_items") as batch:
        batch.drop_column("files_outdated")
        batch.drop_column("site_chapters")
