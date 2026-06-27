"""
interactions.py — Interaction logging and timeline for Pipeline Tracker Pro.

Handles: add interactions, list interactions, build timeline for deep view.
Also handles contacts (multi-contact per company).
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import ensure_db, get_conn, new_id, now_iso, log_activity, touch_lead


# ─── Valid interaction types ──────────────────────────────────────────────────

INTERACTION_TYPES = ["call", "email", "meeting", "follow_up", "note"]


# ─── Contacts ────────────────────────────────────────────────────────────────

def add_contact(lead_id, name=None, email=None, phone=None, job_title=None,
                role="contact", notes=None):
    """
    Add a contact to a lead.
    
    Args:
        lead_id: Lead UUID
        name: Contact name
        email: Email address
        phone: Phone number
        job_title: Job title
        role: One of decision_maker / influencer / contact
        notes: Free text notes
    
    Returns:
        Dict with contact info including id.
    """
    ensure_db()
    
    if role not in ("decision_maker", "influencer", "contact"):
        role = "contact"
    
    contact_id = new_id()
    now = now_iso()
    
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO contacts (id, lead_id, name, email, phone, job_title, role, notes, date_added, date_updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (contact_id, lead_id, name, email, phone, job_title, role, notes, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    
    touch_lead(lead_id)
    log_activity(lead_id, "contact_added", f"Added contact: {name or 'unnamed'} ({role})")
    
    return {
        "id": contact_id,
        "lead_id": lead_id,
        "name": name,
        "email": email,
        "phone": phone,
        "job_title": job_title,
        "role": role,
        "notes": notes,
    }


def update_contact(contact_id, name=None, email=None, phone=None,
                   job_title=None, role=None, notes=None):
    """Update an existing contact. Only non-None fields are changed."""
    ensure_db()
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
        if not row:
            return None
        
        updates = []
        params = []
        
        for field, val in [("name", name), ("email", email), ("phone", phone),
                           ("job_title", job_title), ("role", role), ("notes", notes)]:
            if val is not None:
                updates.append(f"{field} = ?")
                params.append(val)
        
        if updates:
            updates.append("date_updated = ?")
            params.append(now_iso())
            params.append(contact_id)
            conn.execute(f"UPDATE contacts SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()
            touch_lead(row["lead_id"])
        
        row = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def delete_contact(contact_id):
    """Delete a contact."""
    ensure_db()
    conn = get_conn()
    try:
        row = conn.execute("SELECT lead_id FROM contacts WHERE id = ?", (contact_id,)).fetchone()
        if not row:
            return None
        lead_id = row["lead_id"]
        
        conn.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
        conn.commit()
        touch_lead(lead_id)
        log_activity(lead_id, "contact_deleted", f"Deleted contact: {contact_id}")
        return {"deleted": True, "contact_id": contact_id}
    finally:
        conn.close()


def list_contacts(lead_id):
    """List all contacts for a lead."""
    ensure_db()
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM contacts WHERE lead_id = ? ORDER BY "
            "CASE role WHEN 'decision_maker' THEN 0 WHEN 'influencer' THEN 1 ELSE 2 END, date_added",
            (lead_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ─── Interactions ────────────────────────────────────────────────────────────

def add_interaction(lead_id, interaction_type, notes="", outcome="", next_steps="",
                    date=None):
    """
    Log an interaction with a lead.
    
    Args:
        lead_id: Lead UUID
        interaction_type: call / email / meeting / follow_up / note
        notes: What happened
        outcome: What was the result
        next_steps: What needs to happen next
        date: ISO date string (defaults to now)
    
    Returns:
        Dict with interaction info.
    """
    ensure_db()
    
    if interaction_type not in INTERACTION_TYPES:
        raise ValueError(f"Invalid interaction type. Use one of: {', '.join(INTERACTION_TYPES)}")
    
    interaction_id = new_id()
    interaction_date = date or now_iso()
    
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO interactions (id, lead_id, type, date, notes, outcome, next_steps, date_created) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (interaction_id, lead_id, interaction_type, interaction_date,
             notes, outcome, next_steps, now_iso()),
        )
        conn.commit()
    finally:
        conn.close()
    
    touch_lead(lead_id)
    
    # Update last_follow_up extended field
    from db import set_lead_data
    set_lead_data(lead_id, "last_follow_up", interaction_date[:10], "date")
    
    # If next_steps provided, update next_action field
    if next_steps:
        set_lead_data(lead_id, "next_action", next_steps, "text")
    
    log_activity(lead_id, "interaction_logged", f"{interaction_type}: {notes[:80]}")
    
    return {
        "id": interaction_id,
        "lead_id": lead_id,
        "type": interaction_type,
        "date": interaction_date,
        "notes": notes,
        "outcome": outcome,
        "next_steps": next_steps,
    }


def get_interaction_timeline(lead_id, limit=50):
    """
    Get the interaction timeline for a lead (most recent first).
    """
    ensure_db()
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM interactions WHERE lead_id = ? ORDER BY date DESC LIMIT ?",
            (lead_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def format_timeline(lead_id, interactions=None):
    """Format interaction timeline as readable text."""
    if interactions is None:
        interactions = get_interaction_timeline(lead_id)
    
    if not interactions:
        return "  No interactions logged yet."
    
    lines = []
    type_icons = {
        "call": "📞",
        "email": "✉️",
        "meeting": "🤝",
        "follow_up": "🔄",
        "note": "📝",
    }
    
    for inter in interactions:
        icon = type_icons.get(inter["type"], "•")
        date = inter["date"][:10] if inter.get("date") else "?"
        itype = inter["type"]
        notes = inter.get("notes", "")
        
        lines.append(f"  {icon} [{date}] {itype}: {notes}")
        
        if inter.get("outcome"):
            lines.append(f"      → Outcome: {inter['outcome']}")
        if inter.get("next_steps"):
            lines.append(f"      → Next: {inter['next_steps']}")
    
    return "\n".join(lines)


# ─── Self-test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from crud import create_lead
    from db import init_db
    from pipeline import deep_view, format_deep_view
    
    init_db()
    
    # Create lead
    lead = create_lead("Stark Industries", fields={
        "contact_name": "Tony Stark",
        "deal_value": "500000",
    })
    lead_id = lead["id"]
    
    # Add contacts
    c1 = add_contact(lead_id, name="Tony Stark", email="tony@stark.com",
                     role="decision_maker", notes="CEO, prefers email")
    c2 = add_contact(lead_id, name="Pepper Potts", email="pepper@stark.com",
                     role="influencer", job_title="COO")
    
    print(f"Contacts: {list_contacts(lead_id)}")
    
    # Log interactions
    add_interaction(lead_id, "call",
                    notes="Initial discovery call. They need a new ERP system.",
                    outcome="Positive interest",
                    next_steps="Send capabilities deck")
    
    add_interaction(lead_id, "email",
                    notes="Sent capabilities deck and case studies",
                    outcome="Awaiting response")
    
    add_interaction(lead_id, "meeting",
                    notes="Demo session with Tony and Pepper. Very engaged.",
                    outcome="Want proposal by next week",
                    next_steps="Prepare proposal")
    
    # View timeline
    timeline = get_interaction_timeline(lead_id)
    print(f"\nTimeline:")
    print(format_timeline(lead_id, timeline))
    
    # Deep view (now that interactions module exists)
    print("\nDeep View:")
    deep = deep_view(lead_id)
    print(format_deep_view(deep))
    
    print("\n✓ Phase 3 tests passed!")
