#!/usr/bin/env python3
"""Importe le squelette des éditions (étapes, villes de départ/arrivée) depuis Wikidata.

Usage : python tools/import_wikidata.py [année ...]

- Crée data/editions/AAAA.yaml s'il n'existe pas.
- Sinon, met à jour uniquement les champs « squelette » (date, distance, type, départ, arrivée)
  des étapes qui ne sont pas marquées `locked: true`. Les champs enrichis à la main
  (via, track, sources, notes, precision…) ne sont jamais écrasés.
"""
from __future__ import annotations

import re
import sys
from collections import defaultdict

from common import DATA, dump_yaml, edition_path, load_yaml, qid, sparql

STAGES_QUERY = """
SELECT ?ed ?stage ?ord ?sdate ?dist ?type ?sp ?dp WHERE {
  ?ed wdt:P31 wd:Q33881 ; wdt:P527 ?stage .
  OPTIONAL { ?stage wdt:P1545 ?ord }
  OPTIONAL { ?stage wdt:P585 ?sdate }
  OPTIONAL { ?stage wdt:P3157 ?dist }
  OPTIONAL { ?stage wdt:P31 ?type }
  OPTIONAL { ?stage wdt:P1427 ?sp }
  OPTIONAL { ?stage wdt:P1444 ?dp }
}
"""

# Libellés (fr, sinon en) des étapes, types et lieux
LABELS_QUERY = """
SELECT ?x ?lang ?l WHERE {
  { SELECT DISTINCT ?x WHERE {
      ?ed wdt:P31 wd:Q33881 ; wdt:P527 ?stage .
      { ?ed wdt:P527 ?x } UNION { ?stage wdt:P31 ?x } UNION { ?stage wdt:P1427 ?x } UNION { ?stage wdt:P1444 ?x }
  } }
  ?x rdfs:label ?l . BIND(LANG(?l) AS ?lang) FILTER(?lang IN ("fr", "mul", "en", "nl", "de", "it", "es"))
}
"""

COORDS_QUERY = """
SELECT DISTINCT ?x ?c WHERE {
  ?ed wdt:P31 wd:Q33881 ; wdt:P527 ?stage .
  { ?stage wdt:P1427 ?x } UNION { ?stage wdt:P1444 ?x }
  ?x wdt:P625 ?c .
}
"""

EDITION_QUERY = """
SELECT * WHERE {
  ?ed wdt:P31 wd:Q33881 .
  OPTIONAL { ?ed wdt:P580 ?start } OPTIONAL { ?ed wdt:P582 ?end } OPTIONAL { ?ed wdt:P585 ?time }
  OPTIONAL { ?ed wdt:P1545 ?ordinal } OPTIONAL { ?ed wdt:P242 ?map }
  OPTIONAL { ?ed rdfs:label ?edFr FILTER(LANG(?edFr)="fr") }
}
"""


def label(r, var):
    return r.get(var + "Fr") or r.get(var + "En")


def stage_type(label: str | None) -> str:
    l = (label or "").lower()
    if "prologue" in l:
        return "prologue"
    if "équipe" in l or "team" in l:
        return "ttt"
    if "contre-la-montre" in l or "time trial" in l:
        return "itt"
    return "road"


def parse_point(wkt: str | None):
    if not wkt:
        return None
    m = re.match(r"(?i)Point\(([-\d.eE]+) ([-\d.eE]+)\)", wkt)
    if not m:
        return None
    return round(float(m.group(2)), 5), round(float(m.group(1)), 5)


def place(uri, label, coord):
    if not uri:
        return None
    p = {"name": label, "lat": None, "lon": None, "wikidata": qid(uri)}
    pt = parse_point(coord)
    if pt:
        p["lat"], p["lon"] = pt
    return p


def stage_id(ord_: str | None, label: str) -> str:
    if ord_:
        return ord_.strip().lower()
    if "prologue" in label.lower():
        return "P"
    m = re.match(r"(\d+)\s*(?:re|e|er)?\s*(?:étape)?\s*(?:\((\w)\))?", label)
    if m:
        return m.group(1) + (m.group(2) or "")
    return label


def sort_key(s):
    m = re.match(r"(\d+)(.*)", s["id"])
    num = int(m.group(1)) if m else (0 if s["id"] in ("p", "P", "0") else 999)
    return (s.get("date") or "", num, m.group(2) if m else s["id"])


def main(years: set[int]):
    print("Requête Wikidata (éditions)…")
    editions = {}
    for r in sparql(EDITION_QUERY):
        d = r.get("start") or r.get("time")
        m = re.search(r"(\d{4})", label(r, "ed") or "")
        if not m:
            continue
        y = int(m.group(1))
        editions[r["ed"]] = {"year": y, "label": label(r, "ed"), "start": (d or "")[:10] or None,
                             "end": (r.get("end") or "")[:10] or None, "map": r.get("map")}

    print("Requête Wikidata (libellés, coordonnées)…")
    labels: dict[str, dict] = defaultdict(dict)
    for r in sparql(LABELS_QUERY):
        labels[r["x"]][r["lang"]] = r["l"]
    def lab(u):
        ls = labels.get(u, {}) if u else {}
        return next((ls[k] for k in ("fr", "mul", "en", "nl", "de", "it", "es") if k in ls), None)
    coords = {}
    for r in sparql(COORDS_QUERY):
        coords.setdefault(r["x"], r["c"])

    print("Requête Wikidata (étapes)…")
    stages = defaultdict(dict)
    for r in sparql(STAGES_QUERY):
        ed = editions.get(r["ed"])
        if not ed:
            continue
        st = stages[r["ed"]].setdefault(r["stage"], {
            "id": stage_id(r.get("ord"), lab(r["stage"]) or ""),
            "wikidata": qid(r["stage"]),
            "date": (r.get("sdate") or "")[:10] or None,
            "type": "road",
            "distance_km": float(r["dist"]) if r.get("dist") else None,
            "start": None, "finish": None,
        })
        if st["start"] is None and r.get("sp"):
            st["start"] = place(r["sp"], lab(r["sp"]), coords.get(r["sp"]))
        if st["finish"] is None and r.get("dp"):
            st["finish"] = place(r["dp"], lab(r["dp"]), coords.get(r["dp"]))
        t = stage_type(lab(r.get("type")))
        if t != "road":
            st["type"] = t

    corr = load_yaml(DATA / "corrections.yaml") or {}
    for by_ed in stages.values():
        for st in by_ed.values():
            for k in ("start", "finish"):
                if st[k] and st[k]["wikidata"] in (corr.get("places") or {}):
                    st[k] = dict(corr["places"][st[k]["wikidata"]])
            st.update((corr.get("stages") or {}).get(st["wikidata"], {}))

    for ed_uri, ed in sorted(editions.items(), key=lambda kv: kv[1]["year"]):
        y = ed["year"]
        if years and y not in years:
            continue
        # Wikidata rattache parfois aux éditions des éléments qui ne sont pas des étapes
        new_stages = sorted((s for s in stages.get(ed_uri, {}).values()
                             if s["start"] or s["finish"] or s["date"]), key=sort_key)
        if not new_stages:
            continue
        for s in new_stages:
            if s["distance_km"] is not None and s["distance_km"] == int(s["distance_km"]):
                s["distance_km"] = int(s["distance_km"])
        path = edition_path(y)
        if path.exists():
            doc = load_yaml(path)
        else:
            doc = {"year": y, "wikidata": qid(ed_uri), "start_date": ed["start"], "end_date": ed["end"],
                   "sources": [{"id": "wd", "title": "Wikidata", "url": f"https://www.wikidata.org/wiki/{qid(ed_uri)}"}],
                   "stages": []}
        doc["start_date"] = doc.get("start_date") or ed["start"]
        doc["end_date"] = doc.get("end_date") or ed["end"]
        valid = {s["wikidata"] for s in new_stages}
        existing = {s.get("wikidata") or s["id"]: s for s in doc.get("stages", [])
                    if not s.get("wikidata") or s["wikidata"] in valid or s.get("locked")}
        merged = []
        for s in new_stages:
            old = existing.pop(s["wikidata"], None)
            if old is None:
                s["precision"] = 0
                merged.append(s)
                continue
            if not old.get("locked"):
                for k in ("id", "date", "type", "distance_km", "start", "finish"):
                    if s.get(k) is not None:
                        old[k] = s[k]
            merged.append(old)
        merged.extend(existing.values())  # étapes ajoutées à la main
        merged.sort(key=sort_key)
        doc["stages"] = merged
        dump_yaml(doc, path)
        missing = sum(1 for s in merged for k in ("start", "finish") if not s.get(k) or s[k].get("lat") is None)
        print(f"{y}: {len(merged)} étapes{f', {missing} extrémités sans coordonnées' if missing else ''}")


if __name__ == "__main__":
    main({int(a) for a in sys.argv[1:]})
