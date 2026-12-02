#!/usr/bin/env python3
"""Transformateur : data/ → dist/ (site statique publiable sur GitHub Pages).

Usage : python tools/build.py [--out dist]

Pour chaque étape, la géométrie est choisie par ordre de précision :
  1. tracé détaillé  data/tracks/AAAA/<id>.geojson  (précision 2 ou 3)
  2. polyligne passant par les points de passage `via` (précision 1)
  3. segment droit départ → arrivée (précision 0)
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
from datetime import datetime, timezone

from common import DATA, ROOT, TRACKS, iter_editions, load_yaml

SITE = ROOT / "site"

PRECISION_LABELS = {
    0: "Départ et arrivée seulement (ligne droite)",
    1: "Quelques points de passage attestés (cols…) ; tracé indicatif entre eux",
    2: "Itinéraire détaillé (localités traversées), relié par la route quand le routage est disponible",
    3: "Tracé officiel ou numérisé depuis une carte d'époque",
}
DENSE_KM = 40  # un point attesté au moins tous les 40 km → itinéraire détaillé


def effective_precision(s, has_track, track_method=None):
    """Précision déduite des données : elle ne dépend pas de la façon dont on dessine le tracé."""
    if track_method == "official" or s.get("precision") == 3:
        return 3
    located = [v for v in s.get("via") or [] if v.get("lat") is not None]
    if not located:
        return 0
    km = s.get("distance_km") or 0
    return 2 if km and km / (len(located) + 1) <= DENSE_KM else 1


def haversine(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[1], a[0], b[1], b[0]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def line_length(coords):
    return sum(haversine(coords[i], coords[i + 1]) for i in range(len(coords) - 1))


def simplify(coords, tol):
    """Douglas-Peucker (tolérance en degrés), itératif."""
    if len(coords) < 3:
        return coords
    keep = [False] * len(coords)
    keep[0] = keep[-1] = True
    stack = [(0, len(coords) - 1)]
    while stack:
        i, j = stack.pop()
        ax, ay = coords[i]
        bx, by = coords[j]
        dx, dy = bx - ax, by - ay
        norm = dx * dx + dy * dy
        best, idx = -1.0, -1
        for k in range(i + 1, j):
            px, py = coords[k]
            if norm == 0:
                d = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / norm))
                d = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d > best:
                best, idx = d, k
        if best > tol * tol:
            keep[idx] = True
            stack += [(i, idx), (idx, j)]
    return [c for c, k in zip(coords, keep) if k]


def pt(p):
    if not p or p.get("lat") is None or p.get("lon") is None:
        return None
    return [round(p["lon"], 5), round(p["lat"], 5)]


def load_track(year, stage_id):
    path = TRACKS / str(year) / f"{stage_id}.geojson"
    if not path.exists():
        return None, None
    gj = json.loads(path.read_text(encoding="utf-8"))
    feats = gj["features"] if gj.get("type") == "FeatureCollection" else [gj]
    coords, props = [], {}
    for f in feats:
        g = f["geometry"]
        props = props or f.get("properties", {})
        if g["type"] == "LineString":
            coords += g["coordinates"]
        elif g["type"] == "MultiLineString":
            for part in g["coordinates"]:
                coords += part
    return [[round(c[0], 5), round(c[1], 5)] for c in coords], props


def stage_feature(year, s, sources_by_id):
    start, finish = pt(s.get("start")), pt(s.get("finish"))
    via = [v for v in s.get("via") or [] if pt(v)]
    track, track_props = load_track(year, s["id"])
    precision = effective_precision(s, bool(track), (track_props or {}).get("method"))
    if track:
        coords = simplify(track, 0.00015)
    elif via:
        coords = [c for c in [start] + [pt(v) for v in via] + [finish] if c]
    elif start and finish:
        coords = [start, finish] if start != finish else [start]
    else:
        coords = []
    if not coords:
        geom = None
    elif len(coords) == 1:
        geom = {"type": "Point", "coordinates": coords[0]}
    else:
        geom = {"type": "LineString", "coordinates": coords}
    src_ids = s.get("sources") or []
    props = {
        "id": s["id"],
        "date": s.get("date"),
        "type": s.get("type", "road"),
        "km": s.get("distance_km"),
        "drawn_km": round(line_length(coords), 1) if len(coords) > 1 else 0,
        "start": (s.get("start") or {}).get("name"),
        "finish": (s.get("finish") or {}).get("name"),
        "startPt": start,
        "finishPt": finish,
        "precision": precision,
        "via": [{"n": v["name"], "c": pt(v), "k": v.get("kind", "town")} for v in via],
        "sources": [sources_by_id[i] for i in src_ids if i in sources_by_id],
        "track_source": track_props.get("source") if track_props else None,
        "note": s.get("note"),
        "wikidata": s.get("wikidata"),
    }
    return {"type": "Feature", "geometry": geom, "properties": props}


def build(out):
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(SITE, out)
    (out / "data").mkdir(exist_ok=True)

    index, overview = [], []
    for _, ed in iter_editions():
        year = ed["year"]
        sources_by_id = {s["id"]: s for s in ed.get("sources", [])}
        feats = [stage_feature(year, s, sources_by_id) for s in ed.get("stages", [])]
        fc = {"type": "FeatureCollection", "year": year,
              "start_date": ed.get("start_date"), "end_date": ed.get("end_date"),
              "wikidata": ed.get("wikidata"), "note": ed.get("note"),
              "sources": ed.get("sources", []), "features": feats}
        (out / "data" / f"{year}.json").write_text(json.dumps(fc, ensure_ascii=False, separators=(",", ":")),
                                                     encoding="utf-8")
        precs = [f["properties"]["precision"] for f in feats]
        index.append({
            "year": year, "stages": len(feats),
            "km": round(sum(f["properties"]["km"] or 0 for f in feats)),
            "start_date": ed.get("start_date"),
            "precision": {str(p): precs.count(p) for p in sorted(set(precs))},
            "start": feats[0]["properties"]["start"] if feats else None,
        })
        for f in feats:
            g = f["geometry"]
            if g and g["type"] == "LineString":
                overview.append([year, f["properties"]["id"], simplify(g["coordinates"], 0.01)])
        print(f"{year}: {len(feats)} étapes, précision {index[-1]['precision']}")

    meta = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "precision_labels": PRECISION_LABELS,
            "editions": index}
    (out / "data" / "index.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    (out / "data" / "overview.json").write_text(json.dumps(overview, separators=(",", ":")), encoding="utf-8")
    total = sum(e["stages"] for e in index)
    print(f"→ {out} : {len(index)} éditions, {total} étapes")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "dist"))
    args = ap.parse_args()
    from pathlib import Path
    build(Path(args.out))
