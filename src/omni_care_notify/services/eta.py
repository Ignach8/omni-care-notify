"""Road ETA calculator using OSRM with Santiago urban Haversine + congestion fallback."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo

import httpx

logger = logging.getLogger(__name__)

_EARTH_RADIUS_KM = 6371.0088
_SANTIAGO_ROAD_CIRCUITY = 1.32
_PARKING_BUFFER_MINUTES = 3
_MIN_ETA_MINUTES = 3
_MAX_ETA_MINUTES = 180


@dataclass(frozen=True)
class ETAResult:
    """Computed arrival time estimate and provenance."""

    eta_minutes: int
    distance_km: float | None
    source: Literal["osrm", "haversine_santiago_fallback", "manual_override"]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return _EARTH_RADIUS_KM * c


def santiago_urban_speed_kmh(
    departure_time: datetime | None = None,
    timezone_name: str = "America/Santiago",
) -> float:
    """Estimate realistic Santiago de Chile urban driving speed (km/h) by local hour."""
    now = departure_time or datetime.now(UTC)
    local_dt = now.astimezone(ZoneInfo(timezone_name))
    is_weekday = local_dt.weekday() < 5
    hour_decimal = local_dt.hour + (local_dt.minute / 60.0)

    if is_weekday and ((7.5 <= hour_decimal <= 9.5) or (17.5 <= hour_decimal <= 20.0)):
        return 18.0  # Santiago morning/evening rush hour (taco)
    if 9.5 < hour_decimal < 17.5:
        return 24.0  # Standard urban daytime traffic
    return 32.0  # Off-peak / weekend urban flow


def estimate_haversine_santiago_eta(
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    *,
    departure_time: datetime | None = None,
    timezone_name: str = "America/Santiago",
) -> ETAResult:
    """Compute realistic Santiago urban road ETA without external network access."""
    straight_km = haversine_km(origin_lat, origin_lon, dest_lat, dest_lon)
    road_km = straight_km * _SANTIAGO_ROAD_CIRCUITY
    speed_kmh = santiago_urban_speed_kmh(
        departure_time=departure_time, timezone_name=timezone_name
    )
    travel_minutes = (road_km / speed_kmh) * 60.0
    raw_eta = math.ceil(travel_minutes) + _PARKING_BUFFER_MINUTES
    eta_minutes = int(max(_MIN_ETA_MINUTES, min(_MAX_ETA_MINUTES, raw_eta)))
    return ETAResult(
        eta_minutes=eta_minutes,
        distance_km=round(road_km, 2),
        source="haversine_santiago_fallback",
    )


class ETAService:
    """Calculates clinician travel time via OSRM with resilient Santiago urban fallback."""

    def __init__(
        self,
        osrm_base_url: str = "https://router.project-osrm.org",
        timeout_seconds: float = 3.5,
        offline_fallback_only: bool = False,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.osrm_base_url = osrm_base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.offline_fallback_only = offline_fallback_only
        self._http_client = http_client

    async def calculate_eta(
        self,
        *,
        origin_lat: float | None,
        origin_lon: float | None,
        dest_lat: float | None,
        dest_lon: float | None,
        override_eta_minutes: int | None = None,
        departure_time: datetime | None = None,
        timezone_name: str = "America/Santiago",
    ) -> ETAResult:
        """Compute ETA from manual override, OSRM driving route, or Santiago Haversine fallback."""
        if override_eta_minutes is not None:
            return ETAResult(
                eta_minutes=override_eta_minutes,
                distance_km=None,
                source="manual_override",
            )

        if (
            origin_lat is None
            or origin_lon is None
            or dest_lat is None
            or dest_lon is None
        ):
            raise ValueError(
                "Either override_eta_minutes or complete GPS coordinates "
                "(current_lat, current_lon, dest_lat, dest_lon) must be provided."
            )

        if not self.offline_fallback_only:
            osrm_result = await self._try_osrm(origin_lat, origin_lon, dest_lat, dest_lon)
            if osrm_result is not None:
                return osrm_result

        return estimate_haversine_santiago_eta(
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            departure_time=departure_time,
            timezone_name=timezone_name,
        )

    async def _try_osrm(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
    ) -> ETAResult | None:
        url = (
            f"{self.osrm_base_url}/route/v1/driving/"
            f"{origin_lon},{origin_lat};{dest_lon},{dest_lat}"
            "?overview=false"
        )
        try:
            if self._http_client is not None:
                response = await self._http_client.get(url)
            else:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.get(url)
            response.raise_for_status()
            payload = response.json()
            routes = payload.get("routes") or []
            if not routes:
                return None
            duration_seconds = float(routes[0]["duration"])
            distance_meters = float(routes[0]["distance"])
            # Apply mild urban traffic cushion (1.15x) + parking buffer for real-world accuracy.
            eta_minutes = int(
                max(
                    _MIN_ETA_MINUTES,
                    min(
                        _MAX_ETA_MINUTES,
                        math.ceil((duration_seconds * 1.15) / 60.0) + 2,
                    ),
                )
            )
            return ETAResult(
                eta_minutes=eta_minutes,
                distance_km=round(distance_meters / 1000.0, 2),
                source="osrm",
            )
        except Exception as exc:
            logger.info("OSRM unavailable (%s); falling back to Santiago Haversine ETA.", exc)
            return None
