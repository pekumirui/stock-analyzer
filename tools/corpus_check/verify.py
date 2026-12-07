from __future__ import annotations

import collections
import os
import sqlite3
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.corpus import tanshin_sections as ts

ZIP, PDF = "tanshin-qualitative-1", "tanshin-pdf-1"


def corpus_docs():
    path = Path(os.environ["PROD_RO_DB"]).parent / "data" / "corpus" / "corpus.db"
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    q = ("SELECT doc_id, doc_type, extractor, available_at, text FROM sections "
         "WHERE source = 'tdnet' AND section = 'qualitative' ORDER BY id")
    for doc_id, doc_type, extractor, available_at, text in con.execute(q):
        yield {"doc_id": doc_id, "doc_type": doc_type, "extractor": extractor, "available_at": available_at, "text": text}


def dump_docs(path: str):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from load import docs

    yield from docs(path)


def shape_ok(line: ts.Line) -> bool:
    key = ts.heading_key(line.text)
    if line.drop is ts.Drop.UNIT:
        return bool(ts.UNIT.match(ts._compact(line.text)))
    if line.drop is ts.Drop.EMPTY_HEADING:
        return key in ts.HEADINGS or key in ts.TOP_LEVEL_HEADINGS
    return ts.PROSE not in line.text


def q(values: list[int]) -> str:
    if len(values) < 2:
        return "-"
    cuts = statistics.quantiles(values, n=10)
    return f"p10 {cuts[0]:.0f} p50 {statistics.median(values):.0f} p90 {cuts[-1]:.0f}"


def main() -> int:
    source = corpus_docs() if "PROD_RO_DB" in os.environ else dump_docs(sys.argv[1])
    groups = collections.defaultdict(lambda: {
        "docs": 0, "chars": 0, "has": collections.Counter(), "sizes": collections.defaultdict(list),
        "drop_chars": collections.Counter(), "drop_lines": collections.Counter(), "bad_shape": collections.Counter(),
        "none": 0, "lossless": 0, "in_order": 0, "examples": collections.defaultdict(list),
        "split_runs": collections.Counter(),
    })
    for d in source:
        ex = d["extractor"]
        at = str(d.get("available_at") or "")
        g = groups[ex]
        targets = [g, groups[f"{ex} {d['doc_type']}"]]
        if ex == PDF and "2025-08" <= at[:7] <= "2025-12":
            targets.append(groups[f"{ex} 2025-08〜12 {d['doc_type']}"])
        text = d["text"]
        labelled = ts.lines(text)
        parts = ts.split(text)
        for target in targets:
            target["docs"] += 1
            target["chars"] += len(text)
            for name, body in parts.items():
                target["has"][name] += 1
                target["sizes"][name].append(len(body))
            if not set(parts) - {"other"}:
                target["none"] += 1
        dropped = [ln for ln in labelled if ln.drop]
        for ln in dropped:
            g["drop_chars"][ln.drop] += len(ln.text) + 1
            g["drop_lines"][ln.drop] += 1
            if not shape_ok(ln):
                g["bad_shape"][ln.drop] += 1
                if len(g["examples"]["shape"]) < 10:
                    g["examples"]["shape"].append((d["doc_id"], ln.drop.value, ln.text[:60]))
        joined = "\n".join(parts.values())
        whole = collections.Counter(text.split("\n"))
        rebuilt = collections.Counter(joined.split("\n") if joined else []) + collections.Counter(ln.text for ln in dropped)
        if whole == rebuilt:
            g["lossless"] += 1
        elif len(g["examples"]["lossless"]) < 10:
            g["examples"]["lossless"].append(d["doc_id"])
        if joined == "\n".join(ln.text for ln in labelled if ln.section):
            g["in_order"] += 1
        else:
            kept = [x for x in labelled if x.section]
            runs = [ln.section for i, ln in enumerate(kept) if i == 0 or kept[i - 1].section != ln.section]
            g["split_runs"].update(name for name, c in collections.Counter(runs).items() if c > 1)
        if not set(parts) - {"other"} and len(g["examples"]["none"]) < 10:
            g["examples"]["none"].append(d["doc_id"])
    for name in sorted(groups):
        g = groups[name]
        print(f"== {name} 通数 {g['docs']} 字数 {g['chars']}")
        for section in ts.SECTIONS:
            sizes = g["sizes"][section]
            print(f"  {section:20s} 通数 {g['has'][section]:6d} ({g['has'][section] / g['docs']:6.1%}) "
                  f"字数 {sum(sizes):11d} ({sum(sizes) / g['chars']:6.1%}) {q(sizes)}")
        print(f"  どの章も取れず「その他」だけ: {g['none']}")
        if name in (ZIP, PDF):
            for kind in ts.Drop:
                print(f"  落とした {kind.value:16s} 行 {g['drop_lines'][kind]:8d} 字 {g['drop_chars'][kind]:10d} "
                      f"({g['drop_chars'][kind] / g['chars']:.2%}) 形の合わない行 {g['bad_shape'][kind]}")
            print(f"  文章を失っていない（行の多重集合が一致）: {g['lossless']} / {g['docs']}")
            print(f"  章を順につなぐと元の順と同じ: {g['in_order']} / {g['docs']}（違う書類で 2 か所以上に分かれた章: {dict(g['split_runs'])}）")
            for kind, values in g["examples"].items():
                print(f"  例 {kind}: {values}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
