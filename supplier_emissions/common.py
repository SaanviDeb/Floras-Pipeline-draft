import csv
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

from rapidfuzz import fuzz, process

try:
    from unidecode import unidecode
except ImportError:  # pragma: no cover
    def unidecode(s): return s

LEGAL_SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "llc",
    "llp", "lp", "plc", "gmbh", "ag", "kg", "sa", "sas", "sarl", "srl", "spa", "bv", "nv",
    "ab", "as", "asa", "oy", "oyj", "kk", "pty", "pte", "sdn", "bhd", "se", "sl", "ltda",
    "cv", "de", "the",
}


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def fnum(x):
    if x is None or str(x).strip() == "":
        return None
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return None


def normalize_name(name: str) -> str:
    s = unidecode(name or "").lower().replace("&", " and ")
    s = s.replace(".", "")                      # "S.A." -> "sa", "N.V." -> "nv"
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(t for t in s.split() if t not in LEGAL_SUFFIXES)


def domain_of(url: str | None) -> str | None:
    if not url:
        return None
    if "://" not in url:
        url = "http://" + url
    host = urlparse(url).netloc.lower().split(":")[0]
    return (host[4:] if host.startswith("www.") else host) or None


def name_similarity(a: str, b: str) -> float:
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    # token_set alone over-rewards subsets ("Acme" vs "Acme Steel Holdings"), so blend it in lightly.
    return (0.7 * fuzz.token_sort_ratio(na, nb) + 0.3 * fuzz.token_set_ratio(na, nb)) / 100


class NameIndex:
    """Index a dataset's rows by identifier columns and normalized names for entity lookup."""

    def __init__(self, rows: list[dict], name_cols: tuple, id_cols: tuple = ()):
        self.by_id, self.by_name = defaultdict(list), defaultdict(list)
        for r in rows:
            for c in id_cols:
                v = self._norm_id(c, r.get(c))
                if v:
                    self.by_id[(c, v)].append(r)
            for c in name_cols:
                n = normalize_name(r.get(c, ""))
                if n and r not in self.by_name[n]:
                    self.by_name[n].append(r)
        self.names = list(self.by_name)

    @staticmethod
    def _norm_id(col, v):
        if not v or not str(v).strip():
            return None
        v = str(v).strip().upper()
        return v.zfill(10) if col == "cik" else v

    def lookup(self, ids: dict, names: list[str], threshold: int = 92) -> list[dict]:
        for col, v in ids.items():
            key = (col, self._norm_id(col, v))
            if key[1] and key in self.by_id:
                return self.by_id[key]
        for name in names:
            n = normalize_name(name or "")
            if not n:
                continue
            if n in self.by_name:
                return self.by_name[n]
            hit = process.extractOne(n, self.names, scorer=fuzz.token_sort_ratio, score_cutoff=threshold)
            if hit:
                return self.by_name[hit[0]]
        return []