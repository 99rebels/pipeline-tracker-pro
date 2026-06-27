"""
init.py — Initialize the Pipeline Tracker Pro database.

Usage:
    python init.py            # Initialize with default schema
    python init.py --reset    # Delete and recreate the database
"""

import os
import sys
import json
from pathlib import Path

# Add scripts dir to path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import init_db, DB_PATH, SCHEMA_PATH


def write_default_schema():
    """Write the default schema.json if it doesn't exist."""
    if os.path.exists(SCHEMA_PATH):
        return False  # already exists

    schema = {
        "version": 1,
        "preset": "default",
        "fields": {
            "contact": [
                {"key": "contact_name", "label": "Contact Name", "type": "text", "active": True},
                {"key": "contact_email", "label": "Contact Email", "type": "text", "active": True},
                {"key": "contact_phone", "label": "Contact Phone", "type": "text", "active": False},
                {"key": "contact_job_title", "label": "Job Title", "type": "text", "active": False},
                {"key": "contact_role", "label": "Contact Role", "type": "picklist",
                 "options": ["decision_maker", "influencer", "contact"], "active": False},
                {"key": "company_size", "label": "Company Size", "type": "picklist",
                 "options": ["solo", "2-10", "11-50", "51-200", "200+"], "active": False},
                {"key": "website", "label": "Website", "type": "text", "active": True},
            ],
            "deal": [
                {"key": "deal_value", "label": "Deal Value", "type": "currency", "active": True},
                {"key": "currency", "label": "Currency", "type": "picklist",
                 "options": ["USD", "EUR", "GBP", "CAD", "AUD"], "active": True},
                {"key": "probability", "label": "Probability %", "type": "number", "min": 0, "max": 100, "active": True},
                {"key": "close_date", "label": "Close Date", "type": "date", "active": True},
                {"key": "deal_type", "label": "Deal Type", "type": "picklist",
                 "options": ["one_off", "retainer", "project", "hourly"], "active": False},
                {"key": "contract_length", "label": "Contract Length", "type": "picklist",
                 "options": ["one_month", "three_months", "six_months", "twelve_months", "ongoing"], "active": False},
            ],
            "scoring": [
                {"key": "lead_score", "label": "Lead Score (1-10)", "type": "number", "min": 1, "max": 10, "active": True},
                {"key": "data_confidence", "label": "Data Confidence", "type": "picklist",
                 "options": ["HIGH", "MEDIUM", "LOW"], "active": False},
            ],
            "notes": [
                {"key": "research_notes", "label": "Research Notes", "type": "text", "active": True},
                {"key": "pitch_notes", "label": "Pitch Notes", "type": "text", "active": False},
                {"key": "discovery_notes", "label": "Discovery Notes", "type": "text", "active": False},
                {"key": "proposal_summary", "label": "Proposal Summary", "type": "text", "active": True},
                {"key": "proposal_date", "label": "Proposal Date", "type": "date", "active": True},
                {"key": "last_follow_up", "label": "Last Follow-Up", "type": "date", "active": True},
                {"key": "next_action", "label": "Next Action", "type": "text", "active": True},
            ],
            "win_loss": [
                {"key": "lost_reason", "label": "Lost Reason", "type": "picklist",
                 "options": ["no_budget", "went_competitor", "no_response", "bad_fit", "timing", "other"], "active": True},
                {"key": "lost_date", "label": "Lost Date", "type": "date", "active": True},
                {"key": "competitor_chosen", "label": "Competitor Chosen", "type": "text", "active": False},
                {"key": "won_date", "label": "Won Date", "type": "date", "active": True},
            ],
            "timeline": [
                {"key": "first_contact_date", "label": "First Contact Date", "type": "date", "active": False},
            ],
        },
    }

    with open(SCHEMA_PATH, "w") as f:
        json.dump(schema, f, indent=2)
    return True


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Initialize Pipeline Tracker Pro database")
    parser.add_argument("--reset", action="store_true", help="Delete and recreate the database")
    parser.add_argument("--path", default=DB_PATH, help="Database path override")
    args = parser.parse_args()

    db_path = args.path if args.path != DB_PATH else DB_PATH

    if args.reset:
        if os.path.exists(db_path):
            os.remove(db_path)
            print(f"✓ Deleted existing database: {db_path}")

    schema_written = write_default_schema()
    if schema_written:
        print(f"✓ Created default schema: {SCHEMA_PATH}")
    else:
        print(f"  Schema already exists: {SCHEMA_PATH}")

    init_db()
    print(f"✓ Database initialized: {db_path}")
    print(f"  Tables: leads, lead_data, contacts, interactions, tags, lead_tags, tasks, activity_log, config")


if __name__ == "__main__":
    main()
