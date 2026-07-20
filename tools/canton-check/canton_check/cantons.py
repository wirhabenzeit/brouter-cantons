"""Swiss canton boundary polygons, fetched from OSM via Overpass.

Canton boundary relations don't come back with rings pre-assembled — Overpass
gives us member ways in arbitrary order/direction, so we stitch them into
closed rings ourselves before handing polygons to shapely.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from shapely.geometry import MultiPolygon, Point, Polygon, mapping

from .common import overpass_query

CANTON_QUERY = """
[out:json][timeout:180];
rel["ISO3166-2"~"^CH-"][admin_level=4][type=boundary][boundary=administrative];
out geom;
"""


def fetch_canton_relations(cache: Path) -> dict:
    return overpass_query(CANTON_QUERY, cache=cache, timeout=300)


def stitch_rings(ways: list[list[tuple[float, float]]]) -> list[list[tuple[float, float]]]:
    """Stitch ordered way coordinate lists into closed rings."""
    rings = []
    pool = [list(w) for w in ways]
    while pool:
        cur = pool.pop(0)
        if cur[0] == cur[-1]:
            rings.append(cur)
            continue
        extended = True
        while extended and cur[0] != cur[-1]:
            extended = False
            for i, w in enumerate(pool):
                if w[0] == cur[-1]:
                    cur.extend(w[1:]); pool.pop(i); extended = True; break
                if w[-1] == cur[-1]:
                    cur.extend(reversed(w[:-1])); pool.pop(i); extended = True; break
                if w[-1] == cur[0]:
                    cur = w + cur[1:]; pool.pop(i); extended = True; break
                if w[0] == cur[0]:
                    cur = list(reversed(w))[:-1] + cur; pool.pop(i); extended = True; break
        if len(cur) >= 4 and cur[0] == cur[-1]:
            rings.append(cur)
    return rings


def relation_polygon(relation: dict):
    outers, inners = [], []
    for m in relation.get("members", []):
        if m.get("type") != "way" or "geometry" not in m:
            continue
        coords = [(p["lon"], p["lat"]) for p in m["geometry"]]
        if len(coords) < 2:
            continue
        role = m.get("role", "")
        if role == "outer":
            outers.append(coords)
        elif role == "inner":
            inners.append(coords)
    outer_rings = stitch_rings(outers)
    inner_rings = stitch_rings(inners)
    if not outer_rings:
        return None
    polys = []
    for o in outer_rings:
        outer_poly = Polygon(o)
        holes = [h for h in inner_rings if outer_poly.contains(Point(h[0]))]
        polys.append(Polygon(o, holes))
    return polys[0] if len(polys) == 1 else MultiPolygon(polys)


@dataclass
class Canton:
    iso: str
    name: str
    polygon: Polygon | MultiPolygon

    @property
    def short(self) -> str:
        return self.iso.replace("CH-", "")


def load_cantons(cache: Path) -> dict[str, Canton]:
    """iso -> Canton, for every canton relation with a resolvable polygon."""
    osm = fetch_canton_relations(cache)
    cantons: dict[str, Canton] = {}
    for el in osm["elements"]:
        tags = el.get("tags", {})
        iso = tags.get("ISO3166-2", "")
        name = tags.get("name", "?")
        poly = relation_polygon(el)
        if poly is not None:
            cantons[iso] = Canton(iso=iso, name=name, polygon=poly)
    return cantons


def cantons_geojson(cache: Path) -> dict:
    """All canton polygons as a GeoJSON FeatureCollection, for map rendering."""
    cantons = load_cantons(cache)
    feats = [
        {
            "type": "Feature",
            "geometry": mapping(c.polygon),
            "properties": {"iso": c.iso, "short": c.short, "name": c.name},
        }
        for c in cantons.values()
    ]
    return {"type": "FeatureCollection", "features": feats}
