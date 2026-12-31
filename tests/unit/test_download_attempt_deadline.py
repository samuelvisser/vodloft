import threading

import pytest


def test_a_download_stops_waiting_for_a_previous_attempt_that_never_lets_go(monkeypatch):
    from config import get_settings
    from downloader import DownloadError
    from task_manager.tasks.workers.download_attempt import serialize_download_attempt

    monkeypatch.setattr(get_settings().scheduler, "stalled_task_timeout_minutes", 0)
    holding, release = threading.Event(), threading.Event()

    def stuck_attempt():
        with serialize_download_attempt(41):
            holding.set()
            release.wait(10)

    worker = threading.Thread(target=stuck_attempt)
    worker.start()
    holding.wait(10)
    try:
        with pytest.raises(DownloadError, match="did not stop"):
            with serialize_download_attempt(41, progress=lambda: False):
                pass
    finally:
        release.set()
        worker.join(10)
