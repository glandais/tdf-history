#!/usr/bin/env python3
"""Calcule un tracé routé à partir de l'itinéraire (départ, points de passage, arrivée).

Usage : python tools/route.py [--force] [année[/étape] ...]

Le routage utilise BRouter (profil « fastbike » : routes, sans autoroutes) sur le réseau
OpenStreetMap actuel, via un serveur local (tools/brouter.sh setup && tools/brouter.sh start ;
autre serveur : variable BROUTER_URL). Entre deux points de passage attestés, le tracé est donc une
reconstitution plausible, pas une certitude : plus les points sont denses, plus il est fidèle.
Les étapes déjà munies d'un tracé importé (précision 3) ne sont jamais recalculées.

Résultat : data/tracks/AAAA/<étape>.geojson, et `precision: 2` dans le YAML.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date

from build import effective_precision, line_length, simplify
from common import TRACKS, dump_yaml, http_get, iter_editions

# Serveur local par défaut (tools/brouter.sh start) : le serveur public brouter.de n'est pas
# fait pour des milliers de requêtes.
BROUTER = os.environ.get("BROUTER_URL", "http://127.0.0.1:17777/brouter")
PROFILE = "fastbike"
MAX_POINTS = 40  # par requête ; au-delà on découpe


def route(points):
    coords = []
    for i in range(0, len(points) - 1, MAX_POINTS - 1):
        chunk = points[i:i + MAX_POINTS]
        lonlats = "|".join(f"{lon:.5f},{lat:.5f}" for lon, lat in chunk)
        raw = http_get(BROUTER, {"lonlats": lonlats, "profile": PROFILE, "alternativeidx": 0, "format": "geojson"},
                       min_interval=0.0 if "127.0.0.1" in BROUTER or "localhost" in BROUTER else 2.0)
        gj = json.loads(raw)
        part = [[round(c[0], 5), round(c[1], 5)] for c in gj["features"][0]["geometry"]["coordinates"]]
        coords += part if not coords else part[1:]
    return coords


def despike(coords, close_m=40, max_detour_km=8.0):
    """Supprime les allers-retours (impasse vers le centre d'une commune seulement longée) :
    le tracé revient à moins de close_m d'un point déjà visité après un détour < max_detour_km."""
    from build import haversine
    out = list(coords)
    i = 0
    while i < len(out) - 2:
        acc, cut = 0.0, None
        for j in range(i + 1, len(out)):
            acc += haversine(out[j - 1], out[j])
            if acc > max_detour_km:
                break
            if j > i + 2 and acc > 0.2 and haversine(out[i], out[j]) * 1000 < close_m:
                cut = j
        if cut:
            del out[i + 1:cut]
        i += 1
    return out


def worst_segment(coords, pts):
    """Compare, tronçon par tronçon, la longueur routée à l'écart de kilométrage indiqué par la
    source (champ km). Renvoie l'indice (dans pts) du point le plus suspect, ou None."""
    from build import haversine
    cum = [0.0]
    for i in range(1, len(coords)):
        cum.append(cum[-1] + haversine(coords[i - 1], coords[i]))
    idx, j = [], 0
    for p in pts:
        c = [p["lon"], p["lat"]]
        k = min(range(j, len(coords)), key=lambda i: haversine(coords[i], c))
        idx.append(k)
        j = k
    worst = None
    for a in range(len(pts) - 1):
        b = a + 1
        ka, kb = pts[a].get("km"), pts[b].get("km")
        if ka is None or kb is None:
            continue
        routed, stated = cum[idx[b]] - cum[idx[a]], kb - ka
        excess = routed - stated * 1.3 - 3
        if excess > 0 and (worst is None or excess > worst[0]):
            worst = (excess, a, b)
    if not worst:
        return None
    _, a, b = worst
    # le suspect est l'extrémité intermédiaire (jamais le départ ni l'arrivée)
    cands = [i for i in (a, b) if 0 < i < len(pts) - 1]
    if not cands:
        return None
    def without(i):
        q = pts[:i] + pts[i + 1:]
        return sum(haversine([q[n]["lon"], q[n]["lat"]], [q[n + 1]["lon"], q[n + 1]["lat"]]) for n in range(len(q) - 1))
    return min(cands, key=without)


def main(argv):
    force = "--force" in argv
    targets = [a for a in argv if not a.startswith("--")]
    want = {}
    for t in targets:
        y, _, sid = t.partition("/")
        want.setdefault(int(y), set()).update([sid] if sid else [])
    for path, ed in iter_editions():
        y = ed["year"]
        if want and y not in want:
            continue
        changed = False
        for s in ed.get("stages", []):
            if want.get(y) and s["id"] not in want[y]:
                continue
            if s.get("precision", 0) >= 3 or not s.get("via"):
                continue
            out = TRACKS / str(y) / f"{s['id']}.geojson"
            if out.exists() and not force:
                continue
            located = [v for v in s["via"] if v.get("lat") is not None and not v.get("route_excluded")]
            pts = [s.get("start")] + located + [s.get("finish")]
            if any(p is None or p.get("lat") is None for p in (pts[0], pts[-1])) or not located:
                print(f"{y}/{s['id']} : départ, arrivée ou points de passage sans coordonnées")
                continue
            if s["type"] in ("itt", "ttt", "prologue") and len(pts) < 3:
                continue
            pts = [p for p in pts if not p.get("route_excluded")]
            try:
                coords = route([(p["lon"], p["lat"]) for p in pts])
                # Points dont le tronçon routé est bien plus long que l'écart de kilométrage annoncé :
                # géocodage douteux, on les écarte du routage (au plus 6 itérations)
                for _ in range(6):
                    bad = worst_segment(coords, pts)
                    if bad is None:
                        break
                    pts[bad]["route_excluded"] = True
                    print(f"  {y}/{s['id']} : point écarté du routage : {pts[bad]['name']}")
                    pts = pts[:bad] + pts[bad + 1:]
                    coords = route([(p["lon"], p["lat"]) for p in pts])
                located = pts[1:-1]
            except Exception as e:  # noqa: BLE001
                print(f"{y}/{s['id']} : échec du routage ({e})")
                continue
            coords = simplify(despike(coords), 0.00004)
            km = line_length(coords)
            gj = {"type": "Feature", "properties": {
                "source": f"Tracé routé (BRouter, profil {PROFILE}, réseau OpenStreetMap actuel) "
                          f"par {len(located)} points de passage attestés",
                "method": "routed", "generated": date.today().isoformat(), "routed_km": round(km, 1)},
                "geometry": {"type": "LineString", "coordinates": coords}}
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(gj, separators=(",", ":")), encoding="utf-8")
            s["precision"] = effective_precision(s, True)
            changed = True
            off = f" ({km / s['distance_km'] * 100 - 100:+.0f} % / officiel {s['distance_km']} km)" if s.get("distance_km") else ""
            print(f"{y}/{s['id']} : {km:.0f} km{off}")
        if changed:
            dump_yaml(ed, path)


if __name__ == "__main__":
    main(sys.argv[1:])
