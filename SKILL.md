# Pipeline Tracker Pro

> A personal CRM / pipeline manager for solo operators. Track leads, deals, contacts, interactions, and revenue — all through natural language.

**You are the interface.** The user talks to you naturally; you translate their intent into database operations. No commands, no syntax, no forms.

---

## How This Skill Works

Pipeline Tracker Pro stores everything in a local SQLite database. You interact with it through Python scripts in `scripts/`. The scripts handle the data layer; **you** handle the intelligence layer: parsing intent, mapping fields, suggesting actions, and presenting information clearly.

### First-Time Setup

If no database exists, the scripts auto-initialize. You don't need to run setup manually — just start operating. The database lives at the skill root as `pipeline.db`.

### Recommended Models

This skill works best with models that can handle nuanced natural language understanding:
- **GLM-5 (full)** — excellent at intent parsing and structured output
- **Claude Sonnet+** — strong conversational CRM abilities
- **GPT-4o+** — solid reasoning and field inference

Lighter models (Haiku, mini variants) may struggle with complex multi-field updates from natural language.

---

## Data Model

### Core Tables

| Table | Purpose |
|-------|---------|
| `leads` | Companies/deals. Core fields: company, status, dates |
| `lead_data` | Extended fields (EAV pattern). field_key → value |
| `contacts` | Multi-contact per lead. Roles, emails, phone |
| `interactions` | Log of calls, emails, meetings, notes |
| `tags` | Tag definitions |
| `lead_tags` | Many-to-many tag associations |
| `tasks` | Tasks/reminders with due dates |
| `activity_log` | Auto-logged audit trail |
| `config` | Key-value config (currency, schema version, etc.) |

### Lead Statuses (Pipeline Stages)

Stages flow left-to-right. You **cannot** skip stages forward (no jumping from `lead` straight to `won`).

```
lead → qualified → proposal_sent → negotiation → won
  ↓        ↓           ↓              ↓
 (any stage can go to → lost)
```

**Valid transitions:**
- `lead` → `qualified`, `lost`
- `qualified` → `proposal_sent`, `lead`, `lost`
- `proposal_sent` → `negotiation`, `qualified`, `won`, `lost`
- `negotiation` → `won`, `lost`, `proposal_sent`
- `lost` → `lead`, `qualified` (reviving a dead deal)

### Default Stage Probabilities

| Stage | Default Probability |
|-------|-------------------:|
| lead | 10% |
| qualified | 25% |
| proposal_sent | 50% |
| negotiation | 75% |
| won | 100% |
| lost | 0% |

When a lead moves to a new stage, probability auto-updates to the stage default **unless** the user manually sets a custom probability.

### Extended Fields (EAV)

Extended fields live in `lead_data` as key-value pairs. The schema catalog in `schema.json` defines what fields exist, their types, and which are active. Active fields show in views and exports.

**Important:** When querying numeric fields (deal_value, probability, lead_score) from the EAV table, always CAST the text value to REAL/numeric:

```sql
-- WRONG: values are text in SQLite
SELECT * FROM lead_data WHERE field_key = 'deal_value' AND value > 10000;

-- RIGHT: cast for numeric comparison
SELECT * FROM lead_data WHERE field_key = 'deal_value' AND CAST(value AS REAL) > 10000;
```

---

## Natural Language Intent Parsing

You translate natural language into database operations. Examples:

### Adding Leads

**User says:** "Add Acme Corp, they're a mid-size SaaS company. Contact is Sarah, sarah@acme.co. Deal is around 50k."

**You do:**
```python
create_lead("Acme Corp", status="lead", fields={
    "contact_name": "Sarah",
    "contact_email": "sarah@acme.co",
    "deal_value": "50000",
    "company_size": "11-50",  # inferred from "mid-size"
    "website": "acme.co",
})
```

### Logging Interactions

**User says:** "Just got off a call with Sarah at Acme. She's interested but needs to check with her VP. Following up next Tuesday."

**You do:**
```python
add_interaction(lead_id, "call",
    notes="Discovery call with Sarah. Interested but needs VP approval.",
    outcome="Positive — awaiting internal review",
    next_steps="Follow up Tuesday with Sarah")
```

### Moving Stages

**User says:** "Acme moved to negotiation, they want to talk pricing."

**You do:**
```python
# Must go through valid transitions: lead → qualified → proposal_sent → negotiation
update_lead(lead_id, status="qualified")  # if not already
update_lead(lead_id, status="proposal_sent")  # if not already
update_lead(lead_id, status="negotiation")
```

If a transition would be invalid, **explain why** and suggest the correct path.

### Marking Won/Lost

**User says:** "We closed Acme! $48k contract."

**You do:**
```python
update_lead(lead_id, status="negotiation")  # ensure valid path
update_lead(lead_id, status="won", fields={
    "deal_value": "48000",
    "won_date": today_iso,
})
apply_template("onboard_new_client", lead_id)
```

**User says:** "Globex went with a competitor. Too expensive."

**You do:**
```python
update_lead(lead_id, status="lost", fields={
    "lost_reason": "no_budget",
    "competitor_chosen": "unknown",  # ask if they know which competitor
})
```

### Fuzzy Intent

If the user references a company ambiguously, search for it and confirm:
- "the SaaS lead" → search by tags or industry keywords
- "that big deal" → search by deal_value DESC
- "Sarah's company" → search contacts table for "Sarah"

When multiple matches exist, list them and ask the user to confirm.

---

## Display Contracts

### Master View (Pipeline Summary)

Show when: user asks "what's in my pipeline", "show me my deals", "pipeline overview".

Format:
```
Company      | Status        | Contact  | Deal Value | Prob% | Score | Next Action        | Updated
-------------+---------------+----------+------------+-------+-------+--------------------+---------
Acme Corp    | qualified     | Sarah    | $50,000    | 25%   | 8     | Follow up Tuesday  | 2026-06-27
Globex Inc   | lead          | —        | $15,000    | 10%   | —     | —                  | 2026-06-26
Won Corp     | won           | —        | $50,000    | 100%  | —     | —                  | 2026-06-25
```

After displaying, suggest the most useful next action based on data state.

### Deep View (Lead Dossier)

Show when: user asks about a specific lead, says "tell me about X", "what's the status of Y".

Include: full lead details, contacts, recent interactions, tasks, tags, activity trail.

### Funnel View

Show when: user asks about conversion rates, "how are my leads converting", "funnel".

Format:
```
lead             ████████████████████████ 3 (50.0% of total)
qualified        ████████████████░░░░░░░░ 2 (66.7% from prev)
proposal_sent    ████████░░░░░░░░░░░░░░░░ 1 (50.0% from prev)
negotiation      ░░░░░░░░░░░░░░░░░░░░░░░░ 0
won              ░░░░░░░░░░░░░░░░░░░░░░░░ 0
```

### Stats View

Show when: user asks "how am I doing", "stats", "summary", "what's my win rate".

Include: total leads, win rate, avg deal size, avg sales cycle, total revenue, avg lead score.

### Pipeline Summary

Show when: user asks "what's my pipeline worth", "weighted pipeline", "forecast".

Include: total pipeline value, weighted value (value × probability), breakdown by stage, forecast for next 30/90 days.

---

## Smart Suggestions

After every pipeline view, suggest the **single most useful next action** based on data state:

| Data State | Suggestion |
|-----------|-----------|
| Lead with no deal_value | "Want to estimate deal value for X?" |
| Lead at `proposal_sent` with no follow-up in 7+ days | "X has been at proposal_sent for N days. Follow up?" |
| Lead with high score but low probability | "X is scored 9/10 but only 10% probability — worth qualifying?" |
| Won deal without onboarding tasks | "Apply the onboarding checklist to X?" |
| Lead with no interactions | "X has no interactions logged. Schedule a discovery call?" |
| Multiple deals closing this month | "You have N deals closing this month. Focus on the highest-value ones?" |
| Lead in `negotiation` | "X is in negotiation — high conversion probability. Prepare final terms?" |

---

## Reminders & Tasks

Reminders are stored in the `tasks` table with a `remind_at` timestamp. This module is **storage-only** — it doesn't push notifications itself.

### Framework Integration

The LLM should explain how to deliver reminders based on the host framework:

**OpenClaw:**
```
Set up a cron job to check for due reminders:
  openclaw cron add --every 30m --task "Check pipeline-tracker-pro for due reminders and notify"
```

**Claude Code:**
```
Use a shell hook or scheduled script:
  python scripts/reminders.py --check-due
```

**Manual / Any Framework:**
```
The user can ask: "Any reminders due?"
The LLM calls get_due_reminders() and presents them.
```

### Task Templates

Built-in templates that create checklist task sets:

| Template | When to Use | Tasks |
|----------|------------|-------|
| `onboard_new_client` | Deal won | 7-step onboarding (welcome email, workspace, kickoff, contract, billing, requirements, check-in) |
| `proposal_follow_up` | Proposal sent | 4-step sequence (send, +3 days, +7 days, +14 days) |
| `lead_qualification` | New lead added | 4-step qualification (research, LinkedIn, intro email, discovery call) |

To apply a template: `apply_template("template_key", lead_id)`

---

## Schema Management

The schema catalog (`schema.json`) defines all available fields. Users can customize it.

### Field Types

- `text` — Free text
- `number` — Numeric (with optional min/max)
- `currency` — Stored as text, treated as number
- `date` — ISO 8601 date
- `picklist` — Fixed options list

### Preset Schemas

| Preset | Description |
|--------|------------|
| `default` | Balanced — standard contact, deal, notes fields |
| `minimal` | Bare minimum — company, contact, value, next action |
| `consulting` | Full-featured for freelance/agency work |
| `productized` | For productized services with pricing tiers |

### Adding Custom Fields

When a user describes wanting to track something new:
1. **Infer the field type** from their description ("budget range" → picklist/currency, "deadline" → date, "notes" → text)
2. Suggest a field key and label
3. Show a schema diff
4. On confirmation, add the field

Example:
- User: "I want to track what industry each lead is in"
- You: add `industry` as a picklist with common options, or as text if the user prefers flexibility

---

## Import/Export

### CSV Export

Exports all leads with active schema fields as columns. The LLM runs the export script and provides the file path to the user.

### CSV Import

1. User provides a CSV file
2. LLM reads headers and sample rows via `propose_csv_mapping()`
3. LLM presents proposed mapping table to user
4. User confirms or adjusts
5. LLM runs `import_csv()` with confirmed mapping

**Fuzzy header matching** handles common variations:
- "Company Name", "Client", "Account" → `company`
- "Email", "E-mail", "Mail" → `contact_email`
- "Deal Value", "Amount", "Budget", "Revenue" → `deal_value`

---

## Guardrails

### Hard Delete Policy

**All deletions are permanent.** When a user asks to delete a lead:
1. Show the lead summary (company name, status, deal value, contact count)
2. Explicitly ask: "This will permanently delete [Company] and all related data (N contacts, N interactions, N tasks). Confirm?"
3. Only proceed after explicit confirmation
4. There is no undo, no soft delete, no archive

### Currency

Single currency per user, set in config table. Default: USD. Change via:
```python
set_config("currency", "EUR")
```

All monetary displays use the configured currency symbol.

### Stage Validation

Never silently bypass stage transition rules. If a user wants to mark a `lead` as `won`, explain the valid path and offer to walk the stages.

### Activity Logging

Every create/update/delete operation logs to `activity_log` automatically. This is the audit trail — don't suppress it.

---

## Script Reference

All scripts live in `scripts/` and are designed to be imported from Python:

| Script | Purpose |
|--------|---------|
| `db.py` | Database connection, initialization, config, tags, validation |
| `init.py` | First-time database setup (run manually or auto-triggered) |
| `crud.py` | Lead CRUD operations (create, read, update, delete, list) |
| `pipeline.py` | View formatters (master, deep, filtered) |
| `deals.py` | Deal intelligence (weighted pipeline, forecast, funnel) |
| `interactions.py` | Contact management + interaction logging |
| `reporting.py` | Stats, revenue reports, win/loss analysis |
| `schema.py` | Schema field management, presets, diff |
| `import_export.py` | CSV import/export, schema import/export |
| `reminders.py` | Reminder storage, task templates |

### Database Path

Default: `<skill_root>/pipeline.db`

Override via environment variable: `PTP_DB_PATH=/path/to/db.sqlite`

### Environment Variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `PTP_DB_PATH` | `<skill>/pipeline.db` | Custom database location |

---

## Quick Start Examples

### "Add a lead"
```
User: I met someone from TechFlow at the conference. Mike Chen, CTO. 
      They might need help with their data pipeline. Probably 30-40k project.

You: Created lead for TechFlow:
     • Contact: Mike Chen (CTO)
     • Estimated deal value: $35,000
     • Status: lead (10% probability)
     • Next action: — 
     
     Want me to set a reminder to follow up next week?
```

### "Show pipeline"
```
User: What does my pipeline look like?

You: [master view table]

     You have 8 active leads worth $340K total ($127K weighted).
     2 deals are sitting at proposal_sent with no follow-up in over a week.
     Want me to draft follow-up emails?
```

### "Log a call"
```
User: Just had a great call with Sarah at Acme. They're ready to move forward 
      but want a formal proposal by Friday.

You: Logged interaction for Acme Corp:
     📞 Call — Positive, ready for proposal
     → Next: Send formal proposal by Friday
     
     Moved Acme from 'lead' to 'qualified'. Want me to apply the 
     proposal follow-up template?
```

### "How am I doing?"
```
User: Give me a pipeline summary.

You: [stats view]
     
     Your win rate is 67% with an avg deal size of $85K.
     Total revenue this quarter: $170K across 2 deals.
     Avg sales cycle: 18 days.
     
     Your strongest stage is proposal_sent → negotiation (75% conversion).
     Weakest: lead → qualified (33%). Want tips on improving qualification?
```

---

## Architecture Notes

- **EAV pattern** for extended fields provides maximum flexibility — add fields without schema migrations
- **SQLite** for zero-config local storage — no server, no setup
- **UUIDs** for all primary keys — safe for distributed use
- **ISO 8601** for all dates — timezone-aware
- **Cascade deletes** via foreign keys — delete a lead, all related data goes with it
- **Activity log** on every write — full audit trail for debugging

---

*Pipeline Tracker Pro — built for solo operators who want CRM power without CRM complexity.*
