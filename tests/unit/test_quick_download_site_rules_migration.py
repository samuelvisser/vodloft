"""Quick download's rule on Sources in config.yml becomes one on Sites."""
from __future__ import annotations

import importlib

import pytest

migration = importlib.import_module(
    "backend.db.background_migrations.versions.e09abbc783eb_quick_download_rules_by_site"
)


@pytest.mark.parametrize(
    ("sources", "rules"),
    [
        ("dailywire, ytdlp", "  allowedSites: dailywire\n  blockedSites: npo\n  otherSites: true\n"),
        ("'npo'", "  allowedSites: npo\n  blockedSites: ''\n  otherSites: false\n"),
        ("ytdlp", "  allowedSites: ''\n  blockedSites: dailywire,npo\n  otherSites: true\n"),
        ("''", "  otherSites: true\n"),
    ],
)
def test_the_sources_quick_download_allowed_become_their_sites(sources, rules):
    source = (
        "quickDownload:\n"
        "  maxQuality: 1080p  # keep this\n"
        f"  allowedSources: {sources}\n"
        "  lockToDefaults: false\n"
        "logLevel: INFO\n"
    )

    updated = migration._with_site_rules(source)

    assert updated == (
        "quickDownload:\n"
        "  maxQuality: 1080p  # keep this\n"
        f"{rules}"
        "  lockToDefaults: false\n"
        "logLevel: INFO\n"
    )
    assert migration._with_site_rules(updated) == updated
