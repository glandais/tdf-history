#!/usr/bin/env python3
"""Importe les tracés officiels publiés par l'organisateur (carte interactive letour.fr, ArcGIS).

Usage : python tools/import_arcgis.py [année ...]

Couvre 2021 → 2026 (selon ce qui est publié). Pour chaque étape :
- le tracé va dans data/tracks/AAAA/<id>.geojson (précision 3) ;
- les ascensions répertoriées (points « Catégorie N ») deviennent des points de passage `kind: col`,
  ordonnés le long du tracé.
Les étapes déjà en précision 3 d'une autre source ne sont pas écrasées sans --force.
"""
from __future__ import annotations

import json
import re
import sys

from build import haversine, line_length, simplify
from common import TRACKS, dump_yaml, edition_path, http_get, load_yaml

BASE = "https://services9.arcgis.com/euYKeqX7FwwgASW5/arcgis/rest/services"
SERVICES = {
    2021: ["Polylines_TDF_2021"],
    2022: ["TDF2022"],
    2023: ["TDF2023"],
    2024: ["Tour_de_France_2024"],
    2025: ["TDF25"],
    2026: ["TDF26bis", "TDF26", "TDF26_E21"],
}
SOURCE = {"id": "aso", "title": "Tracés officiels de l'organisateur (carte interactive letour.fr, ArcGIS)",
          "url": "https://www.letour.fr"}


def get(url, **params):
    return json.loads(http_get(url, {**params, "f": "json"} if params else {"f": "json"}, min_interval=0.5))


def query(service, layer, **extra):
    feats, offset = [], 0
    while True:
        d = json.loads(http_get(f"{BASE}/{service}/FeatureServer/{layer}/query",
                                {"where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson",
                                 "resultOffset": offset, **extra}, min_interval=0.5))
        feats += d.get("features", [])
        if not d.get("properties", {}).get("exceededTransferLimit") and not d.get("exceededTransferLimit"):
            return feats
        offset = len(feats)


def lines_of(geom):
    if geom["type"] == "LineString":
        return [geom["coordinates"]]
    if geom["type"] == "MultiLineString":
        return geom["coordinates"]
    return []


def merge_parts(parts, max_gap_km=3.0):
    """Assemble bout à bout les morceaux de ligne qui se touchent (à max_gap_km près), en partant du
    plus long ; les morceaux isolés (artefacts de numérisation) sont écartés."""
    parts = [[c[:2] for c in p] for p in parts if len(p) > 1]
    if not parts:
        return []
    parts.sort(key=line_length, reverse=True)
    out = parts.pop(0)
    while parts:
        best = None
        for i, p in enumerate(parts):
            for rev in (False, True):
                q = p[::-1] if rev else p
                for at_end in (True, False):
                    d = haversine(out[-1], q[0]) if at_end else haversine(q[-1], out[0])
                    if best is None or d < best[0]:
                        best = (d, i, rev, at_end)
        d, i, rev, at_end = best
        q = parts.pop(i)
        if d > max_gap_km:
            continue
        q = q[::-1] if rev else q
        out = out + q if at_end else q + out
    return out


def col_name(a):
    texte = (a.get("Texte") or "").split("\n")[0].strip()
    if texte and len(texte) < 60:
        return texte
    name = (a.get("Name") or "").strip()
    if name and " > " not in name and name.lower() != "placemark":
        return re.sub(r"\s*\(\d[\d\s]*m\)$", "", name)
    return None


def match_stage(stages, coords):
    """Pour les couches sans numéro d'étape : étape dont départ+arrivée sont les plus proches des bouts."""
    best = None
    for s in stages:
        a, b = s.get("start"), s.get("finish")
        if not a or not b or a.get("lat") is None or b.get("lat") is None:
            continue
        pa, pb = [a["lon"], a["lat"]], [b["lon"], b["lat"]]
        d = min(haversine(coords[0], pa) + haversine(coords[-1], pb), haversine(coords[-1], pa) + haversine(coords[0], pb))
        if best is None or d < best[0]:
            best = (d, s["id"])
    return best[1] if best and best[0] < 30 else None


def stage_num(v):
    m = re.match(r"\s*(\d+)", str(v or ""))
    return m.group(1) if m else None


def main(argv):
    force = "--force" in argv
    years = {int(a) for a in argv if a.isdigit()} or set(SERVICES)
    for year in sorted(years):
        path = edition_path(year)
        if year not in SERVICES or not path.exists():
            continue
        ed = load_yaml(path)
        lines, cols = {}, {}
        for svc in SERVICES[year]:
            layers = get(f"{BASE}/{svc}/FeatureServer").get("layers", [])
            for lyr in layers:
                name = lyr["name"].lower()
                feats = query(svc, lyr["id"])
                if "point" in name:
                    for f in feats:
                        a = f["properties"]
                        n = stage_num(a.get("Etape"))
                        if n and re.match(r"Catégorie|Hors", a.get("Snippet") or "") and f["geometry"]:
                            title = col_name(a)
                            if title:
                                cols.setdefault(n, {})[title] = f["geometry"]["coordinates"][:2]
                else:
                    for f in feats:
                        if not f["geometry"]:
                            continue
                        merged = merge_parts(lines_of(f["geometry"]))
                        n = stage_num(f["properties"].get("Etape")) or (merged and match_stage(ed["stages"], merged))
                        if n and n not in lines:
                            lines[n] = merged
        if not any(s["id"] == "aso" for s in ed["sources"]):
            ed["sources"].append(dict(SOURCE))
        for s in ed["stages"]:
            n = s["id"]
            if n not in lines or not lines[n]:
                continue
            out = TRACKS / str(year) / f"{n}.geojson"
            if out.exists() and s.get("precision") == 3 and not force:
                continue
            coords = simplify([[round(x, 5), round(y, 5)] for x, y in lines[n]], 0.00002)
            # Orienter le tracé du départ vers l'arrivée
            st = s.get("start")
            if st and st.get("lat") is not None and \
                    haversine(coords[-1], [st["lon"], st["lat"]]) < haversine(coords[0], [st["lon"], st["lat"]]):
                coords.reverse()
            km = line_length(coords)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"type": "Feature", "properties": {
                "source": SOURCE["title"], "method": "official", "length_km": round(km, 1)},
                "geometry": {"type": "LineString", "coordinates": coords}}, separators=(",", ":")), encoding="utf-8")

            def pos(c):
                return min(range(len(coords)), key=lambda i: haversine(coords[i], c))
            via = sorted(((pos(c), name, c) for name, c in cols.get(n, {}).items()))
            s["via"] = [{"name": name, "kind": "col", "src": "aso", "lat": round(c[1], 5), "lon": round(c[0], 5)}
                        for _, name, c in via]
            s["precision"] = 3
            s["sources"] = sorted(set(s.get("sources") or []) | {"aso"})
            off = f" (officiel {s['distance_km']} km)" if s.get("distance_km") else ""
            print(f"{year}/{n} : {km:.1f} km{off}, {len(via)} ascensions")
        dump_yaml(ed, path)


if __name__ == "__main__":
    main(sys.argv[1:])
