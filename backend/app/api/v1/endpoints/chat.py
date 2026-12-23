"""
Alphawise Chat & AI Copilot Endpoint
====================================
Provides endpoints for:
  1. Interactive AI Copilot chat (/api/v1/chat): answers questions based on
     the user's invested stocks, optimal allocations, risk statistics,
     and general stock queries with live yfinance data.
  2. Dynamic Commentary Regeneration (/api/v1/memo/regenerate): allows the user
     to re-roll the Institutional Memo or WallStreetBets Roast on demand.
"""

import logging
from typing import Any, Dict, Optional
from fastapi import APIRouter, HTTPException

from app.models.request import ChatRequest, RegenerateMemoRequest
from app.models.response import ChatResponse, AiCommentary, InstitutionalMemo, RoastMemo
from app.services.llm_service import LLMService
from app.services.ai_diagnostics import DiagnosticsEngine
from app.services.portfolio_agent import PortfolioAgent

logger = logging.getLogger("alphawise.chat")
router = APIRouter(tags=["AI Copilot"])


async def _enrich_portfolio_context_if_needed(
    portfolio_context: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    If the user asks the Copilot about their portfolio before clicking
    'Run Institutional Optimization' (or after editing weights in the sidebar),
    automatically run the quantitative pipeline so Groq always sees real,
    up-to-date Sharpe, volatility, N_eff, VaR, stress tests, and rebalances.
    """
    if not portfolio_context or not isinstance(portfolio_context, dict):
        return portfolio_context

    # Already has full optimized metrics matching the user's current inputs
    if portfolio_context.get("is_optimized") is True and not portfolio_context.get("holdings_modified"):
        return portfolio_context

    # Backward-compatibility: caller passed pre-computed metrics without explicit is_optimized flag
    if (
        "is_optimized" not in portfolio_context
        and ("curr_sharpe" in portfolio_context or "opt_sharpe" in portfolio_context)
    ):
        return portfolio_context

    raw_holdings = portfolio_context.get("entered_holdings") or portfolio_context.get("curr_weights") or {}
    tickers = [str(t).strip().upper() for t in raw_holdings.keys() if str(t).strip()]
    if len(tickers) < 2:
        return portfolio_context

    # Normalize weights to sum to 1.0 (handle percentage inputs like 25.0 or decimal 0.25)
    vals = {t: max(0.0, float(raw_holdings[k] or 0.0)) for t, k in zip(tickers, raw_holdings.keys())}
    total_w = sum(vals.values())
    if total_w > 0:
        norm_weights = {t: v / total_w for t, v in vals.items()}
    else:
        norm_weights = {t: 1.0 / len(tickers) for t in tickers}

    lookback_years = int(portfolio_context.get("lookback_years", 3) or 3)
    risk_free_rate = float(portfolio_context.get("risk_free_rate", 0.045) or 0.045)
    if risk_free_rate > 1.0:
        risk_free_rate = risk_free_rate / 100.0
    max_asset_weight = float(portfolio_context.get("max_asset_weight", 1.0) or 1.0)
    if max_asset_weight > 1.0:
        max_asset_weight = max_asset_weight / 100.0

    try:
        agent = PortfolioAgent.get_instance()
        res = await agent.run_full_pipeline(
            tickers=tickers,
            current_weights=norm_weights,
            lookback_years=max(1, min(lookback_years, 10)),
            risk_free_rate=max(0.0, min(risk_free_rate, 0.2)),
            max_asset_weight=max(0.1, min(max_asset_weight, 1.0)),
            frontier_points=12,
        )
        d = res.model_dump()
        curr = d["current_portfolio"]
        opt = d["max_sharpe_portfolio"]
        risk = d["risk_metrics"]
        enriched = dict(portfolio_context)
        enriched.update({
            "is_optimized": True,
            "auto_computed_for_chat": True,
            "holdings_modified": False,
            "metadata": d["metadata"],
            "tickers": d["metadata"]["tickers"],
            "curr_weights": curr["weights"],
            "opt_weights": opt["weights"],
            "curr_ret": curr["expected_return"],
            "curr_vol": curr["volatility"],
            "curr_sharpe": curr["sharpe_ratio"],
            "opt_ret": opt["expected_return"],
            "opt_vol": opt["volatility"],
            "opt_sharpe": opt["sharpe_ratio"],
            "current_portfolio": curr,
            "max_sharpe_portfolio": opt,
            "min_volatility_portfolio": d["min_volatility_portfolio"],
            "risk_parity_portfolio": d.get("risk_parity_portfolio"),
            "hrp_portfolio": d.get("hrp_portfolio"),
            "effective_bets": risk["effective_bets"],
            "risk_metrics": {
                "effective_bets": risk["effective_bets"],
                "annualized_returns": risk["annualized_returns"],
                "annualized_volatilities": risk["annualized_volatilities"],
                "correlation_matrix": risk["correlation_matrix"],
                "var_95": risk.get("var_95"),
                "var_99": risk.get("var_99"),
                "cvar_95": risk.get("cvar_95"),
                "cvar_99": risk.get("cvar_99"),
                "max_drawdown": risk.get("max_drawdown"),
                "sortino_ratio": risk.get("sortino_ratio"),
                "shrinkage_intensity": risk.get("shrinkage_intensity"),
                "return_estimator": risk.get("return_estimator"),
            },
            "var_95": risk.get("var_95"),
            "cvar_95": risk.get("cvar_95"),
            "max_drawdown": risk.get("max_drawdown"),
            "health_score": d.get("health_score"),
            "rebalance_actions": d.get("rebalance_actions", []),
            "stress_tests": d.get("stress_tests", []),
        })
        return enriched
    except Exception as exc:
        logger.warning("Auto-enriching portfolio context for chat failed: %s", exc)
        return portfolio_context


@router.post(
    "/chat",
    response_model=ChatResponse,
    summary="Interactive Portfolio & Stock Copilot Chat",
)
async def chat_with_copilot(req: ChatRequest):
    """
    Multi-turn financial chat co-pilot:
      - Uses active portfolio holdings & metrics for portfolio queries.
      - Auto-computes live quantitative metrics if user has entered holdings
        but hasn't pressed Optimize yet.
      - Resolves stock queries using real-time yfinance market metrics.
      - Powered by Groq or OpenAI-compatible backend.
    """
    try:
        history_dicts = [h.model_dump() for h in req.conversation_history]
        enriched_context = await _enrich_portfolio_context_if_needed(req.portfolio_context)
        result = await LLMService.chat_copilot(
            message=req.message,
            conversation_history=history_dicts,
            portfolio_context=enriched_context,
        )
        return ChatResponse(
            status="success",
            reply=result["reply"],
            mentioned_tickers=result.get("mentioned_tickers", []),
            live_data=result.get("live_data", {}),
            model=result.get("model", "unknown"),
        )
    except Exception as exc:
        logger.exception("Error in copilot chat: %s", exc)
        raise HTTPException(
            status_code=500,
            detail=f"Copilot inference error: {str(exc)}",
        )


@router.post(
    "/memo/regenerate",
    summary="Regenerate Institutional Memo or FinTwit Roast with AI",
)
async def regenerate_memos(req: RegenerateMemoRequest):
    """
    Regenerates the Institutional Memo or WSB Roast for an existing portfolio.
    Falls back to deterministic generation if LLM is unavailable.
    """
    ctx = req.portfolio_context
    tickers = ctx.get("tickers", [])
    curr_weights = ctx.get("curr_weights", {})
    opt_weights = ctx.get("opt_weights", {})
    curr_ret = float(ctx.get("curr_ret", 0.10))
    curr_vol = float(ctx.get("curr_vol", 0.15))
    curr_sharpe = float(ctx.get("curr_sharpe", 0.8))
    opt_ret = float(ctx.get("opt_ret", 0.15))
    opt_vol = float(ctx.get("opt_vol", 0.12))
    opt_sharpe = float(ctx.get("opt_sharpe", 1.2))
    enb = float(ctx.get("effective_bets", 2.0))
    health = ctx.get("health_score", {"grade": "B", "score": 75, "rating": "Balanced"})
    rebalances = ctx.get("rebalance_actions", [])
    stresses = ctx.get("stress_tests", [])

    # Default fallback from rule engine
    baseline = DiagnosticsEngine.generate_plain_english_memos(
        tickers=tickers,
        curr_weights=curr_weights,
        opt_weights=opt_weights,
        curr_ret=curr_ret,
        curr_vol=curr_vol,
        curr_sharpe=curr_sharpe,
        opt_ret=opt_ret,
        opt_vol=opt_vol,
        opt_sharpe=opt_sharpe,
        effective_bets=enb,
        health_score=health,
        rebalance_actions=rebalances,
        stress_tests=stresses,
    )

    inst_memo = baseline["institutional_memo"]
    roast_memo = baseline["roast_memo"]

    # Try Groq LLM generation if configured
    if LLMService.is_configured():
        if req.mode in ("institutional", "both"):
            llm_inst = await LLMService.generate_institutional_memo(
                tickers=tickers,
                curr_weights=curr_weights,
                opt_weights=opt_weights,
                curr_ret=curr_ret,
                curr_vol=curr_vol,
                curr_sharpe=curr_sharpe,
                opt_ret=opt_ret,
                opt_vol=opt_vol,
                opt_sharpe=opt_sharpe,
                effective_bets=enb,
                health_score=health,
                rebalance_actions=rebalances,
                stress_tests=stresses,
            )
            if llm_inst:
                inst_memo = llm_inst

        if req.mode in ("roast", "both"):
            llm_roast = await LLMService.generate_roast_memo(
                tickers=tickers,
                curr_weights=curr_weights,
                opt_weights=opt_weights,
                curr_ret=curr_ret,
                curr_vol=curr_vol,
                curr_sharpe=curr_sharpe,
                opt_sharpe=opt_sharpe,
                effective_bets=enb,
                rebalance_actions=rebalances,
            )
            if llm_roast:
                roast_memo = llm_roast

    return {
        "status": "success",
        "institutional_memo": inst_memo,
        "roast_memo": roast_memo,
        "source": "groq_llm" if LLMService.is_configured() else "rule_engine",
    }
