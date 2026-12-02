#!/usr/bin/env python3
"""Géocode les points de passage (`via`) sans coordonnées.

Usage : python tools/geocode.py [année ...]

Recherche Nominatim (OpenStreetMap) restreinte au corridor de l'étape (rectangle départ/arrivée
élargi), ce qui lève la plupart des homonymies (« Saint-Martin »…). Un point peut préciser
`q:` (requête explicite, ex. « Col du Galibier, Savoie ») quand le nom historique diffère du
nom actuel. Les résultats sont mis en cache dans .cache/nominatim.json.
Les points non trouvés sont listés : à compléter à la main (lat/lon) dans le YAML.
"""
from __future__ import annotations

import json
import sys

from common import CACHE, dump_yaml, http_get, iter_editions

CACHE_FILE = CACHE / "nominatim.json"
COUNTRIES = "fr,be,ch,it,es,de,lu,nl,ad,mc,gb,ie,dk,cz"


def load_cache():
    return json.loads(CACHE_FILE.read_text(encoding="utf-8")) if CACHE_FILE.exists() else {}


def save_cache(c):
    CACHE.mkdir(exist_ok=True)
    CACHE_FILE.write_text(json.dumps(c, ensure_ascii=False, indent=0), encoding="utf-8")


def search(q, box, cache):
    key = f"{q}|{box}"
    if key not in cache:
        params = {"q": q, "format": "jsonv2", "limit": 5, "countrycodes": COUNTRIES, "accept-language": "fr"}
        if box:
            params.update(viewbox=",".join(f"{v:.4f}" for v in box), bounded=1)
        cache[key] = json.loads(http_get("https://nominatim.openstreetmap.org/search", params, min_interval=1.1))
        save_cache(cache)
    return cache[key]


RANK = {"city": 0, "town": 0, "village": 0, "municipality": 0, "hamlet": 1, "suburb": 2,
        "mountain_pass": 0, "saddle": 0, "peak": 1, "administrative": 1}


def best(results, kind):
    if not results:
        return None
    def score(r):
        t = r.get("type") or r.get("addresstype")
        s = RANK.get(t, 3)
        if kind == "col" and t in ("mountain_pass", "saddle"):
            s -= 1
        return s
    return min(results, key=score)


def corridor(stage, margin):
    pts = [p for p in (stage.get("start"), stage.get("finish")) if p and p.get("lat") is not None]
    pts += [v for v in stage.get("via") or [] if v.get("lat") is not None]
    if not pts:
        return None
    lats = [p["lat"] for p in pts]
    lons = [p["lon"] for p in pts]
    return (min(lons) - margin, max(lats) + margin, max(lons) + margin, min(lats) - margin)


def main(years):
    cache = load_cache()
    missing = []
    for path, ed in iter_editions():
        if years and ed["year"] not in years:
            continue
        changed = False
        for s in ed.get("stages", []):
            for v in s.get("via") or []:
                if v.get("lat") is not None:
                    continue
                q = v.pop("q", None) or v["name"]
                hit = None
                for margin in (0.6, 1.5):
                    hit = best(search(q, corridor(s, margin), cache), v.get("kind"))
                    if hit:
                        break
                if hit:
                    v["lat"], v["lon"] = round(float(hit["lat"]), 5), round(float(hit["lon"]), 5)
                    changed = True
                else:
                    v["q"] = q
                    missing.append(f"{ed['year']} étape {s['id']} : {q}")
        if changed:
            dump_yaml(ed, path)
            print(f"{path.name} mis à jour")
    for m in missing:
        print("NON TROUVÉ", m)


if __name__ == "__main__":
    main({int(a) for a in sys.argv[1:]})
