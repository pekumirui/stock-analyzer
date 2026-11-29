from __future__ import annotations

import re

_CODE4_HEAD_RE = re.compile(r"^[0-9][0-9A-Z]{3}$")


def to_code4(company_code: str) -> str:
    code = re.sub(r"\s+", "", company_code or "")
    if not code:
        return ""
    if len(code) == 4:
        return code
    if len(code) >= 5:
        head = code[:4]
        if _CODE4_HEAD_RE.match(head):
            return head
    return code


def jq_lookup_code(company_code: str) -> str:
    code4 = to_code4(company_code)
    if not code4:
        return ""
    return code4 + "0"
