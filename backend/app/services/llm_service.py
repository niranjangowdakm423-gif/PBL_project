"""
Alphawise LLM Service — Groq & OpenAI-Compatible Inference Layer
================================================================
Provides high-speed quantitative narrative generation and interactive
portfolio/stock chatbot assistance using Groq (Llama 3.3 70B / 3.1 8B)
or any OpenAI-compatible API (including Ollama).

Features:
  1. Dynamic Institutional CIO Investment Memo generation
  2. Spicy FinTwit / WallStreetBets Portfolio Roast generation
  3. Interactive Copilot: answers portfolio allocation questions
     and normal stock market queries with live yfinance real-time context.
  4. Non-blocking graceful fallback: if API key is missing or endpoint
     fails, callers fall back to deterministic analytics.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx
import yfinance as yf

from app.core.config import settings

logger = logging.getLogger("alphawise.llm")


class LLMService:
    """Async client for Groq / OpenAI-compatible LLM endpoints."""

    @classmethod
    def is_configured(cls) -> bool:
        """Returns True if an API key or local LLM base URL is configured."""
        if settings.active_api_key:
            return True
        # If pointing to local Ollama (which does not require a key)
        if "localhost" in settings.active_base_url or "127.0.0.1" in settings.active_base_url:
            return True
        return False

    @classmethod
    async def chat_completion(
        cls,
        messages: List[Dict[str, str]],
        temperature: float = 0.6,
        max_tokens: int = 1000,
        response_format: Optional[Dict[str, str]] = None,
        timeout: float = 12.0,
    ) -> Optional[str]:
        """
        Executes an async chat completion against the configured LLM endpoint.
        Returns the raw message content string, or None upon error.
        """
        if not cls.is_configured():
            logger.info("LLM service not configured (missing GROQ_API_KEY). Using fallback.")
            return None

        headers = {"Content-Type": "application/json"}
        if settings.active_api_key:
            headers["Authorization"] = f"Bearer {settings.active_api_key}"

        payload: Dict[str, Any] = {
            "model": settings.active_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format:
            payload["response_format"] = response_format

        endpoint = f"{settings.active_base_url.rstrip('/')}/chat/completions"


        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(endpoint, headers=headers, json=payload)
                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices", [])
                    if choices:
                        return choices[0]["message"]["content"]
                else:
                    logger.warning(
                        "LLM endpoint %s returned status %d: %s",
                        endpoint,
                        resp.status_code,
                        resp.text[:200],
                    )
        except httpx.TimeoutException:
            logger.warning("LLM request timed out after %.1fs. Falling back.", timeout)
        except Exception as exc:
            logger.warning("LLM call failed (%s). Falling back.", exc)

        return None

    # =========================================================================
    # 1. Dynamic Institutional CIO Memo
    # =========================================================================

    @classmethod
    async def generate_institutional_memo(
        cls,
        tickers: List[str],
        curr_weights: Dict[str, float],
        opt_weights: Dict[str, float],
        curr_ret: float,
        curr_vol: float,
        curr_sharpe: float,
        opt_ret: float,
        opt_vol: float,
        opt_sharpe: float,
        effective_bets: float,
        health_score: Dict[str, Any],
        rebalance_actions: List[Dict[str, Any]],
        stress_tests: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """
        Prompts Groq Llama 3.3 to produce a high-pedigree fiduciary memo.
        """
        system_prompt = (
            "You are a Chief Investment Officer and Chief Risk Officer at a Tier-1 institutional quantitative asset manager.\n"
            "Analyze the quantitative portfolio optimization data and produce an executive-ready Fiduciary Risk & Allocation Memo.\n"
            "Write with precise financial vocabulary (eigenvalue dispersion, tangency ray, factor crowding, Cornish-Fisher tail risk).\n"
            "You must return pure JSON matching this exact schema:\n"
            "{\n"
            '  "title": "Institutional Fiduciary Risk & Allocation Memo",\n'
            '  "health_grade": "A|B|C|D|F",\n'
            '  "health_rating": "<short institutional rating>",\n'
            '  "executive_summary": "<2-3 concise sentences detailing return, vol, and Sharpe gain>",\n'
            '  "diversification_analysis": "<analysis of spectral effective bets and correlation crowding>",\n'
            '  "risk_tail_warning": "<warning regarding simulated macro drawdowns and concentrated risk>",\n'
            '  "rebalance_rationale": "<actionable reallocation thesis explaining top buy/sell trades>"\n'
            "}"
        )

        user_content = json.dumps({
            "tickers": tickers,
            "current_weights": curr_weights,
            "optimal_tangency_weights": opt_weights,
            "current_performance": {
                "annualized_return": f"{curr_ret * 100:.2f}%",
                "annualized_volatility": f"{curr_vol * 100:.2f}%",
                "sharpe_ratio": round(curr_sharpe, 3),
            },
            "optimal_performance": {
                "annualized_return": f"{opt_ret * 100:.2f}%",
                "annualized_volatility": f"{opt_vol * 100:.2f}%",
                "sharpe_ratio": round(opt_sharpe, 3),
            },
            "effective_number_of_bets": round(effective_bets, 2),
            "total_assets": len(tickers),
            "health_grade": health_score.get("grade", "B"),
            "health_score": health_score.get("score", 70),
            "rebalance_actions": rebalance_actions[:5],
            "stress_tests": [
                {"name": s.get("name"), "curr_drawdown": f"{s.get('current_drawdown', 0)*100:.1f}%"}
                for s in stress_tests[:3]
            ],
        })

        raw = await cls.chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.3,
            response_format={"type": "json_object"},
            timeout=10.0,
        )

        if not raw:
            return None

        try:
            parsed = json.loads(raw)
            required_keys = [
                "title", "health_grade", "health_rating",
                "executive_summary", "diversification_analysis",
                "risk_tail_warning", "rebalance_rationale",
            ]
            if all(k in parsed for k in required_keys):
                return parsed
        except Exception as err:
            logger.warning("Failed to parse LLM institutional memo JSON: %s", err)

        return None

    # =========================================================================
    # 2. Dynamic WallStreetBets / FinTwit Roast
    # =========================================================================

    @classmethod
    async def generate_roast_memo(
        cls,
        tickers: List[str],
        curr_weights: Dict[str, float],
        opt_weights: Dict[str, float],
        curr_ret: float,
        curr_vol: float,
        curr_sharpe: float,
        opt_sharpe: float,
        effective_bets: float,
        rebalance_actions: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """
        Prompts Groq Llama 3.3 to mercilessly roast the user's asset allocation.
        """
        system_prompt = (
            "You are an unhinged, hilariously sarcastic WallStreetBets / FinTwit degen roast master.\n"
            "Your mission: roast the user's investment portfolio allocations with ruthless financial humor.\n"
            "Call out their tech bagholding, fake diversification (owning 5 mega-cap tech stocks and thinking they're safe), "
            "boomer bond holdings losing to inflation, or weird meme bets.\n"
            "Use internet finance slang appropriately (Wendy's dumpster, diamond hands, Jensen Huang, money printer, boomer beta).\n"
            "You must return pure JSON with this exact schema:\n"
            "{\n"
            '  "title": "WallStreetBets / FinTwit Teardown",\n'
            '  "headline": "<spicy punchy sarcastic headline in quotes>",\n'
            '  "roast_body": "<a sharp, funny, savage 3-paragraph roast tearing their weights and bets apart>",\n'
            '  "verdict": "Verdict: <actionable sarcastic bottom line>",\n'
            '  "spicy_rating": "🌶️🌶️🌶️ Extreme Roast | 🌶️🌶️ High Heat | 🌶️ Mildly Roasted"\n'
            "}"
        )

        user_content = json.dumps({
            "holdings": curr_weights,
            "current_sharpe": round(curr_sharpe, 2),
            "optimal_sharpe": round(opt_sharpe, 2),
            "effective_bets": f"{effective_bets:.2f} out of {len(tickers)} tickers",
            "volatility": f"{curr_vol * 100:.1f}%",
            "suggested_trades": [
                f"{a['action']} {a['ticker']} ({a['delta_weight']*100:+.1f}%)"
                for a in rebalance_actions[:4]
            ],
        })

        raw = await cls.chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.85,
            response_format={"type": "json_object"},
            timeout=10.0,
        )

        if not raw:
            return None

        try:
            parsed = json.loads(raw)
            required_keys = ["title", "headline", "roast_body", "verdict", "spicy_rating"]
            if all(k in parsed for k in required_keys):
                return parsed
        except Exception as err:
            logger.warning("Failed to parse LLM roast memo JSON: %s", err)

        return None

    # =========================================================================
    # 3. Interactive Copilot: Stock & Portfolio Chat
    # =========================================================================

    @classmethod
    def _extract_tickers(cls, query: str) -> List[str]:
        """Finds likely stock ticker symbols mentioned in the query."""
        # Match $TICKER or standalone uppercase 1-5 letters
        found = set(re.findall(r"\$([A-Za-z]{1,5})", query))
        # Look for common ticker words
        words = re.findall(r"\b[A-Z]{2,5}\b", query)
        common_words = {"AND", "THE", "WHY", "HOW", "WHAT", "WHO", "CAN", "FOR", "BUY", "SELL", "HOLD", "ANY", "WITH"}
        for w in words:
            if w not in common_words:
                found.add(w)
        return list(found)[:3]

    @classmethod
    def fetch_live_stock_info(cls, ticker: str) -> Optional[Dict[str, Any]]:
        """Fetches lightweight real-time data using yfinance for ground truth."""
        try:
            t = yf.Ticker(ticker)
            fast = getattr(t, "fast_info", None)
            if fast and hasattr(fast, "last_price") and fast.last_price is not None:
                price = float(fast.last_price)
                prev_close = float(getattr(fast, "previous_close", price))
                change_pct = ((price - prev_close) / prev_close) * 100 if prev_close else 0.0
                return {
                    "ticker": ticker.upper(),
                    "price": round(price, 2),
                    "change_pct": round(change_pct, 2),
                    "currency": getattr(fast, "currency", "USD"),
                    "market_cap": getattr(fast, "market_cap", None),
                    "year_high": round(float(getattr(fast, "year_high", 0.0)), 2),
                    "year_low": round(float(getattr(fast, "year_low", 0.0)), 2),
                }
            # Fallback to info dict
            info = t.info
            if info and "currentPrice" in info or "regularMarketPrice" in info:
                price = info.get("currentPrice") or info.get("regularMarketPrice")
                return {
                    "ticker": ticker.upper(),
                    "name": info.get("shortName", ticker),
                    "price": price,
                    "change_pct": info.get("regularMarketChangePercent", 0.0),
                    "sector": info.get("sector", "N/A"),
                    "pe_ratio": info.get("trailingPE"),
                    "summary": info.get("longBusinessSummary", "")[:300],
                }
        except Exception as exc:
            logger.debug("yfinance lookup for %s failed: %s", ticker, exc)
        return None

    @classmethod
    def _format_portfolio_context(cls, ctx: Dict[str, Any]) -> str:
        """
        Formats active portfolio holdings and all calculated quantitative
        metrics into a crystal-clear, pre-formatted brief so the LLM never
        misses or misreads raw decimals or nested fields.
        """
        lines: List[str] = []

        def _pct(val: Any) -> str:
            if val is None:
                return "N/A"
            try:
                return f"{float(val) * 100:.2f}%"
            except (TypeError, ValueError):
                return str(val)

        def _num(val: Any, digits: int = 2) -> str:
            if val is None:
                return "N/A"
            try:
                return f"{float(val):.{digits}f}"
            except (TypeError, ValueError):
                return str(val)

        def _fmt_weights(w_map: Optional[Dict[str, Any]]) -> str:
            if not w_map:
                return "None"
            parts = []
            for k, v in sorted(w_map.items(), key=lambda kv: -float(kv[1] or 0)):
                fv = float(v or 0)
                pct_val = fv if fv > 1.01 else fv * 100.0
                parts.append(f"{k}: {pct_val:.1f}%")
            return ", ".join(parts)

        meta = ctx.get("metadata") or {}
        tickers = ctx.get("tickers") or meta.get("tickers") or list((ctx.get("entered_holdings") or ctx.get("curr_weights") or {}).keys())
        lines.append(f"Tickers ({len(tickers)}): {', '.join(tickers)}")

        if meta.get("start_date") and meta.get("end_date"):
            rf = meta.get("risk_free_rate", ctx.get("risk_free_rate"))
            lines.append(
                f"Data Window: {meta['start_date']} to {meta['end_date']} "
                f"({meta.get('data_points', 'N/A')} trading days) | Risk-Free Rate: {_pct(rf)}"
            )
        elif ctx.get("lookback_years"):
            rf = ctx.get("risk_free_rate", 0.045)
            cap = ctx.get("max_asset_weight", 1.0)
            lines.append(
                f"Settings: Lookback={ctx['lookback_years']}y | Risk-Free Rate={_pct(rf)} | Max Asset Cap={_pct(cap)}"
            )

        entered = ctx.get("entered_holdings")
        curr_w = ctx.get("curr_weights") or (ctx.get("current_portfolio") or {}).get("weights")
        if curr_w:
            lines.append(f"Current Portfolio Weights: {_fmt_weights(curr_w)}")
        elif entered:
            lines.append(f"User's Entered Holdings (Sidebar): {_fmt_weights(entered)}")

        curr_p = ctx.get("current_portfolio") or {}
        opt_p = ctx.get("max_sharpe_portfolio") or {}
        min_v = ctx.get("min_volatility_portfolio") or {}
        rp_p = ctx.get("risk_parity_portfolio") or {}
        hrp_p = ctx.get("hrp_portfolio") or {}

        curr_ret = curr_p.get("expected_return", ctx.get("curr_ret"))
        curr_vol = curr_p.get("volatility", ctx.get("curr_vol"))
        curr_sharpe = curr_p.get("sharpe_ratio", ctx.get("curr_sharpe"))
        curr_sortino = curr_p.get("sortino_ratio")

        opt_ret = opt_p.get("expected_return", ctx.get("opt_ret"))
        opt_vol = opt_p.get("volatility", ctx.get("opt_vol"))
        opt_sharpe = opt_p.get("sharpe_ratio", ctx.get("opt_sharpe"))
        opt_sortino = opt_p.get("sortino_ratio")
        opt_w = opt_p.get("weights") or ctx.get("opt_weights")

        if curr_sharpe is not None or opt_sharpe is not None:
            lines.append("\n[Current Portfolio Performance]")
            lines.append(
                f"  Expected Annual Return: {_pct(curr_ret)} | Annual Volatility: {_pct(curr_vol)} | "
                f"Sharpe Ratio: {_num(curr_sharpe, 3)}"
                + (f" | Sortino Ratio: {_num(curr_sortino, 3)}" if curr_sortino is not None else "")
            )

            lines.append("\n[Optimized Max-Sharpe (Tangency) Portfolio]")
            lines.append(
                f"  Expected Annual Return: {_pct(opt_ret)} | Annual Volatility: {_pct(opt_vol)} | "
                f"Sharpe Ratio: {_num(opt_sharpe, 3)}"
                + (f" | Sortino Ratio: {_num(opt_sortino, 3)}" if opt_sortino is not None else "")
            )
            if curr_sharpe is not None and opt_sharpe is not None:
                d_sharpe = float(opt_sharpe) - float(curr_sharpe)
                d_vol = (float(opt_vol or 0) - float(curr_vol or 0)) * 100
                d_ret = (float(opt_ret or 0) - float(curr_ret or 0)) * 100
                lines.append(
                    f"  Improvement vs Current: Sharpe {d_sharpe:+.3f} | Vol {d_vol:+.2f}% | Return {d_ret:+.2f}%"
                )
            if opt_w:
                lines.append(f"  Optimal Weights: {_fmt_weights(opt_w)}")

        if min_v:
            lines.append(
                f"\n[Global Min-Volatility Portfolio] Return: {_pct(min_v.get('expected_return'))} | "
                f"Vol: {_pct(min_v.get('volatility'))} | Sharpe: {_num(min_v.get('sharpe_ratio'), 3)} | "
                f"Weights: {_fmt_weights(min_v.get('weights'))}"
            )
        if rp_p:
            lines.append(
                f"[Risk Parity Portfolio] Return: {_pct(rp_p.get('expected_return'))} | "
                f"Vol: {_pct(rp_p.get('volatility'))} | Sharpe: {_num(rp_p.get('sharpe_ratio'), 3)}"
            )
        if hrp_p:
            lines.append(
                f"[Hierarchical Risk Parity (HRP)] Return: {_pct(hrp_p.get('expected_return'))} | "
                f"Vol: {_pct(hrp_p.get('volatility'))} | Sharpe: {_num(hrp_p.get('sharpe_ratio'), 3)}"
            )

        risk = ctx.get("risk_metrics") or {}
        eff_bets = risk.get("effective_bets", ctx.get("effective_bets"))
        var_95 = risk.get("var_95", ctx.get("var_95"))
        var_99 = risk.get("var_99")
        cvar_95 = risk.get("cvar_95", ctx.get("cvar_95"))
        max_dd = risk.get("max_drawdown", ctx.get("max_drawdown"))
        sortino = risk.get("sortino_ratio")
        shrink = risk.get("shrinkage_intensity")

        if any(v is not None for v in (eff_bets, var_95, cvar_95, max_dd)):
            lines.append("\n[Spectral Diversification & Tail Risk]")
            risk_parts = []
            if eff_bets is not None:
                risk_parts.append(f"Effective Number of Bets (N_eff): {_num(eff_bets, 2)} / {len(tickers)}")
            if var_95 is not None:
                risk_parts.append(f"Cornish-Fisher VaR (95%): {_pct(var_95)}")
            if var_99 is not None:
                risk_parts.append(f"VaR (99%): {_pct(var_99)}")
            if cvar_95 is not None:
                risk_parts.append(f"CVaR / Expected Shortfall (95%): {_pct(cvar_95)}")
            if max_dd is not None:
                risk_parts.append(f"Max Historical Drawdown: {_pct(max_dd)}")
            if sortino is not None:
                risk_parts.append(f"Optimal Sortino Ratio: {_num(sortino, 3)}")
            if shrink is not None:
                risk_parts.append(f"Ledoit-Wolf Shrinkage α: {_num(shrink, 3)}")
            lines.append("  " + " | ".join(risk_parts))

        health = ctx.get("health_score") or {}
        if health.get("score") is not None:
            comps = health.get("component_scores") or {}
            comp_str = ", ".join(f"{k}: {v}" for k, v in comps.items()) if comps else ""
            lines.append(
                f"\n[Portfolio Health Score] {health.get('score')}/100 (Grade {health.get('grade', '?')} — "
                f"{health.get('rating', '')})" + (f" | Breakdown: {comp_str}" if comp_str else "")
            )

        ann_ret = risk.get("annualized_returns") or {}
        ann_vol = risk.get("annualized_volatilities") or {}
        if ann_ret or ann_vol:
            lines.append("\n[Individual Asset Stats (Annualized)]")
            for t in tickers:
                if t in ann_ret or t in ann_vol:
                    lines.append(f"  {t}: Return {_pct(ann_ret.get(t))} | Vol {_pct(ann_vol.get(t))}")

        corr = risk.get("correlation_matrix") or {}
        if corr and len(tickers) >= 2:
            pairs = []
            for i, t1 in enumerate(tickers):
                row = corr.get(t1) or {}
                for t2 in tickers[i + 1:]:
                    if t2 in row and row[t2] is not None:
                        pairs.append((float(row[t2]), t1, t2))
            if pairs:
                pairs.sort(reverse=True)
                top_corr = ", ".join(f"{a}-{b}: {v:.2f}" for v, a, b in pairs[:3])
                low_corr = ", ".join(f"{a}-{b}: {v:.2f}" for v, a, b in pairs[-2:])
                lines.append(f"  Highest Correlations: {top_corr} | Lowest Correlations: {low_corr}")

        rebalances = ctx.get("rebalance_actions") or []
        if rebalances:
            lines.append("\n[Recommended Rebalance Trades (Current -> Optimal)]")
            for a in rebalances:
                lines.append(
                    f"  {a.get('action', 'HOLD')} {a.get('ticker')}: "
                    f"{_pct(a.get('current_weight'))} -> {_pct(a.get('target_weight'))} "
                    f"(Delta: {float(a.get('delta_weight', 0))*100:+.1f}%)"
                )

        stresses = ctx.get("stress_tests") or []
        if stresses:
            lines.append("\n[Historical Crisis Stress Tests]")
            for s in stresses:
                lines.append(
                    f"  {s.get('name')}: Current DD {_pct(s.get('current_drawdown'))} "
                    f"(~{s.get('recovery_months')}m recovery) vs Optimal DD {_pct(s.get('optimal_drawdown'))} "
                    f"(~{s.get('optimal_recovery_months')}m recovery) | Cushion: {float(s.get('drawdown_delta', 0))*100:+.1f}% | "
                    f"Worst: {s.get('worst_asset')} | Best Shelter: {s.get('best_shelter')}"
                )

        return "\n".join(lines)

    @classmethod
    async def chat_copilot(
        cls,
        message: str,
        conversation_history: List[Dict[str, str]],
        portfolio_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Interactive chatbot co-pilot that answers based on:
          1. Invested portfolio holdings, weights, risk metrics, and rebalances.
          2. Normal stock market queries (P/E, company summaries, live price checks).
        """
        # 1. Detect if any ticker is referenced
        mentioned_tickers = cls._extract_tickers(message)
        stock_live_data = {}
        for t in mentioned_tickers:
            live = cls.fetch_live_stock_info(t)
            if live:
                stock_live_data[t] = live

        # 2. Build system prompt
        system_prompt = (
            "You are the Portfolio Optimization Tool AI Copilot — an institutional-grade quantitative portfolio manager "
            "and expert financial analyst.\n\n"
            "You serve two primary functions:\n"
            "1. INVESTED PORTFOLIO ADVISOR: When the user asks about their portfolio, holdings, "
            "risk, Sharpe ratio, Sortino ratio, Effective Number of Bets (N_eff), VaR/CVaR, health score, "
            "stress tests, or rebalancing, you MUST directly analyze and cite their EXACT active portfolio data "
            "provided in the ACTIVE INVESTED PORTFOLIO SNAPSHOT below.\n"
            "2. GENERAL STOCK & MARKET EXPERT: When the user asks about a general stock, company fundamentals, "
            "valuation, financial concepts, or market dynamics, you provide clear, sharp, institutional-grade insights.\n\n"
            "CRITICAL RULES:\n"
            "- If ACTIVE INVESTED PORTFOLIO SNAPSHOT is provided below, you ALREADY HAVE the user's holdings, weights, "
            "and calculated quantitative metrics. NEVER claim you don't have their portfolio details and NEVER ask them "
            "to paste their holdings or weights.\n"
            "- Always quote exact numbers from the snapshot (tickers, current vs optimal weights %, Sharpe ratio, "
            "expected return %, volatility %, N_eff, Health Score/Grade, VaR/CVaR, stress-test drawdowns, and BUY/SELL deltas).\n"
            "- Be concise, structured (use short bullet points and bold labels), direct, and actionable.\n"
            "- If live price or valuation data is available in the context, quote it directly.\n"
            "- For questions asking why certain stocks should be bought or sold, explain the mathematical rationale "
            "(risk contribution, correlation crowding, volatility reduction, tangency Sharpe optimization).\n"
            "- Always format numbers cleanly (percentages with %, dollars with $).\n"
            "- Include a single-line fiduciary disclaimer at the end when giving allocation suggestions."
        )

        context_blocks = []
        if portfolio_context:
            formatted_snapshot = cls._format_portfolio_context(portfolio_context)
            context_blocks.append(
                f"### ACTIVE INVESTED PORTFOLIO SNAPSHOT (LIVE FROM USER'S DASHBOARD):\n{formatted_snapshot}"
            )

        if stock_live_data:
            context_blocks.append(
                f"### LIVE MARKET DATA (yfinance):\n{json.dumps(stock_live_data, indent=2)}"
            )

        full_system_content = system_prompt
        if context_blocks:
            full_system_content += "\n\n" + "\n\n".join(context_blocks)

        messages = [{"role": "system", "content": full_system_content}]
        # Append recent history (up to last 6 turns to manage context)
        for h in conversation_history[-6:]:
            if "role" in h and "content" in h:
                messages.append({"role": h["role"], "content": h["content"]})
        messages.append({"role": "user", "content": message})

        # 3. Call LLM
        reply = await cls.chat_completion(
            messages=messages,
            temperature=0.5,
            max_tokens=2048,
            timeout=25.0,
        )

        if not reply:
            if not cls.is_configured():
                reply = (
                    "⚠️ **Groq API Key Not Configured:**\n\n"
                    "To enable the AI Copilot, please set `GROQ_API_KEY=your_key` in your backend `.env` "
                    "or environment variables. You can get a free, ultra-fast API key from "
                    "[console.groq.com](https://console.groq.com)."
                )
            else:
                reply = (
                    "Apologies, the LLM service is momentarily unreachable. "
                    "Please check your API key or network connection and try again."
                )

        return {
            "reply": reply,
            "mentioned_tickers": list(stock_live_data.keys()),
            "live_data": stock_live_data,
            "model": settings.active_model if cls.is_configured() else "offline_fallback",

        }
