"""Utilitaires partagés : chemins, lecture/écriture YAML, requêtes HTTP polies."""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
EDITIONS = DATA / "editions"
TRACKS = DATA / "tracks"
CACHE = ROOT / ".cache"

USER_AGENT = "tdf-history-map/0.1 (open data cartography project)"


# --- YAML ------------------------------------------------------------------

class _Dumper(yaml.SafeDumper):
    pass


def _repr_flow_dict(dumper, data):
    # Les points (nom + coordonnées) restent sur une seule ligne : lisible et diff-friendly.
    if set(data) <= {"name", "lat", "lon", "wikidata", "kind", "src", "note", "approx", "km", "q", "unlocated", "route_excluded"} and "name" in data:
        return dumper.represent_mapping("tag:yaml.org,2002:map", data, flow_style=True)
    return dumper.represent_mapping("tag:yaml.org,2002:map", data)


_Dumper.add_representer(dict, _repr_flow_dict)


def load_yaml(path: Path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def dump_yaml(obj, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(obj, f, Dumper=_Dumper, allow_unicode=True, sort_keys=False, width=120)


def edition_path(year: int) -> Path:
    return EDITIONS / f"{year}.yaml"


def iter_editions():
    for p in sorted(EDITIONS.glob("*.yaml")):
        yield p, load_yaml(p)


# --- HTTP --------------------------------------------------------------------

_last_call: dict[str, float] = {}


def http_get(url: str, params: dict | None = None, headers: dict | None = None,
             min_interval: float = 1.0, retries: int = 4) -> bytes:
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    host = urllib.parse.urlparse(url).netloc
    for attempt in range(retries):
        wait = _last_call.get(host, 0) + min_interval - time.time()
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                _last_call[host] = time.time()
                return r.read()
        except Exception as e:  # noqa: BLE001
            _last_call[host] = time.time()
            if attempt == retries - 1:
                raise
            code = getattr(e, "code", None)
            time.sleep(65 if code == 429 else 5 * (attempt + 1))
            print(f"  retry {url[:80]}… ({e})")
    raise RuntimeError("unreachable")


SPARQL_PREFIXES = """
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
"""

# Le miroir QLever sert le même graphe que query.wikidata.org, sans le service de libellés
# (on utilise rdfs:label) et sans les limitations de débit de WDQS.
SPARQL_ENDPOINT = "https://qlever.dev/api/wikidata"


def sparql(query: str) -> list[dict]:
    raw = http_get(SPARQL_ENDPOINT, {"query": SPARQL_PREFIXES + query},
                   headers={"Accept": "application/sparql-results+json"}, min_interval=2.0)
    rows = json.loads(raw, strict=False)["results"]["bindings"]
    return [{k: v["value"] for k, v in row.items()} for row in rows]


def qid(uri: str | None) -> str | None:
    return uri.rsplit("/", 1)[-1] if uri else None
