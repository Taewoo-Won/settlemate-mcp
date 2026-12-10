"""Deterministic PII masking applied to every string a tool returns.

Masked: 주민등록번호/외국인등록번호, 카드번호, 휴대전화번호, 계좌번호, 이메일.
Kept on purpose: 사업자등록번호 (NNN-NN-NNNNN) — public, required on 세금계산서.
Amounts are integers in JSON and comma-formatted in Markdown, so they never look like accounts.
"""
from __future__ import annotations

import re
from typing import Any

# 900101-1234567 / 9001011234567 (7th digit 1-8 = gender/century/foreigner code)
_RRN = re.compile(r"(?<![\d-])(\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))[-\s]?([1-8])(\d{6})(?![\d-])")
# 1234-5678-9012-3456 or 16 contiguous digits
_CARD = re.compile(r"(?<![\d-])(\d{4})[-\s]?(\d{4})[-\s]?(\d{4})[-\s]?(\d{4})(?![\d-])")
# 010-1234-5678 / 01012345678
_PHONE = re.compile(r"(?<![\d-])(01[016789])[-\s]?(\d{3,4})[-\s]?(\d{4})(?![\d-])")
# 사업자등록번호 — never masked
_BIZNO = re.compile(r"^\d{3}-\d{2}-\d{5}$")
# 계좌번호: hyphenated digit groups (10-16 digits) or 10-14 contiguous digits
_ACCOUNT_HYPHEN = re.compile(r"(?<![\d-])\d{2,6}(?:-\d{1,7}){1,4}(?![\d-])")
_ACCOUNT_PLAIN = re.compile(r"(?<![\d,.-])\d{10,14}(?![\d,.-])")
_EMAIL = re.compile(r"\b([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_DATE_LIKE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _mask_digits_keep(s: str, keep_head_group: bool = True, keep_tail: int = 2) -> str:
    groups = s.split("-")
    total_digits = sum(len(g) for g in groups)
    out, seen = [], 0
    for gi, g in enumerate(groups):
        chars = []
        for ch in g:
            seen += 1
            keep = (keep_head_group and gi == 0) or seen > total_digits - keep_tail
            chars.append(ch if keep else "*")
        out.append("".join(chars))
    return "-".join(out)


def _account_hyphen(m: re.Match) -> str:
    s = m.group(0)
    digits = sum(c.isdigit() for c in s)
    if _BIZNO.match(s) or _DATE_LIKE.match(s) or not (10 <= digits <= 16):
        return s
    return _mask_digits_keep(s)


def _account_plain(m: re.Match) -> str:
    s = m.group(0)
    return s[:3] + "*" * (len(s) - 5) + s[-2:]


def mask_text(text: str) -> tuple[str, int]:
    """Return (masked_text, number_of_masked_spans)."""
    count = 0

    def sub(pattern: re.Pattern, repl, s: str) -> str:
        nonlocal count

        def _r(m: re.Match) -> str:
            nonlocal count
            new = repl(m)
            if new != m.group(0):
                count += 1
            return new

        return pattern.sub(_r, s)

    t = text
    t = sub(_RRN, lambda m: f"{m.group(1)}-{m.group(2)}******", t)
    t = sub(_CARD, lambda m: f"{m.group(1)}-****-****-{m.group(4)}", t)
    t = sub(_PHONE, lambda m: f"{m.group(1)}-****-{m.group(3)}", t)
    t = sub(_ACCOUNT_HYPHEN, _account_hyphen, t)
    t = sub(_ACCOUNT_PLAIN, _account_plain, t)
    t = sub(_EMAIL, lambda m: f"{m.group(1)}***@{m.group(3)}", t)
    return t, count


def mask_obj(obj: Any) -> tuple[Any, int]:
    """Recursively mask every string value (dict keys untouched)."""
    if isinstance(obj, str):
        return mask_text(obj)
    if isinstance(obj, dict):
        total, out = 0, {}
        for k, v in obj.items():
            out[k], n = mask_obj(v)
            total += n
        return out, total
    if isinstance(obj, (list, tuple)):
        total, out_l = 0, []
        for v in obj:
            mv, n = mask_obj(v)
            out_l.append(mv)
            total += n
        return out_l, total
    return obj, 0
