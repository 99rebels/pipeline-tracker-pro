"""
reminders.py — Reminder storage and task templates for Pipeline Tracker Pro.

Reminders are stored in SQLite (tasks table with remind_at column).
This module is framework-neutral — it stores and retrieves reminders.
The SKILL.md contains delivery instructions for different frameworks
(OpenClaw cron, Claude hooks, manual check).

Task templates are predefined checklists that can be instantiated for a lead.
"""

import sys
import json
from pathlib import Path
from datetime import datetime, timezone
sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import ensure_db, get_conn, new_id, now_iso, touch_lead, log_activity


# ─── Reminder CRUD ────────────────────────────────────────────────────────────

def add_reminder(lead_id, title, remind_at, notes="", priority="medium"):
    """
    Create a reminder/task for a lead.
    
    Args:
        lead_id: Lead UUID
        title: Reminder title / task name
        remind_at: ISO 8601 datetime string for when to remind
        notes: Additional context
        priority: low / medium / high
    
    Returns:
        Dict with reminder info.
    """
    ensure_db()
    
    task_id = new_id()
    now = now_iso()
    
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO tasks (id, lead_id, task_name, status, priority, due_date, notes, "
            "is_deliverable, remind_at, date_created, date_updated) "
            "VALUES (?, ?, ?, 'todo', ?, ?, ?, 0, ?, ?, ?)",
            (task_id, lead_id, title, priority, remind_at[:10], notes, remind_at, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    
    touch_lead(lead_id)
    log_activity(lead_id, "reminder_added", f"Reminder: {title} for {remind_at}")
    
    return {
        "id": task_id,
        "lead_id": lead_id,
        "title": title,
        "remind_at": remind_at,
        "priority": priority,
        "notes": notes,
        "status": "todo",
    }


def get_due_reminders(before_dt=None):
    """
    Get all reminders that are due.
    
    Args:
        before_dt: ISO datetime string. If None, uses now.
    
    Returns:
        List of reminder dicts.
    """
    ensure_db()
    cutoff = before_dt or now_iso()
    
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT t.*, l.company FROM tasks t "
            "LEFT JOIN leads l ON t.lead_id = l.id "
            "WHERE t.remind_at IS NOT NULL "
            "AND t.remind_at <= ? "
            "AND t.status = 'todo' "
            "ORDER BY t.remind_at ASC",
            (cutoff,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_lead_reminders(lead_id, include_done=False):
    """Get all reminders for a lead."""
    ensure_db()
    conn = get_conn()
    try:
        if include_done:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE lead_id = ? ORDER BY remind_at, date_created",
                (lead_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE lead_id = ? AND status = 'todo' "
                "ORDER BY remind_at, date_created",
                (lead_id,),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def complete_reminder(task_id):
    """Mark a reminder/task as done."""
    ensure_db()
    conn = get_conn()
    try:
        row = conn.execute("SELECT lead_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return None
        lead_id = row["lead_id"]
        
        conn.execute(
            "UPDATE tasks SET status = 'done', date_updated = ? WHERE id = ?",
            (now_iso(), task_id),
        )
        conn.commit()
        touch_lead(lead_id)
        log_activity(lead_id, "reminder_done", f"Task completed: {task_id}")
        return {"id": task_id, "status": "done"}
    finally:
        conn.close()


def update_reminder(task_id, title=None, remind_at=None, priority=None, notes=None):
    """Update a reminder."""
    ensure_db()
    conn = get_conn()
    try:
        updates = []
        params = []
        
        if title:
            updates.append("task_name = ?")
            params.append(title)
        if remind_at:
            updates.append("remind_at = ?")
            updates.append("due_date = ?")
            params.append(remind_at)
            params.append(remind_at[:10])
        if priority:
            updates.append("priority = ?")
            params.append(priority)
        if notes is not None:
            updates.append("notes = ?")
            params.append(notes)
        
        if updates:
            updates.append("date_updated = ?")
            params.append(now_iso())
            params.append(task_id)
            conn.execute(f"UPDATE tasks SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()
        
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def delete_reminder(task_id):
    """Delete a reminder/task."""
    ensure_db()
    conn = get_conn()
    try:
        row = conn.execute("SELECT lead_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return None
        lead_id = row["lead_id"]
        
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        conn.commit()
        log_activity(lead_id, "reminder_deleted", f"Deleted: {task_id}")
        return {"deleted": True, "task_id": task_id}
    finally:
        conn.close()


# ─── Task Templates ──────────────────────────────────────────────────────────

# Built-in templates
TASK_TEMPLATES = {
    "onboard_new_client": {
        "name": "Onboard New Client",
        "description": "Standard checklist when a deal is won",
        "tasks": [
            {"title": "Send welcome email", "priority": "high", "days_offset": 0},
            {"title": "Create shared workspace", "priority": "high", "days_offset": 1},
            {"title": "Schedule kickoff call", "priority": "high", "days_offset": 2},
            {"title": "Send contract for signature", "priority": "high", "days_offset": 0},
            {"title": "Set up billing/invoicing", "priority": "medium", "days_offset": 3},
            {"title": "Collect initial requirements", "priority": "medium", "days_offset": 5},
            {"title": "Schedule first check-in", "priority": "low", "days_offset": 14},
        ],
    },
    "proposal_follow_up": {
        "name": "Proposal Follow-Up Sequence",
        "description": "Follow-up sequence after sending a proposal",
        "tasks": [
            {"title": "Send proposal", "priority": "high", "days_offset": 0},
            {"title": "Follow-up email (3 days)", "priority": "medium", "days_offset": 3},
            {"title": "Follow-up call (7 days)", "priority": "medium", "days_offset": 7},
            {"title": "Final follow-up (14 days)", "priority": "low", "days_offset": 14},
        ],
    },
    "lead_qualification": {
        "name": "Lead Qualification Checklist",
        "description": "Qualify a new lead",
        "tasks": [
            {"title": "Research company website", "priority": "medium", "days_offset": 0},
            {"title": "Find decision maker on LinkedIn", "priority": "medium", "days_offset": 0},
            {"title": "Send intro email", "priority": "high", "days_offset": 1},
            {"title": "Schedule discovery call", "priority": "high", "days_offset": 3},
        ],
    },
}


def list_templates():
    """List available task templates."""
    return [
        {
            "key": k,
            "name": v["name"],
            "description": v["description"],
            "task_count": len(v["tasks"]),
        }
        for k, v in TASK_TEMPLATES.items()
    ]


def apply_template(template_key, lead_id, start_date=None):
    """
    Apply a task template to a lead, creating all tasks with proper due dates.
    
    Args:
        template_key: Template identifier (e.g., 'onboard_new_client')
        lead_id: Lead to apply template to
        start_date: ISO date string to calculate offsets from (defaults to today)
    
    Returns:
        Dict with created task count and task IDs.
    """
    if template_key not in TASK_TEMPLATES:
        available = list(TASK_TEMPLATES.keys())
        raise ValueError(f"Template '{template_key}' not found. Available: {available}")
    
    template = TASK_TEMPLATES[template_key]
    
    if start_date is None:
        from datetime import date
        start = date.today()
    else:
        from datetime import datetime
        try:
            start = datetime.fromisoformat(start_date).date()
        except ValueError:
            start = datetime.strptime(start_date[:10], "%Y-%m-%d").date()
    
    created = []
    for task in template["tasks"]:
        from datetime import timedelta
        due = start + timedelta(days=task["days_offset"])
        reminder = add_reminder(
            lead_id=lead_id,
            title=task["title"],
            remind_at=due.isoformat(),
            priority=task.get("priority", "medium"),
        )
        created.append(reminder["id"])
    
    log_activity(lead_id, "template_applied", f"Applied template: {template_key}")
    
    return {
        "template": template_key,
        "lead_id": lead_id,
        "tasks_created": len(created),
        "task_ids": created,
    }


# ─── Formatting ───────────────────────────────────────────────────────────────

def format_reminders(reminders):
    """Format a list of reminders for display."""
    if not reminders:
        return "  No reminders."
    
    lines = []
    for r in reminders:
        remind_at = r.get("remind_at", "")[:10] if r.get("remind_at") else "—"
        priority = r.get("priority", "medium")
        company = r.get("company", "")
        title = r.get("task_name", r.get("title", ""))
        
        priority_icon = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(priority, "⚪")
        
        company_str = f" [{company}]" if company else ""
        lines.append(f"  {priority_icon} {title}{company_str} — due {remind_at}")
    
    return "\n".join(lines)


# ─── Self-test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from crud import create_lead
    from db import init_db
    
    init_db()
    
    print("=== Reminders & Templates Test ===\n")
    
    # Create a lead
    lead = create_lead("Reminder Corp", fields={"contact_name": "Test"})
    lead_id = lead["id"]
    
    # Add a manual reminder
    r = add_reminder(lead_id, "Send proposal", "2026-07-01T09:00:00", priority="high")
    print(f"Added: {r}")
    
    # Apply a template
    result = apply_template("onboard_new_client", lead_id)
    print(f"\nTemplate applied: {result}")
    
    # List templates
    templates = list_templates()
    print(f"\nAvailable templates:")
    for t in templates:
        print(f"  {t['key']}: {t['name']} ({t['task_count']} tasks)")
    
    # Get lead reminders
    reminders = get_lead_reminders(lead_id)
    print(f"\nLead reminders:")
    print(format_reminders(reminders))
    
    # Get due reminders
    due = get_due_reminders("2026-07-15T00:00:00")
    print(f"\nDue by July 15: {len(due)}")
    print(format_reminders(due))
    
    # Complete one
    completed = complete_reminder(reminders[0]["id"])
    print(f"\nCompleted: {completed}")
    
    print("\n✓ Phase 6 reminders/templates tests passed!")
