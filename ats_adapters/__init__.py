from __future__ import annotations

from ats_adapters import ashby, greenhouse, lever, smartrecruiters

ADAPTERS = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "smartrecruiters": smartrecruiters,
}

SUPPORTED_ATS = tuple(ADAPTERS.keys())

__all__ = ["ADAPTERS", "SUPPORTED_ATS"]
