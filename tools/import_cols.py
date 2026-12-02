#!/usr/bin/env python3
"""Ajoute les cols franchis, étape par étape, comme points de passage (1947 → 2020).

Usage : python tools/import_cols.py [année ...]

Sources :
- ledicodutour.com « Les cols du Tour de France AAAA » : liste ordonnée des difficultés de chaque
  étape, avec département et altitude (d'après touratlas.nl et Miroir Sprint) ;
- touratlas.nl (Jan Dorrestijn) : coordonnées des cols franchis chaque année.
Les cols non localisés dans touratlas reçoivent une requête `q` (nom + département) pour geocode.py.

N'agit que sur les étapes sans points de passage (les itinéraires détaillés ne sont pas touchés).
"""
from __future__ import annotations

import html
import re
import sys
import unicodedata

from common import CACHE, dump_yaml, edition_path, http_get, load_yaml
from geocode import plausible, prune

DICO = "https://www.ledicodutour.com/cols/cols_par_annees/cols_{year}.html"
ATLAS = "https://www.touratlas.nl/verzamelkaarten/plaatsen-per-jaar-interactief"
SOURCES = [
    {"id": "dico", "title": "Le dico du Tour — les cols du Tour de France {year}", "url": DICO},
    {"id": "atlas", "title": "Tour Atlas (Jan Dorrestijn) — cols franchis par année", "url": ATLAS},
]


def fetch(url, name):
    p = CACHE / "pages" / name
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(http_get(url, min_interval=1.5))
    return p.read_text(encoding="utf-8", errors="replace")


def norm(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"\b(col|cote|montee|mont|port|pas|cormet|puy|pic|colle|passo|alto|de|du|des|la|le|les|l|d)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def load_atlas():
    raw = fetch(ATLAS, "touratlas.html")
    m = re.search(r"const csvData = `(.*?)`", raw, re.S)
    out = {}
    for line in m.group(1).strip().split("\n")[1:]:
        parts = line.replace("\\t", "\t").split("\t")
        if len(parts) < 4:
            continue
        name, year, lon, lat = parts[:4]
        out.setdefault(norm(name), []).append((int(year), float(lat), float(lon), name))
    return out


COL_RE = re.compile(r"\((\d[\d .]*)\s*m\)")
DEPT_RE = re.compile(r"([A-ZÉ][\w'’ .-]+?)\s*\((\d{2}|2A|2B)\)")
PREFIX = re.compile(r"^(?:(?:Hors GPM|Hors cat[ée]gorie|Italie|Suisse|Espagne|Andorre|Belgique|Allemagne|"
                    r"(?:ascension|mont[ée]e) de [\d,.]+ km [àa] [\d,.]+ ?%)\s*)+", re.I)
BOUNDARY = re.compile(r"(\(\w{2,3}\)|\bm\)|Cat\.\s*\S+|H\.?C\.?|étape|© Société du Tour de France)")


def parse_dico(year):
    raw = fetch(DICO.format(year=year), f"dico_{year}.html")
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)))
    stages = {}
    chunks = re.split(r"\bEtape\s+(\d+)\s*([a-cA-C])?\b", text)
    for i in range(1, len(chunks) - 2, 3):
        sid = chunks[i] + (chunks[i + 1] or "").lower()
        body = chunks[i + 2]
        body = re.split(r"\b(?:Lundi|Mardi|Mercredi|Jeudi|Vendredi|Samedi|Dimanche)\s+\d", body)[0]
        cols, pos, dept = [], 0, None
        for m in COL_RE.finditer(body):
            before = body[pos:m.start()]
            for d in DEPT_RE.finditer(before):
                dept = d.group(1).strip()
            cut = list(BOUNDARY.finditer(before))
            name = before[cut[-1].end():] if cut else before
            name = name.strip(" -/,")
            if dept and name.startswith(dept):
                name = name[len(dept):].strip(" -/")
            name = PREFIX.sub("", name).strip(" -/,")
            name = re.sub(r"(\w) (s)$", r"\1\2", name)  # « Cauteret s »
            if name and len(name) < 60 and re.search(r"[A-Za-zÀ-ÿ]{3}", name) and not name.lower().startswith("les difficult"):
                cols.append({"name": " ".join(name.split()), "alt": int(re.sub(r"\D", "", m.group(1))), "dept": dept})
            pos = m.end()
        if cols:
            stages[sid] = cols
    return stages


def locate(col, year, atlas):
    cands = atlas.get(norm(col["name"]), [])
    if not cands:
        return None
    return min(cands, key=lambda c: abs(c[0] - year))


def main(argv):
    years = [int(a) for a in argv if a.isdigit()] or list(range(1947, 2021))
    force = "--force" in argv
    atlas = load_atlas()
    for year in years:
        path = edition_path(year)
        if not path.exists():
            continue
        try:
            parsed = parse_dico(year)
        except Exception as e:  # noqa: BLE001
            print(f"{year} : page indisponible ({e})")
            continue
        ed = load_yaml(path)
        ids = {s["id"] for s in ed["stages"]}
        n_st = n_cols = n_loc = 0
        for sid, cols in parsed.items():
            target = sid if sid in ids else (sid + "a" if sid + "a" in ids and sid + "b" not in parsed else None)
            if target is None and sid + "b" in ids:
                target = sid + "b"  # demi-étape de montagne : en général la seconde
            st = next((s for s in ed["stages"] if s["id"] == target), None)
            if st is None:
                continue
            if st.get("via") and not (force and all(v.get("src") in ("dico", "atlas") for v in st["via"])):
                continue
            via = []
            for c in cols:
                p = {"name": c["name"], "kind": "col", "src": "dico"}
                hit = locate(c, year, atlas)
                if hit and not plausible(st, hit[1], hit[2]):
                    hit = None  # homonyme probable : trop loin du trajet
                if hit:
                    p["lat"], p["lon"] = round(hit[1], 5), round(hit[2], 5)
                    n_loc += 1
                else:
                    p["q"] = c["name"] + (f", {c['dept']}" if c.get("dept") else "")
                via.append(p)
            fin = st.get("finish") or {}
            if via and fin.get("lat") is not None and via[-1].get("lat") is not None and \
                    abs(via[-1]["lat"] - fin["lat"]) < 0.02 and abs(via[-1]["lon"] - fin["lon"]) < 0.02:
                via.pop()  # arrivée au sommet : déjà l'arrivée
            if not via:
                continue
            st["via"] = via
            prune(st)
            st["sources"] = sorted(set(st.get("sources") or []) | {"dico", "atlas"})
            st["precision"] = max(st.get("precision", 0), 1)
            n_st += 1
            n_cols += len(via)
        if n_st:
            have = {s["id"] for s in ed["sources"]}
            for s in SOURCES:
                if s["id"] not in have:
                    ed["sources"].append({k: v.format(year=year) for k, v in s.items()})
            dump_yaml(ed, path)
        print(f"{year} : {n_st} étapes, {n_cols} cols ({n_loc} localisés par Tour Atlas)")


if __name__ == "__main__" and "--early" not in sys.argv and "--fix-cols" not in sys.argv:
    main(sys.argv[1:])


def seg_dist(p, a, b):
    """Distance (km, approx. plane) du point p au segment [a, b], et position relative t ∈ [0, 1]."""
    import math
    k = math.cos(math.radians((a[1] + b[1]) / 2))
    ax, ay, bx, by, px, py = a[0] * k, a[1], b[0] * k, b[1], p[0] * k, p[1]
    dx, dy = bx - ax, by - ay
    n = dx * dx + dy * dy
    t = 0 if n == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / n))
    return math.hypot(px - ax - t * dx, py - ay - t * dy) * 111.0, t


def cheapest_insertion(a, b, pts):
    """Ordonne des points entre a et b par insertion au moindre coût (chemin le plus court)."""
    from build import haversine
    path = [a, b]
    for p in sorted(pts, key=lambda p: -min(haversine(p[1], a), haversine(p[1], b))):
        best = None
        for i in range(len(path) - 1):
            u, v = path[i] if i == 0 else path[i][1], path[i + 1] if i + 1 == len(path) - 1 else path[i + 1][1]
            cost = haversine(u, p[1]) + haversine(p[1], v) - haversine(u, v)
            if best is None or cost < best[0]:
                best = (cost, i + 1)
        path.insert(best[1], p)
    return path[1:-1]


def assign_early(years):
    """1903-1946 : pas de liste par étape. Chaque col de l'année est attribué à l'étape pour laquelle
    le détour qu'il impose consomme la plus faible part du « budget de détour » (distance officielle
    moins distance à vol d'oiseau). Attribution déduite, signalée dans la note."""
    from build import haversine
    atlas = load_atlas()
    by_year = {}
    for cands in atlas.values():
        for y, lat, lon, name in cands:
            by_year.setdefault(y, []).append((name, lat, lon))
    for year in years:
        path = edition_path(year)
        if not path.exists() or year not in by_year:
            continue
        ed = load_yaml(path)
        stages = [s for s in ed["stages"] if s.get("type") == "road" and s.get("distance_km")
                  and (not s.get("via") or all(v.get("src") == "atlas" for v in s["via"]))
                  and all((s.get(k) or {}).get("lat") is not None for k in ("start", "finish"))]
        found, skipped = {}, []
        for name, lat, lon in by_year[year]:
            c = [lon, lat]
            scores = []
            for s in stages:
                a, b = [s["start"]["lon"], s["start"]["lat"]], [s["finish"]["lon"], s["finish"]["lat"]]
                direct = haversine(a, b)
                budget = s["distance_km"] - direct
                if budget <= 0:
                    continue
                scores.append(((haversine(a, c) + haversine(c, b) - direct) / budget, s["id"]))
            scores.sort()
            # Cas net seulement : le col n'est attribué que si une étape se détache clairement
            if scores and scores[0][0] <= 0.9 and (len(scores) == 1 or scores[1][0] >= 2 * scores[0][0] + 0.05):
                found.setdefault(scores[0][1], []).append((name, c))
            elif scores and scores[0][0] <= 0.9:
                skipped.append(name)
        n = 0
        for s in stages:
            s.pop("via", None) if s["id"] not in found else None
            if s["id"] not in found:
                continue
            a, b = [s["start"]["lon"], s["start"]["lat"]], [s["finish"]["lon"], s["finish"]["lat"]]
            cols = cheapest_insertion(a, b, found[s["id"]])
            s["via"] = [{"name": name, "kind": "col", "src": "atlas", "lat": round(c[1], 5), "lon": round(c[0], 5)}
                        for name, c in cols]
            s["sources"] = sorted(set(s.get("sources") or []) | {"atlas"})
            s["precision"] = max(s.get("precision", 0), 1)
            s["note"] = ("Cols franchis cette année-là (Tour Atlas), attribués à l'étape d'après la géographie et la "
                         "distance de l'étape, puis ordonnés au plus court : à confirmer par une source d'époque.")
            n += 1
        if n:
            if not any(x["id"] == "atlas" for x in ed["sources"]):
                ed["sources"].append(dict(SOURCES[1]))
            dump_yaml(ed, path)
        print(f"{year} : {n} étapes reçoivent des cols ({sum(len(v) for v in found.values())} cols)"
              + (f", ambigus écartés : {', '.join(skipped)}" if skipped else ""))


if __name__ == "__main__" and "--early" in sys.argv:
    assign_early([int(a) for a in sys.argv[1:] if a.isdigit()] or range(1904, 1947))


def fix_col_coords(years):
    """Recale les cols des itinéraires (géocodés par Nominatim) sur les coordonnées Tour Atlas."""
    from build import haversine
    atlas = load_atlas()
    for year in years:
        path = edition_path(year)
        if not path.exists():
            continue
        ed = load_yaml(path)
        n = 0
        for st in ed["stages"]:
            for v in st.get("via") or []:
                if v.get("kind") != "col" or v.get("src") == "atlas":
                    continue
                hit = locate(v, year, atlas)
                if not hit or not plausible(st, hit[1], hit[2]):
                    continue
                if v.get("lat") is None or haversine([v["lon"], v["lat"]], [hit[2], hit[1]]) > 1.0:
                    v["lat"], v["lon"] = round(hit[1], 5), round(hit[2], 5)
                    for k in ("q", "unlocated", "route_excluded"):
                        v.pop(k, None)
                    n += 1
        if n:
            dump_yaml(ed, path)
        print(f"{year} : {n} cols recalés sur Tour Atlas")


if __name__ == "__main__" and "--fix-cols" in sys.argv:
    fix_col_coords([int(a) for a in sys.argv[1:] if a.isdigit()] or range(1947, 2021))
