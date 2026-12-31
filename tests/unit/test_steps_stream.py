"""Streamed lookups keep their connection open while a step is quiet."""
from __future__ import annotations

import json
import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import steps


def test_a_quiet_step_sends_empty_lines_until_the_answer(monkeypatch):
    monkeypatch.setattr(steps, "_KEEP_ALIVE_SECONDS", 0.01)
    release = threading.Event()
    app = FastAPI()

    def work(send):
        send(plan={"main_activity": "x", "stages": []})
        release.wait(5)
        return {"match": {"title": "Anthony"}}

    @app.get("/lookup")
    def lookup():
        return steps.stream_steps(work, "failed")

    threading.Timer(0.2, release.set).start()
    text = TestClient(app).get("/lookup").text
    lines = text.split("\n")
    assert "" in lines[1:-1], "a quiet step sends empty lines"
    sent = [json.loads(line) for line in lines if line.strip()]
    assert sent == [{"plan": {"main_activity": "x", "stages": []}}, {"match": {"title": "Anthony"}}]
