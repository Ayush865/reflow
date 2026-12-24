"""Typed, collision-free normalization of business keys.

A key is encoded as a JSON array of `"<tag>:<value>"` strings, so `("a,b","c")` and `("a","b,c")`
differ, and the string "1" never equals the integer 1. The index stores the normalization version;
changing anything here must bump it, which makes every existing index unusable until rebuilt.

Documented behavior:
* strings are compared exactly after Unicode NFC. No trimming and no case folding, because Spark's
  equi-join does neither, and a more generous match here would describe a different join;
* NULL never matches in an equi-join, so a NULL component is rejected in a change request and
  counted, not stored, in an index;
* floats are rejected: equality on them is not a sound join key.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from reflow.domain.errors import ReflowError

NORMALIZATION_VERSION = 1

_TAGS = {"string": "s", "int": "i", "long": "i", "bigint": "i", "date": "d"}


class InvalidKeyError(ReflowError):
    code = "invalid_key"
    http_status = 422


def supported_key_type(column_type: str) -> bool:
    return column_type in _TAGS


def _component(value: Any, column: str, column_type: str) -> str:
    tag = _TAGS.get(column_type)
    if tag is None:
        raise InvalidKeyError(f"Column '{column}' has type {column_type}, unsupported as a key.")
    if value is None:
        raise InvalidKeyError(f"Key column '{column}' is null. A null never matches an equi-join.")
    match tag:
        case "s" if isinstance(value, str):
            return "s:" + unicodedata.normalize("NFC", value)
        case "i" if isinstance(value, int) and not isinstance(value, bool):
            return f"i:{value}"
        case "d" if isinstance(value, date):
            return "d:" + value.isoformat()
        case "d" if isinstance(value, str):
            try:
                return "d:" + date.fromisoformat(value).isoformat()
            except ValueError:
                pass
    raise InvalidKeyError(
        f"Key column '{column}' expects {column_type}, got {type(value).__name__}.", column=column
    )


def normalize_key(values: Sequence[Any], columns: Sequence[str], types: Mapping[str, str]) -> str:
    if len(values) != len(columns):
        raise InvalidKeyError("Key has the wrong number of components.")
    parts = [_component(v, c, types[c]) for v, c in zip(values, columns, strict=True)]
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def has_null(values: Sequence[Any]) -> bool:
    return any(v is None for v in values)


def display_key(key: str, columns: Sequence[str]) -> str:
    """`["s:C101"]` → `customer_id=C101`, for people."""
    return ", ".join(
        f"{c}={part.partition(':')[2]}" for c, part in zip(columns, json.loads(key), strict=True)
    )
