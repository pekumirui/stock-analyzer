from fastapi import APIRouter

from . import chart, earnings, holders, literature, literature_upload, market, market_breadth, market_heatmap, model, pts, ranking, report, screener, stats, stock, stock_decks, stock_facilities, stock_filings, stocks, supply
from .monthly import router_v1

router = APIRouter(prefix="/api")
for _mod in (market, market_breadth, market_heatmap, earnings, chart, screener, pts, ranking, stocks, stock, stock_filings, stock_decks, stock_facilities, holders, supply, stats, model, report, literature, literature_upload):
    router.include_router(_mod.router)

__all__ = ["router", "router_v1"]
