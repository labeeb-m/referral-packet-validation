import json
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path

import pymupdf
import pytest
from pydantic import ValidationError

from referral_verifier.ingestion import (
    DocumentInput,
    IngestionError,
    IngestionLimits,
    ingest_case,
    ingest_document,
    make_evidence,
    verify_evidence,
)
from referral_verifier.ingestion.documents import IngestionCode
from referral_verifier.schemas.documents import DocumentFormat, DocumentMetadata, DocumentRole
from referral_verifier.schemas.evidence import ExtractionMethod, JsonLocation, PageLocation

SOURCE = DocumentRole.SOURCE_RECORD


def pdf_bytes(*pages: str, password: str | None = None) -> bytes:
    with pymupdf.open() as pdf:
        for text in pages:
            page = pdf.new_page()
            if text:
                page.insert_text((72, 72), text)
        pdf.set_metadata({"creationDate": "D:20260906101000-04'00'"})
        if password:
            return pdf.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw=password
            )
        return pdf.tobytes()


def evidence_for(document, location):
    return make_evidence(
        document, location, field_path="clinical_summary[0]", raw_value="synthetic",
        method=ExtractionMethod.RULE,
    )


def test_pdf_pages_snapshot_offsets_and_metadata():
    original = pdf_bytes("SYNTHETIC admission", "", "SYNTHETIC: one-person assistance")
    document = ingest_document(DocumentInput("record.PDF", original), SOURCE)
    assert document.format is DocumentFormat.PDF
    assert document.original_filename == "record.PDF"
    assert document.original_bytes == original
    assert document.content_hash == sha256(original).hexdigest()
    assert tuple(page.number for page in document.pages) == (1, 2, 3)
    assert document.pages_without_text == (2,)
    assert document.metadata.created_at == datetime(2026, 9, 6, 14, 10, tzinfo=timezone.utc)
    assert document.metadata.effective_at is None

    page = document.pages[2]
    start = page.text.index("one-person")
    location = PageLocation(page_number=3, start=start, end=start + len("one-person"))
    evidence = evidence_for(document, location)
    assert evidence.quote == "one-person"
    verify_evidence(document, evidence)
    with pytest.raises(ValueError, match="quote"):
        verify_evidence(document, evidence.model_copy(update={"quote": "two-person"}))
    with pytest.raises(ValueError, match="version"):
        verify_evidence(document.model_copy(update={"document_id": "other"}), evidence)
    with pytest.raises(ValueError, match="outside"):
        evidence_for(document, PageLocation(page_number=4, start=0, end=1))
    with pytest.raises(ValueError, match="outside"):
        evidence_for(document, PageLocation(page_number=2, start=0, end=1))


def test_text_read_preserves_line_endings_and_unicode_offsets(tmp_path: Path):
    path = tmp_path / "notes.txt"
    original = "SYNTHETIC\r\nMobility: 🚶 walk with help.\r\n".encode()
    path.write_bytes(original)
    metadata = DocumentMetadata(effective_at=date(2026, 9, 6), finalized=False)
    document = ingest_document(DocumentInput.from_path(path, metadata=metadata), SOURCE)
    text = document.pages[0].text
    assert text == original.decode()
    start = text.index("walk")
    evidence = evidence_for(document, PageLocation(page_number=1, start=start, end=start + 4))
    assert evidence.quote == "walk"
    assert evidence.effective_at == date(2026, 9, 6)
    with pytest.raises(ValidationError, match="frozen"):
        document.pages[0].text = "changed"
    with pytest.raises(ValidationError, match="frozen"):
        document.original_bytes = b"changed"
    with pytest.raises(ValidationError, match="frozen"):
        document.metadata.finalized = True
    assert "original_bytes" not in document.model_dump()
    assert path.read_bytes() == original


def test_json_retains_lexical_quote_and_matches_nested_pointer():
    text = (
        r'{"synthetic":true,"metadata":{"patient_id":"SYN-P","effective_at":"2026-09-03",'
        r'"finalized":false},"items":[0,{"a/b~c":"exact\u0020value","dose":1.50e+0}]}'
    )
    document = ingest_document(DocumentInput("structured.json", text.encode()), SOURCE)
    assert document.metadata.patient_id == "SYN-P"
    assert document.metadata.effective_at == date(2026, 9, 3)
    assert document.metadata.finalized is False
    assert document.pages[0].text == text
    evidence = evidence_for(document, JsonLocation(pointer="/items/1/a~1b~0c"))
    assert evidence.quote == r'"exact\u0020value"'
    span = evidence.location.span
    assert text[span.start:span.end] == evidence.quote
    verify_evidence(document, evidence)
    assert evidence_for(document, JsonLocation(pointer="/items/1/dose")).quote == "1.50e+0"
    assert evidence_for(document, JsonLocation(pointer="")).quote == text
    with pytest.raises(ValueError, match="does not match"):
        evidence_for(document, JsonLocation(pointer="", span=span))


def test_json_supports_array_root_and_rejects_missing_pointer():
    document = ingest_document(DocumentInput("records.json", b' [true, {"":null, "v":5}] '), SOURCE)
    assert evidence_for(document, JsonLocation(pointer="/1/")).quote == "null"
    with pytest.raises(ValueError, match="array index"):
        evidence_for(document, JsonLocation(pointer="/01"))
    with pytest.raises(ValueError, match="member"):
        evidence_for(document, JsonLocation(pointer="/1/missing"))
    with pytest.raises(ValueError, match="scalar"):
        evidence_for(document, JsonLocation(pointer="/0/value"))


@pytest.mark.parametrize(
    "filename, content, code",
    [
        ("../record.txt", b"synthetic", IngestionCode.UNSAFE_FILENAME),
        (r"C:\tmp\record.txt", b"synthetic", IngestionCode.UNSAFE_FILENAME),
        ("NUL.txt", b"synthetic", IngestionCode.UNSAFE_FILENAME),
        ("archive.png", b"synthetic", IngestionCode.UNSUPPORTED_FORMAT),
        ("notes.txt", b"\xff", IngestionCode.INVALID_DOCUMENT),
        ("notes.txt", b"\x00file", IngestionCode.INVALID_DOCUMENT),
        ("notes.txt", b" \r\n", IngestionCode.NO_EXTRACTABLE_TEXT),
        ("notes.txt", b"", IngestionCode.NO_EXTRACTABLE_TEXT),
        ("notes.json", b'{"bad":}', IngestionCode.INVALID_DOCUMENT),
        ("notes.json", b'{"a":1,"a":2}', IngestionCode.INVALID_DOCUMENT),
        ("notes.json", b'{"a":NaN}', IngestionCode.INVALID_DOCUMENT),
        ("notes.json", b'"text"', IngestionCode.INVALID_DOCUMENT),
        ("notes.json", b'{"metadata":{"finalized":"yes"}}', IngestionCode.INVALID_METADATA),
        ("notes.pdf", b"not a PDF", IngestionCode.INVALID_DOCUMENT),
        ("notes.pdf", b"%PDF-1.7\nnot readable", IngestionCode.INVALID_DOCUMENT),
    ],
)
def test_invalid_documents(filename, content, code):
    with pytest.raises(IngestionError) as error:
        ingest_document(DocumentInput(filename, content), SOURCE)
    assert error.value.code is code


def test_image_only_and_encrypted_pdf_rejected():
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        pixel = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 1, 1), False)
        pixel.clear_with(255)
        page.insert_image(pymupdf.Rect(0, 0, 20, 20), pixmap=pixel)
        image_only = pdf.tobytes()
    for content, expected in (
        (image_only, IngestionCode.NO_EXTRACTABLE_TEXT),
        (pdf_bytes("SYNTHETIC", password="test"), IngestionCode.UNSUPPORTED_FORMAT),
    ):
        with pytest.raises(IngestionError) as error:
            ingest_document(DocumentInput("record.pdf", content), SOURCE)
        assert error.value.code is expected


def test_file_read_and_extraction_limits(tmp_path: Path):
    path = tmp_path / "synthetic.txt"
    path.write_bytes(b"12345")
    with pytest.raises(IngestionError) as error:
        DocumentInput.from_path(path, limits=IngestionLimits(max_file_bytes=4))
    assert error.value.code is IngestionCode.LIMIT_EXCEEDED
    with pytest.raises(IngestionError) as error:
        DocumentInput.from_path(path.with_name("missing.txt"))
    assert error.value.code is IngestionCode.READ_FAILED
    for document, limits in (
        (DocumentInput("sample.txt", b"12345"), IngestionLimits(max_extracted_chars=4)),
        (DocumentInput("sample.pdf", pdf_bytes("a", "b")), IngestionLimits(max_pdf_pages=1)),
        (DocumentInput("sample.pdf", pdf_bytes("abc")), IngestionLimits(max_extracted_chars=2)),
    ):
        with pytest.raises(IngestionError) as error:
            ingest_document(document, SOURCE, limits=limits)
        assert error.value.code is IngestionCode.LIMIT_EXCEEDED


def test_case_retains_roles_stable_ids_and_distinct_time():
    meta = DocumentMetadata(patient_id="SYN-P", encounter_id="SYN-E", effective_at=date(2026, 8, 1))
    one = DocumentInput("record.txt", b"SYNTHETIC history", meta)
    two = DocumentInput("record.json", b'{"synthetic":true}', meta)
    case = ingest_case("SYN-C", [one, two], one)
    anonymous_case = ingest_case("SYN-C", [one], one)
    assert [doc.role for doc in case.source_records] == [SOURCE, SOURCE]
    assert case.referral_packet.role is DocumentRole.REFERRAL_PACKET
    assert case.source_records[0].content_hash == case.referral_packet.content_hash
    assert case.source_records[0].document_id != case.referral_packet.document_id
    assert case.source_records[0].document_id == anonymous_case.source_records[0].document_id
    assert case.source_records[0].metadata.created_at is None


def test_case_rejects_missing_duplicate_and_conflicting_documents():
    source = DocumentInput("source.txt", b"SYNTHETIC", DocumentMetadata(patient_id="SYN-P1"))
    packet = DocumentInput("packet.txt", b"SYNTHETIC", DocumentMetadata(patient_id="SYN-P2"))
    for records, selected, message in (
        ([], packet, "required"),
        ([source, source], packet, "duplicate"),
        ([source], packet, "patient_id"),
    ):
        with pytest.raises(IngestionError, match=message) as error:
            ingest_case("SYN-C", records, selected)
        assert error.value.code is IngestionCode.INVALID_CASE
    with pytest.raises(IngestionError) as error:
        ingest_case("SYN-C", [source, source], packet, limits=IngestionLimits(max_documents=2))
    assert error.value.code is IngestionCode.LIMIT_EXCEEDED


def test_midnight_timestamp_preserves_precision_and_offset():
    content = b'{"metadata":{"created_at":"2026-09-03T00:00:00-04:00","effective_at":"2026-09-03"}}'
    document = ingest_document(DocumentInput("note.json", content), SOURCE)
    assert isinstance(document.metadata.created_at, datetime)
    assert document.metadata.created_at.isoformat() == "2026-09-03T00:00:00-04:00"
    assert type(document.metadata.effective_at) is date


def test_supplied_json_metadata_must_agree():
    content = json.dumps({"metadata": {"encounter_id": "SYN-E1"}}).encode()
    with pytest.raises(IngestionError) as error:
        ingest_document(
            DocumentInput("notes.json", content, DocumentMetadata(encounter_id="SYN-E2")), SOURCE
        )
    assert error.value.code is IngestionCode.INVALID_METADATA
