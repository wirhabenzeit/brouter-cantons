"""canton-check: a Typer CLI wrapping the 26-cantons route pipeline.

    fetch cantons -> route -> check -> derive -> candidates -> cache-legs -> solve -> stats/map

Run `canton-check --help` or `canton-check <command> --help` for details on
any stage.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

import typer
from shapely.geometry import Point
from shapely.prepared import prep

from .cantons import cantons_geojson, load_cantons
from .common import (
    RouteStats,
    Waypoint,
    brouter_request,
    brouter_route,
    haversine_km,
    load_route_summary,
    overpass_query,
    read_gpx_waypoints,
    route_stats,
    write_gpx,
)
from .dp import solve as solve_dp
from .sampling import farthest_first, min_haversine_to_track
from .templates import CANTONS_HTML, COMPARE_HTML

DEFAULT_SERVER = "http://localhost:17777"
DEFAULT_CANTON_CACHE = Path("/tmp/ch_cantons.json")

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Plan and verify a brouter route that visits all 26 Swiss cantons.",
)
map_app = typer.Typer(
    add_completion=False, no_args_is_help=True, help="Render Leaflet HTML maps."
)
app.add_typer(map_app, name="map")


@app.command()
def route(
    gpx: Path = typer.Argument(..., exists=True, help="GPX file with the waypoints to route"),
    out: Path = typer.Option(..., "--out", help="file to write the brouter response to"),
    profile: str = typer.Option(
        "trekking", "--profile", envvar="BROUTER_PROFILE", help="brouter routing profile"
    ),
    server: str = typer.Option(
        DEFAULT_SERVER, "--server", envvar="BROUTER_SERVER", help="brouter server URL"
    ),
    fmt: str = typer.Option("geojson", "--format", help="brouter response format"),
) -> None:
    """Send a GPX's waypoints to a brouter server and save the response."""
    wpts = read_gpx_waypoints(gpx)
    if len(wpts) < 2:
        typer.echo(f"need at least 2 waypoints, got {len(wpts)}", err=True)
        raise typer.Exit(1)
    typer.echo(f"requesting {len(wpts)} waypoints, profile={profile}")
    body = brouter_request(server, [w.lonlat for w in wpts], profile, fmt)
    out.write_bytes(body)
    typer.echo(f"wrote {len(body):,} bytes to {out}")


@app.command()
def check(
    track: Path = typer.Argument(..., exists=True, help="brouter geojson output"),
    cache: Path = typer.Option(DEFAULT_CANTON_CACHE, "--cache", help="canton polygon cache file"),
) -> None:
    """Verify which of the 26 Swiss cantons a route visits."""
    cantons = load_cantons(cache)
    typer.echo(f"cantons parsed: {len(cantons)}")

    coords = json.loads(track.read_text())["features"][0]["geometry"]["coordinates"]
    typer.echo(f"track coords: {len(coords):,}")

    prepared = {iso: prep(c.polygon) for iso, c in cantons.items()}
    hits = {iso: 0 for iso in cantons}
    for lon, lat, *_ in coords:
        pt = Point(lon, lat)
        for iso, pp in prepared.items():
            if pp.contains(pt):
                hits[iso] += 1
                break

    typer.echo("\nCanton coverage:")
    visited, missed = [], []
    for iso in sorted(cantons):
        name = cantons[iso].name
        n = hits[iso]
        flag = "OK" if n > 0 else "  "
        typer.echo(f"  {flag} {iso}  {name:35s} {n:6,d} coords")
        (visited if n > 0 else missed).append((iso, name))

    typer.echo(f"\nVisited: {len(visited)}/26")
    if missed:
        typer.echo("Missed:")
        for iso, name in missed:
            typer.echo(f"  - {iso}  {name}")
        raise typer.Exit(2)
    typer.echo("All 26 cantons visited.")


@app.command()
def derive(
    track: Path = typer.Argument(..., exists=True, help="brouter geojson"),
    cache: Path = typer.Option(DEFAULT_CANTON_CACHE, "--cache"),
    gpx_out: Optional[Path] = typer.Option(
        None, "--gpx-out", help="write a GPX with the derived waypoints"
    ),
    gpx_name: str = typer.Option("cantons-derived", "--gpx-name"),
) -> None:
    """Derive one waypoint per canton: the midpoint of the longest in-canton run."""
    cantons = load_cantons(cache)
    typer.echo(f"cantons: {len(cantons)}")

    coords = json.loads(track.read_text())["features"][0]["geometry"]["coordinates"]
    typer.echo(f"track coords: {len(coords):,}")

    prepared = {iso: prep(c.polygon) for iso, c in cantons.items()}

    labels: list[Optional[str]] = []
    for lon, lat, *_ in coords:
        pt = Point(lon, lat)
        hit = None
        for iso, pp in prepared.items():
            if pp.contains(pt):
                hit = iso
                break
        labels.append(hit)

    # Group into contiguous same-canton runs.
    runs: list[tuple[str, int, int]] = []
    i = 0
    while i < len(labels):
        iso = labels[i]
        j = i
        while j + 1 < len(labels) and labels[j + 1] == iso:
            j += 1
        if iso is not None:
            runs.append((iso, i, j))
        i = j + 1

    best: dict[str, tuple[int, int, int]] = {}
    for iso, s, e in runs:
        length = e - s + 1
        if iso not in best or length > best[iso][2]:
            best[iso] = (s, e, length)

    ordered = sorted(best.items(), key=lambda kv: kv[1][0])

    typer.echo("\nDerived waypoints (route order):")
    waypoints: list[Waypoint] = []
    for iso, (s, e, length) in ordered:
        mid = (s + e) // 2
        lon, lat = coords[mid][0], coords[mid][1]
        name = cantons[iso].name
        short = iso.replace("CH-", "")
        waypoints.append(Waypoint(lat=lat, lon=lon, name=f"via{short}"))
        typer.echo(
            f"  {iso}  {name:30s}  run {length:5d} coords  "
            f"midpoint @ ({lon:.5f}, {lat:.5f})  route_idx={mid}"
        )

    if gpx_out:
        write_gpx(waypoints, gpx_out, gpx_name)
        typer.echo(f"\nwrote {gpx_out}")


def _fetch_places(iso: str, cache_dir: Path) -> list[dict]:
    query = f"""
    [out:json][timeout:180];
    rel["ISO3166-2"="{iso}"][admin_level=4]; map_to_area->.c;
    node(area.c)["place"~"^(city|town|village)$"]["name"];
    out tags center;
    """
    cache = cache_dir / f"places_{iso}.json"
    return overpass_query(query, cache=cache, timeout=240, retries=5, retry_wait=5.0)["elements"]


@app.command()
def candidates(
    derived_gpx: Path = typer.Argument(
        ..., exists=True, help="GPX from `derive` — one point per canton"
    ),
    out: Path = typer.Option(..., "--out", help="where to write the candidate list (JSON)"),
    k: int = typer.Option(8, "--k", help="candidates per canton, including the derived point"),
    cache_dir: Path = typer.Option(Path("/tmp/canton_cache"), "--cache-dir"),
    baseline_track: Optional[Path] = typer.Option(
        None,
        "--baseline-track",
        help="brouter geojson; restrict candidates to within --buffer-km of it",
    ),
    buffer_km: float = typer.Option(10.0, "--buffer-km"),
) -> None:
    """Generate k well-distributed candidate waypoints per canton, from Overpass places.

    The derived point is always included as candidate 0, so the DP solver in
    `solve` can never regress on the baseline route.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)

    baseline_coords = None
    if baseline_track:
        baseline_coords = json.loads(baseline_track.read_text())["features"][0]["geometry"][
            "coordinates"
        ]
        typer.echo(f"baseline track: {len(baseline_coords):,} coords; buffer = {buffer_km} km")

    order = [
        (wp.name[3:] if wp.name.startswith("via") else wp.name, wp.lon, wp.lat)
        for wp in read_gpx_waypoints(derived_gpx)
    ]
    typer.echo(f"derived order ({len(order)} cantons): {[o[0] for o in order]}")

    result = []
    for short, lon, lat in order:
        iso = f"CH-{short}"
        elements = _fetch_places(iso, cache_dir)
        pool_raw = [
            (
                el["lon"],
                el["lat"],
                el.get("tags", {}).get("name", "?"),
                el.get("tags", {}).get("place", "?"),
            )
            for el in elements
        ]
        if baseline_coords is not None and pool_raw:
            pool = [
                p
                for p in pool_raw
                if min_haversine_to_track((p[0], p[1]), baseline_coords) <= buffer_km
            ]
            dropped = len(pool_raw) - len(pool)
        else:
            pool, dropped = pool_raw, 0

        derived_pt = (lon, lat, "derived", "derived")
        if pool:
            picks = farthest_first((lon, lat), pool, k - 1)
            chosen = [derived_pt] + [pool[i] for i in picks]
        else:
            chosen = [derived_pt]

        result.append(
            {
                "iso": iso,
                "short": short,
                "candidates": [
                    {"lon": c[0], "lat": c[1], "name": c[2], "place": c[3]} for c in chosen
                ],
            }
        )
        names = [c[2] for c in chosen]
        suffix = f" (dropped {dropped} far from track)" if dropped else ""
        typer.echo(
            f"  {short}: {len(chosen):2d} candidates: {', '.join(names[:8])}"
            + ("…" if len(names) > 8 else "")
            + suffix
        )

    out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    typer.echo(f"\nwrote {out}")


def _fetch_leg(server: str, p_from, p_to, profile: str, timeout: float) -> dict:
    try:
        d = brouter_route(server, [p_from, p_to], profile, timeout=timeout)
        p = d["features"][0]["properties"]
        return {
            "cost": int(p["cost"]),
            "km": int(p["track-length"]) / 1000,
            "ascent": int(p["filtered ascend"]),
        }
    except Exception as e:
        return {"error": str(e)[:120]}


def _load_or_init_leg_cache(out_path: Path, cantons: list, profile: str) -> dict:
    if out_path.exists():
        d = json.loads(out_path.read_text())
        if d.get("profile") == profile and len(d.get("cantons", [])) == len(cantons):
            done = sum(1 for leg in d["legs"] if leg.get("matrix"))
            typer.echo(f"resuming cache with {done}/{len(cantons) - 1} transitions already done")
            return d
    return {
        "profile": profile,
        "cantons": cantons,
        "legs": [
            {"from_iso": cantons[i]["iso"], "to_iso": cantons[i + 1]["iso"], "matrix": None}
            for i in range(len(cantons) - 1)
        ],
    }


@app.command("cache-legs")
def cache_legs(
    candidates_file: Path = typer.Argument(..., exists=True, help="output of `candidates`"),
    out: Path = typer.Option(..., "--out"),
    profile: str = typer.Option(
        "custom_quiet-paved", "--profile", envvar="BROUTER_PROFILE"
    ),
    server: str = typer.Option(DEFAULT_SERVER, "--server", envvar="BROUTER_SERVER"),
    timeout: float = typer.Option(20.0, "--timeout", help="per-request timeout, seconds"),
    max_leg_km: float = typer.Option(
        80.0,
        "--max-leg-km",
        help="skip candidate pairs farther apart than this (straight-line)",
    ),
) -> None:
    """Route every viable candidate pair between consecutive cantons, caching the cost.

    Writes incrementally after each transition so work isn't lost on interrupt;
    re-running resumes from the last completed transition.
    """
    cantons = json.loads(candidates_file.read_text())
    state = _load_or_init_leg_cache(out, cantons, profile)

    t0 = time.time()
    done = total = skipped = 0
    for i in range(len(cantons) - 1):
        if state["legs"][i].get("matrix"):
            continue
        a, b = cantons[i], cantons[i + 1]
        ca, cb = a["candidates"], b["candidates"]
        matrix = [[None] * len(cb) for _ in ca]
        local_done = local_skip = 0
        local_t0 = time.time()
        for ia, pa in enumerate(ca):
            for ib, pb in enumerate(cb):
                d_km = haversine_km((pa["lon"], pa["lat"]), (pb["lon"], pb["lat"]))
                if d_km > max_leg_km:
                    matrix[ia][ib] = {"skipped": f"haversine {d_km:.0f} km"}
                    local_skip += 1
                    continue
                matrix[ia][ib] = _fetch_leg(
                    server, (pa["lon"], pa["lat"]), (pb["lon"], pb["lat"]), profile, timeout
                )
                local_done += 1
                done += 1
        total += local_done + local_skip
        skipped += local_skip
        state["legs"][i]["matrix"] = matrix
        out.write_text(json.dumps(state))

        costs = [c["cost"] for row in matrix for c in row if isinstance(c, dict) and "cost" in c]
        kms = [c["km"] for row in matrix for c in row if isinstance(c, dict) and "km" in c]
        if costs:
            elapsed = time.time() - local_t0
            typer.echo(
                f"  [{i + 1:2d}/{len(cantons) - 1}] {a['short']}→{b['short']}  "
                f"{len(costs)}/{len(ca) * len(cb)} routed (skip {local_skip}, fail "
                f"{local_done - len(costs)})  cost {min(costs):>7d}–{max(costs):>7d}  "
                f"km {min(kms):4.1f}–{max(kms):4.1f}  ({elapsed:.0f}s)"
            )
        else:
            typer.echo(
                f"  [{i + 1:2d}/{len(cantons) - 1}] {a['short']}→{b['short']}: 0 routed "
                f"(skip {local_skip}, fail {local_done})"
            )

    typer.echo(
        f"\ndone in {(time.time() - t0) / 60:.1f} min  ({done} routed, {skipped} skipped by prefilter)"
    )


@app.command()
def solve(
    cache: Path = typer.Argument(..., exists=True, help="output of `cache-legs`"),
    gpx_out: Path = typer.Option(..., "--gpx-out"),
    gpx_name: str = typer.Option("cantons-dp-optimized", "--gpx-name"),
) -> None:
    """Solve the DP over cached leg costs and emit the optimal per-canton waypoints."""
    data = json.loads(cache.read_text())
    cantons, legs = data["cantons"], data["legs"]
    path, dp = solve_dp(cantons, legs)
    last = path[-1]

    typer.echo(f"DP optimum total cost: {dp[-1][last]:,.0f}")
    typer.echo("\nChosen candidates per canton:")
    waypoints: list[Waypoint] = []
    total_km = 0.0
    total_ascent = 0
    for i, (c, idx) in enumerate(zip(cantons, path)):
        cand = c["candidates"][idx]
        derived_flag = " (derived)" if cand.get("name") == "derived" else ""
        marker = "==" if idx == 0 else "->"
        leg_info = ""
        if i > 0:
            leg = legs[i - 1]["matrix"][path[i - 1]][idx]
            if "km" in leg:
                total_km += leg["km"]
                total_ascent += leg["ascent"]
                leg_info = f"  leg {leg['km']:5.1f} km / {leg['ascent']:4d} m"
        typer.echo(f"  {marker} {c['short']}  idx={idx}  {cand['name']:30s}{derived_flag}{leg_info}")
        waypoints.append(Waypoint(lat=cand["lat"], lon=cand["lon"], name=f"via{c['short']}"))
    typer.echo(f"\nTotal route (sum of cached legs): {total_km:.1f} km, {total_ascent:,} m climb")

    base_total = 0.0
    base_km = 0.0
    base_ok = True
    for leg in legs:
        cell = leg["matrix"][0][0]
        if "cost" not in cell:
            base_ok = False
            break
        base_total += cell["cost"]
        base_km += cell["km"]
    if base_ok:
        typer.echo(f"Baseline (all derived):       {base_km:.1f} km, cost {base_total:,.0f}")
        typer.echo(
            f"DP savings: {base_km - total_km:+.1f} km, "
            f"cost delta {dp[-1][last] - base_total:+,.0f}"
        )

    write_gpx(waypoints, gpx_out, gpx_name)
    typer.echo(f"\nwrote {gpx_out}")


@app.command()
def stats(track: Path = typer.Argument(..., exists=True, help="brouter geojson route")) -> None:
    """Break a brouter route down by highway type, surface, and traffic class."""
    data = json.loads(track.read_text())
    props = data["features"][0]["properties"]
    s = route_stats(data)

    typer.echo(f"track length (sum of Distance): {s.km:.1f} km")
    typer.echo(f"property track-length: {int(props['track-length']) / 1000:.1f} km")
    typer.echo(f"elevation gain (per-segment up): {s.ascent_m:.0f} m")
    typer.echo(f"property filtered ascend: {props['filtered ascend']} m")

    _show_breakdown("By highway type", s.by_highway)
    _show_breakdown("By surface", s.by_surface)
    _show_breakdown(
        "By estimated_traffic_class", s.by_traffic, key_order=["1", "2", "3", "4", "5", "6", "?"]
    )


def _show_breakdown(
    title: str, bucket: dict[str, float], key_order: Optional[list[str]] = None
) -> None:
    typer.echo(f"\n=== {title} ===")
    total = sum(bucket.values())
    if key_order:
        items = sorted(bucket.items(), key=lambda x: key_order.index(x[0]) if x[0] in key_order else 1e9)
    else:
        items = sorted(bucket.items(), key=lambda x: -x[1])
    for k, v in items:
        pct = v / total * 100 if total else 0
        typer.echo(f"  {k:30s} {v / 1000:8.1f} km  {pct:5.1f}%")


def _show_table(rows: list[tuple[str, RouteStats]], category: str, keys: list[str]) -> None:
    profiles = [name for name, _ in rows]
    typer.echo(f"\n=== {category} (km) ===")
    typer.echo(f"  {'tag':30s} " + " ".join(f"{n:>16s}" for n in profiles))
    for k in keys:
        vals = [getattr(s, category).get(k, 0.0) / 1000 for _, s in rows]
        typer.echo(f"  {k:30s} " + " ".join(f"{v:16.1f}" for v in vals))


@app.command("compare-profiles")
def compare_profiles(
    gpx: Path = typer.Argument(..., exists=True),
    profile: list[str] = typer.Option(
        ..., "--profile", "-p", help="brouter profile to test (repeatable)"
    ),
    extra_via: list[str] = typer.Option(
        [],
        "--extra-via",
        help="extra 'lon,lat' via point, inserted before the last waypoint (repeatable)",
    ),
    server: str = typer.Option(DEFAULT_SERVER, "--server", envvar="BROUTER_SERVER"),
    out_dir: Path = typer.Option(Path("/tmp"), "--out-dir"),
) -> None:
    """Run the same waypoint list against multiple brouter profiles and compare."""
    pts = [wp.lonlat for wp in read_gpx_waypoints(gpx)]
    if extra_via:
        head, tail = pts[:-1], pts[-1]
        extras = [tuple(float(x) for x in v.split(",")) for v in extra_via]
        pts = head + extras + [tail]
    typer.echo(f"waypoints: {len(pts)}")

    results: list[tuple[str, RouteStats]] = []
    for prof in profile:
        typer.echo(f"\n--- {prof} ---")
        track = brouter_route(server, pts, prof, timeout=180)
        (out_dir / f"route-{prof}.geojson").write_text(json.dumps(track))
        s = route_stats(track)
        typer.echo(
            f"  length: {s.km:.1f} km   ascent: {s.filtered_ascend_m} m   moving: {s.moving_h:.1f} h"
        )
        results.append((prof, s))

    typer.echo("\n" + "=" * 40)
    typer.echo(f"{'profile':30s} {'km':>8s} {'ascent_m':>10s} {'moving_h':>10s}")
    for name, s in results:
        typer.echo(f"{name:30s} {s.km:8.1f} {s.filtered_ascend_m:10d} {s.moving_h:10.1f}")

    hw_keys = [
        "primary", "secondary", "tertiary", "unclassified", "residential",
        "living_street", "cycleway", "track", "path", "service",
        "primary_link", "secondary_link", "tertiary_link",
        "footway", "pedestrian", "?",
    ]
    _show_table(results, "by_highway", hw_keys)

    sf_keys = [
        "asphalt", "concrete", "paved", "paving_stones", "sett", "cobblestone",
        "compacted", "fine_gravel", "gravel", "ground", "dirt", "grass",
        "unpaved", "wood", "(none)",
    ]
    _show_table(results, "by_surface", sf_keys)

    tc_keys = ["1", "2", "3", "4", "5", "6", "?"]
    _show_table(results, "by_traffic", tc_keys)


def _map_waypoints(gpx: Path) -> list[dict]:
    return [{"lat": w.lat, "lon": w.lon, "name": w.name} for w in read_gpx_waypoints(gpx)]


@map_app.command("compare")
def map_compare(
    baseline_track: Path = typer.Option(..., "--baseline-track", exists=True),
    baseline_gpx: Path = typer.Option(..., "--baseline-gpx", exists=True),
    optimized_track: Path = typer.Option(..., "--optimized-track", exists=True),
    optimized_gpx: Path = typer.Option(..., "--optimized-gpx", exists=True),
    out: Path = typer.Option(..., "--out"),
    title: str = typer.Option("26 cantons route", "--title"),
) -> None:
    """Render an HTML map comparing two routes over OSM tiles."""
    b_coords, b_km, b_asc = load_route_summary(baseline_track)
    o_coords, o_km, o_asc = load_route_summary(optimized_track)

    html = COMPARE_HTML.format(
        title=title,
        baseline_coords=json.dumps([[c[0], c[1]] for c in b_coords]),
        optimized_coords=json.dumps([[c[0], c[1]] for c in o_coords]),
        baseline_wpts=json.dumps(_map_waypoints(baseline_gpx), ensure_ascii=False),
        optimized_wpts=json.dumps(_map_waypoints(optimized_gpx), ensure_ascii=False),
        b_km=f"{b_km:.1f}", b_asc=f"{b_asc:,}",
        o_km=f"{o_km:.1f}", o_asc=f"{o_asc:,}",
    )
    out.write_text(html)
    typer.echo(f"wrote {out}  (open in browser)")


@map_app.command("cantons")
def map_cantons(
    baseline_track: Path = typer.Option(..., "--baseline-track", exists=True),
    baseline_gpx: Path = typer.Option(..., "--baseline-gpx", exists=True),
    optimized_track: Path = typer.Option(..., "--optimized-track", exists=True),
    optimized_gpx: Path = typer.Option(..., "--optimized-gpx", exists=True),
    cantons_cache: Path = typer.Option(DEFAULT_CANTON_CACHE, "--cantons-cache"),
    out: Path = typer.Option(..., "--out"),
    title: str = typer.Option("26 cantons", "--title"),
) -> None:
    """Render a minimalist HTML map: canton outlines + both routes, no basemap tiles."""
    b_coords, b_km, b_asc = load_route_summary(baseline_track)
    o_coords, o_km, o_asc = load_route_summary(optimized_track)
    cantons = cantons_geojson(cantons_cache)

    html = CANTONS_HTML.format(
        title=title,
        cantons=json.dumps(cantons, ensure_ascii=False),
        baseline_coords=json.dumps([[c[0], c[1]] for c in b_coords]),
        optimized_coords=json.dumps([[c[0], c[1]] for c in o_coords]),
        baseline_wpts=json.dumps(_map_waypoints(baseline_gpx), ensure_ascii=False),
        optimized_wpts=json.dumps(_map_waypoints(optimized_gpx), ensure_ascii=False),
        b_km=f"{b_km:.1f}", b_asc=f"{b_asc:,}",
        o_km=f"{o_km:.1f}", o_asc=f"{o_asc:,}",
    )
    out.write_text(html)
    typer.echo(f"wrote {out}")


if __name__ == "__main__":
    app()
