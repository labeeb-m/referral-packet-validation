"""Read visible field additions on a generated referral draft."""

import json
import re

from ..normalization import term_key
from ..verification.alignment import entity_slug
from .facts import ENTITY_NAMES, canonical_catalog
from .rule_builder import RuleBuilder


ADDITION_PREFIX = "Reviewed addition: "


def _field(raw: str) -> tuple[str, str | None]:
    match = re.fullmatch(r"([^\[]+)\[([^\]]+)\](?:\.(.+))?", raw)
    if not match:
        return raw, None
    group, key, attribute = match.groups()
    if group not in ENTITY_NAMES:
        return raw, None
    return f"{group}.{attribute or ENTITY_NAMES[group]}", key


def add_reviewed_field(builder: RuleBuilder, addition: dict, reference) -> None:
    field, key = _field(addition.get("field", "")) if isinstance(addition.get("field"), str) else ("", None)
    raw = addition.get("value")
    if field not in canonical_catalog() or not isinstance(raw, str):
        return
    if field.endswith("no_known_allergies"):
        if term_key(raw) not in ("true", "no known allergies", "nka"):
            return
        raw = True
    unit = None
    if field.endswith((".prescribed_dose", ".administered_dose", ".strength")):
        match = re.fullmatch(r"(\d+(?:\.\d+)?|\.\d+)\s+([\wμµ/]+)", raw.strip())
        if not match:
            return
        raw, unit = match.groups()
        if not field.endswith(".prescribed_dose"):
            raw = {"amount": raw, "unit": unit}
    if key is None:
        builder.add(field, raw, reference, unit=unit)
        return
    group = field.rsplit(".", 1)[0]
    identity = f"{group}.{ENTITY_NAMES[group]}"
    candidates = {
        fact.entity for fact in builder.facts if fact.field == identity
        and fact.comparison is not None and entity_slug(fact.comparison) == key
    }
    if field != identity and len(candidates) != 1:
        return
    entity = next(iter(candidates)) if len(candidates) == 1 else f"review:{key}"
    builder.add(field, raw, reference, entity=entity, unit=unit)


def read_text_addition(builder: RuleBuilder, line: str, reference) -> bool:
    if not builder.document.review_draft or not line.startswith(ADDITION_PREFIX):
        return False
    try:
        data = json.loads(line[len(ADDITION_PREFIX):])
    except ValueError:
        return True
    if isinstance(data, dict):
        add_reviewed_field(builder, data, reference)
    return True
