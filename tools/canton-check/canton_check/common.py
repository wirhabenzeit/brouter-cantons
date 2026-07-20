"""Shared helpers: GPX waypoints, distances, Overpass/brouter HTTP, and route stats.

Split out of the original standalone scripts, where each one redefined its own
copy of the waypoint regex, haversine formula, and route-stats parser.
"""
from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = "canton-check/0.2"


@dataclass
class Waypoint:
    lat: float
    lon: float
    name: str = ""
    kind: str = "via"  # from | via | to

    @property
    def lonlat(self) -> tuple[float, float]:
        return (self.lon, self.lat)


_WPT_RE = re.compile(
    r'<wpt\s+lat="([-\d.]+)"\s+lon="([-\d.]+)">'
    r'(?:<name>([^<]*)</name>)?(?:<type>([^<]*)</type>)?'
)


def read_gpx_waypoints(gpx_path: Path) -> list[Waypoint]:
    """Parse the <wpt> elements out of a GPX file (name/type are optional)."""
    text = gpx_path.read_text()
    return [
        Waypoint(lat=float(lat), lon=float(lon), name=name or "", kind=kind or "via")
        for lat, lon, name, kind in _WPT_RE.findall(text)
    ]


def write_gpx(waypoints: list[Waypoint], out_path: Path, gpx_name: str) -> None:
    """Write a minimal GPX with one <wpt> per waypoint, first/last marked from/to."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>',
        '<gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1" creator="canton-check">',
    ]
    for n, wp in enumerate(waypoints):
        kind = "from" if n == 0 else "to" if n == len(waypoints) - 1 else "via"
        lines.append(
            f' <wpt lat="{wp.lat:.6f}" lon="{wp.lon:.6f}">'
            f'<name>{wp.name}</name><type>{kind}</type></wpt>'
        )
    lines.append(f' <name>{gpx_name}</name>')
    lines.append("</gpx>")
    out_path.write_text("\n".join(lines))


def haversine_km(p: tuple[float, float], q: tuple[float, float]) -> float:
    """Great-circle distance in km between two (lon, lat) points."""
    R = 6371.0
    lat1, lat2 = math.radians(p[1]), math.radians(q[1])
    dlat = lat2 - lat1
    dlon = math.radians(q[0] - p[0])
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def overpass_query(
    query: str,
    cache: Path | None = None,
    timeout: float = 300.0,
    retries: int = 1,
    retry_wait: float = 5.0,
) -> dict:
    """Run an Overpass QL query, optionally caching the raw JSON response on disk."""
    if cache is not None and cache.exists():
        return json.loads(cache.read_text())
    body_data = ("data=" + urllib.parse.quote(query)).encode()
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                OVERPASS_URL, data=body_data, headers={"User-Agent": USER_AGENT}
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            if cache is not None:
                cache.write_bytes(body)
            return json.loads(body)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
            last_err = e
            if attempt + 1 < retries:
                wait = retry_wait * (attempt + 1)
                print(f"  overpass attempt {attempt + 1} failed: {e}; retry in {wait:.0f}s")
                time.sleep(wait)
    raise RuntimeError(f"overpass query failed: {last_err}")


def brouter_request(
    server: str,
    points: list[tuple[float, float]],
    profile: str,
    fmt: str = "geojson",
    timeout: float = 120.0,
) -> bytes:
    """Route `points` (lon, lat pairs, in order) through a brouter server. Returns the raw body."""
    lonlats = "|".join(f"{lon},{lat}" for lon, lat in points)
    url = (
        f"{server}/brouter?lonlats={urllib.parse.quote(lonlats, safe=',')}"
        f"&profile={profile}&alternativeidx=0&format={fmt}"
    )
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def brouter_route(
    server: str, points: list[tuple[float, float]], profile: str, timeout: float = 120.0
) -> dict:
    """Like brouter_request but parses the geojson response."""
    return json.loads(brouter_request(server, points, profile, "geojson", timeout))


def parse_way_tags(s: str) -> dict[str, str]:
    return dict(kv.split("=", 1) for kv in s.split() if "=" in kv)


@dataclass
class RouteStats:
    km: float
    ascent_m: float
    filtered_ascend_m: int
    moving_h: float
    by_highway: dict[str, float] = field(default_factory=dict)
    by_surface: dict[str, float] = field(default_factory=dict)
    by_traffic: dict[str, float] = field(default_factory=dict)


def route_stats(track: dict) -> RouteStats:
    """Break a brouter geojson route down by highway type, surface, and traffic class."""
    props = track["features"][0]["properties"]
    msgs = props["messages"]
    header = msgs[0]
    i_dist = header.index("Distance")
    i_tags = header.index("WayTags")
    i_elev = header.index("Elevation")

    total = 0.0
    by_hw: dict[str, float] = defaultdict(float)
    by_sf: dict[str, float] = defaultdict(float)
    by_tc: dict[str, float] = defaultdict(float)
    prev_elev = None
    ascent = 0.0
    for row in msgs[1:]:
        d = float(row[i_dist])
        total += d
        tags = parse_way_tags(row[i_tags])
        by_hw[tags.get("highway", "?")] += d
        by_sf[tags.get("surface", "(unspecified)")] += d
        by_tc[tags.get("estimated_traffic_class", "?")] += d
        elev = float(row[i_elev]) if row[i_elev] else None
        if elev is not None and prev_elev is not None and elev > prev_elev:
            ascent += elev - prev_elev
        if elev is not None:
            prev_elev = elev

    return RouteStats(
        km=total / 1000,
        ascent_m=ascent,
        filtered_ascend_m=int(props["filtered ascend"]),
        moving_h=int(props["total-time"]) / 3600,
        by_highway=dict(by_hw),
        by_surface=dict(by_sf),
        by_traffic=dict(by_tc),
    )


def load_route_summary(path: Path) -> tuple[list, float, int]:
    """coords, track-length (km), filtered ascend (m) from a brouter geojson file."""
    g = json.loads(path.read_text())
    f = g["features"][0]
    coords = f["geometry"]["coordinates"]
    p = f["properties"]
    return coords, int(p["track-length"]) / 1000, int(p["filtered ascend"])
