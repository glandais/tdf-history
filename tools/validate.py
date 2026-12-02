#!/usr/bin/env python3
"""Contrôle qualité des données.

Usage : python tools/validate.py [--warnings] [année ...]

Erreurs (code de sortie 1) : champ obligatoire manquant, identifiant dupliqué, coordonnées
hors d'Europe, source citée mais non déclarée, tracé GeoJSON illisible.
Avertissements (--warnings) : extrémité sans coordonnées, distance à vol d'oiseau supérieure
à la distance officielle (coordonnées probablement fausses), tracé beaucoup plus long/court
que la distance officielle.
"""
from __future__ import annotations

import json
import sys

from build import haversine, line_length, load_track, pt
from common import TRACKS, iter_editions

BBOX = (34.0, -11.0, 60.0, 20.0)  # lat min, lon min, lat max, lon max
PRECISIONS = {0, 1, 2, 3}
TYPES = {"road", "itt", "ttt", "prologue"}


def main(argv):
    show_warn = "--warnings" in argv
    years = {int(a) for a in argv if a.isdigit()}
    errors, warnings = [], []
    n_stages = 0
    for path, ed in iter_editions():
        y = ed.get("year")
        if years and y not in years:
            continue
        where = path.name
        if y is None or str(y) != path.stem:
            errors.append(f"{where}: année absente ou différente du nom de fichier")
        src_ids = {s.get("id") for s in ed.get("sources", [])}
        for s in ed.get("sources", []):
            if not s.get("id") or not s.get("title"):
                errors.append(f"{where}: source sans id ou titre : {s}")
        seen = set()
        for s in ed.get("stages", []):
            n_stages += 1
            sid = str(s.get("id"))
            w = f"{y} étape {sid}"
            if sid in seen:
                errors.append(f"{w}: identifiant dupliqué")
            seen.add(sid)
            if s.get("type", "road") not in TYPES:
                errors.append(f"{w}: type inconnu {s.get('type')}")
            if s.get("precision", 0) not in PRECISIONS:
                errors.append(f"{w}: précision invalide {s.get('precision')}")
            for k in s.get("sources") or []:
                if k not in src_ids:
                    errors.append(f"{w}: source « {k} » non déclarée dans l'édition")
            pts = [("départ", s.get("start")), ("arrivée", s.get("finish"))] + \
                  [(f"via {v.get('name')}", v) for v in s.get("via") or []]
            for label, p in pts:
                if not p:
                    warnings.append(f"{w}: {label} manquant")
                    continue
                if not p.get("name"):
                    errors.append(f"{w}: {label} sans nom")
                c = pt(p)
                if c is None and not p.get("unlocated"):
                    warnings.append(f"{w}: {label} ({p.get('name')}) sans coordonnées")
                elif c is not None and not (BBOX[0] <= c[1] <= BBOX[2] and BBOX[1] <= c[0] <= BBOX[3]):
                    errors.append(f"{w}: {label} ({p.get('name')}) hors zone : {c}")
            a, b, km = pt(s.get("start")), pt(s.get("finish")), s.get("distance_km")
            if a and b and km and haversine(a, b) > km * 1.05 + 2:
                warnings.append(f"{w}: {haversine(a, b):.0f} km à vol d'oiseau pour {km} km officiels "
                                f"({s['start']['name']} → {s['finish']['name']})")
            try:
                track, _ = load_track(y, sid)
            except (json.JSONDecodeError, KeyError) as e:
                errors.append(f"{w}: tracé illisible ({e})")
                track = None
            if track and km:
                ratio = line_length(track) / km
                if not 0.85 <= ratio <= 1.15:
                    warnings.append(f"{w}: tracé de {line_length(track):.0f} km pour {km} km officiels")
            elif s.get("via") and km:
                coords = [c for c in [a] + [pt(v) for v in s["via"]] + [b] if c]
                if line_length(coords) > km * 1.1:
                    warnings.append(f"{w}: points de passage plus longs ({line_length(coords):.0f} km) que "
                                    f"la distance officielle ({km} km) — ordre ou géocodage suspect")
        if TRACKS.joinpath(str(y)).exists():
            for f in TRACKS.joinpath(str(y)).glob("*.geojson"):
                if f.stem not in seen:
                    errors.append(f"{y}: tracé orphelin {f.name}")

    if show_warn:
        for m in warnings:
            print("AVERTISSEMENT", m)
    for m in errors:
        print("ERREUR", m)
    print(f"{n_stages} étapes contrôlées : {len(errors)} erreur(s), {len(warnings)} avertissement(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
