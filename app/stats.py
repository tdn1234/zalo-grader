"""Số liệu trang /thong-ke.html: so sánh model; số bài, token, chi phí theo lớp, học sinh và theo tháng."""
import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import classes_store, db

GEMINI_PAID = os.getenv("GEMINI_PAID", "0") == "1"  # 1 = key chính GEMINI_API_KEY cũng đã bật trả phí
# Lượt chấm bằng key trả phí dự phòng (grading_stats.paid = 1) luôn tính tiền thật.
DAILY_ITEMS = 30  # để ước tính chi phí 1 tháng
ANSWER = "answer"  # lượt gọi AI để đọc đáp án từ ảnh: tính tiền, token nhưng không phải bài chấm
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")  # tháng tính theo giờ Việt Nam
DEFAULT_USD_VND = 26000  # tỷ giá tham khảo, giáo viên sửa trên trang


def cost_usd(row: dict, price: dict | None) -> float | None:
    """Chi phí 1 lần chấm theo bảng giá (USD). Token suy nghĩ tính theo giá đầu ra."""
    if not price:
        return None
    audio = row.get("audio_tokens") or 0
    other_in = max(0, (row.get("input_tokens") or 0) - audio)
    audio_price = price["audio_per_m"] if price.get("audio_per_m") is not None else price["input_per_m"]
    out = (row.get("output_tokens") or 0) + (row.get("thinking_tokens") or 0)
    return (other_in * price["input_per_m"] + audio * audio_price + out * price["output_per_m"]) / 1e6


def usage_cost(usage: dict) -> dict:
    """Giá một bài trên card, theo bảng giá và tỷ giá hiện tại: {"usd", "vnd"}, None = model chưa có giá."""
    price = next((p for p in db.list_prices() if p["model"] == usage.get("model")), None)
    usd = cost_usd({"input_tokens": usage.get("input"), "output_tokens": usage.get("output"), "thinking_tokens": usage.get("thinking"),
                    "audio_tokens": (usage.get("input_by_modality") or {}).get("AUDIO")}, price) if usage.get("total") else None
    return {"usd": usd, "vnd": usd * usd_vnd() if usd is not None else None}


def usd_vnd() -> float:
    return float(db.get_setting("usd_vnd", str(DEFAULT_USD_VND)))


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _is_free(r: dict) -> bool:
    return r["provider"] == "gemini" and not GEMINI_PAID and not r.get("paid")


def _month_of(iso: str) -> str:
    return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(VN_TZ).strftime("%Y-%m")


def month_range(month: str) -> tuple[datetime, datetime]:
    """"2026-12" -> (đầu tháng, đầu tháng sau) giờ Việt Nam, đổi sang UTC."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("Tháng không hợp lệ (dạng 2026-12).")
    y, m = map(int, month.split("-"))
    start, end = datetime(y, m, 1, tzinfo=VN_TZ), datetime(y + m // 12, m % 12 + 1, 1, tzinfo=VN_TZ)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def _sum(rows: list[dict], prices: dict) -> dict:
    """Cộng token, tiền. Số bài: cùng học sinh + cùng file chỉ tính 1 (chấm lại không tăng số bài)."""
    actual = full = 0.0
    unpriced = 0
    for r in rows:
        c = cost_usd(r, prices.get(r["model"]))
        if c is None:
            unpriced += 1  # model chưa có giá: không tính được tiền
            continue
        full += c
        actual += 0 if _is_free(r) else c
    items = {((r["class_name"] or "").lower(), (r["student"] or "").lower(), r["kind"], r["file_hash"] or f"#{r['id']}")
             for r in rows if r["kind"] != ANSWER}
    inp, out = sum(r["input_tokens"] for r in rows), sum(r["output_tokens"] + r["thinking_tokens"] for r in rows)
    return {"count": len(items), "calls": len(rows), "input": inp, "output": out, "tokens": inp + out,
            "actual_cost": actual, "full_cost": full, "unpriced": unpriced}


def _group(rows: list[dict], key) -> list[list[dict]]:
    """Gom nhóm không phân biệt hoa thường, giữ None (không rõ) khác "" (không chọn)."""
    out: dict = defaultdict(list)
    for r in rows:
        v = key(r)
        out[v if v is None else v.lower()].append(r)
    return list(out.values())


def by_class(rows: list[dict], prices: dict) -> list[dict]:
    natural = lambda s: [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", s.lower())]  # noqa: E731
    out = []
    for rs in _group(rows, lambda r: r["class_name"]):
        graded = [r for r in rs if r["kind"] != ANSWER]
        students = [{"student": g[-1]["student"], **_sum(g, prices)} for g in _group(graded, lambda r: r["student"])]
        students.sort(key=lambda s: (not s["student"], (s["student"] or "").lower()))  # "không tên" cuối cùng
        answers = [r for r in rs if r["kind"] == ANSWER]
        out.append({"class_name": rs[-1]["class_name"], **_sum(rs, prices), "students": students,
                    "answers": _sum(answers, prices) if answers else None})
    # lớp có tên trước (k2 trước k10), rồi "không có lớp", cuối cùng là số liệu cũ không rõ lớp
    return sorted(out, key=lambda c: (c["class_name"] is None, c["class_name"] == "", natural(c["class_name"] or "")))


def by_month(rows: list[dict], prices: dict) -> list[dict]:
    groups: dict[str, list] = defaultdict(list)
    for r in rows:
        groups[_month_of(r["created_at"])].append(r)
    return [{"month": m, **_sum(rs, prices)} for m, rs in sorted(groups.items(), reverse=True)]


def today() -> dict:
    """Tổng tiền hôm nay (giờ Việt Nam) của mọi lớp, kể cả chấm lại và đọc đáp án: hiện ở đầu trang chấm bài."""
    start = datetime.now(VN_TZ).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    s = _sum(db.stats_rows(start.strftime("%Y-%m-%dT%H:%M:%SZ")), {p["model"]: p for p in db.list_prices()})
    return {**s, "usd_vnd": usd_vnd()}


def compute(days: int = 30, kind: str = "", month: str = "", group: str = "") -> dict:
    """group: "online" = các lớp online, "offline" = còn lại (kể cả không có lớp, lớp đã xoá), "" = tất cả."""
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    now = datetime.now(timezone.utc)
    since, until = month_range(month) if month else (now - timedelta(days=days), None)
    prices = {p["model"]: p for p in db.list_prices()}
    year = db.stats_rows(iso(now - timedelta(days=db.STATS_DAYS)), kind)
    online = {n.lower() for n in classes_store.online_names()}
    is_online = lambda name: (name or "").lower() in online  # noqa: E731
    if group:
        year = [r for r in year if is_online(r["class_name"]) == (group == classes_store.ONLINE)]
    rows = [r for r in year if r["created_at"] >= iso(since) and (not until or r["created_at"] < iso(until))]
    calls = db.model_usage_since((since - timedelta(days=0 if month else 1)).strftime("%Y-%m-%d"),
                                 until.strftime("%Y-%m-%d") if until else "9999")

    groups: dict[tuple, list] = defaultdict(list)
    for r in rows:
        groups[(r["provider"], r["model"], r["kind"])].append(r)

    models = []
    for (provider, model, k), rs in sorted(groups.items()):
        price = prices.get(model)
        costs = [cost_usd(r, price) for r in rs]
        n_corr = sum(r["n_corrections"] for r in rs)
        avg_cost = _avg(costs)
        free = all(_is_free(r) for r in rs)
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
            "actual_cost_total": 0.0 if free else (sum(x for r, x in zip(rs, costs) if x and not _is_free(r))
                                                   if avg_cost is not None else None),
            "paid_count": n_paid,
            "paid_cost_total": sum(x for x in costs if x) if avg_cost is not None else None,
            "monthly_estimate": avg_cost * DAILY_ITEMS * 30 if avg_cost is not None and k not in (ANSWER, "lesson") else None,
            "free_tier": free and not n_paid,
            "calls_ok": c.get("ok", 0), "calls_fail": c.get("fail", 0),
            "fail_rate": (c.get("fail", 0) / total_calls) if total_calls else None,
            "avg_corrections": n_corr / len(rs) if k == "grammar" else None,
            "unchecked_rate": (sum(r["n_unchecked"] for r in rs) / n_corr) if n_corr else None,
            "answer_changed_rate": (sum(r["n_answer_changed"] for r in rs) / n_corr) if n_corr else None,
            "message_edited_rate": sum(r["message_edited"] for r in rs) / len(rs) if k != ANSWER else None,
        })

    providers = []
    for p in sorted({m["provider"] for m in models}):
        ms = [m for m in models if m["provider"] == p]
        graded = [m for m in ms if m["kind"] != ANSWER]  # tiền tính cả lượt đọc đáp án, số bài và chất lượng thì không
        n = sum(m["count"] for m in graded)
        priced = [m for m in ms if m["paid_cost_total"] is not None]
        free = all(m["free_tier"] for m in ms)
        providers.append({
            "provider": p, "count": n,
            # None = chưa tính được vì model chưa có giá (không hiện "0 USD" gây hiểu nhầm)
            "actual_cost_total": 0.0 if free else (sum(m["actual_cost_total"] for m in priced) if priced else None),
            "paid_cost_total": sum(m["paid_cost_total"] for m in priced) if priced else None,
            "unpriced_models": sorted({m["model"] for m in ms if m["paid_cost_total"] is None}),
            "avg_latency_s": sum((m["avg_latency_s"] or 0) * m["count"] for m in graded) / n if n else None,
            "message_edited_rate": sum(m["message_edited_rate"] * m["count"] for m in graded) / n if n else None,
        })
    classes = [{**c, "online": is_online(c["class_name"])} for c in by_class(rows, prices)]
    return {"days": days, "month": month, "kind": kind, "group": group, "classes": classes, "total": _sum(rows, prices),
            "months": by_month(year, prices), "usd_vnd": usd_vnd(), "daily_items": DAILY_ITEMS, "gemini_paid": GEMINI_PAID,
            "models": models, "providers": providers}
