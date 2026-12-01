"""Turn the Quick download rule on Sources in config.yml into one on Sites.

Revision ID: e09abbc783eb
Revises: d5c37c24b233

Quick download's rules used to allow some Sources (``quickDownload.allowedSources``). They now have a switch per Site
and one for every other Site: ``allowedSites``, ``blockedSites`` and ``otherSites``. What was allowed carries over:
The Daily Wire and NPO Start Sources become their Sites, and yt-dlp, which fetches any site, becomes every other Site.
Changing the config file is why this is not part of the database migration.
"""

from __future__ import annotations

from pathlib import Path
import os
import stat
import tempfile

import yaml
from yaml.nodes import MappingNode, ScalarNode

from config.registry import reload_settings
from config.settings.base import get_config_path


revision = "e09abbc783eb"
down_revision = "d5c37c24b233"
title = "Turn the Quick download rule on Sources into one on Sites"

_SECTIONS = {"quickDownload", "quick_download"}
_OLD = {"allowedSources", "allowed_sources"}
_SOURCE_SITES = {"dailywire": "dailywire", "npo": "npo"}
"""The Sources made for one Site, and that Site's key."""
_ANY_SITE_SOURCE = "ytdlp"


def _site_rules(sources: str) -> dict[str, object]:
    """The Site rules that allow what the Sources did. No Sources was no rule: every Site."""
    keys = {key.strip() for key in sources.split(",") if key.strip()}
    if not keys:
        return {"otherSites": True}
    allowed = sorted(_SOURCE_SITES[key] for key in keys if key in _SOURCE_SITES)
    other_sites = _ANY_SITE_SOURCE in keys
    # Every other Site now includes The Daily Wire and NPO Start; one whose Source was not allowed stays off.
    blocked = sorted(site for site in _SOURCE_SITES.values() if site not in allowed) if other_sites else []
    return {"allowedSites": ",".join(allowed), "blockedSites": ",".join(blocked), "otherSites": other_sites}


def _with_site_rules(source: str) -> str:
    """Replace the one-line ``allowedSources`` setting with the Site rules, leaving the rest of the file as it is."""
    root = yaml.compose(source) if source.strip() else None
    if not isinstance(root, MappingNode):
        return source
    lines = source.splitlines(keepends=True)
    replaced: dict[int, str] = {}
    for section_key, section_value in root.value:
        if (
            not isinstance(section_key, ScalarNode)
            or section_key.value not in _SECTIONS
            or not isinstance(section_value, MappingNode)
        ):
            continue
        for key, value in section_value.value:
            if not isinstance(key, ScalarNode) or key.value not in _OLD:
                continue
            # The setting is written on one line.
            if not isinstance(value, ScalarNode) or value.end_mark.line != key.start_mark.line:
                continue
            indent = " " * key.start_mark.column
            rules = _site_rules(value.value)
            replaced[key.start_mark.line] = "".join(
                f"{indent}{yaml.safe_dump({name: setting}, default_flow_style=False).strip()}\n"
                for name, setting in rules.items()
            )

    if not replaced:
        return source
    return "".join(replaced.get(number, line) for number, line in enumerate(lines))


async def migrate(context) -> None:
    context.raise_if_canceled()
    path = get_config_path()
    try:
        original = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return

    updated = _with_site_rules(original)
    if updated == original:
        return

    # Write into the same directory so replacement is atomic, and keep the
    # original file mode rather than exposing configuration secrets.
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".vodloft-settings-",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(updated)

        temporary_path.chmod(stat.S_IMODE(path.stat().st_mode))
        context.raise_if_canceled()
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    reload_settings()
