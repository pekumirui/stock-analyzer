from pathlib import Path

from tools.dataflow.render import load_entries

ROOT = Path(__file__).resolve().parents[2]
STATEMENTS_WRITERS = {"jobs/market/run_batch.py", "jobs/xbrl/xbrl_statements.py"}


def test_only_the_market_batch_and_xbrl_statements_write_statements():
    _, entries = load_entries(ROOT)
    writers = {e.name for e in entries if "statements" in e.writes()}
    assert writers == STATEMENTS_WRITERS, (
        f"statements を書く入口が変わった: 増えた {sorted(writers - STATEMENTS_WRITERS)} / "
        f"減った {sorted(STATEMENTS_WRITERS - writers)}。決算速報の正本は J-Quants（run_batch）と"
        "短信 XBRL（xbrl_statements）だけが書く。EDINET や API からは書かない。"
        "XBRL の値で書くなら app/xbrl/statements.py に寄せる。意図した変更なら STATEMENTS_WRITERS と "
        "docs/jobs/xbrl.md「禁止事項」を直す"
    )
