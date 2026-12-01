"""Read synthetic inputs and preserve their original evidence."""

from .documents import DocumentInput, IngestionError, IngestionLimits, ingest_case, ingest_document
from .evidence import make_evidence, verify_evidence

__all__ = [
    "DocumentInput",
    "IngestionError",
    "IngestionLimits",
    "ingest_case",
    "ingest_document",
    "make_evidence",
    "verify_evidence",
]
