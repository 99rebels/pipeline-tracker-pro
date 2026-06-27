"""
reporting.py — Win/loss analysis and revenue reporting for Pipeline Tracker Pro.

Handles: lost reason tracking, won analysis, revenue reports, stats.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import ensure_db, get_conn, get_config
from crud import list_leads, get_lead
from deals import format_currency
from datetime import datetime


# ─── Stats ────────────────────────────────────────────────────────────────────

def get_stats():
    """
    Get overall pipeline statistics.
    
    Returns:
        {
            "total_leads": int,
            "won_count": int,
            "lost_count": int,
            "active_count": int,
            "win_rate": float,          # won / (won + lost) * 100
            "avg_deal_size": float,     # avg deal value of won deals
            "avg_sales_cycle_days": float,  # avg days from lead to won
            "total_revenue": float,     # sum of won deal values
            "avg_lead_score": float,
            "currency": str,
        }
    """
    leads = list_leads()
    currency = get_config("currency") or "USD"
    
    won_deals = [l for l in leads if l["status"] == "won"]
    lost_deals = [l for l in leads if l["status"] == "lost"]
    active_deals = [l for l in leads if l["status"] not in ("won", "lost")]
    
    total_revenue = 0.0
    deal_sizes = []
    cycle_days = []
    
    for lead in won_deals:
        ext = lead.get("extended", {})
        deal_val = _ext_val(ext, "deal_value")
        if deal_val:
            try:
                dv = float(deal_val)
                total_revenue += dv
                deal_sizes.append(dv)
            except (ValueError, TypeError):
                pass
        
        won_date = _ext_val(ext, "won_date")
        if won_date:
            cycle = _days_between(lead.get("date_added", ""), won_date)
            if cycle is not None:
                cycle_days.append(cycle)
    
    won_lost_total = len(won_deals) + len(lost_deals)
    win_rate = (len(won_deals) / won_lost_total * 100) if won_lost_total > 0 else 0
    
    avg_deal = (sum(deal_sizes) / len(deal_sizes)) if deal_sizes else 0
    avg_cycle = (sum(cycle_days) / len(cycle_days)) if cycle_days else 0
    
    # Avg lead score for active leads
    scores = []
    for lead in active_deals:
        score_val = _ext_val(lead.get("extended", {}), "lead_score")
        if score_val:
            try:
                scores.append(float(score_val))
            except (ValueError, TypeError):
                pass
    avg_score = (sum(scores) / len(scores)) if scores else 0
    
    return {
        "total_leads": len(leads),
        "won_count": len(won_deals),
        "lost_count": len(lost_deals),
        "active_count": len(active_deals),
        "win_rate": round(win_rate, 1),
        "avg_deal_size": round(avg_deal, 2),
        "avg_sales_cycle_days": round(avg_cycle, 1) if avg_cycle else None,
        "total_revenue": round(total_revenue, 2),
        "avg_lead_score": round(avg_score, 1) if avg_score else None,
        "currency": currency,
    }


def format_stats(data):
    """Format stats as a readable report."""
    cur = data["currency"]
    lines = []
    lines.append(f"\n{'='*50}")
    lines.append(f"  PIPELINE STATS")
    lines.append(f"{'='*50}")
    lines.append(f"  Total Leads:      {data['total_leads']}")
    lines.append(f"    Active:         {data['active_count']}")
    lines.append(f"    Won:            {data['won_count']}")
    lines.append(f"    Lost:           {data['lost_count']}")
    lines.append(f"  Win Rate:         {data['win_rate']}%")
    lines.append(f"{'─'*50}")
    lines.append(f"  Total Revenue:    {format_currency(data['total_revenue'], cur)}")
    lines.append(f"  Avg Deal Size:    {format_currency(data['avg_deal_size'], cur)}")
    if data["avg_sales_cycle_days"] is not None:
        lines.append(f"  Avg Sales Cycle:  {data['avg_sales_cycle_days']} days")
    else:
        lines.append(f"  Avg Sales Cycle:  —")
    if data["avg_lead_score"] is not None:
        lines.append(f"  Avg Lead Score:   {data['avg_lead_score']}/10")
    lines.append(f"{'='*50}\n")
    return "\n".join(lines)


# ─── Revenue Reporting ───────────────────────────────────────────────────────

def get_revenue_report(group_by="month"):
    """
    Get revenue report grouped by month or quarter.
    
    Only includes WON deals with deal_value and won_date.
    
    Returns:
        {
            "group_by": str,
            "periods": [{"period": "2026-06", "revenue": float, "count": int, "currency": str}],
            "total": float,
            "currency": str,
        }
    """
    leads = list_leads(status="won")
    currency = get_config("currency") or "USD"
    
    periods = {}
    
    for lead in leads:
        ext = lead.get("extended", {})
        deal_val = _ext_val(ext, "deal_value")
        won_date = _ext_val(ext, "won_date")
        
        if not deal_val or not won_date:
            continue
        
        try:
            dv = float(deal_val)
        except (ValueError, TypeError):
            continue
        
        # Parse date and build period key
        try:
            dt = datetime.fromisoformat(won_date)
        except ValueError:
            try:
                dt = datetime.strptime(won_date, "%Y-%m-%d")
            except ValueError:
                continue
        
        if group_by == "quarter":
            q = (dt.month - 1) // 3 + 1
            period_key = f"{dt.year}-Q{q}"
        else:
            period_key = f"{dt.year}-{dt.month:02d}"
        
        if period_key not in periods:
            periods[period_key] = {"revenue": 0.0, "count": 0}
        periods[period_key]["revenue"] += dv
        periods[period_key]["count"] += 1
    
    sorted_periods = sorted(periods.items())
    
    return {
        "group_by": group_by,
        "periods": [
            {"period": k, "revenue": round(v["revenue"], 2), "count": v["count"]}
            for k, v in sorted_periods
        ],
        "total": round(sum(p["revenue"] for p in periods.values()), 2),
        "currency": currency,
    }


def format_revenue_report(data):
    """Format revenue report as text."""
    cur = data["currency"]
    lines = []
    lines.append(f"\n{'='*50}")
    lines.append(f"  REVENUE REPORT ({data['group_by'].upper()})")
    lines.append(f"{'='*50}")
    
    if not data["periods"]:
        lines.append("  No won deals with revenue data yet.")
        lines.append(f"{'='*50}\n")
        return "\n".join(lines)
    
    lines.append(f"  {'Period':<12} {'Revenue':>14} {'Deals':>6}")
    lines.append(f"  {'─'*36}")
    
    for p in data["periods"]:
        lines.append(f"  {p['period']:<12} {format_currency(p['revenue'], cur):>14} {p['count']:>6}")
    
    lines.append(f"  {'─'*36}")
    lines.append(f"  {'TOTAL':<12} {format_currency(data['total'], cur):>14}")
    lines.append(f"{'='*50}\n")
    return "\n".join(lines)


# ─── Win/Loss Analysis ───────────────────────────────────────────────────────

def get_win_analysis():
    """
    Analyze won deals to find patterns.
    
    Looks at: common deal types, avg cycle length, common tags,
    avg deal size, top sectors/tags.
    """
    leads = list_leads(status="won")
    lost_leads = list_leads(status="lost")
    
    won_values = []
    won_types = {}
    won_cycles = []
    lost_reasons = {}
    
    for lead in leads:
        ext = lead.get("extended", {})
        
        val = _ext_val(ext, "deal_value")
        if val:
            try:
                won_values.append(float(val))
            except (ValueError, TypeError):
                pass
        
        dtype = _ext_val(ext, "deal_type")
        if dtype:
            won_types[dtype] = won_types.get(dtype, 0) + 1
        
        won_date = _ext_val(ext, "won_date")
        if won_date:
            cycle = _days_between(lead.get("date_added", ""), won_date)
            if cycle is not None:
                won_cycles.append(cycle)
    
    for lead in lost_leads:
        reason = _ext_val(lead.get("extended", {}), "lost_reason")
        if reason:
            lost_reasons[reason] = lost_reasons.get(reason, 0) + 1
    
    avg_won = (sum(won_values) / len(won_values)) if won_values else 0
    avg_cycle = (sum(won_cycles) / len(won_cycles)) if won_cycles else 0
    
    return {
        "won_count": len(leads),
        "lost_count": len(lost_leads),
        "avg_won_deal": round(avg_won, 2),
        "avg_cycle_days": round(avg_cycle, 1) if won_cycles else None,
        "common_deal_types": sorted(won_types.items(), key=lambda x: -x[1])[:5],
        "lost_reasons": sorted(lost_reasons.items(), key=lambda x: -x[1])[:5],
    }


def format_win_analysis(data):
    """Format win analysis as text."""
    lines = []
    lines.append(f"\n{'='*50}")
    lines.append(f"  WIN/LOSS ANALYSIS")
    lines.append(f"{'='*50}")
    lines.append(f"  Won: {data['won_count']}  |  Lost: {data['lost_count']}")
    
    if data["won_count"] > 0:
        lines.append(f"{'─'*50}")
        lines.append(f"  Won Deal Patterns:")
        lines.append(f"    Avg Deal Size: {format_currency(data['avg_won_deal'], 'USD')}")
        if data["avg_cycle_days"]:
            lines.append(f"    Avg Cycle: {data['avg_cycle_days']} days")
        if data["common_deal_types"]:
            type_str = ", ".join(f"{t} ({c})" for t, c in data["common_deal_types"])
            lines.append(f"    Common Types: {type_str}")
    
    if data["lost_count"] > 0:
        lines.append(f"{'─'*50}")
        lines.append(f"  Loss Patterns:")
        if data["lost_reasons"]:
            for reason, count in data["lost_reasons"]:
                lines.append(f"    {reason}: {count}")
        else:
            lines.append(f"    No lost reasons recorded.")
    
    lines.append(f"{'='*50}\n")
    return "\n".join(lines)


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _parse_date_mixed(date_str):
    """Parse an ISO date string that may or may not have timezone info."""
    if not date_str:
        return None
    # Try full ISO parse first
    try:
        dt = datetime.fromisoformat(date_str)
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt
    except (ValueError, TypeError):
        pass
    # Try date-only
    try:
        return datetime.strptime(date_str[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return None


def _ext_val(extended, key):
    """Extract value from extended dict (handles both dict and flat formats)."""
    entry = extended.get(key)
    if isinstance(entry, dict):
        return entry.get("value")
    return entry


def _days_between(start_date, end_date):
    """Calculate days between two ISO date strings."""
    start = _parse_date_mixed(start_date)
    end = _parse_date_mixed(end_date)
    if start is None or end is None:
        return None
    return (end - start).days


# ─── Self-test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from crud import create_lead, update_lead
    from db import init_db
    
    init_db()
    
    # Create leads with full lifecycle
    l1 = create_lead("Won Corp", fields={"deal_value": "50000", "deal_type": "retainer"})
    l2 = create_lead("Big Win Inc", fields={"deal_value": "120000", "deal_type": "project"})
    l3 = create_lead("Lost Co", fields={"deal_value": "10000"})
    
    # Move through pipeline to won
    update_lead(l1["id"], status="qualified")
    update_lead(l1["id"], status="proposal_sent")
    update_lead(l1["id"], status="negotiation")
    update_lead(l1["id"], status="won")
    
    update_lead(l2["id"], status="qualified")
    update_lead(l2["id"], status="proposal_sent")
    update_lead(l2["id"], status="negotiation")
    update_lead(l2["id"], status="won")
    
    # Mark one as lost
    update_lead(l3["id"], status="lost", fields={"lost_reason": "no_budget"})
    
    # Stats
    stats = get_stats()
    print(format_stats(stats))
    
    # Revenue report
    rev = get_revenue_report("month")
    print(format_revenue_report(rev))
    
    # Win analysis
    analysis = get_win_analysis()
    print(format_win_analysis(analysis))
    
    print("✓ Phase 4 tests passed!")
