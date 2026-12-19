import json
from pathlib import Path

import pytest

from downloader.storage.relocation import PathMove, RelocationTransaction


def test_arbitrary_subtitle_suffix_relocates_and_rolls_back_with_media(tmp_path):
    source, target = tmp_path/'Movie.mp4', tmp_path/'Renamed.mp4'
    subtitle, renamed = tmp_path/'Movie.en.srt', tmp_path/'Renamed.en.srt'
    source.write_bytes(b'media'); subtitle.write_text('1\nSubtitle')
    transaction = RelocationTransaction((PathMove(source, target), PathMove(subtitle, renamed)))
    transaction.execute()
    assert target.read_bytes() == b'media'
    assert renamed.read_text() == '1\nSubtitle'
    assert not source.exists() and not subtitle.exists()
    transaction.rollback()
    assert source.read_bytes() == b'media'
    assert subtitle.read_text() == '1\nSubtitle'
    assert not target.exists() and not renamed.exists()


def test_relocation_cycles_never_overwrite(tmp_path):
    first, second = tmp_path/'one.mp4', tmp_path/'two.mp4'
    first.write_bytes(b'one'); second.write_bytes(b'two')
    transaction = RelocationTransaction((PathMove(first, second), PathMove(second, first)))
    transaction.execute()
    assert first.read_bytes() == b'two' and second.read_bytes() == b'one'
    transaction.rollback()
    assert first.read_bytes() == b'one' and second.read_bytes() == b'two'


def test_external_collision_keeps_all_sources(tmp_path):
    source, destination = tmp_path/'Movie.en.srt', tmp_path/'External.en.srt'
    source.write_bytes(b'managed'); destination.write_bytes(b'external')
    transaction = RelocationTransaction((PathMove(source, destination),))
    with pytest.raises(FileExistsError):
        transaction.execute()
    assert source.read_bytes() == b'managed'
    assert destination.read_bytes() == b'external'


class _Crash(BaseException):
    """Stands in for the process dying: nothing after it runs, not even the rollback."""


def _crash_after(step):
    calls = []

    def progress(_value):
        calls.append(_value)
        if len(calls) == step:
            raise _Crash()
    return progress


def _interrupted(tmp_path, monkeypatch, moves, *, step):
    from downloader.storage import relocation

    journals = tmp_path / 'journals'
    monkeypatch.setattr(relocation.RelocationTransaction, 'rollback', lambda self: None)
    transaction = RelocationTransaction(moves, journal=journals / 'one.json', context=['ctx'])
    if step is None:
        transaction.execute()
    else:
        with pytest.raises(_Crash):
            transaction.execute(_crash_after(step))
    monkeypatch.undo()
    return journals


def _hidden(tmp_path):
    return sorted(path.name for path in tmp_path.rglob('*') if 'vodloft-rename' in path.name)


@pytest.mark.parametrize('step', [1, 4, 5, None], ids=['while-staging', 'first-published', 'two-published', 'all-moved'])
def test_a_relocation_a_crash_interrupted_is_moved_back_at_the_next_start(tmp_path, monkeypatch, step):
    from downloader.storage.relocation import recover_relocations

    first, second, third = tmp_path/'one.mp4', tmp_path/'two.mp4', tmp_path/'three.mp4'
    first.write_bytes(b'one'); second.write_bytes(b'two'); third.write_bytes(b'three')
    moves = (PathMove(first, second), PathMove(second, first), PathMove(third, tmp_path/'sub'/'three.mp4'))

    journals = _interrupted(tmp_path, monkeypatch, moves, step=step)
    assert recover_relocations(journals, lambda context: False) == 1

    assert first.read_bytes() == b'one' and second.read_bytes() == b'two' and third.read_bytes() == b'three'
    assert not (tmp_path/'sub'/'three.mp4').exists()
    assert _hidden(tmp_path) == []
    assert list(journals.iterdir()) == []


def test_a_relocation_the_application_recorded_keeps_its_files_at_the_next_start(tmp_path, monkeypatch):
    from downloader.storage.relocation import recover_relocations

    source, destination = tmp_path/'Movie.mp4', tmp_path/'Renamed.mp4'
    source.write_bytes(b'media')
    journals = _interrupted(tmp_path, monkeypatch, (PathMove(source, destination),), step=None)

    seen = []
    assert recover_relocations(journals, lambda context: seen.append(context) or True) == 1

    assert seen == [['ctx']]
    assert destination.read_bytes() == b'media' and not source.exists()
    assert list(journals.iterdir()) == []


def test_a_finished_relocation_leaves_no_journal(tmp_path):
    source, destination = tmp_path/'Movie.mp4', tmp_path/'Renamed.mp4'
    source.write_bytes(b'media')
    journal = tmp_path/'journals'/'one.json'
    transaction = RelocationTransaction((PathMove(source, destination),), journal=journal, context=[])
    transaction.execute()
    assert journal.exists()
    transaction.finish()
    assert not journal.exists()


def test_a_rename_that_only_changes_letter_case_moves_the_file(tmp_path):
    from downloader.storage.relocation import PathMove, RelocationTransaction, taken_by_another

    source = tmp_path / "the show" / "episode.mkv"
    source.parent.mkdir()
    source.write_bytes(b"media")
    destination = tmp_path / "the show" / "Episode.mkv"
    # On a disk that ignores letter case, such as this one on Windows or a Mac, the destination "exists": it is the
    # source itself. Elsewhere it is free.
    assert not taken_by_another(destination, {source})

    transaction = RelocationTransaction((PathMove(source, destination),))
    transaction.execute()
    transaction.finish()

    assert [path.name for path in destination.parent.iterdir()] == ["Episode.mkv"]
    assert destination.read_bytes() == b"media"

    other = tmp_path / "the show" / "Other.mkv"
    other.write_bytes(b"another")
    assert taken_by_another(other, {destination})


def test_a_file_whose_name_is_near_the_limit_is_renamed(tmp_path):
    # A long title in a script that takes two bytes a letter, within the 255 bytes a name may have.
    source = tmp_path / ('ж' * 116 + ' [id].mp4')
    destination = tmp_path / 'season' / ('д' * 116 + ' [id].mp4')
    assert 230 < len(source.name.encode()) < 255
    source.write_bytes(b'media')

    RelocationTransaction((PathMove(source, destination),)).execute()

    assert destination.read_bytes() == b'media' and not source.exists()
    assert _hidden(tmp_path) == []


def test_an_unfinished_copy_to_another_disk_is_removed_at_the_next_start(tmp_path, monkeypatch):
    from downloader.storage.relocation import _portable_path, recover_relocations

    source, destination = tmp_path/'Movie.mp4', tmp_path/'other'/'Movie.mp4'
    source.write_bytes(b'media')
    journals = _interrupted(tmp_path, monkeypatch, (PathMove(source, destination),), step=1)
    # The crash came while the staged file was copied to the destination's disk.
    journal = journals / 'one.json'
    journal.write_text(json.dumps({**json.loads(journal.read_text()), 'phase': 'publishing'}))
    destination.parent.mkdir()
    _portable_path(destination).write_bytes(b'med')

    assert recover_relocations(journals, lambda context: False) == 1

    assert source.read_bytes() == b'media' and not destination.exists()
    assert _hidden(tmp_path) == []

