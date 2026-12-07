"""Strict JSON parsing and exact RFC 6901 locations in the original text."""

import json
import re
from decimal import Decimal


_DECODER = json.JSONDecoder(parse_float=Decimal)
_WHITESPACE = re.compile(r"[ \t\n\r]*")
_ARRAY_INDEX = re.compile(r"0|[1-9][0-9]*")


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ValueError("non-finite JSON constant")


def parse_json_value(text: str):
    return json.loads(
        text,
        object_pairs_hook=_unique_keys,
        parse_constant=_reject_constant,
        parse_float=Decimal,
    )


def parse_json(text: str) -> dict | list:
    value = parse_json_value(text)
    if not isinstance(value, (dict, list)):
        raise ValueError("structured JSON must contain an object or array")
    return value


def _skip_whitespace(text: str, offset: int) -> int:
    return _WHITESPACE.match(text, offset).end()


def _object_value(text: str, start: int, token: str) -> int:
    while text[start] != "}":
        key, end = _DECODER.raw_decode(text, start)
        colon = _skip_whitespace(text, end)
        value_start = _skip_whitespace(text, colon + 1)
        if key == token:
            return value_start
        _, end = _DECODER.raw_decode(text, value_start)
        delimiter = _skip_whitespace(text, end)
        start = _skip_whitespace(text, delimiter + 1) if text[delimiter] == "," else delimiter
    raise ValueError("JSON pointer does not select an object member")


def _array_value(text: str, start: int, token: str) -> int:
    if not _ARRAY_INDEX.fullmatch(token):
        raise ValueError("JSON pointer has an invalid array index")
    index = 0
    while text[start] != "]":
        if str(index) == token:
            return start
        _, end = _DECODER.raw_decode(text, start)
        delimiter = _skip_whitespace(text, end)
        start = _skip_whitespace(text, delimiter + 1) if text[delimiter] == "," else delimiter
        index += 1
    raise ValueError("JSON pointer array index is out of range")


def json_value_span(text: str, pointer: str) -> tuple[int, int]:
    """Resolve a validated pointer against a previously validated JSON snapshot."""
    start = _skip_whitespace(text, 0)
    for escaped in pointer.split("/")[1:]:
        token = escaped.replace("~1", "/").replace("~0", "~")
        child_start = _skip_whitespace(text, start + 1)
        match text[start]:
            case "{":
                start = _object_value(text, child_start, token)
            case "[":
                start = _array_value(text, child_start, token)
            case _:
                raise ValueError("JSON pointer cannot descend into a scalar")
    _, end = _DECODER.raw_decode(text, start)
    return start, end
