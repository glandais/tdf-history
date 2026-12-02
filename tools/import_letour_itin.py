#!/usr/bin/env python3
"""Importe les itinéraires horaires officiels (letour.fr, copies archivées par la Wayback Machine).

Usage : python tools/import_letour_itin.py [--dir .cache/letour_itin] [année ...]

Les pages brutes sont attendues dans <dir>/<année>_<étape>.html, avec un index.tsv
(année, étape, url d'origine, horodatage Wayback…). Seuls les lieux et kilométrages sont
retenus (les horaires de passage sont hors périmètre).

Chaque lieu est localisé dans le gazetier des communes françaises (Wikidata, code INSEE →
département) ; les lieux hors de France et les cols reçoivent une requête `q` pour geocode.py.
Contrôle : un point est écarté si sa distance à vol d'oiseau au point gardé précédent dépasse
l'écart de kilométrage annoncé (géocodage incohérent).
"""
from __future__ import annotations

import argparse
import csv
import html
import re
import unicodedata
from pathlib import Path

from build import haversine
from common import CACHE, ROOT, dump_yaml, edition_path, load_yaml

GAZ = CACHE / "communes_fr.tsv"
MIN_STEP_KM = 3.0
COUNTRIES = {"FRANCE", "ITALIE", "SUISSE", "ESPAGNE", "BELGIQUE", "ALLEMAGNE", "LUXEMBOURG", "PAYS-BAS",
             "ANDORRE", "MONACO", "ROYAUME-UNI", "ANGLETERRE", "IRLANDE", "DANEMARK", "PRINCIPAUTE D'ANDORRE"}
SKIP = re.compile(r"^(carrefour|passage|rond[- ]point|giratoire|pont\b|embranchement|bifurcation|ravitaillement|"
                  r"zone|sprint|bonification|limite|fin de|d[ée]but|km|route|av\.|avenue|rue|bd|boulevard|"
                  r"ex\.?$|d\.\s?\d|place|quai|chemin|tunnel|barrage|gare|lieu-dit|usine|station|stade|a[ée]rodrome|a[ée]roport|camping|h[ôo]pital|z\.?[ai]\.?\b|parking|p[ée]age|douane|fronti[èe]re)", re.I)
ROAD = r"(?:R?[DNA]|RD|RN|CD|SS|SP|SR|C|V|GR|N°)\s?\.?\s?\d+[a-zA-Z]?(?:\s?[a-z])?"
ROAD_RE = re.compile(rf"\(?\s*{ROAD}(?:\s*[-/]\s*{ROAD})*\s*\)?\s*$")
ROAD_PAREN = re.compile(rf"\(\s*{ROAD}(?:\s*[-/]\s*{ROAD})*\s*\)")
TAGS = re.compile(r"(D[ée]part (fictif|r[ée]el)|Arriv[ée]e|\((pr[èe]s|entr[ée]e|sortie|centre|ville|nord|sud|est|ouest)\))", re.I)


def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\bste?\b\.?", lambda m: "sainte" if m.group(0).startswith("ste") else "saint", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def load_gazetteer():
    gaz = {}
    with open(GAZ, encoding="utf-8") as f:
        next(f)
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 4:
                continue
            insee = parts[1].strip('"')
            m = re.match(r"POINT\(([-\d.]+) ([-\d.]+)\)", parts[2])
            label = re.sub(r'"@fr$', "", parts[3]).strip('"')
            if not m:
                continue
            dept = insee[:3] if insee.startswith("97") else insee[:2]
            gaz.setdefault(norm(label), []).append((dept, float(m.group(2)), float(m.group(1)), label))
    return gaz


def cells_of(row):
    return [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", c)).split())
            for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S | re.I)]


def to_float(c):
    c = c.replace(",", ".").strip()
    return float(c) if re.fullmatch(r"\d+(\.\d+)?", c) else None


def parse_page(raw: bytes):
    try:
        t = raw.decode("utf-8")
    except UnicodeDecodeError:
        t = raw.decode("latin-1")
    # Pages doublement encodées (UTF-8 relu en Latin-1), parfois en partie seulement
    def unmojibake(m):
        try:
            return m.group(0).encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return m.group(0)
    t = re.sub(r"[\xc2-\xf4][\x80-\xbf]+", unmojibake, t)
    rows = []
    dept, country = None, "FRANCE"
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S | re.I):
        cells = cells_of(r)
        # Le nom du lieu est la première cellule non numérique (selon les années, les
        # kilométrages sont avant ou après lui)
        texts = [c for c in cells if c and to_float(c) is None and not re.fullmatch(r"\d{1,2}[:h]\d{2}", c)
                 and not ROAD_RE.fullmatch(c) and not re.fullmatch(r"(Ex\.?|Sprint \w|Ravitaillement|H\.?C\.?|[1-4](e|è|ème)? ?cat\.?)", c, re.I)]
        if not texts:
            continue
        first = texts[0]
        if re.match(r"(de l.arriv|du d[ée]part|itin[ée]raire|kilom|caravane)", first, re.I):
            continue  # en-tête
        m = re.match(r"^-\s*(.+?)\s*(?:\((\w{2,3})\))?\s*-$", first)
        if m:
            dept = m.group(2) or m.group(1)
            continue
        if first.upper() in COUNTRIES and len(texts) == 1:
            country, dept = first.upper(), None
            continue
        nums = [to_float(c) for c in cells]
        nums = [n for n in nums if n is not None]
        if len(nums) < 2:
            continue
        to_finish, from_start = nums[0], nums[1]
        rest = " ".join(texts[1:])
        kind = "col" if re.search(r"\b(H\.?C\.?|[1-4](e|è|ème)?\s*cat|cat\.?\s*[1-4])\b", rest, re.I) or \
            re.match(r"(col|c[ôo]te|mont[ée]e|port|cormet|pas|puy|alto|passo)\b", first, re.I) else "town"
        rows.append({"raw": first, "km": from_start, "to_finish": to_finish, "dept": dept,
                     "country": country, "kind": kind})
    return rows


def clean(raw):
    s = TAGS.sub("", raw)
    s = ROAD_PAREN.sub("", s)
    for _ in range(3):
        s = ROAD_RE.sub("", s).strip(" -,")
    s = re.sub(r"\s+", " ", s).strip(" -,")
    hamlet, commune = s, None
    m = re.match(r"^(.*?)\s*\(([^()]+)\)$", s)
    if m:
        hamlet, commune = m.group(1).strip(), m.group(2).strip()
    return s, hamlet, commune


def pretty(s):
    return s if not s.isupper() else "-".join(w.capitalize() if w not in ("SUR", "LES", "LE", "LA", "DE", "DU", "DES", "EN", "SOUS", "LÈS", "LÉS", "AUX", "AU")
                                             else w.lower() for w in s.split("-")).replace(" ", " ")


def title_case(s):
    out = []
    for w in s.split(" "):
        pre = "(" if w.startswith("(") else ""
        w = w[len(pre):]
        t = pretty(w)
        out.append(pre + (t[:1].upper() + t[1:] if pre else t))
    r = " ".join(out)
    return r[:1].upper() + r[1:]


def locate(name, dept, gaz, prev):
    cands = gaz.get(norm(name), [])
    if dept:
        same = [c for c in cands if c[0] == str(dept)]
        cands = same or ([] if re.fullmatch(r"\d\w|\d{2,3}", str(dept)) else cands)
    if not cands:
        return None
    if prev:
        return min(cands, key=lambda c: haversine([c[2], c[1]], prev))
    return cands[0]


def build_via(rows, gaz, start, finish):
    via, prev_pt, prev_km, last_kept_km = [], None, 0.0, -99.0
    slack = 12.0  # zone neutralisée : le km 0 (départ réel) est à quelques km du départ fictif
    if start and start.get("lat") is not None:
        prev_pt = [start["lon"], start["lat"]]
    total = max((r["km"] for r in rows), default=0)
    for r in rows:
        if r["km"] <= 0.5 or r["km"] >= total - 0.5:
            continue  # départ / arrivée
        full, hamlet, commune = clean(r["raw"])
        if not full or SKIP.match(full) or SKIP.match(hamlet):
            continue
        is_col = r["kind"] == "col"
        if not is_col and r["km"] - last_kept_km < MIN_STEP_KM:
            continue
        name = title_case(re.sub(r"\s*\((pr[èe]s|entr[ée]e|sortie|centre)\)", "", full, flags=re.I))
        p = {"name": name, "km": r["km"], "src": None}
        if is_col:
            p["kind"] = "col"
        hit = None
        if r["country"] == "FRANCE" and not is_col:
            hit = locate(commune or hamlet, r["dept"], gaz, prev_pt) or (locate(hamlet, r["dept"], gaz, prev_pt) if commune else None)
        if hit:
            pt = [hit[2], hit[1]]
            if prev_pt and haversine(prev_pt, pt) > (r["km"] - prev_km) * 1.0 + 2.5 + slack:
                continue  # incohérent avec le kilométrage : homonyme probable
            slack = 0.0
            p["lat"], p["lon"] = round(hit[1], 5), round(hit[2], 5)
            if not commune and norm(hit[3]) == norm(hamlet):
                p["name"] = hit[3]  # graphie officielle (accents, casse)
            if commune:
                p["approx"] = True  # centre de la commune, pas le hameau
            prev_pt, prev_km = pt, r["km"]
        else:
            where = r["dept"] if r["dept"] and not re.fullmatch(r"\d\w|\d{2,3}", str(r["dept"])) else None
            q = title_case(hamlet) + (f", {title_case(commune)}" if commune else "")
            p["q"] = q + (f", {title_case(where)}" if where else "")
            if not is_col and r["country"] == "FRANCE":
                if r["km"] - last_kept_km < 6:
                    continue  # lieu-dit introuvable dans le gazetier ; Nominatim seulement pour combler un trou
                p["q"] = title_case(hamlet) + (f", {title_case(commune)}" if commune else "") + ", France"
        via.append(p)
        last_kept_km = r["km"]
    return via


def load_index(d: Path):
    idx = {}
    p = d / "index.tsv"
    if p.exists():
        with open(p, encoding="utf-8") as f:
            for row in csv.reader(f, delimiter="\t"):
                if row and row[0].isdigit():
                    idx[(int(row[0]), row[1])] = row
    return idx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT / ".cache" / "letour_itin"))
    ap.add_argument("years", nargs="*", type=int)
    a = ap.parse_args()
    d = Path(a.dir)
    gaz = load_gazetteer()
    idx = load_index(d)
    files = sorted(d.glob("*_*.html"))
    by_year = {}
    for f in files:
        y, _, sid = f.stem.partition("_")
        if y.isdigit() and (not a.years or int(y) in a.years):
            by_year.setdefault(int(y), []).append((sid, f))
    for year, items in sorted(by_year.items()):
        path = edition_path(year)
        if not path.exists():
            continue
        ed = load_yaml(path)
        src_id = "itin"
        n = 0
        for sid, f in items:
            st = next((s for s in ed["stages"] if s["id"] == sid.lower()), None)
            if st is None or st.get("precision", 0) >= 3:
                continue
            rows = parse_page(f.read_bytes())
            via = build_via(rows, gaz, st.get("start"), st.get("finish"))
            if len(via) < 3:
                print(f"{year}/{sid} : itinéraire inexploitable ({len(rows)} lignes)")
                continue
            for p in via:
                p["src"] = src_id
            # Conserver les cols déjà connus (autre source) absents de l'itinéraire
            known = {norm(p["name"]) for p in via}
            extra = [c for c in st.get("via") or [] if c.get("kind") == "col" and norm(c["name"]) not in known]
            st["via"] = via
            if extra:
                st["note"] = (st.get("note") or "") + " Cols non repris de l'itinéraire : " + \
                    ", ".join(c["name"] for c in extra) + "."
            st["sources"] = sorted(set(st.get("sources") or []) | {src_id})
            st["precision"] = 1
            n += 1
            meta = idx.get((year, sid))
            print(f"{year}/{sid} : {len(rows)} lignes → {len(via)} points")
        if n:
            if not any(s["id"] == src_id for s in ed["sources"]):
                url = None
                meta = next((idx[k] for k in idx if k[0] == year), None)
                if meta and len(meta) > 3:
                    url = f"https://web.archive.org/web/{meta[3]}/{meta[2]}"
                ed["sources"].append({"id": src_id, "title": f"Itinéraire horaire officiel {year} (letour.fr, archive Wayback Machine)",
                                      "url": url or "https://web.archive.org/web/*/letour.fr*"})
            dump_yaml(ed, path)


if __name__ == "__main__":
    main()
