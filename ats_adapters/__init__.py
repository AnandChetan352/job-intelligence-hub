from __future__ import annotations

from ats_adapters import (
    ashby, bamboohr, greenhouse, icims, lever, personio,
    recruitee, smartrecruiters, successfactors, teamtailor, workable,
    workday,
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
    "successfactors": successfactors,
    "workday": workday,
    "icims": icims,
}

SUPPORTED_ATS = tuple(ADAPTERS.keys())

__all__ = ["ADAPTERS", "SUPPORTED_ATS"]
