"""A session from get_session only reads; a write on it raises, also one written out as SQL."""
from __future__ import annotations

import pytest
from sqlalchemy import text


def test_written_out_sql_that_writes_raises_on_a_read_session(task_database):
    from backend.db.core import UnguardedWriteError, get_session, run_write_transaction

    task_database().close()
    session = get_session()
    try:
        with pytest.raises(UnguardedWriteError):
            session.execute(text("UPDATE task_definitions SET title = 'changed'"))
        # Reading stays allowed.
        assert session.execute(text("SELECT 1")).scalar_one() == 1
        assert session.execute(text("  with one as (select 1 as x) select x from one")).scalar_one() == 1
    finally:
        session.close()

    # The same statement in a write transaction is fine.
    run_write_transaction(lambda s: s.execute(text("UPDATE task_definitions SET title = 'changed'")))
