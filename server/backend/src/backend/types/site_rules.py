"""Which Sites something may use: a switch per Site, and one for every other Site.

A user limited to some Sites, and the Quick download rules in Settings, both say per Site whether it may be used.
A Site that has no switch of its own, such as one VODLoft did not know yet when the rules were set, follows
``other_sites``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class SiteRules:
    sites: Mapping[str, bool] = field(default_factory=lambda: MappingProxyType({}))
    """Site key -> whether it may be used."""
    other_sites: bool = True
    """Whether a Site without a switch of its own may be used."""

    @classmethod
    def of(cls, sites: Mapping[str, bool], other_sites: bool) -> "SiteRules":
        return cls(MappingProxyType(dict(sites)), other_sites)

    def allows(self, site_key: str | None) -> bool:
        """Whether the Site may be used. Something on no Site, such as a collection made only of the user's own lists,
        is not limited by Site."""
        return site_key is None or self.sites.get(site_key, self.other_sites)

    @property
    def allows_everything(self) -> bool:
        return self.other_sites and all(self.sites.values())

    @property
    def allowed(self) -> list[str]:
        return sorted(key for key, allowed in self.sites.items() if allowed)
