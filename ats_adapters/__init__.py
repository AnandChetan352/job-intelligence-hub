from __future__ import annotations

from ats_adapters import (
    ashby, bamboohr, greenhouse, lever, personio,
    recruitee, smartrecruiters, teamtailor, workable,
)

ADAPTERS = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "smartrecruiters": smartrecruiters,
    "workable": workable,
    "personio": personio,
    "teamtailor": teamtailor,
    "bamboohr": bamboohr,
    "recruitee": recruitee,
}

SUPPORTED_ATS = tuple(ADAPTERS.keys())

__all__ = ["ADAPTERS", "SUPPORTED_ATS"]
