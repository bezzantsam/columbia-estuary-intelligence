"""Registry of ingestion sources that were verified reachable."""
from .cmop_saturn import CmopSaturn
from .erddap_oisst import ErddapOisst
from .ncei_ghcnd import NceiGhcnd
from .ndbc import Ndbc
from .noaa_coops import NoaaCoops
from .noaa_currents import NoaaCurrents
from .usgs_waterdata import UsgsWaterData
from .wdfw_creel import WdfwCreel

REGISTRY = {cls.source_id: cls for cls in (NoaaCoops, UsgsWaterData, Ndbc, NceiGhcnd, ErddapOisst,
                                                 WdfwCreel, CmopSaturn, NoaaCurrents)}


def get_source(source_id: str):
    try:
        return REGISTRY[source_id]()
    except KeyError:
        raise KeyError(f"unknown source {source_id!r}; choose from {sorted(REGISTRY)}") from None
