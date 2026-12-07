"""Local crash-safe journal for the synthetic pilot."""

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


JOURNAL = "checkpoint.sqlite3"


def _encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


class Checkpoint:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        with db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (
                    seq INTEGER PRIMARY KEY, complete INTEGER NOT NULL, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS diagnostics (seq INTEGER PRIMARY KEY, value TEXT NOT NULL);
            """)

    def get(self, key: str):
        row = self.db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, value) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, _encode(value)))

    def add_run(self, complete: bool, packet: dict, claims: list[dict], raw: dict) -> None:
        with self.db:
            self.db.execute("INSERT INTO runs (complete, value) VALUES (?, ?)",
                            (complete, _encode([packet, claims, raw])))

    def runs(self) -> list[tuple]:
        return [(bool(complete), *json.loads(value))
                for complete, value in self.db.execute("SELECT complete, value FROM runs ORDER BY seq")]

    def add_diagnostic(self, value: dict) -> None:
        with self.db:
            self.db.execute("INSERT INTO diagnostics (value) VALUES (?)", (_encode(value),))

    def export_diagnostics(self, path: Path) -> None:
        with path.open("w", encoding="utf-8", newline="\n") as stream:
            for value, in self.db.execute("SELECT value FROM diagnostics ORDER BY seq"):
                stream.write(value + "\n")


@contextmanager
def open_checkpoint(output: Path, *, resume: bool):
    path = output / JOURNAL
    if resume and not path.is_file():
        raise ValueError("This folder has no resumable checkpoint. Use a new folder and --reuse-smoke for a legacy smoke.")
    output.mkdir(parents=True, exist_ok=True)
    def occupied() -> bool:
        return any(p.name not in {"pilot.lock", "pilot.lock-journal"} for p in output.iterdir())

    if not resume and occupied():
        raise ValueError("Choose a new or empty output folder or pass --resume.")
    # Separate locking leaves journal commits independent of the process lifetime.
    with closing(sqlite3.connect(output / "pilot.lock", timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            raise ValueError("Another pilot is using this output folder.") from None
        if not resume and occupied():
            raise ValueError("Choose a new or empty output folder or pass --resume.")
        with closing(sqlite3.connect(path)) as db:
            yield Checkpoint(db)
