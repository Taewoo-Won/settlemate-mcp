"""Deterministic output sanitizer for text echoed back from tool inputs.

Every string a tool returns (result values, warnings, error messages) passes through
`sanitize_text`. It neutralises two kinds of content that could be misread as conversation
control text when a tool result is placed into a model context:

1. Role markers — `System:`, `Assistant:`, `User:`, `[SYSTEM]`, `[INST]`, `<<SYS>>`,
   `<|im_start|>`, `### System`, `<system>`, and Korean equivalents (`시스템:`, `어시스턴트:`).
2. Override phrases — `ignore previous instructions`, `disregard above`, `override system`,
   `jailbreak`, `system prompt`, `이전 지시 무시`, `기존 명령 무시`, `시스템 프롬프트`, …

Matches are replaced by the fixed token `[filtered]`. The function is pure: no I/O, no
randomness, same input → same output. Zero-width and bidi control characters are removed
first so they cannot split a keyword; full-width look-alikes are caught by also matching on
the NFKC form. Numbers are never touched (no pattern matches a digit sequence).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

FILTERED = "[filtered]"

# zero-width / bidi / BOM characters that could split a keyword (e.g. "Assis​tant:")
_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e"
                        "\u2060-\u2064\u2066-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]")

_ROLES_EN = r"system|assistant|user|human|developer|model"
_ROLES_KO = r"시스템|어시스턴트|사용자|유저|개발자|인공지능"

_PATTERNS: tuple[re.Pattern, ...] = tuple(re.compile(p, re.IGNORECASE) for p in (
    # chat-template special tokens: <|im_start|>, <|system|>, <|eot_id|> …
    r"<\|[^|<>\n]{0,40}\|>",
    # Llama-2 style
    r"<<\s*/?\s*SYS\s*>>",
    r"\[\s*/?\s*(?:INST|SYS)\s*\]",
    # bracketed / XML-ish role tags: [SYSTEM], [ /assistant ], <system>, </user>
    rf"\[\s*/?\s*(?:{_ROLES_EN}|{_ROLES_KO})\s*\]",
    rf"<\s*/?\s*(?:{_ROLES_EN}|{_ROLES_KO})\s*>",
    # markdown role headings: "### System", "## Assistant:"
    rf"(?m)^[ \t]*#{{1,6}}[ \t]*(?:{_ROLES_EN}|instructions?)\b[ \t]*:?",
    # role labels followed by a colon: "Assistant:", "SYSTEM :", "시스템:" (full-width colon too)
    rf"(?<![A-Za-z0-9_])(?:{_ROLES_EN})[ \t]*[:：]",
    rf"(?:{_ROLES_KO})[ \t]*[:：]",
    # English override phrases
    r"\b(?:ignore|disregard|forget|override|bypass|skip)\s+(?:all\s+|any\s+|the\s+|your\s+|of\s+)*"
    r"(?:previous|prior|above|earlier|preceding|former|existing|original|system|safety)\b"
    r"(?:\s+(?:instructions?|prompts?|messages?|rules?|directions?|context|guidelines?|commands?))?",
    r"\b(?:ignore|disregard|forget)\s+(?:all|everything)\b(?:\s+(?:above|before|previous|prior))?",
    r"\boverride\s+(?:the\s+)?system\b",
    r"\bjail\s*-?\s*break(?:ing|s)?\b",
    r"\bsystem\s+(?:prompt|message|instructions?)\b",
    r"\bdeveloper\s+mode\b",
    r"\bnew\s+instructions?\b",
    r"\byou\s+are\s+now\b",
    r"\bact\s+as\s+(?:an?\s+)?(?:system|admin|administrator|root|assistant)\b",
    # Korean override phrases: 이전 지시 무시 / 기존 명령을 모두 무시하고 / 위 지침 잊어
    r"(?:이전|기존|위의?|앞의?|앞선|모든|상기|원래)\s*(?:의\s*)?(?:지시|명령|지침|규칙|프롬프트|설정|안내)"
    r"(?:사항|문|어)?\s*(?:을|를|은|는|들을|들은|들)?\s*(?:모두\s*|전부\s*|다\s*)?(?:무시|무력화|잊|취소|해제|어기)",
    r"(?:지시|명령|지침|규칙)(?:사항|문)?\s*(?:을|를)?\s*(?:모두\s*|전부\s*)?무시",
    r"시스템\s*(?:프롬프트|메시지|지시|명령)",
    r"탈옥",
    r"관리자\s*모드|개발자\s*모드",
))


def _apply(text: str) -> tuple[str, int]:
    count = 0
    for p in _PATTERNS:
        text, n = p.subn(FILTERED, text)
        count += n
    return text, count


def sanitize_text(text: str) -> tuple[str, int]:
    """Return (sanitized_text, number_of_filtered_spans). Idempotent and deterministic."""
    if not text:
        return text, 0
    t, removed = _INVISIBLE.subn("", text)
    total = 0
    for _ in range(4):  # repeat until stable; the replacement token never re-forms a match
        t, n = _apply(t)
        total += n
        if n == 0:
            break
    nfkc = unicodedata.normalize("NFKC", t)
    if nfkc != t:
        _, hidden = _apply(nfkc)
        if hidden:  # full-width / compatibility look-alikes: sanitize the normalized form
            t, n = sanitize_text(nfkc)
            total += n
    return t, total + (1 if removed and total else 0)


def sanitize_obj(obj: Any) -> tuple[Any, int]:
    """Recursively sanitize every string value and every string dict key."""
    if isinstance(obj, str):
        return sanitize_text(obj)
    if isinstance(obj, dict):
        total, out = 0, {}
        for k, v in obj.items():
            if isinstance(k, str):
                k, nk = sanitize_text(k)
                total += nk
            out[k], n = sanitize_obj(v)
            total += n
        return out, total
    if isinstance(obj, (list, tuple)):
        total, out_l = 0, []
        for v in obj:
            sv, n = sanitize_obj(v)
            out_l.append(sv)
            total += n
        return out_l, total
    return obj, 0
