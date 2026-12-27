"""What became of each part of a converted template, and of the template as a whole."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..contract import SUPPORT_ORDER as _ORDER, CustomIndexPlan, Support



@dataclass(frozen=True)
class PartReport:
    source: str
    """The part as written in the original template."""
    result: str
    """What it became in the VODLoft template; empty when it was left out."""
    support: Support
    reason: str | None = None
    """Why it is improved, close or unsupported, and what the import did instead."""


@dataclass(frozen=True)
class ConversionReport:
    original: str
    """The template as the other program had it."""
    ytdlp_template: str
    """The template as yt-dlp saw it, after Pinchflat's expansion."""
    output_template: str | None
    """The VODLoft template, or None when no valid one could be made."""
    parts: tuple[PartReport, ...] = ()
    custom_indexes: tuple[CustomIndexPlan, ...] = ()
    errors: tuple[str, ...] = ()
    actions: tuple[PartReport, ...] = ()
    """What became of each metadata action of the option files."""

    @property
    def support(self) -> Support:
        """The weakest support of any part: the template is only as exact as its least exact part. An improved part
        loses nothing, so it only makes the template improved when every other part is exact."""
        if self.output_template is None:
            return "unsupported"
        return max((part.support for part in (*self.parts, *self.actions)), key=_ORDER.__getitem__, default="exact")

    def lines(self) -> list[str]:
        """The report as text, one line per part that changed: renamed, nearly the same or not converted."""
        lines = [f"{_quoted(self.original)} becomes {_quoted(self.output_template)}" if self.output_template
                 else f"{_quoted(self.original)} could not be converted"]
        lines.extend(self.errors)
        for part in (*self.actions, *self.parts):
            if part.support == "exact" and part.source == part.result:
                continue
            if part.support == "exact" and part in self.actions and not part.result:
                # A metadata action the template doesn't use changes nothing for this profile.
                continue
            result = _quoted(part.result) if part.result else "nothing"
            how = {"exact": "exact", "improved": "improved", "close": "nearly the same"}.get(part.support, "not converted")
            line = f"{_quoted(part.source)} becomes {result} ({how}). {part.reason or ''}".rstrip()
            if line not in lines:
                lines.append(line)
        return lines


def _quoted(text: str) -> str:
    """``text`` in quotes, exactly as it is: no escapes added, so backslashes read as written."""
    quote = '"' if "'" in text else "'"
    return f"{quote}{text}{quote}"


@dataclass
class ReportBuilder:
    parts: list[PartReport] = field(default_factory=list)

    def add(self, source: str, result: str, support: Support = "exact", reason: str | None = None) -> None:
        self.parts.append(PartReport(source, result, support, reason))
