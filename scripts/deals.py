"""
deals.py — Deal intelligence for Pipeline Tracker Pro.

Handles: weighted pipeline calculation, forecasting, funnel reporting.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import ensure_db, get_conn, get_lead_data, STAGE_PROBABILITY_DEFAULTS, STAGE_ORDER
from crud import list_leads, get_lead
from pipeline import format_currency


def get_weighted_pipeline(status_filter=None):
    """
    Calculate total and weighted pipeline values.
    
    Returns:
        {
            "total": float,           # sum of all deal values
            "weighted": float,        # sum of (value × probability)
            "currency": str,
            "by_stage": {stage: {"count": int, "total": float, "weighted": float}},
            "lead_count": int,
        }
    """
    leads = list_leads(status=status_filter)
    
    total = 0.0
    weighted = 0.0
    by_stage = {}
    
    for lead in leads:
        ext = lead.get("extended", {})
        deal_value_raw = ext.get("deal_value", {}).get("value") if isinstance(ext.get("deal_value"), dict) else None
        
        if deal_value_raw is None:
            continue
        
        try:
            deal_value = float(deal_value_raw)
        except (ValueError, TypeError):
            continue
        
        prob_raw = ext.get("probability", {}).get("value") if isinstance(ext.get("probability"), dict) else None
        try:
            prob = float(prob_raw) if prob_raw else STAGE_PROBABILITY_DEFAULTS.get(lead["status"], 0)
        except (ValueError, TypeError):
            prob = STAGE_PROBABILITY_DEFAULTS.get(lead["status"], 0)
        
        total += deal_value
        weighted += deal_value * prob / 100.0
        
        stage = lead["status"]
        if stage not in by_stage:
            by_stage[stage] = {"count": 0, "total": 0.0, "weighted": 0.0}
        by_stage[stage]["count"] += 1
        by_stage[stage]["total"] += deal_value
        by_stage[stage]["weighted"] += deal_value * prob / 100.0
    
    # Get currency from config
    from db import get_config
    currency = get_config("currency") or "USD"
    
    return {
        "total": total,
        "weighted": weighted,
        "currency": currency,
        "by_stage": by_stage,
        "lead_count": len(leads),
    }


def get_forecast(period="month"):
    """
    Get a revenue forecast for the upcoming period.
    
    Args:
        period: 'month' or 'quarter'
    
    Returns:
        {
            "period": str,
            "weighted_expected": float,
            "best_case": float,      # all deals closing in period
            "deals_in_period": list,
            "currency": str,
        }
    """
    from datetime import datetime, timedelta
    from db import get_config
    
    now = datetime.now()
    if period == "quarter":
        end = now + timedelta(days=90)
    else:
        end = now + timedelta(days=30)
    
    leads = list_leads()
    currency = get_config("currency") or "USD"
    
    weighted_expected = 0.0
    best_case = 0.0
    deals_in_period = []
    
    for lead in leads:
        if lead["status"] in ("won", "lost"):
            continue
        
        ext = lead.get("extended", {})
        deal_value_raw = ext.get("deal_value", {}).get("value") if isinstance(ext.get("deal_value"), dict) else None
        if deal_value_raw is None:
            continue
        
        try:
            deal_value = float(deal_value_raw)
        except (ValueError, TypeError):
            continue
        
        close_date_raw = ext.get("close_date", {}).get("value") if isinstance(ext.get("close_date"), dict) else None
        
        if close_date_raw:
            try:
                close_date = datetime.fromisoformat(close_date_raw)
            except ValueError:
                try:
                    close_date = datetime.strptime(close_date_raw, "%Y-%m-%d")
                except ValueError:
                    continue
            
            if close_date <= end:
                prob_raw = ext.get("probability", {}).get("value") if isinstance(ext.get("probability"), dict) else None
                try:
                    prob = float(prob_raw) if prob_raw else STAGE_PROBABILITY_DEFAULTS.get(lead["status"], 0)
                except (ValueError, TypeError):
                    prob = STAGE_PROBABILITY_DEFAULTS.get(lead["status"], 0)
                
                weighted_expected += deal_value * prob / 100.0
                best_case += deal_value
                deals_in_period.append({
                    "company": lead["company"],
                    "value": deal_value,
                    "probability": prob,
                    "close_date": close_date_raw,
                    "status": lead["status"],
                    "lead_id": lead["id"],
                })
    
    return {
        "period": period,
        "weighted_expected": weighted_expected,
        "best_case": best_case,
        "deals_in_period": deals_in_period,
        "currency": currency,
    }


def get_funnel():
    """
    Generate a conversion funnel report.
    
    Shows how many leads are at each stage and conversion rates between stages.
    """
    leads = list_leads()
    
    # Count by stage (include won for historical funnel)
    stage_counts = {}
    for stage in STAGE_ORDER + ["lost"]:
        stage_counts[stage] = 0
    
    for lead in leads:
        if lead["status"] in stage_counts:
            stage_counts[lead["status"]] += 1
    
    total_leads = len(leads)
    
    # Build funnel stages
    funnel_stages = []
    prev_count = total_leads
    for stage in STAGE_ORDER:
        count = stage_counts[stage]
        # Conversion rate from total leads to this stage
        conversion = (count / total_leads * 100) if total_leads > 0 else 0
        # Step conversion from previous stage
        step_conv = (count / prev_count * 100) if prev_count > 0 else 0
        funnel_stages.append({
            "stage": stage,
            "count": count,
            "conversion_from_top": round(conversion, 1),
            "step_conversion": round(step_conv, 1) if prev_count > 0 else None,
        })
        prev_count = count
    
    return {
        "view": "funnel",
        "total_leads": total_leads,
        "stages": funnel_stages,
        "lost": stage_counts["lost"],
    }


def format_funnel(data):
    """Format funnel data as text."""
    lines = []
    lines.append(f"\n{'='*50}")
    lines.append(f"  CONVERSION FUNNEL")
    lines.append(f"{'='*50}")
    lines.append(f"  Total leads: {data['total_leads']}")
    lines.append(f"{'─'*50}")
    
    max_count = max((s["count"] for s in data["stages"]), default=1) or 1
    
    for stage in data["stages"]:
        count = stage["count"]
        bar_len = int(count / max_count * 30) if max_count > 0 else 0
        bar = "█" * bar_len + "░" * (30 - bar_len)
        
        step_str = f"  (← {stage['step_conversion']}% from prev)" if stage["step_conversion"] is not None else ""
        lines.append(f"  {stage['stage']:<16} {bar} {count}{step_str}")
    
    lines.append(f"{'─'*50}")
    lines.append(f"  Lost: {data['lost']}")
    lines.append(f"{'='*50}\n")
    return "\n".join(lines)


def format_pipeline_summary(data):
    """Format weighted pipeline data as a summary."""
    currency = data["currency"]
    lines = []
    lines.append(f"\n{'='*50}")
    lines.append(f"  PIPELINE SUMMARY")
    lines.append(f"{'='*50}")
    lines.append(f"  Total Pipeline:   {format_currency(data['total'], currency)}")
    lines.append(f"  Weighted:         {format_currency(data['weighted'], currency)}")
    lines.append(f"  Active Leads:     {data['lead_count']}")
    lines.append(f"{'─'*50}")
    lines.append(f"  By Stage:")
    
    for stage in STAGE_ORDER:
        sd = data["by_stage"].get(stage)
        if sd and sd["count"] > 0:
            lines.append(
                f"    {stage:<16} {sd['count']:>3} deals  "
                f"{format_currency(sd['total'], currency):>12}  "
                f"(weighted: {format_currency(sd['weighted'], currency)})"
            )
    
    if "lost" in data["by_stage"]:
        sd = data["by_stage"]["lost"]
        if sd["count"] > 0:
            lines.append(f"    {'lost':<16} {sd['count']:>3} deals  {format_currency(sd['total'], currency):>12}")
    
    lines.append(f"{'='*50}\n")
    return "\n".join(lines)


def format_forecast(data):
    """Format forecast data as text."""
    currency = data["currency"]
    period_label = "30 days" if data["period"] == "month" else "90 days"
    
    lines = []
    lines.append(f"\n{'='*50}")
    lines.append(f"  FORECAST (next {period_label})")
    lines.append(f"{'='*50}")
    lines.append(f"  Weighted Expected:  {format_currency(data['weighted_expected'], currency)}")
    lines.append(f"  Best Case (all):    {format_currency(data['best_case'], currency)}")
    lines.append(f"  Deals in window:    {len(data['deals_in_period'])}")
    lines.append(f"{'─'*50}")
    
    if data["deals_in_period"]:
        lines.append(f"  {'Company':<20} {'Value':>12} {'Prob':>6} {'Close':>12} {'Status':>12}")
        for d in sorted(data["deals_in_period"], key=lambda x: x["close_date"]):
            lines.append(
                f"  {d['company'][:20]:<20} {format_currency(d['value'], currency):>12} "
                f"{int(d['probability']):>5}% {d['close_date'][:10]:>12} {d['status']:>12}"
            )
    
    lines.append(f"{'='*50}\n")
    return "\n".join(lines)


# ─── Self-test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from crud import create_lead, update_lead
    from db import init_db
    
    init_db()
    
    # Create test data
    l1 = create_lead("Acme Corp", fields={"deal_value": "25000", "close_date": "2026-07-01"})
    l2 = create_lead("Globex", fields={"deal_value": "75000", "close_date": "2026-07-15"})
    l3 = create_lead("Initech", fields={"deal_value": "15000"})
    
    update_lead(l1["id"], status="qualified")
    update_lead(l2["id"], status="proposal_sent", fields={"probability": "60"})
    
    # Weighted pipeline
    wp = get_weighted_pipeline()
    print(format_pipeline_summary(wp))
    
    # Forecast
    fc = get_forecast("month")
    print(format_forecast(fc))
    
    # Funnel
    fn = get_funnel()
    print(format_funnel(fn))
