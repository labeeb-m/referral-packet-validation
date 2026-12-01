"""Apply a reviewed patch only to a new packet text snapshot."""

import json
import re
from hashlib import sha256
from pathlib import PurePath

from ..ingestion.documents import DEFAULT_LIMITS
from ..ingestion.evidence import verify_evidence
from ..ingestion.json_text import parse_json
from ..schemas.documents import DocumentFormat, IngestedDocument, PageText
from ..schemas.evidence import JsonLocation
from ..schemas.verification import FindingStatus, VerificationFinding
from .models import PacketPatch


class DraftConflict(ValueError):
    """The proposed patch cannot be located or applied safely."""


def proposal(finding: VerificationFinding) -> str | None:
    if (
        finding.status in (FindingStatus.CONTRADICTED, FindingStatus.MISSING)
        and finding.source_evidence
    ):
        if finding.correction is not None:
            return finding.correction.suggested_replacement
        return finding.suggested_correction
    return None


def previous_value(finding: VerificationFinding):
    if finding.correction is not None:
        return finding.correction.original_packet_value
    if finding.packet_evidence:
        return finding.packet_evidence[0].raw_value
    return None


def _replace_json(token: str, replacement: str, field: str, prior_value):
    original = json.loads(token)
    if isinstance(original, dict) and field.endswith(".prescribed_dose"):
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?|\.\d+)\s*([\wμµ/]+)\s*", replacement)
        if match is None or "unit" not in original or not ({"amount", "value"} & original.keys()):
            raise DraftConflict("Enter the revised dose as an amount and unit, for example 500 mg.")
        amount_key = "amount" if "amount" in original else "value"
        return json.dumps(original | {amount_key: match[1], "unit": match[2]}, ensure_ascii=False)
    if isinstance(original, str):
        if str(prior_value).casefold() != original.casefold():
            raise DraftConflict("The cited JSON value does not identify the packet field uniquely.")
        return json.dumps(replacement, ensure_ascii=False)
    if isinstance(original, bool) or isinstance(original, (int, float)):
        try:
            revised = json.loads(replacement)
        except ValueError:
            raise DraftConflict("Enter a value of the same JSON type as the original field.") from None
        if type(original) is not type(revised) and not (
            type(original) in (int, float) and type(revised) in (int, float)
        ):
            raise DraftConflict("Enter a value of the same JSON type as the original field.")
        return replacement
    raise DraftConflict("This JSON value requires an unambiguous scalar or a supported dose object.")


def _replace_patch(original: IngestedDocument, current: IngestedDocument,
                   finding: VerificationFinding, field: str, replacement: str) -> PacketPatch:
    prior = previous_value(finding)
    if prior is None:
        raise DraftConflict("The finding has no specific original value. Record a review note instead.")
    matches: dict[tuple[int, int, int], PacketPatch] = {}
    for evidence in finding.packet_evidence:
        try:
            verify_evidence(original, evidence)
        except (ValueError, KeyError):
            continue
        location = evidence.location.span if isinstance(evidence.location, JsonLocation) else evidence.location
        if location is None or location.page_number > len(current.pages):
            continue
        text = current.pages[location.page_number - 1].text
        positions = []
        if current.document_id == original.document_id:
            positions = [location.start]
        else:
            positions = [match.start() for match in re.finditer(re.escape(evidence.quote), text)]
        if len(positions) != 1:
            continue
        start = positions[0]
        if text[start:start + len(evidence.quote)] != evidence.quote:
            continue
        if current.format is DocumentFormat.JSON:
            if not isinstance(evidence.location, JsonLocation):
                continue
            new_text = _replace_json(evidence.quote, replacement, field, prior)
            end = start + len(evidence.quote)
        else:
            needle = str(prior)
            anchors = list(re.finditer(re.escape(needle), evidence.quote, re.IGNORECASE))
            if len(anchors) != 1 or not needle:
                continue
            match = anchors[0]
            start += match.start()
            end = start + len(match[0])
            new_text = replacement
        matches[location.page_number, start, end] = PacketPatch(
            field_path=field, page_number=location.page_number, start=start, end=end,
            old_text=text[start:end], new_text=new_text,
        )
    if len(matches) != 1:
        raise DraftConflict("The packet location changed or is ambiguous. Reverify the latest draft and review the new finding.")
    return next(iter(matches.values()))


def _addition_patch(current: IngestedDocument, field: str, replacement: str) -> PacketPatch:
    addition = {"field": field, "value": replacement}
    text = current.pages[-1].text
    if current.format is DocumentFormat.JSON:
        data = json.loads(text)
        if not isinstance(data, dict):
            raise DraftConflict("Additions require a JSON packet with an object at the root.")
        items = data.get("_review_additions", [])
        if not isinstance(items, list) or any(
            item.get("field") == field for item in items if isinstance(item, dict)
        ):
            raise DraftConflict("This field is already in the current draft. Reverify before editing it.")
        # Append to the exact original object. Preserve all existing source bytes
        # and avoid reformatting other packet values or changing number precision.
        if "_review_additions" in data:
            from ..ingestion.json_text import json_value_span

            start, end = json_value_span(text, "/_review_additions")
            payload = text[start:end - 1].rstrip()
            new_text = payload + (", " if items else "") + json.dumps(addition, ensure_ascii=False) + "]"
            return PacketPatch(
                field_path=field, page_number=1, start=start, end=end,
                old_text=text[start:end], new_text=new_text,
            )
        position = text.rfind("}")
        new_text = ("," if data else "") + '\n  "_review_additions": [' + json.dumps(addition, ensure_ascii=False) + "]\n"
    else:
        prefix = "Reviewed addition: "
        for line in text.splitlines():
            if line.startswith(prefix) and json.loads(line[len(prefix):]).get("field") == field:
                raise DraftConflict("This field is already in the current draft. Reverify before editing it.")
        position = len(text)
        new_text = "\n\n" + prefix + json.dumps(addition, ensure_ascii=False) + "\n"
    return PacketPatch(
        field_path=field, page_number=current.pages[-1].number,
        start=position, end=position, old_text="", new_text=new_text,
    )


def create_draft(original: IngestedDocument, current: IngestedDocument,
                 finding: VerificationFinding, replacement: str) -> tuple[IngestedDocument, PacketPatch]:
    field = finding.field_path or finding.claim_id or ""
    if finding.status is FindingStatus.MISSING and previous_value(finding) is None:
        patch = _addition_patch(current, field, replacement)
    else:
        patch = _replace_patch(original, current, finding, field, replacement)
    if patch.old_text == patch.new_text:
        raise DraftConflict("The draft already contains this value.")
    pages = list(current.pages)
    page = pages[patch.page_number - 1]
    new_page = page.text[:patch.start] + patch.new_text + page.text[patch.end:]
    pages[patch.page_number - 1] = PageText(number=page.number, text=new_page)
    content = "\f".join(item.text for item in pages).encode("utf-8")
    if len(content) > DEFAULT_LIMITS.max_file_bytes or sum(len(page.text) for page in pages) > DEFAULT_LIMITS.max_extracted_chars:
        raise DraftConflict("The proposed draft exceeds the document size limit.")
    if current.format is DocumentFormat.JSON:
        try:
            parse_json(new_page)
        except (ValueError, ArithmeticError):
            raise DraftConflict("The proposed edit does not preserve valid structured JSON.") from None
    content_hash = sha256(content).hexdigest()
    document_id = sha256(f"{current.document_id}:{content_hash}".encode()).hexdigest()
    converted_pdf = current.format is DocumentFormat.PDF
    return IngestedDocument(
        document_id=document_id, original_filename=(
            f"{PurePath(current.original_filename).stem} (draft).txt"
            if converted_pdf else current.original_filename
        ), role=current.role, format=DocumentFormat.TEXT if converted_pdf else current.format,
        metadata=current.metadata, content_hash=content_hash, pages=tuple(pages),
        original_bytes=content, review_draft=True,
    ), patch
