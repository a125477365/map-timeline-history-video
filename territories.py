#!/usr/bin/env python3
"""Territory geometry helpers for map-and-timeline history videos.

Reference implementation for the map-timeline-history-video skill.

Two parts:
1. Geometry helpers (extend_line, split_piece, clean, clip_lon,
   drop_small) — reusable for any production that builds state
   territories from real geography: splitting a region by a river,
   mountain range or wall; cleaning and simplifying polygons.
2. The BUILDERS registry — the timeline engine looks up the
   territory builder by name from the config ("territory_builder")
   and calls it with no arguments; it must return
   {region_key: shapely geometry} in lon/lat coordinates. Each
   production registers its own builders here (one per region set),
   built from that production's own geography dataset. The only
   builder shipped here is "geojson_file", which loads region
   geometries from a territories.json data file — a new production
   can start from that file alone, with no code changes. The file
   is a GeoJSON FeatureCollection; each feature's "name" property
   is its region key and its geometry is a Polygon or
   MultiPolygon. The path defaults to territories.json next to
   this file and can be overridden with the TERRITORIES_FILE
   environment variable.

The production-specific builders of the original video (region
tiles built from that region's provinces, and the full-video
builder that reads that video's audited state-polygon dataset)
are deliberately NOT included: territory building is
per-production, and each production writes its own builders for
its own geography, following the pattern above. Do not copy a
builder from another production's geography — a region tile
assigned wholesale to a later state while a smaller state's own
polygon still sits inside that tile is the commonest cause of
overlapping territories.
"""
import json, math, os
from shapely.geometry import Polygon, MultiPolygon, LineString, Point
from shapely.ops import split, unary_union
from shapely import make_valid
from shapely.geometry import shape

BASE = os.path.dirname(os.path.abspath(__file__))


def extend_line(coords, dist=60.0):
    pts = [tuple(map(float, p)) for p in coords]
    x0, y0 = pts[0]; x1, y1 = pts[1]
    dx, dy = x0 - x1, y0 - y1
    L = math.hypot(dx, dy) or 1.0
    pts[0] = (x0 + dx / L * dist, y0 + dy / L * dist)
    x0, y0 = pts[-1]; x1, y1 = pts[-2]
    dx, dy = x0 - x1, y0 - y1
    L = math.hypot(dx, dy) or 1.0
    pts[-1] = (x0 + dx / L * dist, y0 + dy / L * dist)
    return pts


def split_piece(geom, line_coords, test_point):
    line = LineString(extend_line(line_coords))
    try:
        parts = split(geom, line)
    except Exception:
        return None
    pt = Point(test_point)
    geoms = list(parts.geoms) if hasattr(parts, "geoms") else [parts]
    for g in geoms:
        if g.contains(pt) or g.intersects(pt):
            return g
    geoms = [g for g in geoms if not g.is_empty]
    return max(geoms, key=lambda g: g.area) if geoms else None


def clean(geom):
    if geom is None or geom.is_empty:
        return None
    try:
        g = make_valid(geom)
    except Exception:
        g = geom
    if g.geom_type == "GeometryCollection":
        parts = [p for p in g.geoms
                 if p.geom_type in ("Polygon", "MultiPolygon") and not p.is_empty]
        if not parts:
            return None
        return unary_union(parts)
    return g if g.geom_type in ("Polygon", "MultiPolygon") else None


def clip_lon(geom, value, keep):
    minx, miny, maxx, maxy = geom.bounds
    pad = 5.0
    if keep == "le":
        box = Polygon([(minx - pad, miny - pad), (value, miny - pad),
                       (value, maxy + pad), (minx - pad, maxy + pad)])
    else:
        box = Polygon([(value, miny - pad), (maxx + pad, miny - pad),
                       (maxx + pad, maxy + pad), (value, maxy + pad)])
    return geom.intersection(box)


def drop_small(geom, min_area=0.5):
    if geom is None or geom.is_empty:
        return geom
    if geom.geom_type == "GeometryCollection":
        parts = [p for p in geom.geoms
                 if p.geom_type in ("Polygon", "MultiPolygon") and p.area >= min_area]
        return unary_union(parts) if parts else geom
    polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    keep = [p for p in polys if p.area >= min_area]
    return unary_union(keep) if keep else geom


def load_geojson_polygons(path, name_property="name"):
    """Load a GeoJSON FeatureCollection of polygons into
    {name: shapely geometry}, where name is the feature's
    `name_property`. Features with no geometry, or with a geometry
    that is not a Polygon/MultiPolygon, are skipped."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    out = {}
    for ft in data.get("features", []):
        name = ft.get("properties", {}).get(name_property)
        geom = ft.get("geometry")
        if name is None or geom is None:
            continue
        try:
            g = clean(shape(geom))
        except Exception:
            continue
        if g is not None and not g.is_empty:
            out[name] = g
    return out


def build_from_geojson(path=None):
    """BUILDERS entry: load {region_key: geometry} from a GeoJSON
    data file. The path defaults to territories.json next to this
    file, or the TERRITORIES_FILE environment variable. The region
    keys must match the config's "regions"."""
    path = path or os.environ.get(
        "TERRITORIES_FILE", os.path.join(BASE, "territories.json"))
    return load_geojson_polygons(path)


BUILDERS = {
    "geojson_file": build_from_geojson,
}
