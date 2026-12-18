"""The readable thesis-monitor report 「持仓论点监测-<标的>-<日期>.md」 and the dashboard page (ant-thesis-monitor 4.2, 4.3).

Both are rendered from the same `sections(payload)`, so the page and the report cannot say different things.
Code results (conclusion, rules, indicators) and the model's explanation are separate sections; the first lines
state the data coverage.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any

from .shapes import num

STATE_ORDER = ("恶化", "增长放缓", "正常", "历史不足", "未覆盖", "只列证据")
CAVEAT_NOTE = {"无": "", "口径变化": "口径变化", "一次性因素": "一次性因素", "数据局限": "数据局限"}


@dataclass
class Table:
    headers: list[str]
    rows: list[list[str]]
    caption: str = ""


@dataclass
class Section:
    title: str
    lines: list[str] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)


def _clean(text: Any, limit: int = 0) -> str:
    out = " ".join(str(text or "").split()).replace("|", "／")
    return out[:limit] + "…" if limit and len(out) > limit else out


def _points(used: list) -> str:
    shown = []
    for item in (used or [])[-4:]:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            period, value = item
            shown.append(f"{period}: {num(value)}" if isinstance(value, (int, float)) else f"{period}: {value}")
        else:
            shown.append(str(item))
    return "；".join(shown) or "—"


def _state(item: dict) -> str:
    shown = item.get("shown") or item["verdict"]
    if item["verdict"] == "只列证据":
        return "由模型判读"
    return shown + ("（代理）" if item.get("proxied") else "")


def coverage_lines(payload: dict) -> list[str]:
    items = payload["indicators"]
    counts = Counter(i.get("shown") or i["verdict"] for i in items)
    parts = [f"{name} {counts[name]}" for name in STATE_ORDER if counts.get(name)]
    proxied = [i["key"] for i in items if i.get("proxied") and i["verdict"] != "未覆盖"]
    missing = [i["key"] for i in items if i["verdict"] == "未覆盖"]
    short = [i["key"] for i in items if i["verdict"] == "历史不足"]
    lines = [f"**数据覆盖**：{len(items)} 个指标中 " + "、".join(parts).replace("只列证据", "由模型判读") + "。"]
    if proxied:
        lines.append(f"用代理口径：{'、'.join(proxied)}（主口径无法判定时改用的备用口径，依据里写明）。")
    if short:
        lines.append(f"历史不足（读数期数不够，不产生信号）：{'、'.join(short)}。")
    if missing:
        lines.append(f"未覆盖（没有可用读数）：{'、'.join(missing)}。")
    if any("首份季报" in r for r in payload.get("no_add_reasons") or []):
        lines.append("首份季报入库前，公司披露类指标大多只有招股书一期，\"连续两季\"类条件显示历史不足，这是预期情况。")
    return lines


def sections(payload: dict) -> list[Section]:
    rules = payload["rules"]
    indicators = payload["indicators"]
    out = [Section("数据覆盖", coverage_lines(payload))]

    # 一、结论
    held = [r["id"] for r in rules if r["kind"] == "exit" and r["outcome"] == "成立"]
    reduce_q = "、".join(payload.get("reduce_questions") or [])
    lines = [f"**结论：{payload['conclusion']}**",
             "复核点：" + ("是（" + "；".join(payload.get("review_reasons") or []) + "）" if payload.get("review_point")
                         else "否（不在复核点时信号只记录，不标为可行动）"),
             "退出信号：" + ("有（" + "、".join(held) + "）" if payload.get("exit_signal") else "无"),
             f"减仓：{payload.get('reduce_signal')}" + (f"（涉及问题：{reduce_q}）" if reduce_q else ""),
             "升档：" + ("全部满足" if payload.get("add_signal") else "不满足"),
             "加仓禁止窗口：" + ("是（" + "；".join(payload.get("no_add_reasons") or []) + "）" if payload.get("no_add")
                           else "否")]
    if payload.get("priority_note"):
        lines.append(f"信号优先级：{payload['priority_note']}")
    out.append(Section("一、结论（代码算出）", lines))

    # 二、规则
    tables = []
    for kind, caption in (("exit", "退出"), ("reduce", "减仓"), ("add", "加仓（须全部满足）")):
        picked = [r for r in rules if r["kind"] == kind]
        if not picked:
            continue
        if any(r.get("question") for r in picked):
            tables.append(Table(["编号", "规则", "问题", "结果", "依据"],
                                [[r["id"], _clean(r["label"]), r.get("question") or "—", r["outcome"],
                                  _clean(r["basis"], 1200)] for r in picked], caption))
        else:
            tables.append(Table(["编号", "规则", "结果", "依据"],
                                [[r["id"], _clean(r["label"]), r["outcome"], _clean(r["basis"], 1200)] for r in picked],
                                caption))
    out.append(Section("二、规则结果（代码算出）", tables=tables))

    # 三、指标
    tables = []
    questions = list(dict.fromkeys(i.get("question") or "其他" for i in indicators if not i.get("background")))
    for question in questions:
        rows = [[i["key"], _state(i), _clean(i.get("criterion"), 120), _clean(i.get("basis"), 800), _points(i.get("used"))]
                for i in indicators if not i.get("background") and (i.get("question") or "其他") == question]
        tables.append(Table(["指标", "判定", "恶化条件", "依据", "最近读数"], rows, question))
    background = [[i["key"], _state(i), _clean(i.get("basis"), 800), _points(i.get("used"))]
                  for i in indicators if i.get("background")]
    if background:
        tables.append(Table(["指标", "判定", "依据", "最近读数"], background, "背景读数（没有规则引用，只记录，不单独构成信号）"))
    out.append(Section("三、指标（代码算出）", tables=tables))

    # 四、模型解释
    out.append(_narration_section(payload))

    # 五、说明
    notes = [f"配置版本：{payload['config_digest']}" + (f"；上一期：{payload['previous_ref']}" if payload.get("previous_ref") else "；首期"),
             "金额读数（收入、承诺、RPO 等）单位为美元，\"亿\"即亿美元；份额、费用率等比例读数按原始数值显示。",
             "竞品评测成绩的日期以首次采集为准，精度约一周；领先窗口按此计算。",
             "推理毛利的\"降价\"由 OpenRouter 标价与发布登记判断；老型号按今天的标价，假设上市后未改价。",
             "本报告只说明哪条预先写好的规则成立及依据，不含下单数量或目标仓位。"]
    out.append(Section("五、说明与局限", notes))
    return out


def _narration_section(payload: dict) -> Section:
    title = "四、模型解释（只作说明，不改变上面任何判定）"
    n = payload.get("narration")
    if not n:
        return Section(title, ["本期没有模型解释。"])
    if n["status"] in ("skipped", "failed"):
        return Section(title, [("本期跳过模型解释：" if n["status"] == "skipped" else "模型解释失败：") + (n.get("note") or "")])
    lines = [("（沿用相同输入的缓存回答，本期未发请求）" if n["status"] == "cached" else "（本期请求 1 次）")]
    if n.get("summary"):
        lines.append(f"**摘要**：{_clean(n['summary'])}")
    tables = []
    if n.get("judged"):
        tables.append(Table(["定性指标", "模型结论", "理由", "引用"],
                            [[j["indicator"], j["conclusion"], _clean(j.get("reason"), 300),
                              _clean("；".join(j.get("citations") or []), 300) or "—"] for j in n["judged"]],
                            "定性指标判读"))
    if n.get("hits"):
        code = {i["key"]: _state(i) for i in payload["indicators"]}
        code.update({r["id"]: r["outcome"] for r in payload["rules"]})
        tables.append(Table(["命中项", "代码判定", "模型解释", "提示", "提示说明"],
                            [[h["target"], code.get(h["target"], "—"), _clean(h.get("explanation"), 300),
                              CAVEAT_NOTE.get(h.get("caveat", "无"), "") or "—", _clean(h.get("caveat_note"), 300) or "—"]
                             for h in n["hits"]], "代码命中的解释"))
    if n.get("dropped"):
        lines.append("已丢弃的越界条目：" + "；".join(n["dropped"]))
    return Section(title, lines, tables)


# --------------------------------------------------------------------------- #
# Renderers
# --------------------------------------------------------------------------- #
def render_markdown(payload: dict) -> str:
    out = [f"# 持仓论点监测 · {payload['entity']} · {payload['run_date']}", ""]
    for section in sections(payload):
        out += [f"## {section.title}", ""]
        for line in section.lines:
            out += [line, ""]
        for table in section.tables:
            if table.caption:
                out += [f"**{table.caption}**", ""]
            out.append("| " + " | ".join(table.headers) + " |")
            out.append("|" + "---|" * len(table.headers))
            out += ["| " + " | ".join(cell or "—" for cell in row) + " |" for row in table.rows]
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def _md_inline(text: str) -> str:
    """The only markdown the sections use inline is **bold**."""
    parts = escape(text).split("**")
    return "".join(f"<b>{p}</b>" if k % 2 else p for k, p in enumerate(parts))


def render_html(payload: dict) -> str:
    out = []
    for section in sections(payload):
        body = "".join(f"<div>{_md_inline(line)}</div>" for line in section.lines)
        for table in section.tables:
            head = "".join(f"<th>{escape(h)}</th>" for h in table.headers)
            rows = "".join("<tr>" + "".join(f'<td class="wrap">{escape(c or "—")}</td>' for c in row) + "</tr>"
                           for row in table.rows)
            body += (f'<div class="muted" style="margin-top:8px"><b>{escape(table.caption)}</b></div>' if table.caption
                     else "") + f'<div class="scroll"><table class="inner"><tr>{head}</tr>{rows}</table></div>'
        out.append(f'<div class="card"><h2>{escape(section.title)}</h2>{body}</div>')
    return "".join(out)


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #
def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while (candidate := path.with_name(f"{path.stem}-v{n}{path.suffix}")).exists():
        n += 1
    return candidate


def file_name(payload: dict) -> str:
    return f"持仓论点监测-{payload['entity']}-{payload['run_date']}.md"


def write(store, projection_ids: list[str], *, output_dir: str | Path) -> list[str]:
    """One new file per published monitor projection; an existing file is never replaced."""
    folder = Path(output_dir)
    if not folder.is_dir():
        return []
    paths = []
    for pid in projection_ids:
        row = store.get_task_projection(pid)
        if not row or row.get("agent_role") != "thesis_monitor":
            continue
        payload = row["payload"] if isinstance(row.get("payload"), dict) else json.loads(row["payload"] or "{}")
        path = _unique(folder / file_name(payload))
        path.write_text(render_markdown(payload), encoding="utf-8")
        paths.append(str(path))
    return paths


def stamp(created_at: str) -> str:
    try:
        return datetime.fromisoformat(created_at).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError):
        return created_at or "—"
