from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session


def _session():
    return Session(create_engine("sqlite:///:memory:"))


def test_work_after_a_commit_runs_once_it_committed_and_never_after_a_rollback():
    from task_manager.after_commit import call_after_commit

    calls = []
    session = _session()
    session.execute(text("select 1"))
    call_after_commit(session, lambda: calls.append("committed"))
    assert calls == []
    session.commit()
    assert calls == ["committed"]

    session.execute(text("select 1"))
    call_after_commit(session, lambda: calls.append("rolled back"))
    session.rollback()
    session.commit()
    assert calls == ["committed"]


def test_a_savepoint_that_rolls_back_drops_only_its_own_work():
    from task_manager.after_commit import call_after_commit

    calls = []
    session = _session()
    session.execute(text("select 1"))
    call_after_commit(session, lambda: calls.append("outer"))
    with session.begin_nested() as savepoint:
        call_after_commit(session, lambda: calls.append("inner"))
        savepoint.rollback()
    session.commit()
    assert calls == ["outer"]
