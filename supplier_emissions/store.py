import json
import sqlite3
from dataclasses import asdict

from .models import SupplierInput


class ResultStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS results(
            supplier_id TEXT PRIMARY KEY, payload TEXT, tier TEXT, total_t REAL, boundary TEXT,
            isic TEXT, country TEXT, size_tier TEXT, revenue_usd REAL, overall_conf REAL,
            last_checked TEXT, next_check TEXT);
        CREATE TABLE IF NOT EXISTS history(
            supplier_id TEXT, changed_at TEXT, old_tier TEXT, new_tier TEXT, old_total REAL, new_total REAL);
        """)

    def upsert(self, r):
        sid = r.supplier.supplier_id
        e = r.estimate
        tier, total = (e.tier.value, e.total_t) if e else (None, None)
        old = self.db.execute("SELECT tier, total_t FROM results WHERE supplier_id=?", (sid,)).fetchone()
        if old and old[0] != tier:
            self.db.execute("INSERT INTO history VALUES (?,?,?,?,?,?)", (sid, r.last_checked, old[0], tier, old[1], total))
        self.db.execute("INSERT OR REPLACE INTO results VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
            sid, json.dumps(asdict(r), default=str), tier, total, e.boundary if e else None,
            r.industry.isic if r.industry else None, (r.tags.country or "").upper(), r.tags.size_tier,
            (e.revenue_usd if e and e.revenue_usd else r.financials.revenue_usd), r.overall_confidence, r.last_checked, r.next_check))
        self.db.commit()

    def due(self, now_iso) -> list[SupplierInput]:
        rows = self.db.execute("SELECT payload FROM results WHERE next_check <= ?", (now_iso,)).fetchall()
        return [SupplierInput(**json.loads(p)["supplier"]) for (p,) in rows]

    def peer_rows(self, exclude_ids):
        rows = self.db.execute(
            "SELECT supplier_id, isic, country, size_tier, revenue_usd, total_t FROM results "
            "WHERE tier='T1_reported' AND boundary='scope1_2'").fetchall()
        return [row[1:] for row in rows if row[0] not in exclude_ids]