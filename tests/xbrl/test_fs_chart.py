from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from app.xbrl.fs_chart import chart_series

M = 1_000_000


def col(end: str, pt: str, values: dict[str, float], consolidated: bool = True,
        standard: str | None = "JPGAAP") -> SimpleNamespace:
    day = date.fromisoformat(end)
    return SimpleNamespace(primary=SimpleNamespace(period_type=pt, period_end=day), period_end=day,
                           values={k: v * M for k, v in values.items()}, consolidated=consolidated, standard=standard)


def test_pl_quarter_is_cumulative_minus_previous_quarter():
    run = [
        col("2025-06-30", "Q1", {"NetSales": 100, "OperatingIncome": 10}),
        col("2025-09-30", "Q2", {"NetSales": 250, "OperatingIncome": 30}),
        col("2025-12-31", "Q3", {"NetSales": 360, "OperatingIncome": 35}),
        col("2026-03-31", "FY", {"NetSales": 500, "OperatingIncome": 50}),
    ]
    out = chart_series(run, run[1:], "PL", {})
    assert out["series"]["net_sales"] == [250 * M, 360 * M, 500 * M]
    assert out["quarter"]["net_sales"] == [150 * M, 110 * M, 140 * M]
    assert out["quarter"]["operating_income"] == [20 * M, 5 * M, 15 * M]


def test_pl_quarter_is_blank_without_the_previous_quarter():
    run = [
        col("2025-09-30", "Q2", {"NetSales": 250}),
        col("2026-03-31", "FY", {"NetSales": 500}),
        col("2026-06-30", "Q1", {"NetSales": 130}),
    ]
    out = chart_series(run, run, "PL", {})
    assert out["quarter"]["net_sales"] == [None, None, 130 * M]


def test_pl_quarter_of_a_shortened_year_is_the_year_minus_its_last_quarter():
    run = [
        col("2025-07-31", "Q3", {"NetSales": 24827}, consolidated=False),
        col("2025-10-31", "FY", {"NetSales": 34289}),
        col("2026-01-31", "Q1", {"NetSales": 10856}),
        col("2026-04-30", "FY", {"NetSales": 21006}),
        col("2026-07-31", "Q1", {"NetSales": 10443}),
    ]
    out = chart_series(run, run, "PL", {})
    assert out["quarter"]["net_sales"] == [None, 9462 * M, 10856 * M, 10150 * M, 10443 * M]


def test_pl_quarter_of_an_eight_month_year_is_blank_because_the_rest_is_two_months():
    run = [col("2025-06-30", "Q1", {"NetSales": 100}), col("2025-09-30", "Q2", {"NetSales": 200}),
           col("2025-11-30", "FY", {"NetSales": 270})]
    assert chart_series(run, run, "PL", {})["quarter"]["net_sales"] == [100 * M, 100 * M, None]


def test_pl_quarter_of_a_full_year_skips_a_missing_third_quarter():
    run = [col("2025-09-30", "Q2", {"NetSales": 250}), col("2026-03-31", "FY", {"NetSales": 500})]
    assert chart_series(run, run, "PL", {})["quarter"]["net_sales"] == [None, None]


def test_pl_quarter_crosses_the_switch_to_consolidated_and_marks_it():
    from app.xbrl.fs_chart import basis_changed

    run = [col("2025-06-30", "Q1", {"NetSales": 100}, consolidated=False), col("2025-09-30", "Q2", {"NetSales": 250})]
    assert chart_series(run, run, "PL", {})["quarter"]["net_sales"] == [100 * M, 150 * M]
    assert [basis_changed(run, i) for i in range(2)] == [False, True]


def test_pl_quarter_is_blank_across_standard_change():
    run = [col("2025-03-31", "Q1", {"NetSales": 100}), col("2025-06-30", "Q2", {"NetSales": 250}),
           col("2025-09-30", "Q3", {"NetSales": 390}, standard="IFRS"),
           col("2025-12-31", "FY", {"NetSales": 520}, standard="IFRS")]
    assert chart_series(run, run, "PL", {})["quarter"]["net_sales"] == [100 * M, 150 * M, None, 130 * M]


def test_net_income_prefers_owners_of_parent_and_falls_back_to_profit_loss():
    run = [
        col("2025-03-31", "FY", {"ProfitLoss": 90}),
        col("2026-03-31", "FY", {"ProfitLoss": 120, "ProfitLossAttributableToOwnersOfParent": 100}),
    ]
    assert chart_series(run, run, "PL", {})["series"]["net_income"] == [90 * M, 100 * M]


def test_net_sales_falls_back_to_company_total_revenue_label():
    run = [col("2026-03-31", "FY", {"ext:SalesOfProductsIFRS": 45, "ext:TotalNetRevenuesIFRS": 50})]
    labels = {"ext:SalesOfProductsIFRS": "商品・製品売上収益", "ext:TotalNetRevenuesIFRS": "営業収益合計"}
    assert chart_series(run, run, "PL", labels)["series"]["net_sales"] == [50 * M]


def test_ifrs_bs_and_cf_items():
    bs = [col("2026-03-31", "FY", {"CurrentAssetsIFRS": 3, "NonCurrentAssetsIFRS": 5, "AssetsIFRS": 8,
                                    "TotalCurrentLiabilitiesIFRS": 2, "NonCurrentLabilitiesIFRS": 2, "EquityIFRS": 4})]
    s = chart_series(bs, bs, "BS", {})["series"]
    assert [s[k][0] / M for k in ("current_assets", "noncurrent_assets", "current_liabilities",
                                  "noncurrent_liabilities", "net_assets")] == [3, 5, 2, 2, 4]
    cf = [col("2026-03-31", "FY", {"NetCashProvidedByUsedInOperatingActivitiesIFRS": 10,
                                    "NetCashProvidedByUsedInInvestingActivitiesIFRS": -4,
                                    "NetCashProvidedByUsedInFinancingActivitiesIFRS": -3,
                                    "CashAndCashEquivalentsIFRS": 20})]
    out = chart_series(cf, cf, "CF", {})
    assert "quarter" not in out
    assert [out["series"][k][0] / M for k in ("operating_cf", "investing_cf", "financing_cf", "cash_end")] == [10, -4, -3, 20]
