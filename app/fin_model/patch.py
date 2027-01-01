from __future__ import annotations

from collections.abc import Collection, Mapping
from copy import deepcopy
from typing import Any

SETTABLE_KEYS = ("meta", "horizon", "theses", "plAnchors", "actualOverrides", "scenarios", "segments", "nextQuarter")
REPORT_SETTABLE_KEYS = ("stance", "stanceReason", "bullSurvived", "bearSurvived", "rejected", "sources", "sections")
_ANCHORS = ("after", "before")
_ITEM_KEYS = ("id", "name", "rowId")


def _row_ids(rows: list[Any]) -> list[str | None]:
    return [row.get("id") if isinstance(row, dict) else None for row in rows]


def _item_name(item: Any) -> str | None:
    return next((item[key] for key in _ITEM_KEYS if isinstance(item.get(key), str)), None) if isinstance(item, dict) else None


def _slot(node: Any, part: str, path: str) -> Any:
    if isinstance(node, dict):
        if part in node:
            return part
        raise ValueError(f"set の {path}: {part} は無い。あるのは {list(node)}")
    if isinstance(node, list):
        names = [_item_name(item) for item in node]
        if names.count(part) == 1:
            return names.index(part)
        if names.count(part) > 1:
            raise ValueError(f"set の {path}: {part} が {names.count(part)} 件ある。0 から数えた番号で指す")
        if part.isdecimal() and int(part) < len(node):
            return int(part)
        raise ValueError(f"set の {path}: {part} は無い。あるのは {names}（番号なら 0〜{len(node) - 1}）")
    raise ValueError(f"set の {path}: {part} の手前が値なので、その先は指せない")


def _set_path(doc: dict[str, Any], path: str, value: Any) -> None:
    *way, last = path.split(".")
    node: Any = doc
    for part in way:
        node = node[_slot(node, part, path)]
    node[last if isinstance(node, dict) else _slot(node, last, path)] = value


def with_set(doc: Mapping[str, Any], updates: object, whole: Collection[str], inside: Collection[str] = ()) -> dict[str, Any]:
    if not isinstance(updates, dict):
        raise ValueError(f"set は {list(whole)} のうち置き換えるキーのオブジェクトです。")
    unknown = sorted(key for key in updates
                     if key not in whole and not ("." in key and key.partition(".")[0] in (*whole, *inside)))
    if unknown:
        raise ValueError(f"set で置き換えられないキー {unknown}。使えるのは {list(whole)} と、その中を . でたどる道")
    out = deepcopy(dict(doc))
    for key, value in updates.items():
        if "." in key:
            _set_path(out, key, value)
        elif key == "actualOverrides" and value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def patched(doc: Mapping[str, Any], body: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, list[str]]]:
    rows = doc.get("rows")
    if not isinstance(rows, list):
        raise ValueError("元の文書の rows が配列でないので、変更点を当てられない。文書を丸ごと送り直す。")
    rows = list(rows)
    changes: dict[str, list[str]] = {"replaced": [], "added": [], "deleted": [], "set": []}

    deletes = body.get("delete_rows", [])
    if not isinstance(deletes, list) or not all(isinstance(row_id, str) for row_id in deletes):
        raise ValueError("delete_rows は行 id の配列です。")
    for row_id in deletes:
        if row_id not in _row_ids(rows):
            raise ValueError(f"delete_rows の行 {row_id} は無い。")
        rows.pop(_row_ids(rows).index(row_id))
        changes["deleted"].append(row_id)

    given = body.get("rows", [])
    if not isinstance(given, list):
        raise ValueError("rows は行の配列です。")
    for item in given:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ValueError("rows の各要素は id を持つ行のオブジェクトです。")
        row = {key: value for key, value in item.items() if key not in _ANCHORS}
        row_id = row["id"]
        anchors = [(key, item[key]) for key in _ANCHORS if key in item]
        if len(anchors) > 1:
            raise ValueError(f"行 {row_id}: after と before は片方だけ書く。")
        existing = _row_ids(rows)
        at = existing.index(row_id) if row_id in existing else None
        if anchors:
            key, anchor = anchors[0]
            if anchor == row_id or anchor not in existing:
                raise ValueError(f"行 {row_id}: {key} の行 {anchor} は無い（自分自身も指せない）。")
            if at is not None:
                rows.pop(at)
            spot = _row_ids(rows).index(anchor)
            rows.insert(spot + 1 if key == "after" else spot, row)
        elif at is not None:
            rows[at] = row
        else:
            rows.append(row)
        changes["replaced" if at is not None else "added"].append(row_id)

    updates = body.get("set", {})
    out = with_set({**doc, "rows": rows}, updates, SETTABLE_KEYS, ("rows",))
    changes["set"] = list(updates)
    return out, changes
