from __future__ import annotations

from contextlib import contextmanager

from alembic import context
from sqlalchemy.engine import make_url

from backend.db.alembic_version import apply_settings_version_table
from backend.db.core import Base, get_engine, load_database_models
from config import get_settings


load_database_models()
target_metadata = Base.metadata

# APScheduler's SQLAlchemy job store owns this table itself. It deliberately
# lives in the same database, but it is not part of VODLoft's ORM schema and
# must never be considered a candidate for Alembic removal/autogeneration.
_UNMANAGED_TABLES = {"apscheduler_jobs"}


def _include_name(name: str | None, type_: str, _parent_names: dict[str, str]) -> bool:
    if type_ == "table" and name in _UNMANAGED_TABLES:
        return False
    return True


def _set_sqlite_foreign_keys(connection, *, enabled: bool) -> None:
    """Temporarily control SQLite FK enforcement around Alembic batch DDL.

    Runtime connections enforce foreign keys. SQLite batch migrations may need
    to rebuild/drop tables that are referenced by other tables, which cannot be
    done while FK enforcement is active. Use the raw DB-API connection here so
    changing the pragma does not create a SQLAlchemy transaction before Alembic
    starts its own migration transaction.
    """
    if connection.dialect.name != "sqlite":
        return

    dbapi_connection = connection.connection.dbapi_connection
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(f"PRAGMA foreign_keys={'ON' if enabled else 'OFF'}")
    finally:
        cursor.close()


@contextmanager
def _sqlite_transactional_ddl(connection):
    """Let the migration's own BEGIN hold its DDL too, so a migration that fails part way leaves nothing behind.

    Python's sqlite3 commits a CREATE or ALTER at once when no INSERT, UPDATE or DELETE came before it, so a
    failed migration would keep the tables it made but not its new revision, and fail on them at every later start.
    Without the driver's own transaction handling, the BEGIN the migration starts with holds every statement.
    """
    if connection.dialect.name != "sqlite":
        yield
        return
    dbapi_connection = connection.connection.dbapi_connection
    previous = dbapi_connection.isolation_level
    dbapi_connection.isolation_level = None
    try:
        yield
    finally:
        # The connection goes back to the pool as the runtime uses it.
        dbapi_connection.isolation_level = previous


def run_migrations_offline() -> None:
    database_url = get_settings().resolved_database_url
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # Batch mode rebuilds tables, which only SQLite needs to alter them.
        render_as_batch=make_url(database_url).get_backend_name() == "sqlite",
        compare_type=True,
        include_name=_include_name,
    )
    apply_settings_version_table(context.get_context())

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with get_engine().connect() as connection:
        _set_sqlite_foreign_keys(connection, enabled=False)
        try:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=connection.dialect.name == "sqlite",
                compare_type=True,
                include_name=_include_name,
            )
            apply_settings_version_table(context.get_context())

            with _sqlite_transactional_ddl(connection), context.begin_transaction():
                if connection.dialect.name == "sqlite":
                    connection.exec_driver_sql("BEGIN")
                context.run_migrations()
        finally:
            # Return pooled runtime connections with the same integrity contract
            # established by backend.db.core's connect listener.
            _set_sqlite_foreign_keys(connection, enabled=True)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
