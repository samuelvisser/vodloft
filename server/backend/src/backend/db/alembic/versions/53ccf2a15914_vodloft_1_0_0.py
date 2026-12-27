"""Upgrade the VODLoft 0.10.1 schema to 1.0.0.

Revision ID: 53ccf2a15914
Revises: c41e7d09b2a8
Create Date: 2026-12-08

The single release migration for 1.0.0. It takes a 0.10.1 database straight to 1.0.0; each step's comment says what
it does. It keeps the revision of the last pre-release migration, so a test database that ran those is already
current. The steps run in the order the pre-release migrations did, so a 0.10.1 database ends up exactly as one that
ran them one by one.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op
from jinja2 import Environment, TemplateSyntaxError


revision = "53ccf2a15914"
down_revision = "c41e7d09b2a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    _upgrade_drop_episode_number_counters()
    _upgrade_site_number_template_variable()
    _upgrade_attention_states()
    _upgrade_needs_attention_states()
    _upgrade_toasts_are_events()
    _upgrade_rules_by_severity()
    _upgrade_users_limited_by_site()
    _upgrade_generic_request_wait_reasons()
    _upgrade_collection_show_seasons()
    _upgrade_episode_collection_source_slug_index()
    _upgrade_local_media_profile_chosen()


def downgrade() -> None:
    _downgrade_local_media_profile_chosen()
    _downgrade_episode_collection_source_slug_index()
    _downgrade_collection_show_seasons()
    _downgrade_generic_request_wait_reasons()
    _downgrade_users_limited_by_site()
    _downgrade_rules_by_severity()
    _downgrade_toasts_are_events()
    _downgrade_needs_attention_states()
    _downgrade_attention_states()
    _downgrade_site_number_template_variable()
    # The episode number counters only ever ran ahead of the identifiers; numbering after them is what they gave too.


def _is_sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def _drop_columns(table: str, *columns: str, recreate: str = "auto") -> None:
    if _is_sqlite():
        # SQLite drops a column by rebuilding the table, which keeps its AUTOINCREMENT id.
        with op.batch_alter_table(table, recreate=recreate, table_kwargs={"sqlite_autoincrement": True}) as batch:
            for column in columns:
                batch.drop_column(column)
    else:
        for column in columns:
            op.drop_column(table, column)


def _json(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


_rules = sa.table(
    "notification_rules",
    sa.column("id", sa.Integer()), sa.column("position", sa.Integer()), sa.column("user_id", sa.Integer()),
    sa.column("personal", sa.Boolean()), sa.column("default_key", sa.String()), sa.column("enabled", sa.Boolean()),
    sa.column("event", sa.String()), sa.column("collection_scope", sa.String()), sa.column("collection_ids", sa.JSON()),
    sa.column("push", sa.Boolean()), sa.column("destination_ids", sa.JSON()), sa.column("delivery", sa.String()),
    sa.column("summary_time", sa.String()), sa.column("remind_daily", sa.Boolean()),
)
_states = sa.table(
    "attention_states",
    sa.column("kind", sa.String()), sa.column("subject_key", sa.String()), sa.column("collection_id", sa.Integer()),
    sa.column("title", sa.String()), sa.column("body", sa.Text()), sa.column("url", sa.String()),
    sa.column("data", sa.JSON()), sa.column("opened_at", sa.DateTime(timezone=True)),
    sa.column("put_off_until", sa.DateTime(timezone=True)), sa.column("resolved_at", sa.DateTime(timezone=True)),
)


# Collections no longer keep counters of the trailer, auxiliary and date numbers they gave out: every Source's episodes
# are numbered after the identifiers the collection has.

_COUNTERS = ("ep_id.latest_aux_num", "ep_id.latest_trailer_num", "ep_id.latest_ep_date")


def _upgrade_drop_episode_number_counters() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM metadata WHERE parent_table = 'collections' AND key IN :keys").bindparams(
            sa.bindparam("keys", expanding=True),
        ),
        {"keys": list(_COUNTERS)},
    )


# The template variable source_number is called site_number: every Site that numbers its episodes fills it, not only
# The Daily Wire. Saved output, NFO and existing-file scan templates name the new variable; only the variable is
# renamed, not literal text, so every file keeps its name.

_OLD_NUMBER_VARIABLE = "source_number"
_NEW_NUMBER_VARIABLE = "site_number"

_TEMPLATE_COLUMNS = (
    ("local_media_profiles", "output_template"),
    ("local_media_profiles_collection", "episode_title_template"),
    ("local_media_profiles_collection", "episode_description_template"),
    ("existing_file_scans", "template"),
)
"""Every stored template that can name an episode's variables."""


def _upgrade_site_number_template_variable() -> None:
    _rename_in_templates(_OLD_NUMBER_VARIABLE, _NEW_NUMBER_VARIABLE)


def _downgrade_site_number_template_variable() -> None:
    _rename_in_templates(_NEW_NUMBER_VARIABLE, _OLD_NUMBER_VARIABLE)


def _rename_variable(source: str, old: str, new: str) -> str:
    """Rename one variable in a Jinja template, leaving all other text, such as literal text, as it is."""
    try:
        tokens = list(Environment().lex(source))
    except TemplateSyntaxError:
        return source
    if "".join(value for _, _, value in tokens) != source:
        return source
    return "".join(new if kind == "name" and value == old else value for _, kind, value in tokens)


def _rename_in_templates(old: str, new: str) -> None:
    connection = op.get_bind()
    for table_name, column_name in _TEMPLATE_COLUMNS:
        table = sa.table(table_name, sa.column("id"), sa.column(column_name))
        column = table.c[column_name]
        rows = connection.execute(sa.select(table.c.id, column).where(column.like(f"%{old}%"))).all()
        for row_id, template in rows:
            renamed = _rename_variable(template, old, new)
            if renamed != template:
                connection.execute(table.update().where(table.c.id == row_id).values({column_name: renamed}))


# Attention states, and a severity on every event. What is true until someone fixes it, such as a destination that
# keeps failing, becomes a stored state that Home shows. Every event records the severity of its kind, and
# installations get the default rule that pushes failing destinations to administrators, which until now went out as
# "a task keeps failing".

_SEVERITIES = {
    "download_failed": "problem",
    "sign_in_needed": "problem",
    "task_failing": "problem",
    "disk_almost_full": "problem",
    "new_lists_found": "needs_you",
}
"""The severity of each kind that was stored before this migration; every other kind is news."""

_events = sa.table("notification_events", sa.column("event", sa.String()), sa.column("severity", sa.String()))


def _upgrade_attention_states() -> None:
    op.create_table(
        "attention_states",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(length=32), nullable=False, comment="Its kind in the happenings registry"),
        sa.Column(
            "subject_key", sa.String(length=128), nullable=False,
            comment="What it is about, such as destination:4 or task:collection_health",
        ),
        sa.Column(
            "collection_id", sa.Integer(), sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=True,
            comment="The collection it is about, if any",
        ),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("url", sa.String(length=512), nullable=True, comment="Where in VODLoft to fix it"),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("put_off_until", sa.DateTime(timezone=True), nullable=True, comment="Hidden from Home until then"),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_attention_states_collection_id", "attention_states", ["collection_id"])
    op.create_index("ix_attention_states_resolved_at", "attention_states", ["resolved_at"])
    op.create_index(
        "uq_attention_states_open", "attention_states", ["kind", "subject_key"], unique=True,
        sqlite_where=sa.text("resolved_at IS NULL"), postgresql_where=sa.text("resolved_at IS NULL"),
    )

    op.add_column("notification_events", sa.Column(
        "severity", sa.String(length=16), nullable=True,
        comment="problem, needs_you or news: its kind's severity when it happened",
    ))
    bind = op.get_bind()
    bind.execute(_events.update().values(severity="news"))
    for event, severity in _SEVERITIES.items():
        bind.execute(_events.update().where(_events.c.event == event).values(severity=severity))
    if _is_sqlite():
        with op.batch_alter_table("notification_events", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.alter_column("severity", existing_type=sa.String(length=16), nullable=False)
    else:
        op.alter_column("notification_events", "severity", existing_type=sa.String(length=16), nullable=False)

    # An installation that has its default rules gets the new one; a fresh one gets it from the initial seed.
    shared = _rules.c.personal.is_(False)
    has_defaults = bind.scalar(sa.select(sa.func.count()).select_from(_rules).where(
        shared, _rules.c.default_key.is_not(None),
    ))
    has_rule = bind.scalar(sa.select(sa.func.count()).select_from(_rules).where(
        shared, _rules.c.default_key == "destination_failing",
    ))
    if has_defaults and not has_rule:
        position = bind.scalar(sa.select(sa.func.max(_rules.c.position)).where(shared)) or 0
        bind.execute(_rules.insert().values(
            position=position + 1, user_id=None, personal=False, default_key="destination_failing", enabled=True,
            event="destination_failing", collection_scope="any", collection_ids=[], push=True, destination_ids=[],
            delivery="now", summary_time="08:00",
        ))


def _downgrade_attention_states() -> None:
    bind = op.get_bind()
    bind.execute(_rules.delete().where(_rules.c.event == "destination_failing"))
    _drop_columns("notification_events", "severity")
    op.drop_index("uq_attention_states_open", table_name="attention_states")
    op.drop_index("ix_attention_states_resolved_at", table_name="attention_states")
    op.drop_index("ix_attention_states_collection_id", table_name="attention_states")
    op.drop_table("attention_states")


# Home's Needs attention is made of attention states only. What a collection stored about its own health (downloads
# that wait to be moved, lists that wait for a choice) becomes open attention states, and so do the creator
# suggestions the user put off. The collection health columns and the health_dismissals table go. The texts are short
# until the next collection health check writes them in full.

_FOREVER = datetime(9999, 1, 1, tzinfo=timezone.utc)
"""A dismissal for good: the put-off time that never comes."""

_health_collections = sa.table(
    "collections",
    sa.column("id", sa.Integer()), sa.column("slug", sa.String()), sa.column("title", sa.String()),
    sa.column("health_issues", sa.JSON()),
)
_lists = sa.table(
    "collection_lists",
    sa.column("id", sa.Integer()), sa.column("collection_id", sa.Integer()), sa.column("title", sa.String()),
    sa.column("status", sa.String()),
)
_dismissals = sa.table(
    "health_dismissals",
    sa.column("kind", sa.String()), sa.column("subject", sa.String()), sa.column("until", sa.DateTime(timezone=True)),
)


def _upgrade_needs_attention_states() -> None:
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    states = []
    for collection_id, slug, title, issues in bind.execute(sa.select(
        _health_collections.c.id, _health_collections.c.slug, _health_collections.c.title,
        _health_collections.c.health_issues,
    )):
        issues = _json(issues)
        state = {"collection_id": collection_id, "body": "", "opened_at": now}
        if issues.get("moves"):
            count = int(issues["moves"])
            states.append({
                **state, "kind": "moves_waiting", "subject_key": f"collection:{collection_id}",
                "title": f"{count} to move in {title}"[:255], "url": f"/collection/{slug}?move=1",
                "data": {"count": count},
            })
        if issues.get("new_lists"):
            names = list(bind.scalars(sa.select(_lists.c.title).where(
                _lists.c.collection_id == collection_id, _lists.c.status == "new",
            ).order_by(_lists.c.id)))
            states.append({
                **state, "kind": "new_lists_found", "subject_key": f"collection:{collection_id}",
                "title": f"New lists for {title}"[:255], "url": f"/edit-collection/{collection_id}?seasons=1",
                "data": {"count": len(names) or int(issues["new_lists"]), "lists": names},
            })
    for subject, until in bind.execute(sa.select(_dismissals.c.subject, _dismissals.c.until).where(
        _dismissals.c.kind == "creators",
    )):
        states.append({
            "kind": "creators_to_group", "subject_key": subject[:128], "collection_id": None,
            "title": "Group a creator's collections", "body": "", "url": None, "data": {}, "opened_at": now,
            "put_off_until": until or _FOREVER,
        })
    if states:
        bind.execute(_states.insert(), [{"put_off_until": None, **state} for state in states])

    op.drop_index("ix_collections_healthy", table_name="collections")
    _drop_columns("collections", "health_issues", "healthy")
    op.drop_table("health_dismissals")


def _downgrade_needs_attention_states() -> None:
    op.create_table(
        "health_dismissals",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("kind", "subject", name="uq_health_dismissal"),
    )
    op.add_column("collections", sa.Column("healthy", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("collections", sa.Column("health_issues", sa.JSON(), nullable=False, server_default="{}"))
    op.create_index("ix_collections_healthy", "collections", ["healthy"])
    bind = op.get_bind()
    for kind, subject, until in bind.execute(sa.select(
        _states.c.kind, _states.c.subject_key, _states.c.put_off_until,
    ).where(_states.c.resolved_at.is_(None), _states.c.put_off_until.is_not(None))):
        if kind == "creators_to_group":
            bind.execute(_dismissals.insert().values(
                kind="creators", subject=subject, until=None if until.year >= 9999 else until,
            ))
    bind.execute(_states.delete().where(_states.c.kind.in_(("moves_waiting", "new_lists_found", "creators_to_group"))))


# Toasts are events for one person. How an action someone started ended is an event of theirs, shown as a toast until
# they saw it, instead of a flag on the action. An import remembers who started it, so its file scans can tell them
# when they are done.

def _upgrade_toasts_are_events() -> None:
    op.add_column("notification_events", sa.Column(
        "toast_seen_at", sa.DateTime(timezone=True), nullable=True,
        comment="When its person saw it as a toast, for a kind that shows as one",
    ))
    started_by = sa.Column(
        "started_by_id", sa.Integer(), nullable=True, comment="Who started it, to tell them when its file scans are done",
    )
    op.drop_index("ix_task_operations_notification_seen_at", table_name="task_operations")
    if _is_sqlite():
        with op.batch_alter_table("import_runs", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.add_column(started_by)
            batch.create_foreign_key("fk_import_runs_started_by_id_users", "users", ["started_by_id"], ["id"], ondelete="SET NULL")
        with op.batch_alter_table("task_operations") as batch:
            batch.drop_column("notification_seen_at")
    else:
        op.add_column("import_runs", started_by)
        op.create_foreign_key(
            "fk_import_runs_started_by_id_users", "import_runs", "users", ["started_by_id"], ["id"], ondelete="SET NULL",
        )
        op.drop_column("task_operations", "notification_seen_at")


def _downgrade_toasts_are_events() -> None:
    op.add_column("task_operations", sa.Column("notification_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_task_operations_notification_seen_at", "task_operations", ["notification_seen_at"])
    if _is_sqlite():
        with op.batch_alter_table("import_runs", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.drop_constraint("fk_import_runs_started_by_id_users", type_="foreignkey")
            batch.drop_column("started_by_id")
        with op.batch_alter_table("notification_events", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.drop_column("toast_seen_at")
    else:
        op.drop_constraint("fk_import_runs_started_by_id_users", "import_runs", type_="foreignkey")
        op.drop_column("import_runs", "started_by_id")
        op.drop_column("notification_events", "toast_seen_at")


# Rules can hear about a whole severity, and remind daily of what stays open. The default rules that each pushed one
# kind of problem, or the new playlist question, to administrators become two: "any problem" and "VODLoft needs a
# choice". An installation that still has every one of them as it came gets the two new rules in their place. One that
# changed or deleted any of them keeps them as its own rules, and gets the new ones switched off, so nothing it chose
# changes. A rule may also send again, every day, what is still open on Home.

_MERGED_RULES = (
    ("problems", "any_problem", ("download_failed", "sign_in_needed", "disk_almost_full", "task_failing",
                                 "destination_failing")),
    ("choices", "any_needs_you", ("new_lists_found",)),
)
"""Each new default rule, what it hears about, and the old default rules it takes the place of."""


def _as_it_came(row) -> bool:
    return (
        row.enabled and row.push and not row.destination_ids and row.delivery == "now"
        and row.collection_scope == "any" and row.event == row.default_key
    )


def _upgrade_rules_by_severity() -> None:
    op.add_column("notification_rules", sa.Column(
        "remind_daily", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="Also send a reminder every day while something it sent stays open on Home",
    ))
    op.add_column("notification_events", sa.Column(
        "reminder", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="A reminder that a state is still open; only rules that remind send it",
    ))
    op.add_column("attention_states", sa.Column(
        "reminded_at", sa.DateTime(timezone=True), nullable=True,
        comment="When rules that remind daily last sent it again",
    ))

    bind = op.get_bind()
    shared = _rules.c.personal.is_(False)
    if not bind.scalar(sa.select(sa.func.count()).select_from(_rules).where(shared, _rules.c.default_key.is_not(None))):
        # A fresh installation gets its default rules from the initial seed.
        return
    for key, event, old_keys in _MERGED_RULES:
        old = list(bind.execute(sa.select(_rules).where(shared, _rules.c.default_key.in_(old_keys))))
        position = min((row.position for row in old), default=None)
        if position is None:
            position = (bind.scalar(sa.select(sa.func.max(_rules.c.position)).where(shared)) or 0) + 1
        untouched = len(old) == len(old_keys) and all(_as_it_came(row) for row in old)
        if untouched:
            bind.execute(_rules.delete().where(_rules.c.id.in_([row.id for row in old])))
        else:
            bind.execute(_rules.update().where(_rules.c.id.in_([row.id for row in old])).values(default_key=None))
        bind.execute(_rules.insert().values(
            position=position, user_id=None, personal=False, default_key=key, enabled=untouched, event=event,
            collection_scope="any", collection_ids=[], push=True, destination_ids=[], delivery="now",
            summary_time="08:00", remind_daily=False,
        ))


def _downgrade_rules_by_severity() -> None:
    bind = op.get_bind()
    shared = _rules.c.personal.is_(False)
    for key, _event, old_keys in _MERGED_RULES:
        new = bind.execute(sa.select(_rules).where(shared, _rules.c.default_key == key)).first()
        if new is None:
            continue
        bind.execute(_rules.delete().where(_rules.c.id == new.id))
        kept = set(bind.scalars(sa.select(_rules.c.event).where(shared, _rules.c.event.in_(old_keys))))
        for offset, old_key in enumerate(old_keys):
            if old_key in kept:
                continue
            bind.execute(_rules.insert().values(
                position=new.position + offset, user_id=None, personal=False, default_key=old_key,
                enabled=new.enabled, event=old_key, collection_scope="any", collection_ids=[], push=new.push,
                destination_ids=[], delivery="now", summary_time="08:00", remind_daily=False,
            ))
    bind.execute(_rules.delete().where(_rules.c.event.in_(("any_problem", "any_needs_you", "any_tip"))))
    _drop_columns("attention_states", "reminded_at")
    _drop_columns("notification_events", "reminder")
    _drop_columns("notification_rules", "remind_daily")


# A limited user may use Sites, not Sources and domains. A user whose access was limited to some Sources, each with all
# its domains or a list of them, now has a switch per Site and one for every other Site (user_site_access and
# users.other_sites). What they could use carries over:
# - The Daily Wire and NPO Start Sources become their Sites.
# - yt-dlp with all its domains could fetch any site, so it becomes every other Site, apart from The Daily Wire and
#   NPO Start when the user could not use their own Sources.
# - yt-dlp limited to domains becomes the Sites VODLoft knows on those domains. A domain no Site VODLoft knows is on
#   is left out: the user may use less, never more, and an administrator can switch the Site on once it is added.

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


def _upgrade_users_limited_by_site() -> None:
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
    _drop_columns("users", "all_sources", recreate="always")


def _downgrade_users_limited_by_site() -> None:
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
    _drop_columns("users", "all_sites", "other_sites", recreate="always")


# The request pacer's waits are no longer named for The Daily Wire. A wait reported by the request pacer is stored in
# the progress of a task run or operation. Its reasons daily_wire_request_cooldown and daily_wire_request_queue become
# request_cooldown and request_queue, and the messages stored beside them, the one of upstream_retry included, no
# longer name The Daily Wire.

_RENAMED_WAITS = {
    "daily_wire_request_cooldown": "request_cooldown",
    "daily_wire_request_queue": "request_queue",
    "Waiting for The Daily Wire request cooldown": "Waiting for the request cooldown",
    "Waiting for a turn to request The Daily Wire": "Waiting for a turn to make a request",
    "Waiting for The Daily Wire retry interval": "Waiting for the server's retry interval",
}

_WAIT_COLUMNS = {
    "task_runs": ("meta", "result"),
    "task_operations": ("result", "context"),
}


def _renamed(value, names: dict[str, str]):
    if isinstance(value, dict):
        return {key: _renamed(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [_renamed(item, names) for item in value]
    if isinstance(value, str):
        return names.get(value, value)
    return value


def _rename_waits(names: dict[str, str], *patterns: str) -> None:
    bind = op.get_bind()
    for table_name, column_names in _WAIT_COLUMNS.items():
        table = sa.table(table_name, sa.column("id", sa.Integer), *(sa.column(name, sa.JSON) for name in column_names))
        for name in column_names:
            column = table.c[name]
            as_text = sa.cast(column, sa.Text)
            rows = bind.execute(
                sa.select(table.c.id, column).where(
                    sa.or_(*(as_text.like(pattern) for pattern in patterns))
                )
            ).all()
            for row_id, value in rows:
                renamed = _renamed(value, names)
                if renamed != value:
                    bind.execute(sa.update(table).where(table.c.id == row_id).values({name: renamed}))


def _upgrade_generic_request_wait_reasons() -> None:
    _rename_waits(_RENAMED_WAITS, "%daily_wire_request_%", "%The Daily Wire%")


def _downgrade_generic_request_wait_reasons() -> None:
    _rename_waits(
        {new: old for old, new in _RENAMED_WAITS.items()}, "%request_cooldown%", "%request_queue%", "%retry interval%",
    )


# Collections get a Show seasons setting, and a channel season no longer holds what has a season of its own. Show
# seasons is whether a collection's page shows one season at a time. Every collection starts without it, as its page
# showed every episode together unless another setting made it show its seasons, which those settings still do.
# A channel season that also held the videos with a season of their own (loose_videos everything) now holds only what
# is in none of them (one_season). The next time the collection plans its seasons, the second episode of each such
# video leaves; a downloaded one is kept. A change of that setting that waits for the Move action says the same, or
# drops out when it no longer changes anything.

_season_collections = sa.table(
    "collections", sa.column("id", sa.Integer()), sa.column("loose_videos", sa.String()), sa.column("move_causes", sa.JSON()),
)


def _causes_now(causes: list[dict]) -> list[dict]:
    """The stored setting changes, with the channel season holding everything read as one season."""
    now = []
    for cause in causes:
        if cause.get("setting") == "loose_videos":
            cause = {**cause, **{side: "one_season" for side in ("before", "after") if cause.get(side) == "everything"}}
            if cause.get("before") == cause.get("after"):
                continue
        now.append(cause)
    return now


def _upgrade_collection_show_seasons() -> None:
    op.add_column("collections", sa.Column(
        "show_seasons", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="Its page shows one season at a time, rather than every episode together; some settings always show them",
    ))
    bind = op.get_bind()
    bind.execute(
        _season_collections.update().where(_season_collections.c.loose_videos == "everything").values(
            loose_videos="one_season",
        )
    )
    for collection_id, causes in bind.execute(sa.select(_season_collections.c.id, _season_collections.c.move_causes)).all():
        if causes and _causes_now(causes) != causes:
            bind.execute(_season_collections.update().where(_season_collections.c.id == collection_id).values(
                move_causes=_causes_now(causes),
            ))


def _downgrade_collection_show_seasons() -> None:
    _drop_columns("collections", "show_seasons")


# Index a collection's episodes by their video, so a list of every season shows each video once quickly.

def _upgrade_episode_collection_source_slug_index() -> None:
    op.create_index(
        "ix_media_items_episode_collection_source_slug", "media_items_episode", ["collection_id", "source_slug"],
    )


def _downgrade_episode_collection_source_slug_index() -> None:
    op.drop_index("ix_media_items_episode_collection_source_slug", table_name="media_items_episode")


# A Collection Local Media Profile can be limited to chosen creators and collections.

def _upgrade_local_media_profile_chosen() -> None:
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


def _downgrade_local_media_profile_chosen() -> None:
    op.drop_index("ix_local_media_profile_collections_collection_id", table_name="local_media_profile_collections")
    op.drop_table("local_media_profile_collections")
    op.drop_index("ix_local_media_profile_creators_creator_id", table_name="local_media_profile_creators")
    op.drop_table("local_media_profile_creators")
    _drop_columns("local_media_profiles_collection", "limited_to_chosen")
