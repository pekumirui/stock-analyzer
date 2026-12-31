from datetime import datetime

import pytest

from app.db import SessionLocal
from app.fin_model.actuals import build_actuals, model_context
from tests.fin_model.test_fin_model_actuals import statements
from tests.xbrl.test_three_statements import Seeder, x


@pytest.fixture(scope="module", autouse=True)
def _seeded(_fresh_db_per_file):
    seed = Seeder()
    code = "68570"
    seed.stock(code, "テスト")
    for n, s in enumerate(statements(code)[:4], 1):
        s.type_of_document = s.type_of_document.replace("_JP", "_IFRS")
        seed.db.add(s)
        if n == 4:
            continue
        end = s.period_end.isoformat()
        seed.filing(100 + n, "tdnet", f"Q{n}", end, f"{s.disclosed_date} 15:30:00", code=code, standard="IFRS")
        values = {
            "NetSalesIFRS": 100000 * n,
            "GrossProfitIFRS": 80000 * n,
            "SellingGeneralAndAdministrativeExpensesIFRS": [50514, 105868, 162064][n - 1],
            "OperatingProfitLossIFRS": 20000 * n,
        }
        seed.facts(100 + n, end, [x(key, "d", value, "jpigp_cor") for key, value in values.items()],
                   start=s.period_start.isoformat())
        seed.roles(100 + n, [("ConsolidatedStatementOfProfitOrLossIFRS", "PL", True, True, list(values))])

    switch_code = "68580"
    seed.stock(switch_code, "区分移行")
    for n, s in enumerate(statements(switch_code)[:4], 1):
        consolidated = n >= 3
        standard = "IFRS" if n == 4 else "JPGAAP"
        basis = "Consolidated" if consolidated else "NonConsolidated"
        suffix = "IFRS" if standard == "IFRS" else "JP"
        s.disclosure_no = s.disclosure_no[:-1] + "2"
        s.type_of_document = f"{s.type_of_period}FinancialStatements_{basis}_{suffix}"
        seed.db.add(s)
        end = s.period_end.isoformat()
        ptype = "FY" if n == 4 else f"Q{n}"
        seed.filing(200 + n, "tdnet", ptype, end, f"{s.disclosed_date} 15:30:00", code=switch_code, standard=standard)
        ns = "jpigp_cor" if standard == "IFRS" else "jppfs_cor"
        sfx = "IFRS" if standard == "IFRS" else ""
        op_el = "OperatingProfitLossIFRS" if standard == "IFRS" else "OperatingIncome"
        values = {
            f"NetSales{sfx}": 100000 * n,
            f"GrossProfit{sfx}": 80000 * n,
            f"SellingGeneralAndAdministrativeExpenses{sfx}": [10000, 22000, 40000, 60000][n - 1],
            op_el: 20000 * n,
        }
        seed.facts(200 + n, end, [x(key, "d", value, ns) for key, value in values.items()],
                   consolidated=consolidated, start=s.period_start.isoformat())
        role = "ConsolidatedStatementOfProfitOrLossIFRS" if standard == "IFRS" else (
            "ConsolidatedStatementOfIncome" if consolidated else "StatementOfIncome")
        seed.roles(200 + n, [(role, "PL", consolidated, True, list(values))])
    seed.close()


def test_販管費はIFRSの開示累計から単独にし未開示期と締切後は空欄():
    code = "68570"
    with SessionLocal() as db:
        before = build_actuals(db, code, as_of=datetime(2025, 6, 10, 15, 29))["quarters"]
        assert before["2025-3Q"]["sga"] is None
        quarters = model_context(db, code)["actuals"]["quarters"]
        assert [v["sga"] for v in quarters.values()] == [50514, 55354, 56196, None]
        assert not build_actuals(db, code, consolidation="non_consolidated")["quarters"]


def test_販管費は連結開始前の個別も拾い連結区分や会計基準をまたぐ期は空欄():
    code = "68580"
    with SessionLocal() as db:
        quarters = build_actuals(db, code)["quarters"]
        assert [quarters[q]["sga"] for q in ("2025-1Q", "2025-2Q", "2025-3Q", "2025-4Q")] == [10000, 12000, None, None]
        alone = build_actuals(db, code, consolidation="non_consolidated")["quarters"]
        assert [alone[q]["sga"] for q in ("2025-1Q", "2025-2Q")] == [10000, 12000]
