"""
crud.py — CRUD operations for Pipeline Tracker Pro leads.

Handles: create, read (single/list), update, delete leads.
Uses EAV pattern for extended fields via lead_data table.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import (
    ensure_db, get_conn, new_id, now_iso,
    set_lead_data, get_lead_data, get_field_info,
    log_activity, touch_lead, validate_transition,
    STAGE_PROBABILITY_DEFAULTS, VALID_STATUSES,
)


def create_lead(company, status="lead", fields=None):
    """
    Create a new lead.
    
    Args:
        company: Company name (required)
        status: Initial status (default 'lead')
        fields: Dict of field_key -> value for extended data
    
    Returns:
        Dict with lead info including id.
    """
    ensure_db()
    
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Use one of: {', '.join(VALID_STATUSES)}")

    lead_id = new_id()
    now = now_iso()
    fields = fields or {}

    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO leads (id, company, status, date_added, date_updated, status_since) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (lead_id, company, status, now, now, now),
        )
        conn.commit()
    finally:
        conn.close()

    # Set extended fields
    for key, value in fields.items():
        field_info = get_field_info(key)
        value_type = field_info["type"] if field_info else "text"
        set_lead_data(lead_id, key, value, value_type)

    # If status has a default probability, set it
    if status in STAGE_PROBABILITY_DEFAULTS and "probability" not in fields:
        set_lead_data(lead_id, "probability", STAGE_PROBABILITY_DEFAULTS[status], "number")

    log_activity(lead_id, "created", f"Lead created with status '{status}'")
    return {"id": lead_id, "company": company, "status": status}


def get_lead(lead_id):
    """
    Get full lead data: core record + all extended fields.
    Returns dict or None if not found.
    """
    ensure_db()
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM leads WHERE id = ?", (lead_id,)
        ).fetchone()
        if not row:
            return None
    finally:
        conn.close()

    lead = dict(row)
    lead["extended"] = get_lead_data(lead_id)
    return lead


def list_leads(status=None, search=None):
    """
    List leads, optionally filtered by status or search term.
    
    Args:
        status: Filter by status (e.g., 'lead', 'won')
        search: Search company names
    
    Returns:
        List of lead dicts with extended fields.
    """
    ensure_db()
    conn = get_conn()
    try:
        query = "SELECT * FROM leads"
        params = []
        conditions = []
        
        if status:
            conditions.append("status = ?")
            params.append(status)
        if search:
            conditions.append("company LIKE ?")
            params.append(f"%{search}%")
        
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        
        query += " ORDER BY date_updated DESC"
        
        rows = conn.execute(query, params).fetchall()
        leads = [dict(r) for r in rows]
    finally:
        conn.close()

    # Attach extended data
    for lead in leads:
        lead["extended"] = get_lead_data(lead["id"])

    return leads


def update_lead(lead_id, company=None, status=None, fields=None):
    """
    Update a lead's core fields and/or extended fields.
    
    Args:
        lead_id: Lead UUID
        company: New company name (optional)
        status: New status (optional, validated against transition rules)
        fields: Dict of extended field_key -> value
    
    Returns:
        Updated lead dict, or None if lead not found.
    
    Raises:
        ValueError on invalid status transition.
    """
    ensure_db()
    lead = get_lead(lead_id)
    if not lead:
        return None

    fields = fields or {}
    current_status = lead["status"]

    # Validate status transition
    if status and status != current_status:
        ok, reason = validate_transition(current_status, status)
        if not ok:
            raise ValueError(reason)

    conn = get_conn()
    try:
        updates = []
        params = []
        
        if company:
            updates.append("company = ?")
            params.append(company)
        
        if status and status != current_status:
            updates.append("status = ?")
            updates.append("status_since = ?")
            params.append(status)
            params.append(now_iso())
            
            # Update probability to match new stage if not manually overridden
            if "probability" not in fields and status in STAGE_PROBABILITY_DEFAULTS:
                set_lead_data(lead_id, "probability", STAGE_PROBABILITY_DEFAULTS[status], "number")
            
            # Handle won/lost date auto-set
            if status == "won" and "won_date" not in fields:
                from datetime import date
                set_lead_data(lead_id, "won_date", date.today().isoformat(), "date")
                log_activity(lead_id, "status_won", "Deal marked as WON")
            elif status == "lost" and "lost_date" not in fields:
                from datetime import date
                set_lead_data(lead_id, "lost_date", date.today().isoformat(), "date")
                log_activity(lead_id, "status_lost", "Deal marked as LOST")
            else:
                log_activity(lead_id, "status_change", f"Status: {current_status} → {status}")
        
        if updates:
            updates.append("date_updated = ?")
            params.append(now_iso())
            params.append(lead_id)
            conn.execute(
                f"UPDATE leads SET {', '.join(updates)} WHERE id = ?", params
            )
            conn.commit()
        else:
            touch_lead(lead_id)
    finally:
        conn.close()

    # Update extended fields
    for key, value in fields.items():
        field_info = get_field_info(key)
        value_type = field_info["type"] if field_info else "text"
        set_lead_data(lead_id, key, value, value_type)

    log_activity(lead_id, "updated", f"Lead updated. Fields changed: {', '.join(list(fields.keys())) if fields else 'core'}")
    return get_lead(lead_id)


def delete_lead(lead_id):
    """
    Hard delete a lead and ALL related data (cascading).
    
    Args:
        lead_id: Lead UUID
    
    Returns:
        Dict with deletion summary, or None if lead not found.
    
    WARNING: This is irreversible. The LLM should confirm with the user first.
    """
    ensure_db()
    lead = get_lead(lead_id)
    if not lead:
        return None

    company = lead["company"]
    
    conn = get_conn()
    try:
        # Count related records before deletion for summary
        counts = {}
        for table in ["lead_data", "contacts", "interactions", "activity_log"]:
            count = conn.execute(
                f"SELECT COUNT(*) as c FROM {table} WHERE lead_id = ?", (lead_id,)
            ).fetchone()
            counts[table] = count["c"]
        
        # lead_tags
        lt_count = conn.execute(
            "SELECT COUNT(*) as c FROM lead_tags WHERE lead_id = ?", (lead_id,)
        ).fetchone()
        counts["lead_tags"] = lt_count["c"]
        
        # tasks
        task_count = conn.execute(
            "SELECT COUNT(*) as c FROM tasks WHERE lead_id = ?", (lead_id,)
        ).fetchone()
        counts["tasks"] = task_count["c"]

        # Cascade delete (SQLite handles lead_data, contacts, interactions via FK)
        # But we need to manually handle lead_tags and tasks since they don't have ON DELETE CASCADE
        conn.execute("DELETE FROM lead_tags WHERE lead_id = ?", (lead_id,))
        conn.execute("DELETE FROM tasks WHERE lead_id = ?", (lead_id,))
        conn.execute("DELETE FROM activity_log WHERE lead_id = ?", (lead_id,))
        conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
        conn.commit()
    finally:
        conn.close()

    return {
        "deleted": True,
        "lead_id": lead_id,
        "company": company,
        "cascaded": counts,
    }


def get_activity_log(lead_id, limit=50):
    """Get activity log for a lead, most recent first."""
    ensure_db()
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM activity_log WHERE lead_id = ? ORDER BY created_at DESC LIMIT ?",
            (lead_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ─── Test helper ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Quick self-test
    print("=== Pipeline Tracker Pro — CRUD Self-Test ===\n")
    
    # Create
    result = create_lead("Test Corp", fields={
        "contact_name": "Jane Doe",
        "deal_value": "50000",
        "website": "https://testcorp.example.com",
    })
    print(f"Created: {result}")
    lead_id = result["id"]
    
    # Read
    lead = get_lead(lead_id)
    print(f"\nFull lead: {lead}")
    
    # Update
    updated = update_lead(lead_id, status="qualified", fields={"contact_email": "jane@testcorp.example.com"})
    print(f"\nUpdated status to: {updated['status']}")
    print(f"Probability auto-set: {updated['extended'].get('probability', {}).get('value')}")
    
    # List
    leads = list_leads()
    print(f"\nTotal leads: {len(leads)}")
    
    # Delete
    result = delete_lead(lead_id)
    print(f"\nDeleted: {result}")
    
    # Verify gone
    assert get_lead(lead_id) is None, "Lead should be deleted!"
    print("\n✓ All CRUD tests passed!")
