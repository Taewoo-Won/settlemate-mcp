"""Uniform, deterministic response envelope for every tool.

- No timestamps, no random ids, no environment data: the same input yields the same bytes.
- PII is masked *before* hashing, so the digest certifies exactly what the caller sees.
- Role markers and override phrases echoed from inputs are neutralised (sanitize.py) before
  masking and hashing; the count is reported in a separate `content_filter` field.
- `digest` lets format_settlement_package detect a result that was altered between calls.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .pii import mask_obj
from .sanitize import FILTERED, sanitize_obj

ENGINE = "settlemate-engine/1.0.1"


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest_of(result: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(result).encode("utf-8")).hexdigest()


def clean_message(text: str) -> str:
    """Sanitize + PII-mask a free-text message (used for tool error messages)."""
    t, _ = sanitize_obj(text)
    t, _ = mask_obj(t)
    return t


def envelope(tool: str, result: dict, warnings: list[str] | None = None) -> dict:
    clean_result, f_res = sanitize_obj(result)
    clean_warn, f_warn = sanitize_obj(list(warnings or []))
    masked_result, n_res = mask_obj(clean_result)
    masked_warn, n_warn = mask_obj(clean_warn)
    return {
        "tool": tool,
        "engine": ENGINE,
        "ok": True,
        "result": masked_result,
        "warnings": masked_warn,
        "privacy": {
            "pii_masked_spans": n_res + n_warn,
            "external_calls": 0,
            "persisted": False,
        },
        "content_filter": {"filtered_spans": f_res + f_warn, "replacement": FILTERED},
        "digest": digest_of(masked_result),
    }
