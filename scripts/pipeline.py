"""
pipeline.py — Pipeline view formatters for Pipeline Tracker Pro.

Provides:
- master_view: One-line-per-lead summary table
- deep_view: Full lead dossier (contacts, interactions, tasks, activity)
- filtered_view: Filter by status, tag, value range
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import ensure_db, get_conn, get_lead_data, get_lead_tags, get_active_fields, get_field_info
from crud import get_lead, list_leads
from datetime import datetime


# ─── Currency Formatting ─────────────────────────────────────────────────────

CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "CAD": "C$", "AUD": "A$"}


def format_currency(value, currency="USD"):
    """Format a numeric value as currency string."""
    if value is None:
        return "—"
    try:
        val = float(value)
    except (ValueError, TypeError):
        return "—"
    symbol = CURRENCY_SYMBOLS.get(currency, "$")
    if val >= 1000:
        return f"{symbol}{val:,.0f}"
    return f"{symbol}{val:,.2f}"


# ─── Master View ─────────────────────────────────────────────────────────────

def master_view(status_filter=None):
    """
    Generate the master pipeline view — one line per lead.
    
    Columns: Company | Status | Contact | Deal Value | Prob | Score | Next Action | Updated
    
    Returns:
        Dict with 'columns', 'rows', 'count', and 'raw' (full lead data for downstream use).
    """
    leads = list_leads(status=status_filter)
    
    columns = ["Company", "Status", "Contact", "Deal Value", "Prob%", "Score", "Next Action", "Updated"]
    rows = []
    
    for lead in leads:
        ext = lead.get("extended", {})
        
        def ext_val(key):
            entry = ext.get(key)
            if isinstance(entry, dict):
                return entry.get("value", "")
            return entry or ""
        
        # Deal value + currency formatting
        deal_value_raw = ext_val("deal_value")
        currency = ext_val("currency") or "USD"
        deal_value_str = format_currency(deal_value_raw, currency) if deal_value_raw else "—"
        
        # Probability
        prob = ext_val("probability") or ""
        prob_str = f"{int(float(prob))}%" if prob else "—"
        
        # Score
        score = ext_val("lead_score") or ""
        score_str = str(int(float(score))) if score else "—"
        
        # Next action
        next_action = ext_val("next_action") or ""
        if len(next_action) > 40:
            next_action = next_action[:37] + "..."
        
        # Updated (just the date part)
        updated = lead.get("date_updated", "")[:10] if lead.get("date_updated") else ""
        
        rows.append({
            "Company": lead["company"],
            "Status": lead["status"],
            "Contact": ext_val("contact_name") or "—",
            "Deal Value": deal_value_str,
            "Prob%": prob_str,
            "Score": score_str,
            "Next Action": next_action or "—",
            "Updated": updated,
            "_lead_id": lead["id"],  # for internal use
        })
    
    return {
        "view": "master",
        "columns": columns,
        "rows": rows,
        "count": len(rows),
        "status_filter": status_filter,
    }


def format_master_view(data):
    """Format master view data as a text table for display."""
    if not data["rows"]:
        return "No leads found."
    
    # Determine column widths
    widths = {}
    for col in data["columns"]:
        widths[col] = len(col)
        for row in data["rows"]:
            val = str(row.get(col, ""))
            if len(val) > widths[col]:
                widths[col] = len(val)
    
    # Truncate wide columns
    max_widths = {"Next Action": 40, "Contact": 25}
    for col, mw in max_widths.items():
        if widths.get(col, 0) > mw:
            widths[col] = mw
    
    # Build table
    lines = []
    header = " | ".join(col.ljust(widths[col]) for col in data["columns"])
    separator = "-+-".join("-" * widths[col] for col in data["columns"])
    lines.append(header)
    lines.append(separator)
    
    for row in data["rows"]:
        line = " | ".join(str(row.get(col, "")).ljust(widths[col])[:widths[col]] for col in data["columns"])
        lines.append(line)
    
    lines.append(f"\n{data['count']} lead(s)" + (f" (filtered: {data['status_filter']})" if data.get("status_filter") else ""))
    return "\n".join(lines)


# ─── Deep View ───────────────────────────────────────────────────────────────

def deep_view(lead_id):
    """
    Generate a full dossier for a single lead.
    
    Includes: core info, all active extended fields, contacts,
    interaction timeline, tasks, tags, activity log.
    """
    lead = get_lead(lead_id)
    if not lead:
        return None

    from interactions import get_interaction_timeline
    from db import get_conn
    
    # Get contacts
    ensure_db()
    conn = get_conn()
    try:
        contact_rows = conn.execute(
            "SELECT * FROM contacts WHERE lead_id = ? ORDER BY date_added", (lead_id,)
        ).fetchall()
        contacts = [dict(r) for r in contact_rows]
        
        task_rows = conn.execute(
            "SELECT * FROM tasks WHERE lead_id = ? ORDER BY due_date, date_created", (lead_id,)
        ).fetchall()
        tasks = [dict(r) for r in task_rows]
    finally:
        conn.close()
    
    tags = get_lead_tags(lead_id)
    interactions = get_interaction_timeline(lead_id)
    
    from crud import get_activity_log
    activity = get_activity_log(lead_id, limit=20)
    
    return {
        "view": "deep",
        "lead": lead,
        "contacts": contacts,
        "interactions": interactions,
        "tasks": tasks,
        "tags": tags,
        "activity": activity,
    }


def format_deep_view(data):
    """Format deep view data as a readable text report."""
    lead = data["lead"]
    ext = lead.get("extended", {})
    
    def ext_val(key):
        entry = ext.get(key)
        if isinstance(entry, dict):
            return entry.get("value", "")
        return entry or ""
    
    lines = []
    lines.append(f"{'='*60}")
    lines.append(f"  {lead['company']}")
    lines.append(f"{'='*60}")
    lines.append(f"  Status: {lead['status']}  |  Added: {lead['date_added'][:10]}  |  Updated: {lead['date_updated'][:10]}")
    lines.append(f"  ID: {lead['id']}")
    lines.append("")
    
    # Deal info
    deal_value = ext_val("deal_value")
    currency = ext_val("currency") or "USD"
    if deal_value:
        prob = ext_val("probability") or "0"
        weighted = float(deal_value) * float(prob) / 100 if prob else 0
        close_date = ext_val("close_date") or "—"
        lines.append(f"  💰 Deal Value: {format_currency(deal_value, currency)}  |  Prob: {prob}%  |  Weighted: {format_currency(weighted, currency)}")
        lines.append(f"     Close Date: {close_date}")
    
    # Contact info
    contact_name = ext_val("contact_name")
    contact_email = ext_val("contact_email")
    if contact_name or contact_email:
        lines.append(f"\n  👤 {contact_name or '—'} ({contact_email or 'no email'})")
    
    website = ext_val("website")
    if website:
        lines.append(f"  🌐 {website}")
    
    # Score
    score = ext_val("lead_score")
    if score:
        lines.append(f"  ⭐ Score: {score}/10")
    
    # Tags
    if data["tags"]:
        tag_str = ", ".join(t["name"] for t in data["tags"])
        lines.append(f"  🏷️  {tag_str}")
    
    # Next action
    next_action = ext_val("next_action")
    if next_action:
        lines.append(f"\n  ▶️ Next Action: {next_action}")
    
    # Notes sections
    for note_field in ["research_notes", "discovery_notes", "pitch_notes", "proposal_summary"]:
        val = ext_val(note_field)
        if val:
            label = note_field.replace("_", " ").title()
            lines.append(f"\n  📝 {label}:")
            for note_line in val.split("\n"):
                lines.append(f"     {note_line}")
    
    # Contacts
    if data["contacts"]:
        lines.append(f"\n  {'─'*56}")
        lines.append(f"  Contacts ({len(data['contacts'])}):")
        for c in data["contacts"]:
            lines.append(f"    • {c.get('name', '—')} — {c.get('role', 'contact')}")
            if c.get("email"):
                lines.append(f"      {c['email']}")
            if c.get("phone"):
                lines.append(f"      {c['phone']}")
    
    # Recent interactions
    if data["interactions"]:
        lines.append(f"\n  {'─'*56}")
        lines.append(f"  Recent Interactions ({len(data['interactions'])}):")
        for inter in data["interactions"][:5]:
            date = inter.get("date", "")[:10]
            itype = inter.get("type", "note")
            notes = inter.get("notes", "")
            if len(notes) > 60:
                notes = notes[:57] + "..."
            lines.append(f"    [{date}] {itype}: {notes}")
    
    # Tasks
    if data["tasks"]:
        lines.append(f"\n  {'─'*56}")
        lines.append(f"  Tasks ({len(data['tasks'])}):")
        for t in data["tasks"]:
            status_icon = "✓" if t["status"] == "done" else "○" if t["status"] == "todo" else "◐"
            due = f" (due {t['due_date'][:10]})" if t.get("due_date") else ""
            lines.append(f"    {status_icon} {t['task_name']}{due}")
    
    lines.append(f"\n{'='*60}")
    return "\n".join(lines)


# ─── Filtered Views ──────────────────────────────────────────────────────────

def filtered_view(status=None, tag=None, min_value=None, max_value=None, search=None):
    """
    Get a filtered master view with additional filters.
    
    Args:
        status: Filter by status
        tag: Filter by tag name
        min_value: Minimum deal value (numeric)
        max_value: Maximum deal value
        search: Search company names
    
    Returns:
        Same format as master_view().
    """
    leads = list_leads(status=status, search=search)
    
    # Apply additional filters
    filtered = []
    for lead in leads:
        ext = lead.get("extended", {})
        
        def ext_val(key):
            entry = ext.get(key)
            if isinstance(entry, dict):
                return entry.get("value")
            return entry
        
        # Tag filter
        if tag:
            lead_tags = get_lead_tags(lead["id"])
            tag_names = [t["name"].lower() for t in lead_tags]
            if tag.lower() not in tag_names:
                continue
        
        # Value range filters
        if min_value is not None:
            val = ext_val("deal_value")
            if val is None or float(val) < float(min_value):
                continue
        
        if max_value is not None:
            val = ext_val("deal_value")
            if val is None or float(val) > float(max_value):
                continue
        
        filtered.append(lead)
    
    # Build same format as master_view
    columns = ["Company", "Status", "Contact", "Deal Value", "Prob%", "Score", "Next Action", "Updated"]
    rows = []
    for lead in filtered:
        ext = lead.get("extended", {})
        
        def ext_val(key):
            entry = ext.get(key)
            if isinstance(entry, dict):
                return entry.get("value", "")
            return entry or ""
        
        deal_value_raw = ext_val("deal_value")
        currency = ext_val("currency") or "USD"
        deal_value_str = format_currency(deal_value_raw, currency) if deal_value_raw else "—"
        
        prob = ext_val("probability") or ""
        prob_str = f"{int(float(prob))}%" if prob else "—"
        
        score = ext_val("lead_score") or ""
        score_str = str(int(float(score))) if score else "—"
        
        next_action = ext_val("next_action") or ""
        if len(next_action) > 40:
            next_action = next_action[:37] + "..."
        
        updated = lead.get("date_updated", "")[:10] if lead.get("date_updated") else ""
        
        rows.append({
            "Company": lead["company"],
            "Status": lead["status"],
            "Contact": ext_val("contact_name") or "—",
            "Deal Value": deal_value_str,
            "Prob%": prob_str,
            "Score": score_str,
            "Next Action": next_action or "—",
            "Updated": updated,
            "_lead_id": lead["id"],
        })
    
    filters = []
    if status: filters.append(f"status={status}")
    if tag: filters.append(f"tag={tag}")
    if min_value: filters.append(f"min={min_value}")
    if max_value: filters.append(f"max={max_value}")
    if search: filters.append(f"search='{search}'")
    
    return {
        "view": "filtered",
        "columns": columns,
        "rows": rows,
        "count": len(rows),
        "filters": ", ".join(filters) if filters else "none",
    }
