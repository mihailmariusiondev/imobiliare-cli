"""Local SQLite snapshots, isolated by canonical search and active filters."""
import json
import sqlite3
from contextlib import closing

from .client import Failure, path_at


def history_path():
    return path_at("XDG_DATA_HOME", ".local/share") / "history.sqlite3"


def scope_key(url, filters):
    return json.dumps([url, filters], sort_keys=True, separators=(",", ":"))


def save_snapshot(path, scope, started, ended, items):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY, scope TEXT NOT NULL, started TEXT NOT NULL, observed TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS snapshot_scope ON snapshots(scope, id)")
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
            snapshot_id INTEGER NOT NULL REFERENCES snapshots(id), listing_id TEXT NOT NULL,
            row TEXT NOT NULL, PRIMARY KEY (snapshot_id, listing_id))""")
        last = db.execute("SELECT observed FROM snapshots WHERE scope=? ORDER BY id DESC LIMIT 1", (scope,)).fetchone()
        if last and last[0] >= started:
            raise Failure(1, "overlapping_snapshot", "A snapshot for this search completed after this one started", True)
        snapshot = db.execute("INSERT INTO snapshots(scope, started, observed) VALUES (?, ?, ?)",
                              (scope, started, ended)).lastrowid
        db.executemany("INSERT INTO observations VALUES (?, ?, ?)",
                       [(snapshot, row["id"], json.dumps(row, ensure_ascii=False)) for row in items])
    return snapshot


def connect_readonly(path):
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)


def observations(path, listing_id):
    if not path.exists():
        return []
    with closing(connect_readonly(path)) as db:
        rows = db.execute("""SELECT s.id, s.observed, o.row FROM observations AS o
            JOIN snapshots AS s ON s.id=o.snapshot_id WHERE o.listing_id=? ORDER BY s.id""", (listing_id,))
        return [{"snapshot_id": snapshot, "observed_utc": utc, **json.loads(row)} for snapshot, utc, row in rows]


def compare(path, scope):
    if not path.exists():
        return None
    with closing(connect_readonly(path)) as db:
        db.execute("BEGIN")
        snapshots = db.execute("SELECT id, observed FROM snapshots WHERE scope=? ORDER BY id DESC LIMIT 2",
                               (scope,)).fetchall()
        if len(snapshots) < 2:
            return None
        current, previous = snapshots
        new, old = [{listing_id: json.loads(payload) for listing_id, payload in db.execute(
            "SELECT listing_id, row FROM observations WHERE snapshot_id=?", (snapshot,))}
            for snapshot, _ in snapshots]
    changes = []
    for listing_id in sorted(old.keys() | new.keys()):
        before, after = old.get(listing_id), new.get(listing_id)
        if before is None:
            kind = "new"
        elif after is None:
            kind = "removed"
        elif before["price"] is not None and before["currency"] and after["price"] is not None and after["currency"] and (
            (before["price"], before["currency"].upper()) != (after["price"], after["currency"].upper())
            or len({before.get("price_period"), after.get("price_period")} - {None}) > 1  # None: older snapshots did not record it
        ):
            kind = "repriced"
        else:
            continue
        source = after if after is not None else old[listing_id]
        changes.append({"id": listing_id, "change": kind, "source_url": source["source_url"],
                        "retrieved_utc": source["retrieved_utc"], "before": before, "after": after})
    return {"current_snapshot": current[0], "current_observed_utc": current[1],
            "previous_snapshot": previous[0], "previous_observed_utc": previous[1],
            "items": changes}
