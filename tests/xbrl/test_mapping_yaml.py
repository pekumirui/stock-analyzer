from collections import Counter

from app.xbrl.mappings import load_mapping_specs, load_std_items_spec


def _elements():
    return [(str(spec["std_item"]), el) for spec in load_mapping_specs() for el in spec.get("elements") or []]


def test_mappings_are_found():
    assert len(_elements()) > 100


def test_mapping_ns_is_a_namespace_key_not_a_uri():
    bad = [f"{s}: {el['ns']} {el['name']}" for s, el in _elements() if any(ch in str(el["ns"]) for ch in "/:#")]
    assert not bad, f"config/xbrl/mappings の ns は URI でなく namespace_key（jppfs_cor など）で書く: {bad}"


def test_mapping_std_items_are_defined():
    known = {str(item["code"]) for item in load_std_items_spec()}
    bad = sorted({str(spec["std_item"]) for spec in load_mapping_specs()} - known)
    assert not bad, f"config/xbrl/std_items.yaml に無い std_item をマッピングしている: {bad}。標準科目は人に聞いてから足す"


def test_each_element_is_mapped_once_per_std_item_and_standard():
    keys = Counter((s, str(el["ns"]), str(el["name"]), el.get("standard")) for s, el in _elements())
    dup = sorted(k for k, n in keys.items() if n > 1)
    assert not dup, f"同じ要素を同じ std_item・会計基準に二度書かない。後の行の priority が黙って勝つ: {dup}"
