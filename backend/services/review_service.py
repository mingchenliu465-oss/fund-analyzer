"""AI 每日复盘服务。

MVP 阶段使用规则引擎（基于真实数据：收益归因/资产快照/持仓结构）生成
结构化复盘文案。接口采用 provider 模式，为未来接入 DeepSeek/OpenAI 预留
扩展点：任何 LLM 只要实现 `_generate_segments(context)` 语义即可替换规则引擎，
不改变前端契约（segments + summary 结构）。
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable

from services import portfolio_service

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# LLM 扩展点（本轮用规则引擎，未来接入真 LLM 替换即可）
# ---------------------------------------------------------------------------

def _generate_with_llm(context: dict, provider: str) -> list[dict]:
    """未来接入 DeepSeek/OpenAI 时在此调用 LLM，返回与规则引擎同构的 segments。

    context 已包含：
      attribution：今日归因（summary + contributions）
      snapshots  ：资产历史快照
      structure  ：持仓类型占比
    接入方式示例（后续实现）：
        import os, openai
        client = openai.OpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url=os.environ.get("DEEPSEEK_BASE_URL"))
        resp = client.chat.completions.create(model="deepseek-chat", messages=[...])
        ... parse to [ {type, text}, ... ]

    当前阶段未配置 API key，抛错并回退规则引擎。
    """
    raise NotImplementedError(
        f"LLM provider '{provider}' 尚未接入；当前使用规则引擎生成。"
    )


# ---------------------------------------------------------------------------
# 规则引擎
# ---------------------------------------------------------------------------

def _round_asset(v: float) -> str:
    return f"¥{round(v, 2):,.2f}"


def _seg(type_: str, text: str) -> dict:
    return {"type": type_, "text": text}


def _signed_asset(v: float) -> str:
    sign = "+" if v > 0 else "-" if v < 0 else ""
    return f"{sign}{_round_asset(abs(v))}"


def _nav_dates(attribution: dict | None) -> list[str]:
    if not attribution:
        return []
    return sorted(
        {
            str(c["nav_date"])
            for c in attribution.get("contributions") or []
            if c.get("nav_date")
        }
    )


def _nav_date_phrase(nav_dates: list[str]) -> str:
    if not nav_dates:
        return ""
    if len(nav_dates) == 1:
        return f"净值日期 {nav_dates[0]}，"
    return f"净值日期 {nav_dates[0]} 至 {nav_dates[-1]}（各基金净值日不同），"


def _build_segments(context: dict) -> list[dict]:
    segments: list[dict] = []
    a = context.get("attribution")
    structure = context.get("structure", {})

    if a is None:
        return [_seg("提示", "持仓数据暂时不可用，复盘未生成；这不表示暂无持仓。")]

    summary = a.get("summary") or {}
    summary_status = summary.get("status")
    contributions = a.get("contributions") or []
    available_count = len(contributions)
    unavailable_fund_count = summary.get("unavailable_fund_count") or 0
    holding_count = summary.get("holding_count")
    if not isinstance(holding_count, int) or holding_count < available_count:
        holding_count = available_count + unavailable_fund_count
    is_partial = summary_status == "partial" or unavailable_fund_count > 0
    # 同一基金部分批次不可用时，基金数口径会显示“1 只中仅 1 只可用”，
    # 此时只说部分持仓不可用，不报误导性的基金计数。
    coverage_text = (
        f"{holding_count} 只基金中仅 {available_count} 只净值可用"
        if holding_count > available_count
        else "部分持仓净值不可用"
    )
    # 配置占比只由可用净值的贡献行算出；部分缺失时必须限定口径。
    has_holding = bool(contributions)

    # ── 收益与贡献 ──
    if summary_status == "unavailable":
        count_text = f"{holding_count} 只基金" if holding_count else "持仓基金"
        segments.append(
            _seg(
                "提示",
                f"有持仓，但{count_text}净值均不可用；组合收益未计算，"
                "暂不能判断组合整体涨跌（不是空仓）。",
            )
        )
    elif not contributions:
        if summary.get("sold_only"):
            segments.append(_seg("提示", "当前无持有仓位，本净值区间无持仓收益可复盘。"))
        else:
            segments.append(_seg("提示", "暂无持仓，今日无收益数据。前往“我的组合”录入持仓后即可生成复盘。"))
    elif a.get("today_return") is None:
        segments.append(
            _seg(
                "提示",
                f"{coverage_text}；组合收益未计算，暂不能判断组合整体涨跌。",
            )
        )
    else:
        tr = a["today_return"]
        pct = a.get("today_return_pct")
        nav_phrase = _nav_date_phrase(_nav_dates(a))
        if is_partial:
            perf = (
                f"{coverage_text}；"
                f"{nav_phrase}已覆盖部分 {_signed_asset(tr)}，"
                "暂不能判断组合整体涨跌。"
            )
        else:
            direction = "上涨" if tr > 0 else "下跌" if tr < 0 else "持平"
            pct_text = (
                f"（{'+' if pct > 0 else ''}{pct:.2f}%）"
                if pct is not None
                else "（收益率不可用）"
            )
            perf = (
                f"{nav_phrase}组合收益 {_signed_asset(tr)}"
                f"{pct_text}，整体表现{direction}。"
            )
        segments.append(_seg("收益", perf))

        scope = "已覆盖部分中" if is_partial else ""
        gainer = summary.get("top_gainer_name")
        loser = summary.get("top_loser_name")
        if gainer:
            segments.append(_seg("贡献", f"{scope}主要贡献来自 {gainer}。"))
        if loser:
            segments.append(_seg("拖累", f"{scope}拖累来自 {loser}。"))

    # ── 配置与风险（有持仓时）──
    if has_holding:
        equity = structure.get("equity_pct", 0.0)
        bond = structure.get("bond_pct", 0.0)
        if equity > 0 or bond > 0:
            if equity > 80:
                allocation = f"权益类占比约 {equity:.0f}%，为主要持仓类型。"
            elif bond > 80:
                allocation = f"固收类占比约 {bond:.0f}%，为主要持仓类型。"
            else:
                allocation = f"权益类占比约 {equity:.0f}%，固收类占比约 {bond:.0f}%。"
            scope = "已覆盖部分中" if is_partial else ""
            segments.append(
                _seg("配置", scope + allocation + "以上为历史持仓结构描述，不构成投资建议。")
            )

        if structure.get("risk_level"):
            segments.append(
                _seg(
                    "风险",
                    f"组合风险等级为 {structure['risk_level']}（评分 {structure.get('risk_score')}），"
                    f"请结合自身风险承受能力评估。",
                )
            )

    return segments


def generate_daily_review(provider: str = "llm") -> dict:
    """生成今日复盘。

    provider 参数：
      - "llm"：优先尝试 LLM，未配置 API key 时自动回退规则引擎（默认）
      - "rules"：强制使用规则引擎
    返回结构：{ date, generated_date, nav_date, nav_dates, provider, segments, summary }
    date 为兼容旧前端保留，等于 generated_date（复盘生成日期），不是净值日期。
    """
    generated_date = date.today().isoformat()

    # ── 收集上下文（全部来自现有真实数据）──
    attribution = None
    structure = {"equity_pct": 0.0, "bond_pct": 0.0, "risk_level": None, "risk_score": None}
    try:
        attribution = portfolio_service.attribution()
        if attribution and attribution.get("contributions"):
            contributions = attribution["contributions"]
            total = sum(c["current_value"] for c in contributions)
            equity = 0.0
            bond = 0.0
            for c in contributions:
                ft = c.get("fund_type") or _portfolio_fund_type(c["fund_code"])
                if ft in ("股票型", "ETF", "ETF联接"):
                    equity += c["current_value"]
                elif ft in ("债券型", "货币型"):
                    bond += c["current_value"]
            # 配置权重以持仓市值为基数，不能使用当日盈亏。
            equity_pct = round((equity / total * 100), 1) if total else 0.0
            bond_pct = round((bond / total * 100), 1) if total else 0.0
            structure = {
                "equity_pct": equity_pct,
                "bond_pct": bond_pct,
                "risk_level": None,
                "risk_score": None,
            }
    except Exception as exc:
        logger.warning("Daily review data collection failed: %s", exc)
        # attribution 已取到时保留它，只放弃配置结构；取不到时保持 None，
        # 规则引擎会明说数据不可用，绝不误报暂无持仓。

    context = {
        "attribution": attribution,
        "snapshots": _load_recent_snapshots(),
        "structure": structure,
    }

    # ── 生成 ──
    actual_provider = provider
    if provider == "llm":
        try:
            segments = _generate_with_llm(context, "llm")
            actual_provider = "llm"
        except NotImplementedError:
            logger.info("LLM 未接入，回退规则引擎")
            segments = _build_segments(context)
            actual_provider = "rules"
        except Exception as exc:
            logger.warning("LLM 生成失败，回退规则引擎: %s", exc)
            segments = _build_segments(context)
            actual_provider = "rules"
    else:
        segments = _build_segments(context)
        actual_provider = "rules"

    if not segments:
        segments = [_seg("提示", "复盘未生成；这不表示暂无持仓。")]

    summary = segments[0]["text"] if segments else ""
    nav_dates = _nav_dates(attribution)
    return {
        "date": generated_date,
        "generated_date": generated_date,
        "nav_date": nav_dates[-1] if nav_dates else None,
        "nav_dates": nav_dates,
        "provider": actual_provider,
        "segments": segments,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------

def _load_recent_snapshots() -> list[dict]:
    try:
        return portfolio_service.portfolio_history("1M")
    except Exception:
        return []


def _portfolio_fund_type(code: str) -> str:
    """从持仓或基金列表取基金类型（用于权重估算）。"""
    try:
        from services import fund_service

        funds = fund_service._load_fund_list()
        f = next((f for f in funds if f.code == code), None)
        return f.type if f else ""
    except Exception:
        return ""
