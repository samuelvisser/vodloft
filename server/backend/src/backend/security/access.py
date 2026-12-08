"""What the person behind a request may see and change.

VODLoft runs in one of two modes. Without user accounts there is one shared
password (or none), and whoever is signed in may do everything: ``Access.full()``
stands in for the missing user, so every check passes and the code paths stay
those of a single-user install. With user accounts on, each user has one level
per :class:`Area`, optional limits on the Sites they may use, and
two switches that no level covers.

Levels are ordered: ``none`` < ``view`` < ``manage``. Each area only offers the
levels that mean something for it; the interface names them per area ("Use",
"Own", "Everyone's"), the stored value is always one of the three.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping, Optional

from backend.types.site_rules import SiteRules
from sources import Source, UnknownSourceError, get_source, site_for, site_of


class Area(StrEnum):
    LIBRARY = "library"
    ADD_MEDIA = "add_media"
    MANAGED_DOWNLOADS = "managed_downloads"
    QUICK_DOWNLOADS = "quick_downloads"
    DOWNLOAD_PROFILES = "download_profiles"
    LOCAL_MEDIA_PROFILES = "local_media_profiles"
    STREAM_PROFILES = "stream_profiles"
    TASKS = "tasks"
    LOGS = "logs"
    SETTINGS = "settings"
    SOURCES = "sources"
    USERS = "users"


class Level(StrEnum):
    NONE = "none"
    VIEW = "view"
    MANAGE = "manage"

    @property
    def rank(self) -> int:
        return _LEVEL_RANK[self]


_LEVEL_RANK = {Level.NONE: 0, Level.VIEW: 1, Level.MANAGE: 2}

# The levels each area offers, lowest first.
AREA_LEVELS: Mapping[Area, tuple[Level, ...]] = MappingProxyType({
    Area.LIBRARY: (Level.NONE, Level.VIEW, Level.MANAGE),
    Area.ADD_MEDIA: (Level.NONE, Level.VIEW),
    Area.MANAGED_DOWNLOADS: (Level.NONE, Level.VIEW, Level.MANAGE),
    Area.QUICK_DOWNLOADS: (Level.NONE, Level.VIEW, Level.MANAGE),
    Area.DOWNLOAD_PROFILES: (Level.NONE, Level.VIEW, Level.MANAGE),
    Area.LOCAL_MEDIA_PROFILES: (Level.NONE, Level.VIEW, Level.MANAGE),
    Area.STREAM_PROFILES: (Level.NONE, Level.VIEW, Level.MANAGE),
    Area.TASKS: (Level.NONE, Level.VIEW, Level.MANAGE),
    Area.LOGS: (Level.NONE, Level.VIEW),
    Area.SETTINGS: (Level.NONE, Level.MANAGE),
    Area.SOURCES: (Level.NONE, Level.MANAGE),
    Area.USERS: (Level.NONE, Level.MANAGE),
})


def highest_level(area: Area) -> Level:
    return AREA_LEVELS[area][-1]


@dataclass(frozen=True)
class Template:
    key: str
    name: str
    levels: Mapping[Area, Level]
    delete_files: bool = False


def _levels(**levels: Level) -> Mapping[Area, Level]:
    resolved = {area: Level.NONE for area in Area}
    resolved.update({Area(name): level for name, level in levels.items()})
    return MappingProxyType(resolved)


TEMPLATES: Mapping[str, Template] = MappingProxyType({
    template.key: template
    for template in (
        Template(
            key="administrator",
            name="Administrator",
            levels=MappingProxyType({area: highest_level(area) for area in Area}),
            delete_files=True,
        ),
        Template(
            key="library_manager",
            name="Library manager",
            levels=_levels(
                library=Level.MANAGE,
                add_media=Level.VIEW,
                managed_downloads=Level.MANAGE,
                quick_downloads=Level.VIEW,
                download_profiles=Level.VIEW,
                local_media_profiles=Level.VIEW,
                stream_profiles=Level.VIEW,
                tasks=Level.VIEW,
            ),
        ),
        Template(
            key="viewer",
            name="Viewer",
            levels=_levels(
                library=Level.VIEW,
                managed_downloads=Level.VIEW,
                stream_profiles=Level.VIEW,
            ),
        ),
        Template(
            key="downloader",
            name="Downloader",
            levels=_levels(quick_downloads=Level.VIEW),
        ),
    )
})

ADMINISTRATOR_TEMPLATE = "administrator"


def is_administrator_levels(levels: Mapping[Area, Level]) -> bool:
    """A user who may manage users can give themselves everything, so they get everything."""
    return levels.get(Area.USERS, Level.NONE) is Level.MANAGE


class LinkNotAllowed(PermissionError):
    """The user may not use this Site or link; the message says what they may use."""


@dataclass(frozen=True)
class Access:
    """The resolved access of whoever is behind one request."""

    levels: Mapping[Area, Level]
    user_id: Optional[int] = None
    username: Optional[str] = None
    # ``None``: every Site. Otherwise the Sites the user may use.
    site_rules: Optional[SiteRules] = None
    members_only: bool = True
    delete_files: bool = True
    must_change_password: bool = False
    # Signed in with the environment password while no administrator can sign in.
    recovery: bool = False
    template_key: Optional[str] = None
    session_version: int = 0

    @classmethod
    def full(cls, *, recovery: bool = False) -> "Access":
        """Everything, as in an install without user accounts."""
        return cls(
            levels=TEMPLATES[ADMINISTRATOR_TEMPLATE].levels,
            recovery=recovery,
            template_key=ADMINISTRATOR_TEMPLATE,
        )

    @classmethod
    def for_user(
        cls,
        *,
        user_id: int,
        username: str,
        levels: Mapping[Area, Level],
        site_rules: Optional[SiteRules],
        members_only: bool,
        delete_files: bool,
        must_change_password: bool,
        template_key: Optional[str],
        session_version: int,
    ) -> "Access":
        resolved = {area: levels.get(area, Level.NONE) for area in Area}
        if is_administrator_levels(resolved):
            resolved = dict(TEMPLATES[ADMINISTRATOR_TEMPLATE].levels)
            site_rules = None
            members_only = True
            delete_files = True
        return cls(
            levels=MappingProxyType(resolved),
            user_id=user_id,
            username=username,
            site_rules=site_rules,
            members_only=members_only,
            delete_files=delete_files,
            must_change_password=must_change_password,
            template_key=template_key,
            session_version=session_version,
        )

    @property
    def is_user(self) -> bool:
        return self.user_id is not None

    @property
    def is_administrator(self) -> bool:
        return is_administrator_levels(self.levels)

    def level(self, area: Area) -> Level:
        return self.levels.get(area, Level.NONE)

    def allows(self, area: Area, level: Level = Level.VIEW) -> bool:
        return self.level(area).rank >= level.rank

    def allows_site(self, site_key: str | None) -> bool:
        return self.site_rules is None or self.site_rules.allows(site_key)

    def allows_link(self, source_key: str, url: str) -> bool:
        """The user may use the Site the link is on, as the Source that fetches it tells, whichever Source that is."""
        return self.site_rules is None or self.site_rules.allows(site_for(url, source_key).key)

    def check_site(self, site_key: str | None) -> None:
        if not self.allows_site(site_key):
            raise LinkNotAllowed(f"Your account may not use {site_of(site_key).name}. {self.what_you_may_use()}")

    def check_link_at(self, source_key: str, url: str | None) -> None:
        """``check_link`` for a Source named by its key. Without a link, the Site a Source is made for is checked,
        such as The Daily Wire; an unknown key is left to the caller to refuse."""
        try:
            source = get_source(source_key)
        except UnknownSourceError:
            return
        if url:
            self.check_link(source, url)
        elif len(source.sites) == 1:
            self.check_site(source.sites[0].key)

    def check_link(self, source: Source, url: str) -> None:
        if self.site_rules is None:
            return
        site = site_for(url, source.id)
        if not self.site_rules.allows(site.key):
            raise LinkNotAllowed(f"Your account may not use {site.name}. {self.what_you_may_use()}")

    def what_you_may_use(self) -> str:
        rules = self.site_rules
        if rules is None:
            return "You may use every site."
        names = [site_of(key).name for key in rules.allowed]
        if rules.other_sites:
            names.append("other sites")
        if not names:
            return "Your account may not use any site."
        return f"You may use {', '.join(names[:-1]) + ' and ' if len(names) > 1 else ''}{names[-1]}."
