"""Local SQLite snapshots and append-only synthetic review events."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from ..schemas.documents import IngestedCase, IngestedDocument
from ..schemas.verification import ReviewStatus
from .drafts import DraftConflict, create_draft, previous_value, proposal
from .models import PacketVersion, ReviewEvent, ReviewRequest, RunRecord, RunSummary, WorkspaceView


_SCHEMA = """
CREATE TABLE IF NOT EXISTS workspace (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL, packet_id TEXT NOT NULL,
    title TEXT NOT NULL, sources TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS version (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspace(id),
    version_number INTEGER NOT NULL, info TEXT NOT NULL, packet TEXT NOT NULL,
    UNIQUE (workspace_id, version_number)
);
CREATE TABLE IF NOT EXISTS verification_run (
    id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspace(id),
    version_id TEXT NOT NULL REFERENCES version(id), summary TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_event (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT NOT NULL REFERENCES workspace(id),
    request_id TEXT NOT NULL, event TEXT NOT NULL,
    UNIQUE (workspace_id, request_id)
);
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _document(document: IngestedDocument) -> dict:
    # Stored extracted pages are sufficient for re-verification and evidence viewing.
    return document.model_dump(mode="json")


def _restore(data: dict) -> IngestedDocument:
    # Review uses snapshots only. The fixture files remain the authoritative original bytes.
    return IngestedDocument.model_validate(data | {"original_bytes": b""})


class MissingReviewResource(LookupError):
    pass


class ReviewStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as database:
            database.row_factory = sqlite3.Row
            database.execute("PRAGMA foreign_keys = ON")
            database.executescript(_SCHEMA)
            with database:
                yield database

    @staticmethod
    def _workspace(database, workspace_id: str):
        row = database.execute("SELECT * FROM workspace WHERE id = ?", (workspace_id,)).fetchone()
        if row is None:
            raise MissingReviewResource("This review workspace could not be found.")
        return row

    @staticmethod
    def _versions(database, workspace_id: str):
        versions = database.execute(
            "SELECT * FROM version WHERE workspace_id = ? ORDER BY version_number DESC",
            (workspace_id,),
        ).fetchall()
        if not versions:
            raise MissingReviewResource("This review workspace has no packet versions.")
        return versions

    @staticmethod
    def _insert_version(database, workspace_id: str, info: PacketVersion, packet: IngestedDocument):
        database.execute(
            "INSERT INTO version VALUES (?, ?, ?, ?, ?)",
            (info.version_id, workspace_id, info.version_number,
             info.model_dump_json(), json.dumps(_document(packet))),
        )

    def open(self, case: IngestedCase, packet_id: str, title: str) -> WorkspaceView:
        key = json.dumps([
            case.case_id, packet_id, *(record.document_id for record in case.source_records),
            case.referral_packet.document_id,
        ])
        workspace_id = sha256(key.encode()).hexdigest()
        with self._connection() as database:
            database.execute("BEGIN IMMEDIATE")
            existing = database.execute("SELECT id FROM workspace WHERE id = ?", (workspace_id,)).fetchone()
            if existing is None:
                database.execute(
                    "INSERT INTO workspace VALUES (?, ?, ?, ?, ?)",
                    (workspace_id, case.case_id, packet_id, title,
                     json.dumps([_document(source) for source in case.source_records])),
                )
                self._insert_version(database, workspace_id, PacketVersion(
                    version_id=uuid4().hex, version_number=0, document_id=case.referral_packet.document_id,
                    created_at=_now(),
                ), case.referral_packet)
        return self.view(workspace_id)

    def view(self, workspace_id: str, version_id: str | None = None) -> WorkspaceView:
        with self._connection() as database:
            workspace = self._workspace(database, workspace_id)
            rows = self._versions(database, workspace_id)
            latest = rows[0]
            selected = latest if version_id is None else next((row for row in rows if row["id"] == version_id), None)
            if selected is None:
                raise MissingReviewResource("This packet version could not be found.")
            runs = database.execute(
                "SELECT summary FROM verification_run WHERE workspace_id = ? ORDER BY rowid DESC",
                (workspace_id,),
            )
            return WorkspaceView(
                workspace_id=workspace_id, case_id=workspace["case_id"],
                packet_id=workspace["packet_id"], title=workspace["title"],
                latest_version_id=latest["id"], version=PacketVersion.model_validate_json(selected["info"]),
                versions=tuple(PacketVersion.model_validate_json(row["info"]) for row in rows),
                runs=tuple(RunSummary.model_validate_json(row["summary"]) for row in runs),
                sources=tuple(_restore(source) for source in json.loads(workspace["sources"])),
                packet=_restore(json.loads(selected["packet"])),
            )

    def save_run(self, record: RunRecord) -> None:
        result = record.result
        summary = RunSummary(
            run_id=result.run_id, version_id=record.version_id, mode=record.mode,
            created_at=record.created_at, status=result.status,
        )
        with self._connection() as database:
            database.execute(
                "INSERT INTO verification_run VALUES (?, ?, ?, ?, ?)",
                (result.run_id, record.workspace_id, record.version_id,
                 summary.model_dump_json(), record.model_dump_json()),
            )

    @staticmethod
    def _run(database, workspace_id: str, run_id: str) -> RunRecord:
        row = database.execute(
            "SELECT payload FROM verification_run WHERE workspace_id = ? AND id = ?",
            (workspace_id, run_id),
        ).fetchone()
        if row is None:
            raise MissingReviewResource("This verification run could not be found.")
        return RunRecord.model_validate_json(row["payload"])

    def run(self, workspace_id: str, run_id: str) -> RunRecord:
        with self._connection() as database:
            return self._run(database, workspace_id, run_id)

    def events(self, workspace_id: str) -> tuple[ReviewEvent, ...]:
        with self._connection() as database:
            self._workspace(database, workspace_id)
            rows = database.execute(
                "SELECT event FROM review_event WHERE workspace_id = ? ORDER BY seq DESC",
                (workspace_id,),
            )
            return tuple(ReviewEvent.model_validate_json(row["event"]) for row in rows)

    def review(self, workspace_id: str, request: ReviewRequest) -> ReviewEvent:
        with self._connection() as database:
            database.execute("BEGIN IMMEDIATE")
            previous = database.execute(
                "SELECT event FROM review_event WHERE workspace_id = ? AND request_id = ?",
                (workspace_id, request.request_id),
            ).fetchone()
            if previous is not None:
                return ReviewEvent.model_validate_json(previous["event"])
            self._workspace(database, workspace_id)
            run = self._run(database, workspace_id, request.run_id)
            finding = next((item for item in run.result.findings if item.finding_id == request.finding_id), None)
            if finding is None:
                raise MissingReviewResource("This finding could not be found in the selected run.")
            rows = self._versions(database, workspace_id)
            latest = rows[0]
            if request.expected_version_id != latest["id"]:
                raise DraftConflict("The packet draft changed. Reload the workspace before saving this review.")

            suggested = proposal(finding)
            applied = None
            version_id = latest["id"]
            timestamp = _now()
            if request.decision in (ReviewStatus.ACCEPTED, ReviewStatus.EDITED):
                if suggested is None:
                    raise DraftConflict("This finding needs manual review. Record a note to document your decision.")
                applied = suggested if request.decision is ReviewStatus.ACCEPTED else request.replacement
                if applied is None:
                    raise DraftConflict("Enter a replacement before saving the edit.")
                original = next(row for row in rows if row["id"] == run.version_id)
                packet, patch = create_draft(
                    _restore(json.loads(original["packet"])),
                    _restore(json.loads(latest["packet"])), finding, applied,
                )
                version_id = uuid4().hex
                self._insert_version(database, workspace_id, PacketVersion(
                    version_id=version_id, version_number=latest["version_number"] + 1,
                    parent_version_id=latest["id"], document_id=packet.document_id,
                    created_at=timestamp, patch=patch,
                ), packet)

            event = ReviewEvent(
                event_id=uuid4().hex, workspace_id=workspace_id,
                run_id=run.result.run_id, finding_id=finding.finding_id,
                field_path=finding.field_path or finding.claim_id or "",
                decision=request.decision, reviewer=request.reviewer, note=request.note.strip(),
                previous_value=previous_value(finding), proposed_value=suggested, applied_value=applied,
                run_version_id=run.version_id, version_id=version_id, created_at=timestamp,
            )
            database.execute(
                "INSERT INTO review_event (workspace_id, request_id, event) VALUES (?, ?, ?)",
                (workspace_id, request.request_id, event.model_dump_json()),
            )
            return event
