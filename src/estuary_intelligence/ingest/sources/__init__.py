"""Registry of ingestion sources that were verified reachable."""
from .cmop_saturn import CmopSaturn
from .erddap_oisst import ErddapOisst
from .ncei_ghcnd import NceiGhcnd
from .ndbc import Ndbc
from .noaa_coops import NoaaCoops
from .noaa_currents import NoaaCurrents
from .nwfsc_trawl import NwfscTrawl
from .odfw_buoy10 import OdfwBuoy10
from .odfw_halibut import OdfwHalibut
from .odfw_lcr_summary import OdfwLcrSummary
from .odfw_ocean_salmon import OdfwOceanSalmon
from .odfw_ocean_sport import OdfwOceanSport
from .usgs_waterdata import UsgsWaterData
from .wdfw_crc import WdfwCrc
from .wdfw_creel import WdfwCreel
from .wdfw_ocean_creel import WdfwOceanCreel

_SOURCES = (NoaaCoops, NoaaCurrents, UsgsWaterData, Ndbc, NceiGhcnd, ErddapOisst, CmopSaturn,
            WdfwCreel, WdfwOceanCreel, NwfscTrawl, OdfwBuoy10, OdfwLcrSummary,
            WdfwCrc, OdfwHalibut, OdfwOceanSalmon, OdfwOceanSport)
REGISTRY = {cls.source_id: cls for cls in _SOURCES}


def get_source(source_id: str):
    try:
        return REGISTRY[source_id]()
    except KeyError:
        raise KeyError(f"unknown source {source_id!r}; choose from {sorted(REGISTRY)}") from None
