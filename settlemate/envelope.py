"""Uniform, deterministic response envelope for every tool.

- No timestamps, no random ids, no environment data: the same input yields the same bytes.
- PII is masked *before* hashing, so the digest certifies exactly what the caller sees.
- `digest` lets format_settlement_package detect a result that was altered in transit
  (e.g. an LLM retyping a number).
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .pii import mask_obj

ENGINE = "settlemate-engine/1.0.0"


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest_of(result: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(result).encode("utf-8")).hexdigest()


def envelope(tool: str, result: dict, warnings: list[str] | None = None) -> dict:
    masked_result, n_res = mask_obj(result)
    masked_warn, n_warn = mask_obj(list(warnings or []))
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
        "digest": digest_of(masked_result),
    }
