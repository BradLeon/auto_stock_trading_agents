"""Daily closing NLV series for the account allocation layer and L4 drawdown (D8).

Design invariants:
- Drawdowns are computed directly on broker closing NLV without cash-flow adjustment (user 2026-12-09).
- Cash flows (deposits/withdrawals) are recorded alongside only to annotate the daily allocation report.
- Missing days are stored explicitly as ``status='missing', nlv=None`` and NEVER forward-filled.
- Backfill imports only broker statement files (IBKR Flex XML or Activity/NAV CSV) — never bare hand-typed numbers.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .flex_statement import FlexUnavailable, _scrub, fetch_statement

log = logging.getLogger("ats.daily_nlv")
_ET = ZoneInfo("America/New_York")

# Priority order when refreshing an existing row on the same (account_id, trade_date):
# broker official statement sources beat live-close snapshots, and any 'ok' beats 'missing'.
_SOURCE_PRIORITY = {
    "flex_xml": 3,
    "statement_csv": 3,
    "clerk_close": 2,
    "performance_backfill": 1,
}

# IBKR Flex Activity Query field reference (verified against IBKR Flex XML schema):
# - Section: <EquitySummaryInBase> -> <EquitySummaryByReportDateInBase>
#   * reportDate: YYYYMMDD (or YYYY-MM-DD)
#   * total: closing Net Asset Value in account base currency (USD)
#   * accountId: IBKR account identifier (e.g. U13198981)
#   * currency: base currency (USD)
# - Section: <CashTransactions> -> <CashTransaction>
#   * type: "Deposits/Withdrawals" (or "Deposits & Withdrawals")
#   * reportDate / dateTime: YYYYMMDD
#   * amount: cash flow in transaction currency; multiplied by fxRateToBase (default 1.0)
# - Section: <ChangeInNAV> -> <ChangeInNAV>
#   * toDate: YYYYMMDD
#   * depositsWithdrawals: net deposits/withdrawals in base currency
FLEX_NAV_FIELD_MAP: dict[str, str] = {
    "EquitySummaryByReportDateInBase.reportDate": "trade_date (YYYYMMDD -> YYYY-MM-DD)",
    "EquitySummaryByReportDateInBase.total": "nlv (closing NAV in base currency, USD)",
    "EquitySummaryByReportDateInBase.accountId": "account_id",
    "CashTransaction[type=Deposits/Withdrawals].amount * fxRateToBase": "cash_flow_usd (daily report note only)",
    "ChangeInNAV.depositsWithdrawals": "cash_flow_usd fallback when CashTransactions omitted",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_date(raw: str) -> str:
    text = (raw or "").strip()
    if re.fullmatch(r"\d{8}", text):
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    if re.fullmatch(r"\d{4}/\d{2}/\d{2}", text):
        return text.replace("/", "-")
    # IBKR dateTime like "20261208;160000" or "2026-12-08, 16:00:00"
    m = re.match(r"(\d{4})[-/]?(\d{2})[-/]?(\d{2})", text)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    raise ValueError(f"unreadable date {raw!r}")


def _to_float(raw: str | float | int | None) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    cleaned = str(raw).strip().replace(",", "").replace("$", "")
    if not cleaned or cleaned in ("--", "-", "N/A", "null", "None"):
        return None
    return float(cleaned)


def nav_flex_credentials() -> tuple[str, str] | None:
    """Flex token + NAV query id (falls back to IBKR_FLEX_QUERY_ID when a single query includes NAV)."""
    from ..config import get_config

    secrets = get_config().secrets
    qid = secrets.ibkr_flex_nav_query_id or secrets.ibkr_flex_query_id
    if secrets.ibkr_flex_token and qid:
        return secrets.ibkr_flex_token, qid
    return None


def parse_flex_nav_xml(body: str) -> list[dict[str, Any]]:
    """Parse daily closing NLV and deposits/withdrawals from an IBKR Activity Flex XML statement."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise FlexUnavailable(f"daily NLV statement is not valid XML: {str(exc)[:120]}") from exc

    cash_flows: dict[tuple[str, str], float] = {}

    for ct in root.iter("CashTransaction"):
        a = ct.attrib
        ctype = (a.get("type") or "").strip().lower()
        if "deposit" not in ctype and "withdraw" not in ctype:
            continue
        raw_dt = a.get("reportDate") or a.get("settleDate") or a.get("dateTime") or ""
        if not raw_dt:
            continue
        try:
            td = _normalize_date(raw_dt)
            amt = _to_float(a.get("amount"))
            fx = _to_float(a.get("fxRateToBase")) or 1.0
        except ValueError:
            continue
        if amt is None:
            continue
        acct = (a.get("accountId") or "").strip()
        cash_flows[(acct, td)] = cash_flows.get((acct, td), 0.0) + amt * fx

    for cin in root.iter("ChangeInNAV"):
        a = cin.attrib
        raw_dt = a.get("toDate") or a.get("reportDate") or ""
        dep = _to_float(a.get("depositsWithdrawals"))
        if not raw_dt or dep is None:
            continue
        try:
            td = _normalize_date(raw_dt)
        except ValueError:
            continue
        acct = (a.get("accountId") or "").strip()
        if (acct, td) not in cash_flows:
            cash_flows[(acct, td)] = dep

    rows_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for el in root.iter("EquitySummaryByReportDateInBase"):
        a = el.attrib
        raw_dt = a.get("reportDate") or ""
        total = _to_float(a.get("total"))
        if not raw_dt or total is None or total <= 0:
            continue
        td = _normalize_date(raw_dt)
        acct = (a.get("accountId") or "").strip()
        cf = round(cash_flows.get((acct, td), cash_flows.get(("", td), 0.0)), 2)
        rows_by_key[(acct, td)] = {
            "account_id": acct,
            "trade_date": td,
            "nlv": round(total, 2),
            "status": "ok",
            "cash_flow_usd": cf,
            "has_cash_flow": abs(cf) > 1e-6,
            "note": "",
        }

    return [rows_by_key[k] for k in sorted(rows_by_key)]


def parse_nav_csv(text: str, *, account_id: str = "") -> list[dict[str, Any]]:
    """Parse daily closing NLV from an IBKR Flex CSV or Activity Statement CSV export.

    Accepts two broker CSV shapes:
    1. Flat Flex CSV with columns including `ReportDate` (or `Date`) and `Total` (or `TotalLong` / `NAV` / `NetLiquidation`),
       plus optional `ClientAccountID` / `AccountId` and `DepositsWithdrawals` / `CashFlow`.
    2. IBKR multi-section Activity Statement CSV containing `Net Asset Value` / `Equity Summary` rows.
    """
    rows_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    cash_flows: dict[tuple[str, str], float] = {}
    reader = list(csv.reader(io.StringIO(text)))
    if not reader:
        raise ValueError("empty CSV statement")

    header = [c.strip().lstrip("\ufeff") for c in reader[0]]
    lower_hdr = [c.lower() for c in header]

    # Shape 1: Flat Flex CSV (first row is header with date + total/nav column)
    date_idx = next((i for i, h in enumerate(lower_hdr) if h in ("reportdate", "report date", "date", "trade_date")), None)
    val_idx = next((i for i, h in enumerate(lower_hdr)
                    if h in ("total", "nav", "nlv", "netliquidation", "net liquidation", "net asset value")), None)
    if date_idx is not None and val_idx is not None:
        acct_idx = next((i for i, h in enumerate(lower_hdr)
                         if h in ("clientaccountid", "accountid", "account_id", "account")), None)
        cf_idx = next((i for i, h in enumerate(lower_hdr)
                       if h in ("depositswithdrawals", "deposits/withdrawals", "cash_flow_usd", "cashflow")), None)
        for row in reader[1:]:
            if len(row) <= max(date_idx, val_idx):
                continue
            raw_d = row[date_idx].strip()
            if not raw_d or raw_d.lower() in ("reportdate", "date", "total"):
                continue
            try:
                td = _normalize_date(raw_d)
                nlv = _to_float(row[val_idx])
            except ValueError:
                continue
            if nlv is None or nlv <= 0:
                continue
            acct = (row[acct_idx].strip() if acct_idx is not None and len(row) > acct_idx else account_id).strip()
            cf = (_to_float(row[cf_idx]) if cf_idx is not None and len(row) > cf_idx else 0.0) or 0.0
            rows_by_key[(acct, td)] = {
                "account_id": acct,
                "trade_date": td,
                "nlv": round(nlv, 2),
                "status": "ok",
                "cash_flow_usd": round(cf, 2),
                "has_cash_flow": abs(cf) > 1e-6,
                "note": "",
            }
        return [rows_by_key[k] for k in sorted(rows_by_key)]

    # Shape 2: IBKR multi-section Activity Statement CSV
    nav_header: list[str] = []
    dep_header: list[str] = []
    detected_acct = account_id.strip()
    for row in reader:
        if len(row) < 3:
            continue
        sec, kind = row[0].strip().lstrip("\ufeff"), row[1].strip()
        if sec == "Account Information" and kind == "Data" and len(row) >= 4 and row[2].strip() == "Account":
            detected_acct = detected_acct or row[3].strip()
        elif sec in ("Net Asset Value", "Equity Summary", "Net Asset Value (NAV) in Base") and kind == "Header":
            nav_header = [c.strip().lower() for c in row]
        elif sec in ("Net Asset Value", "Equity Summary", "Net Asset Value (NAV) in Base") and kind == "Data" and nav_header:
            d_col = next((i for i, h in enumerate(nav_header) if "date" in h), None)
            v_col = next((i for i, h in enumerate(nav_header) if h in ("total", "current total", "nav")), None)
            if d_col is not None and v_col is not None and len(row) > max(d_col, v_col):
                try:
                    td = _normalize_date(row[d_col])
                    nlv = _to_float(row[v_col])
                except ValueError:
                    continue
                if nlv is not None and nlv > 0:
                    rows_by_key[(detected_acct, td)] = {
                        "account_id": detected_acct,
                        "trade_date": td,
                        "nlv": round(nlv, 2),
                        "status": "ok",
                        "cash_flow_usd": 0.0,
                        "has_cash_flow": False,
                        "note": "",
                    }
        elif sec in ("Deposits & Withdrawals", "Deposits/Withdrawals") and kind == "Header":
            dep_header = [c.strip().lower() for c in row]
        elif sec in ("Deposits & Withdrawals", "Deposits/Withdrawals") and kind == "Data" and dep_header:
            d_col = next((i for i, h in enumerate(dep_header) if "date" in h), None)
            a_col = next((i for i, h in enumerate(dep_header) if "amount" in h), None)
            if d_col is not None and a_col is not None and len(row) > max(d_col, a_col):
                try:
                    td = _normalize_date(row[d_col])
                    amt = _to_float(row[a_col])
                except ValueError:
                    continue
                if amt is not None:
                    cash_flows[(detected_acct, td)] = cash_flows.get((detected_acct, td), 0.0) + amt

    for key, rec in rows_by_key.items():
        cf = round(cash_flows.get(key, 0.0), 2)
        if abs(cf) > 1e-6:
            rec["cash_flow_usd"] = cf
            rec["has_cash_flow"] = True
    return [rows_by_key[k] for k in sorted(rows_by_key)]


def import_rows(
    store,
    rows: list[dict[str, Any]],
    *,
    source: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Idempotently persist parsed daily closing NLV rows.

    - Re-importing the same (account_id, trade_date) never creates duplicates.
    - Never forward-fills missing dates.
    - Upgrades 'missing' -> 'ok', or replaces lower-priority source when broker statement differs.
    """
    inserted = 0
    updated = 0
    skipped = 0
    now = _now_iso()
    new_prio = _SOURCE_PRIORITY.get(source, 1)

    for r in rows:
        acct = str(r.get("account_id") or "").strip()
        td = _normalize_date(str(r["trade_date"]))
        nlv = _to_float(r.get("nlv"))
        status = "ok" if (nlv is not None and nlv > 0 and r.get("status", "ok") == "ok") else "missing"
        nlv_val = round(nlv, 2) if status == "ok" and nlv is not None else None
        cf = round(float(r.get("cash_flow_usd") or 0.0), 2)
        has_cf = 1 if (r.get("has_cash_flow") or abs(cf) > 1e-6) else 0
        note = str(r.get("note") or "")

        existing = store.conn.execute(
            "SELECT nlv, status, cash_flow_usd, has_cash_flow, source, note "
            "FROM daily_nlv WHERE account_id = ? AND trade_date = ?",
            (acct, td),
        ).fetchone()
        if existing is None:
            inserted += 1
            if not dry_run:
                store.conn.execute(
                    "INSERT INTO daily_nlv (account_id, trade_date, nlv, status, cash_flow_usd, "
                    "has_cash_flow, source, recorded_at, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (acct, td, nlv_val, status, cf, has_cf, source, now, note),
                )
            continue

        old_prio = _SOURCE_PRIORITY.get(existing["source"], 1)
        old_status = existing["status"]
        # Never overwrite a valid 'ok' row with a 'missing' row.
        if old_status == "ok" and status != "ok":
            skipped += 1
            continue
        same_vals = (
            old_status == status
            and (existing["nlv"] == nlv_val or (
                existing["nlv"] is not None and nlv_val is not None and abs(existing["nlv"] - nlv_val) < 1e-6))
            and abs(float(existing["cash_flow_usd"] or 0.0) - cf) < 1e-6
            and int(existing["has_cash_flow"] or 0) == has_cf
        )
        if same_vals:
            skipped += 1
            continue
        if old_status == "missing" or new_prio >= old_prio:
            updated += 1
            if not dry_run:
                store.conn.execute(
                    "UPDATE daily_nlv SET nlv = ?, status = ?, cash_flow_usd = ?, has_cash_flow = ?, "
                    "source = ?, recorded_at = ?, note = ? WHERE account_id = ? AND trade_date = ?",
                    (nlv_val, status, cf, has_cf, source, now, note, acct, td),
                )
        else:
            skipped += 1

    if not dry_run and (inserted or updated):
        store.conn.commit()
    return {
        "source": source,
        "total_rows": len(rows),
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
        "dry_run": dry_run,
    }


def record_close_nlv(
    store,
    *,
    trade_date: str,
    nlv: float | None,
    account_id: str = "",
    source: str = "clerk_close",
    cash_flow_usd: float = 0.0,
    note: str = "",
) -> dict[str, Any]:
    """Record one day's closing NLV after market close.

    When `nlv` is None or <= 0, writes an explicit `status='missing'` row with `nlv=None`
    and NEVER carries forward the previous trading day's value.
    """
    td = _normalize_date(trade_date)
    status = "ok" if (nlv is not None and nlv > 0) else "missing"
    row = {
        "account_id": (account_id or "").strip(),
        "trade_date": td,
        "nlv": round(float(nlv), 2) if status == "ok" and nlv is not None else None,
        "status": status,
        "cash_flow_usd": round(float(cash_flow_usd or 0.0), 2),
        "has_cash_flow": abs(float(cash_flow_usd or 0.0)) > 1e-6,
        "note": note or ("收盘 NLV 未能取得" if status == "missing" else ""),
    }
    res = import_rows(store, [row], source=source)
    return {**row, **res}


def import_statement_file(store, path: str | Path, *, account_id: str = "", dry_run: bool = False) -> dict[str, Any]:
    """Import daily closing NLV from a broker-exported Flex XML or CSV file (no hand-typed numbers)."""
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig")
    stripped = text.lstrip()
    if stripped.startswith("<"):
        rows = parse_flex_nav_xml(text)
        source = "flex_xml"
    else:
        rows = parse_nav_csv(text, account_id=account_id)
        source = "statement_csv"
    if not rows:
        raise ValueError(f"no daily NLV rows found in broker statement {p.name}")
    summary = import_rows(store, rows, source=source, dry_run=dry_run)
    summary["file"] = str(p)
    summary["first_date"] = rows[0]["trade_date"]
    summary["last_date"] = rows[-1]["trade_date"]
    return summary


def backfill_from_flex(store, *, dry_run: bool = False, fetch=None) -> dict[str, Any]:
    """Fetch IBKR Flex XML and backfill daily closing NLV rows. Never raises."""
    creds = nav_flex_credentials()
    if creds is None:
        return {"status": "skipped", "reason": "IBKR_FLEX_TOKEN / IBKR_FLEX_NAV_QUERY_ID not set"}
    try:
        body = (fetch or fetch_statement)(*creds)
        rows = parse_flex_nav_xml(body)
    except Exception as exc:  # noqa: BLE001
        msg = _scrub(str(exc), creds[0])[:200]
        log.warning("daily_nlv flex backfill unavailable: %s", msg)
        return {"status": "unavailable", "error": msg}
    if not rows:
        return {
            "status": "no_nav_section",
            "reason": "Flex statement contains no EquitySummaryByReportDateInBase rows",
        }
    res = import_rows(store, rows, source="flex_xml", dry_run=dry_run)
    return {
        "status": "ok",
        "first_date": rows[0]["trade_date"],
        "last_date": rows[-1]["trade_date"],
        **res,
    }


def _resolve_account_filter(store, account_id: str) -> str:
    """Resolve an explicit account_id, or the single account present when callers pass ''."""
    acct = (account_id or "").strip()
    if acct:
        return acct
    rows = store.conn.execute(
        "SELECT DISTINCT account_id FROM daily_nlv WHERE account_id != ''"
    ).fetchall()
    if len(rows) == 1:
        return rows[0]["account_id"]
    return ""


def daily_nlv_series(
    store,
    *,
    account_id: str = "",
    start_date: str | None = None,
    end_date: str | None = None,
    include_missing: bool = False,
) -> list[dict[str, Any]]:
    """Return ordered daily closing NLV rows."""
    acct = _resolve_account_filter(store, account_id)
    clauses = []
    params: list[Any] = []
    if acct:
        clauses.append("account_id = ?")
        params.append(acct)
    elif account_id == "":
        # Keep rows matching '' or all rows when only empty account_id is used
        pass
    if start_date:
        clauses.append("trade_date >= ?")
        params.append(_normalize_date(start_date))
    if end_date:
        clauses.append("trade_date <= ?")
        params.append(_normalize_date(end_date))
    if not include_missing:
        clauses.append("status = 'ok' AND nlv IS NOT NULL AND nlv > 0")
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = (
        "SELECT account_id, trade_date, nlv, status, cash_flow_usd, has_cash_flow, "
        f"source, recorded_at, note FROM daily_nlv {where} ORDER BY trade_date ASC"
    )
    return [dict(r) for r in store.conn.execute(sql, params).fetchall()]


def rolling_peak_and_drawdown(
    store,
    *,
    as_of_date: str,
    window_days: int = 364,
    account_id: str = "",
    current_nlv_override: float | None = None,
    floor_start_date: str | None = None,
) -> dict[str, Any]:
    """Query past 52-week (strictly `t - window_days < τ <= t`) peak closing NLV, current drawdown, and cash-flow flag.

    - Strictly follows design.md §3 & §7:
      * H_t = max{ NAV_τ : t - window_days < τ <= t } (closing NLV only, inclusive of t).
      * d_t = 1 - NAV_t / H_t (drawdown_frac >= 0, drawdown_pct = -d_t * 100 <= 0).
    - Scheme 1A variation (`floor_start_date`, 2026-12-19):
      * ONLY passed by the allocation layer's CPPI floor (Risk L4 NEVER passes it, keeping L4 on
        the full 52-week window so existing risk guardrails are never loosened).
      * Prevents CPPI cash-lock when adopting the strategy mid-drawdown: while `t >= start_date`
        and fewer than 52 weeks have elapsed (`t - (window_days - 1) < start_date`), the peak window
        is anchored to `[start_date, t]`; once 52 weeks elapse it seamlessly transitions to rolling.
    - When `as_of_date` is missing and `current_nlv_override` is None, returns `current_nlv=None`,
      `current_status='missing'` — NEVER forward-fills the previous trading day.
    - `current_nlv_override` is used by intraday Risk L4 to compare live NLV against the 52-week
      closing NLV peak (including live NLV in the peak so new intraday highs report 0% drawdown).
    """
    td = _normalize_date(as_of_date)
    as_of_dt = date.fromisoformat(td)
    # Strictly > (t - window_days): i.e. earliest inclusive date is as_of_dt - (window_days - 1) days.
    earliest_rolling = (as_of_dt - timedelta(days=window_days - 1)).isoformat()
    start_anchor = _normalize_date(floor_start_date) if floor_start_date else None
    anchor_active = bool(start_anchor and td >= start_anchor and start_anchor > earliest_rolling)
    earliest_inclusive = start_anchor if anchor_active else earliest_rolling

    acct = _resolve_account_filter(store, account_id)
    acct_clause = "AND account_id = ?" if acct else ""
    acct_params: tuple[Any, ...] = (acct,) if acct else ()

    today_row = store.conn.execute(
        f"SELECT nlv, status, cash_flow_usd, has_cash_flow, source, note "
        f"FROM daily_nlv WHERE trade_date = ? {acct_clause} "
        f"ORDER BY CASE status WHEN 'ok' THEN 0 ELSE 1 END LIMIT 1",
        (td, *acct_params),
    ).fetchone()

    window_rows = store.conn.execute(
        f"SELECT trade_date, nlv FROM daily_nlv "
        f"WHERE trade_date >= ? AND trade_date <= ? AND status = 'ok' AND nlv IS NOT NULL AND nlv > 0 "
        f"{acct_clause} ORDER BY trade_date ASC",
        (earliest_inclusive, td, *acct_params),
    ).fetchall()

    has_cash_flow = bool(today_row and (today_row["has_cash_flow"] or abs(float(today_row["cash_flow_usd"] or 0.0)) > 1e-6))
    cash_flow_usd = round(float(today_row["cash_flow_usd"] or 0.0), 2) if today_row else 0.0

    if current_nlv_override is not None and current_nlv_override > 0:
        current_nlv: float | None = float(current_nlv_override)
        current_status = "ok"
    elif today_row is not None and today_row["status"] == "ok" and today_row["nlv"] is not None and today_row["nlv"] > 0:
        current_nlv = float(today_row["nlv"])
        current_status = "ok"
    else:
        current_nlv = None
        current_status = "missing"

    peak_nlv: float | None = None
    peak_date: str | None = None
    for r in window_rows:
        v = float(r["nlv"])
        if peak_nlv is None or v >= peak_nlv:
            peak_nlv = v
            peak_date = str(r["trade_date"])

    if current_nlv is not None and (peak_nlv is None or current_nlv >= peak_nlv):
        peak_nlv = current_nlv
        peak_date = td

    drawdown_frac: float | None = None
    drawdown_pct: float | None = None
    if current_nlv is not None and peak_nlv is not None and peak_nlv > 0:
        drawdown_frac = max(0.0, 1.0 - current_nlv / peak_nlv)
        drawdown_pct = round((current_nlv / peak_nlv - 1.0) * 100.0, 4)

    return {
        "as_of_date": td,
        "account_id": acct,
        "window_days": window_days,
        "window_start_date": earliest_inclusive,
        "floor_start_date": start_anchor,
        "floor_start_anchor_active": anchor_active,
        "current_nlv": current_nlv,
        "current_status": current_status,
        "peak_nlv": peak_nlv,
        "peak_date": peak_date,
        "drawdown_frac": drawdown_frac,
        "drawdown_pct": drawdown_pct,
        "has_cash_flow": has_cash_flow,
        "cash_flow_usd": cash_flow_usd,
        "observation_count": len(window_rows),
    }


def latest_trading_date_et(now: datetime | None = None) -> str:
    """US Eastern calendar date for close-of-day NLV recording."""
    dt = (now or datetime.now(timezone.utc)).astimezone(_ET)
    return dt.date().isoformat()
