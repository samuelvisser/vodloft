"""A Collection Local Media Profile can be limited to chosen creators and collections.

Revision ID: 53ccf2a15914
Revises: 854df5b25b04
Create Date: 2026-12-07
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "53ccf2a15914"
down_revision = "854df5b25b04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("local_media_profiles_collection", sa.Column(
        "limited_to_chosen", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="Only offered for its chosen creators and collections, rather than for every collection",
    ))
    op.create_table(
        "local_media_profile_creators",
        sa.Column("local_media_profile_id", sa.Integer(), sa.ForeignKey("local_media_profiles_collection.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("creator_id", sa.Integer(), sa.ForeignKey("creators.id", ondelete="CASCADE"), primary_key=True),
        comment="The creators a Collection Local Media Profile limited to its chosen ones is offered for",
    )
    op.create_index("ix_local_media_profile_creators_creator_id", "local_media_profile_creators", ["creator_id"])
    op.create_table(
        "local_media_profile_collections",
        sa.Column("local_media_profile_id", sa.Integer(), sa.ForeignKey("local_media_profiles_collection.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("collection_id", sa.Integer(), sa.ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True),
        comment="The collections a Collection Local Media Profile limited to its chosen ones is offered for",
    )
    op.create_index("ix_local_media_profile_collections_collection_id", "local_media_profile_collections", ["collection_id"])


def downgrade() -> None:
    op.drop_index("ix_local_media_profile_collections_collection_id", table_name="local_media_profile_collections")
    op.drop_table("local_media_profile_collections")
    op.drop_index("ix_local_media_profile_creators_creator_id", table_name="local_media_profile_creators")
    op.drop_table("local_media_profile_creators")
    with op.batch_alter_table("local_media_profiles_collection") as batch:
        batch.drop_column("limited_to_chosen")
