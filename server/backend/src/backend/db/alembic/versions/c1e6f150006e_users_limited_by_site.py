"""A limited user may use Sites, not Sources and domains.

Revision ID: c1e6f150006e
Revises: 7d2b9e41c6a3
Create Date: 2026-12-01

A user whose access was limited to some Sources, each with all its domains or a list of them, now has a switch per
Site and one for every other Site (``user_site_access`` and ``users.other_sites``). What they could use carries over:

- The Daily Wire and NPO Start Sources become their Sites.
- yt-dlp with all its domains could fetch any site, so it becomes every other Site, apart from The Daily Wire and
  NPO Start when the user could not use their own Sources.
- yt-dlp limited to domains becomes the Sites VODLoft knows on those domains. A domain no Site VODLoft knows is on
  is left out: the user may use less, never more, and an administrator can switch the Site on once it is added.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c1e6f150006e"
down_revision = "7d2b9e41c6a3"
branch_labels = None
depends_on = None

_SOURCE_SITES = {"dailywire": "dailywire", "npo": "npo"}
"""The Sources made for one Site, and that Site's key."""

_ANY_SITE_SOURCE = "ytdlp"

_users = sa.table(
    "users", sa.column("id", sa.Integer()), sa.column("all_sources", sa.Boolean()),
    sa.column("all_sites", sa.Boolean()), sa.column("other_sites", sa.Boolean()),
)
_source_access = sa.table(
    "user_source_access", sa.column("user_id", sa.Integer()), sa.column("source_key", sa.String()),
    sa.column("domains", sa.JSON(none_as_null=True)),
)
_site_access = sa.table(
    "user_site_access", sa.column("user_id", sa.Integer()), sa.column("site_key", sa.String()),
    sa.column("allowed", sa.Boolean()),
)
_sites = sa.table("sites", sa.column("key", sa.String()), sa.column("domains", sa.JSON()))


def _bare(domain: str) -> str:
    domain = domain.strip().lower().lstrip(".")
    return domain[4:] if domain.startswith("www.") else domain


def _within(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def _sites_on(domains: list[str], known: dict[str, list[str]]) -> set[str]:
    """The keys of the known Sites whose domains are on one of the domains, such as YouTube for youtube.com."""
    wanted = [_bare(domain) for domain in domains if _bare(domain)]
    return {
        key for key, own in known.items()
        if any(_within(_bare(site_domain), domain) for site_domain in own for domain in wanted)
    }


def _drop_columns(table: str, *columns: str) -> None:
    if op.get_bind().dialect.name == "sqlite":
        # SQLite drops a column by rebuilding the table, which keeps its AUTOINCREMENT id.
        with op.batch_alter_table(table, recreate="always", table_kwargs={"sqlite_autoincrement": True}) as batch:
            for column in columns:
                batch.drop_column(column)
    else:
        for column in columns:
            op.drop_column(table, column)


def upgrade() -> None:
    op.add_column("users", sa.Column(
        "all_sites", sa.Boolean(), nullable=False, server_default=sa.true(),
        comment="Off: only the Sites user_site_access allows, and other Sites by other_sites",
    ))
    op.add_column("users", sa.Column(
        "other_sites", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="With all_sites off: may use the Sites without a row in user_site_access",
    ))
    op.create_table(
        "user_site_access",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("site_key", sa.String(), primary_key=True, comment="Key of the Site"),
        sa.Column("allowed", sa.Boolean(), nullable=False, comment="Whether the user may use the Site"),
    )

    bind = op.get_bind()
    known = {key: list(domains or []) for key, domains in bind.execute(sa.select(_sites.c.key, _sites.c.domains))}
    limited = list(bind.scalars(sa.select(_users.c.id).where(_users.c.all_sources.is_(False))))
    bind.execute(_users.update().values(all_sites=_users.c.all_sources))
    for user_id in limited:
        allowed: set[str] = set()
        other_sites = False
        for source_key, domains in bind.execute(
            sa.select(_source_access.c.source_key, _source_access.c.domains).where(_source_access.c.user_id == user_id)
        ):
            if source_key in _SOURCE_SITES:
                allowed.add(_SOURCE_SITES[source_key])
            elif source_key == _ANY_SITE_SOURCE and domains is None:
                other_sites = True
            elif source_key == _ANY_SITE_SOURCE:
                allowed |= _sites_on(domains, known)
        bind.execute(_users.update().where(_users.c.id == user_id).values(other_sites=other_sites))
        # Every other Site now includes The Daily Wire and NPO Start; a user who could not use their Sources keeps
        # them switched off.
        refused = set(_SOURCE_SITES.values()) - allowed if other_sites else set()
        rows = [{"user_id": user_id, "site_key": key, "allowed": key in allowed} for key in sorted(allowed | refused)]
        if rows:
            bind.execute(_site_access.insert(), rows)

    op.drop_table("user_source_access")
    _drop_columns("users", "all_sources")


def downgrade() -> None:
    op.add_column("users", sa.Column(
        "all_sources", sa.Boolean(), nullable=False, server_default=sa.true(),
        comment="Off: only the Sources in user_source_access",
    ))
    op.create_table(
        "user_source_access",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source_key", sa.String(64), primary_key=True, comment="Id of the Source, as registered in sources"),
        sa.Column(
            "domains", sa.JSON(), nullable=True,
            comment="Domains (and their subdomains) the user may use; null: all of the Source's domains",
        ),
    )

    bind = op.get_bind()
    known = {key: list(domains or []) for key, domains in bind.execute(sa.select(_sites.c.key, _sites.c.domains))}
    bind.execute(_users.update().values(all_sources=_users.c.all_sites))
    sources = {site_key: source_key for source_key, site_key in _SOURCE_SITES.items()}
    for user_id, other_sites in bind.execute(sa.select(_users.c.id, _users.c.other_sites).where(_users.c.all_sites.is_(False))):
        allowed = list(bind.scalars(sa.select(_site_access.c.site_key).where(
            _site_access.c.user_id == user_id, _site_access.c.allowed.is_(True),
        )))
        rows = [{"user_id": user_id, "source_key": sources[key], "domains": None} for key in allowed if key in sources]
        domains = sorted({domain for key in allowed if key not in sources for domain in known.get(key, [])})
        if other_sites or domains:
            rows.append({"user_id": user_id, "source_key": _ANY_SITE_SOURCE, "domains": None if other_sites else domains})
        if rows:
            bind.execute(_source_access.insert(), rows)

    op.drop_table("user_site_access")
    _drop_columns("users", "all_sites", "other_sites")
