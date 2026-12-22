from __future__ import annotations

import importlib
import pkgutil
import re
from collections.abc import Callable

from jobs.monthly.html_issuers._pages import PAGES

_MODULE_RE = re.compile(r"^i([0-9][0-9A-Z]{3})$")


def _load_parsers() -> dict[str, Callable]:
    out: dict[str, Callable] = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        m = _MODULE_RE.fullmatch(info.name)
        if m is None:
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        out[m.group(1)] = module.parse
    out.update({code: page.parse for code, page in PAGES.items()})
    return dict(sorted(out.items()))


PARSERS: dict[str, Callable] = _load_parsers()


def parse_issuer(html: str, code: str, *, fy_end_month: int | None = None, **_kwargs: object) -> dict:
    from jobs.monthly.html_monthly import assert_html_document_complete
    from jobs.monthly.tdnet_monthly_r2 import display_code

    assert_html_document_complete(html)
    key = display_code(code)
    parser = PARSERS.get(key)
    if parser is None:
        raise ValueError(f"{key} page does not match declaration")
    return parser(html, fy_end_month=fy_end_month)
