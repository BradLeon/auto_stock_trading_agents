"""Layer rebalancing hints for the Chief (l1-model-layer-coverage D7, 4.4).

The sector allocation ranks names inside each layer (relative strength, no weights); the risk review of THIS
cycle's live book says how much of each layer is held and what its effective ceiling is. Joining the two gives,
per layer: occupancy and headroom, "add first", "trim first when over the cap" and "rotate-out candidates".

Deterministic, no model request. A hint, never a rule: the risk gate and the approval do not read it.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

ADDABLE = ("超配", "标配")
MAX_REVIEW_AGE = timedelta(days=1)


def bands(ranked: int) -> tuple[int, int]:
    """(enter, exit): the top ⌈n/3⌉ (at least 1) may be added; the bottom ⌊n/3⌋ (n ≥ 3) are rotate-out candidates.

    The gap between the two is the buffer that keeps a name near the edge from flipping in and out each week.
    """
    enter = max(1, math.ceil(ranked / 3))
    leave = ranked // 3 if ranked >= 3 else 0
    return enter, leave


def _holdings(review, resolve) -> tuple[dict[str, dict[str, float]], set[str]]:
    """{layer: {ranking symbol: net exposure weight}} from the review's symbol→layer rows, and the symbols whose
    exposure includes options.

    Multipliers and splits are already in the rows. Option rows are labelled `NVDA[BUY_CALL]`; they are netted into
    their underlying (a covered call offsets the stock), so the hint reads one line per name.
    """
    out: dict[str, dict[str, float]] = {}
    optioned: set[str] = set()
    for sl in getattr(review, "symbol_layers", None) or []:
        parts = dict(sl.split) if sl.split else ({sl.layer: 1.0} if sl.layer else {})
        base = sl.symbol.split("[", 1)[0]
        sym = resolve(base)
        if base != sl.symbol or (sl.sec_type or "STK") == "OPT":
            optioned.add(sym)
        for layer, frac in parts.items():
            row = out.setdefault(layer, {})
            row[sym] = row.get(sym, 0.0) + float(sl.weight or 0.0) * float(frac)
    return out, optioned


def _resolver():
    try:
        from ...config import load_instrument_risk_registry

        registry = load_instrument_risk_registry()
    except Exception:  # noqa: BLE001 - without the registry a holding is matched by its own symbol
        return lambda sym: sym.upper()

    def resolve(sym: str) -> str:
        try:
            return (registry.resolve(sym).layer_symbol or sym).upper()
        except Exception:  # noqa: BLE001
            return sym.upper()
    return resolve


def _place(name: dict | None) -> str:
    if not name:
        return "层内无排名（不在名单）"
    if name.get("rank"):
        return f"第{name['rank']}/{name['ranked']}" + (f"，判{name['view']}" if name.get("view") else "")
    if name.get("basis") == "非量化":
        return f"层内无排名（无截面，判{name.get('view') or '—'}）"
    return "层内无排名（无截面、无判断）"


def _band(name: dict | None) -> str:
    if not name or not name.get("rank"):
        return "无排名"
    enter, leave = bands(name["ranked"])
    if name["rank"] <= enter:
        return "进入带"
    if leave and name["rank"] > name["ranked"] - leave:
        return "退出带"
    return "中段"


def layer_hints(allocation: dict | None, review, *, now: datetime, resolve=None) -> str:
    """The block text. States why no hint is given instead of guessing from an older book."""
    if not allocation or not allocation.get("layers"):
        return "（行业配置不可用：不给层级调仓提示）"
    if any(n.get("basis") == "quant" for n in allocation.get("names") or []) and \
            not any(n.get("rank") for n in allocation.get("names") or []):
        # Published before names were ranked (12-08): every held name would read as "no cross-section".
        return "（行业配置发布于层内排名上线之前，没有层内排名：不给层级调仓提示，等下一次行业复核）"
    if review is None:
        return "（本周期没有风控审查：不给层级调仓提示）"
    as_of = review.as_of if review.as_of.tzinfo else review.as_of.replace(tzinfo=now.tzinfo)
    if now - as_of > MAX_REVIEW_AGE:
        return f"（风控审查截至 {as_of:%Y-%m-%d %H:%M}，已超过 1 天：不给层级调仓提示，不拿旧账本代替）"

    resolve = resolve or _resolver()
    held_by_layer, optioned = _holdings(review, resolve)
    caps = {c.key: c for c in getattr(review, "chain_layers", None) or [] if not c.is_group}
    names: dict[str, dict[str, dict]] = {}
    for n in allocation.get("names") or []:
        names.setdefault(n["layer"], {})[n["symbol"].upper()] = n

    lines, bands_by_symbol = [], {}
    for layer in allocation["layers"]:
        key, alloc = layer["layer"], layer.get("allocation") or ""
        in_layer, held = names.get(key, {}), held_by_layer.get(key, {})
        cap = caps.get(key)
        if cap is not None and cap.cap is not None:
            room = cap.cap - cap.weight
            head = (f"{key} {alloc} · 上限 {cap.cap:.1%}，占用 {cap.weight:.1%}，"
                    + (f"余量 {room:.1%}" if room >= 0 else f"**超限 {-room:.1%}**"))
        else:
            room = None
            head = f"{key} {alloc} · 风控没有该层上限，占用 {sum(held.values()):.1%}"
        out = [head]
        if held:
            out.append("  持仓（真实敞口，期权按 delta 并入标的）：" + "、".join(
                f"{s} {w:.1%}" + ("（含期权）" if s in optioned else "") + f"（{_place(in_layer.get(s))}）"
                                            for s, w in sorted(held.items(), key=lambda kv: -kv[1])))
        for sym in held:
            bands_by_symbol.setdefault(sym, []).append(f"{key} {_band(in_layer.get(sym))}")

        if room is not None and room < 0 and held:
            def weakness(sym):
                n = in_layer.get(sym) or {}
                if n.get("view") == "减持":
                    return (0, 0)
                if not n.get("rank"):
                    return (1, 0)
                return (2, -n["rank"])
            out.append("  超限先减（从弱到强）：" + "、".join(f"{s}（{_place(in_layer.get(s))}）"
                                                      for s in sorted(held, key=weakness)))
        elif room is not None and room > 0 and alloc in ADDABLE:
            adds = [n for n in in_layer.values() if _band(n) == "进入带" and n.get("view") != "减持"]
            adds.sort(key=lambda n: n["rank"])
            if adds:
                out.append("  可加优先：" + "、".join(
                    f"{n['symbol']}（{_place(n)}，" + (f"已持 {held[n['symbol'].upper()]:.1%}"
                                                     if n["symbol"].upper() in held else "未持") + "）"
                    for n in adds))
        rotate = [s for s in held if _band(in_layer.get(s)) == "退出带" or (in_layer.get(s) or {}).get("view") == "减持"]
        if rotate:
            out.append("  换出候选：" + "、".join(f"{s}（{_place(in_layer.get(s))}）" for s in rotate))
        unranked = [s for s in held if _band(in_layer.get(s)) == "无排名"
                    and (in_layer.get(s) or {}).get("view") != "减持"]
        if unranked:
            out.append("  " + "、".join(unranked) + "：层内无排名，不列为可加优先")
        lines.extend(out)

    multi = [f"{s}：" + "、".join(v) for s, v in sorted(bands_by_symbol.items())
             if len(v) > 1 and len({x.split(" ", 1)[1] for x in v}) > 1]
    if multi:
        lines.append("多层成员各层提示不一致（并列，由你权衡）：" + "；".join(multi))
    lines.append(f"规则：进入带 = 层内前 ⌈n/3⌉，退出带 = n≥3 时后 ⌊n/3⌋；风控审查截至 {as_of:%m-%d %H:%M}。"
                 "只提示，不进风控、不拦单；持多少由你在层上限与风控规则内决定。")
    return "\n".join(lines)
