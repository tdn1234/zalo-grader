"""Số liệu so sánh hiệu năng và chi phí giữa các model (trang /thong-ke.html)."""
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from . import db

GEMINI_PAID = os.getenv("GEMINI_PAID", "0") == "1"  # 1 = key chính GEMINI_API_KEY cũng đã bật trả phí
# Lượt chấm bằng key trả phí dự phòng (grading_stats.paid = 1) luôn tính tiền thật.
DAILY_ITEMS = 30  # để ước tính chi phí 1 tháng


def cost_usd(row: dict, price: dict | None) -> float | None:
    """Chi phí 1 lần chấm theo bảng giá (USD). Token suy nghĩ tính theo giá đầu ra."""
    if not price:
        return None
    audio = row.get("audio_tokens") or 0
    other_in = max(0, (row.get("input_tokens") or 0) - audio)
    audio_price = price["audio_per_m"] if price.get("audio_per_m") is not None else price["input_per_m"]
    out = (row.get("output_tokens") or 0) + (row.get("thinking_tokens") or 0)
    return (other_in * price["input_per_m"] + audio * audio_price + out * price["output_per_m"]) / 1e6


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def compute(days: int = 30, kind: str = "") -> dict:
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    rows = db.stats_rows(since.strftime("%Y-%m-%dT%H:%M:%SZ"), kind)
    prices = {p["model"]: p for p in db.list_prices()}
    calls = db.model_usage_since((since - timedelta(days=1)).strftime("%Y-%m-%d"))

    groups: dict[tuple, list] = defaultdict(list)
    for r in rows:
        groups[(r["provider"], r["model"], r["kind"])].append(r)

    models = []
    for (provider, model, k), rs in sorted(groups.items()):
        price = prices.get(model)
        costs = [cost_usd(r, price) for r in rs]
        n_corr = sum(r["n_corrections"] for r in rs)
        avg_cost = _avg(costs)
        is_free = lambda r: provider == "gemini" and not GEMINI_PAID and not r.get("paid")  # noqa: E731
        free = all(is_free(r) for r in rs)
        n_paid = sum(1 for r in rs if r.get("paid"))
        c = calls.get(model, {})
        total_calls = (c.get("ok") or 0) + (c.get("fail") or 0)
        models.append({
            "provider": provider, "model": model, "kind": k, "count": len(rs),
            "avg_latency_s": _avg([r["latency_ms"] / 1000 for r in rs]),
            "avg_input": _avg([r["input_tokens"] for r in rs]),
            "avg_output": _avg([r["output_tokens"] for r in rs]),
            "avg_thinking": _avg([r["thinking_tokens"] for r in rs]),
            "has_price": price is not None,
            "cost_per_item": avg_cost,                       # theo bảng giá (nếu trả phí)
            "actual_cost_total": 0.0 if free else (sum(x for r, x in zip(rs, costs) if x and not is_free(r))
                                                   if avg_cost is not None else None),
            "paid_count": n_paid,
            "paid_cost_total": sum(x for x in costs if x) if avg_cost is not None else None,
            "monthly_estimate": avg_cost * DAILY_ITEMS * 30 if avg_cost is not None else None,
            "free_tier": free and not n_paid,
            "calls_ok": c.get("ok", 0), "calls_fail": c.get("fail", 0),
            "fail_rate": (c.get("fail", 0) / total_calls) if total_calls else None,
            "avg_corrections": n_corr / len(rs) if k == "grammar" else None,
            "unchecked_rate": (sum(r["n_unchecked"] for r in rs) / n_corr) if n_corr else None,
            "answer_changed_rate": (sum(r["n_answer_changed"] for r in rs) / n_corr) if n_corr else None,
            "message_edited_rate": sum(r["message_edited"] for r in rs) / len(rs),
        })

    providers = []
    for p in sorted({m["provider"] for m in models}):
        ms = [m for m in models if m["provider"] == p]
        n = sum(m["count"] for m in ms)
        priced = [m for m in ms if m["paid_cost_total"] is not None]
        free = all(m["free_tier"] for m in ms)
        providers.append({
            "provider": p, "count": n,
            # None = chưa tính được vì model chưa có giá (không hiện "0 USD" gây hiểu nhầm)
            "actual_cost_total": 0.0 if free else (sum(m["actual_cost_total"] for m in priced) if priced else None),
            "paid_cost_total": sum(m["paid_cost_total"] for m in priced) if priced else None,
            "unpriced_models": sorted({m["model"] for m in ms if m["paid_cost_total"] is None}),
            "avg_latency_s": sum((m["avg_latency_s"] or 0) * m["count"] for m in ms) / n if n else None,
            "message_edited_rate": sum(m["message_edited_rate"] * m["count"] for m in ms) / n if n else None,
        })
    return {"days": days, "kind": kind, "daily_items": DAILY_ITEMS, "gemini_paid": GEMINI_PAID,
            "models": models, "providers": providers}
