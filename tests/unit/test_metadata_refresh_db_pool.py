from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from sources import ItemRef, VideoDetails


def test_no_transaction_stays_open_while_a_source_looks_items_up_and_the_item_is_read_again_after(monkeypatch):
    from backend.db.models import Episode
    from task_manager.tasks.workers.refresh_metadata import service

    calls: list[str] = []
    rows = [SimpleNamespace(metadata_is_final=True)]

    class FakeSession:
        def rollback(self):
            calls.append("rollback")

        def get(self, model, item_id):
            calls.append("get")
            return rows[-1]

    def look_up(source_key, refs):
        calls.append("look up")
        return service._Answers(details={ref.slug: VideoDetails(slug=ref.slug, url=ref.url, title="New") for ref in refs})

    monkeypatch.setattr(service, "_look_up", look_up)
    monkeypatch.setattr(service, "unknown_tiers", lambda *_args: [])
    monkeypatch.setattr(service, "run_write_transaction", lambda work, **_kwargs: work(FakeSession()))
    monkeypatch.setattr(service, "_failed", {})
    item = service._Watched(
        Episode, 71, "dailywire", "The Daily Wire", ItemRef("episode", "https://www.dailywire.com/episode/episode"),
        datetime(2026, 9, 8, tzinfo=timezone.utc), (3600,), None,
    )

    service._refresh(FakeSession(), [item], datetime(2026, 9, 9, tzinfo=timezone.utc))

    assert calls[:2] == ["rollback", "look up"]
    # The item became final while it was looked up, so what the Source said is not stored.
    assert calls[2:] == ["get"]
