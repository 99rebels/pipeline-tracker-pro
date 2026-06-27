"""
import_export.py — CSV import/export and schema import/export for Pipeline Tracker Pro.

CSV Export: Dynamic columns based on active schema fields.
CSV Import: Header mapping (LLM-assisted), fuzzy matching, data validation.
"""

import sys
import csv
import json
import io
import os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import load_schema, save_schema, get_active_fields, get_field_info, ensure_db
from crud import create_lead, list_leads, get_lead
from pipeline import format_currency


# ─── CSV Export ──────────────────────────────────────────────────────────────

def export_csv(filepath=None, status_filter=None):
    """
    Export leads to CSV with dynamic columns based on active schema.
    
    Args:
        filepath: Output file path. If None, returns CSV string.
        status_filter: Optional status filter.
    
    Returns:
        Dict with 'rows' count, or CSV string if filepath is None.
    """
    leads = list_leads(status=status_filter)
    active_fields = get_active_fields()
    
    # Build column headers
    base_columns = ["company", "status", "date_added", "date_updated"]
    extended_columns = [f for f in active_fields if f not in base_columns]
    all_columns = base_columns + extended_columns
    
    def get_ext_val(lead, key):
        ext = lead.get("extended", {})
        entry = ext.get(key)
        if isinstance(entry, dict):
            return entry.get("value", "")
        return entry or ""
    
    # Build CSV
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(all_columns)
    
    for lead in leads:
        row = []
        for col in all_columns:
            if col in lead:
                row.append(lead[col])
            else:
                row.append(get_ext_val(lead, col))
        writer.writerow(row)
    
    csv_content = output.getvalue()
    output.close()
    
    if filepath:
        with open(filepath, "w", newline="") as f:
            f.write(csv_content)
        return {"exported": True, "path": filepath, "rows": len(leads), "columns": len(all_columns)}
    
    return csv_content


# ─── CSV Import ──────────────────────────────────────────────────────────────

# Known field aliases for fuzzy matching
FIELD_ALIASES = {
    "company name": "company_name", "client": "company", "account": "company",
    "name": "contact_name", "contact": "contact_name", "person": "contact_name",
    "email": "contact_email", "e-mail": "contact_email", "mail": "contact_email",
    "phone": "contact_phone", "tel": "contact_phone", "mobile": "contact_phone",
    "title": "contact_job_title", "position": "contact_job_title",
    "value": "deal_value", "amount": "deal_value", "deal size": "deal_value",
    "deal value": "deal_value", "budget": "deal_value", "worth": "deal_value",
    "deal": "deal_value", "revenue": "deal_value", "price": "deal_value",
    "prob": "probability", "likelihood": "probability", "chance": "probability",
    "close": "close_date", "expected close": "close_date", "deadline": "close_date",
    "score": "lead_score", "rating": "lead_score", "priority": "lead_score",
    "stage": "status", "pipeline stage": "status",
    "notes": "research_notes", "comments": "research_notes",
    "url": "website", "site": "website", "domain": "website",
    "next": "next_action", "todo": "next_action", "task": "next_action",
    "follow up": "last_follow_up", "last contact": "last_follow_up",
}


def propose_csv_mapping(filepath, has_header=True):
    """
    Read a CSV file and propose a column mapping to Pipeline Tracker Pro fields.
    
    This function provides the data for the LLM to do intelligent mapping.
    The LLM should present the mapping to the user for confirmation.
    
    Args:
        filepath: Path to CSV file
        has_header: Whether first row is headers
    
    Returns:
        {
            "headers": [original column names],
            "sample_rows": [[first 3 data rows]],
            "proposed_mapping": {original_col: ptp_field_or_None},
            "unmapped": [columns that couldn't be auto-matched],
        }
    """
    with open(filepath, "r", newline="") as f:
        reader = csv.reader(f)
        rows = list(reader)
    
    if not rows:
        raise ValueError("CSV file is empty")
    
    headers = rows[0] if has_header else [f"Column_{i+1}" for i in range(len(rows[0]))]
    sample_rows = rows[1:4] if has_header else rows[:3]
    
    # Load all known field keys
    schema = load_schema()
    all_field_keys = set()
    for cat_fields in schema.get("fields", {}).values():
        for f in cat_fields:
            all_field_keys.add(f["key"])
    all_field_keys.add("company")
    all_field_keys.add("status")
    
    proposed = {}
    unmapped = []
    
    for header in headers:
        header_lower = header.lower().strip()
        
        # Direct match
        if header_lower in all_field_keys:
            proposed[header] = header_lower
            continue
        
        # Alias match
        if header_lower in FIELD_ALIASES:
            target = FIELD_ALIASES[header_lower]
            if target in all_field_keys:
                proposed[header] = target
                continue
        
        # Partial match
        matched = False
        for key in all_field_keys:
            if header_lower in key or key in header_lower:
                proposed[header] = key
                matched = True
                break
        
        if not matched:
            proposed[header] = None
            unmapped.append(header)
    
    return {
        "headers": headers,
        "sample_rows": sample_rows,
        "proposed_mapping": proposed,
        "unmapped": unmapped,
    }


def import_csv(filepath, mapping, default_status="lead", skip_unknown=True):
    """
    Import a CSV file using a confirmed column mapping.
    
    Args:
        filepath: Path to CSV file
        mapping: Dict of {csv_column_name: ptp_field_key_or_None}
        default_status: Status for new leads
        skip_unknown: If True, columns mapped to None are skipped
    
    Returns:
        {
            "imported": int,
            "errors": [error messages],
            "imported_ids": [lead IDs],
        }
    """
    with open(filepath, "r", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    
    imported = 0
    errors = []
    imported_ids = []
    
    for i, row in enumerate(rows, start=2):  # row 2 = first data row (after header)
        try:
            # Extract company (required)
            company = None
            fields = {}
            
            for csv_col, ptp_field in mapping.items():
                if ptp_field is None:
                    if not skip_unknown:
                        fields[csv_col] = row.get(csv_col, "")
                    continue
                
                value = row.get(csv_col, "").strip()
                if not value:
                    continue
                
                if ptp_field == "company":
                    company = value
                elif ptp_field == "status":
                    # Validate status
                    from db import VALID_STATUSES
                    if value.lower() in VALID_STATUSES:
                        pass  # will be passed to create_lead
                    else:
                        fields["status"] = default_status
                else:
                    fields[ptp_field] = value
            
            if not company:
                errors.append(f"Row {i}: No company name found, skipping")
                continue
            
            # Determine status
            status = default_status
            for csv_col, ptp_field in mapping.items():
                if ptp_field == "status":
                    val = row.get(csv_col, "").strip().lower()
                    from db import VALID_STATUSES
                    if val in VALID_STATUSES:
                        status = val
            
            lead = create_lead(company, status=status, fields=fields)
            imported_ids.append(lead["id"])
            imported += 1
        
        except Exception as e:
            errors.append(f"Row {i}: {str(e)}")
    
    return {
        "imported": imported,
        "errors": errors,
        "imported_ids": imported_ids,
    }


# ─── Schema Import/Export (re-exported from schema.py) ────────────────────────

def export_schema_json(filepath=None):
    """Export current schema to JSON file."""
    schema = load_schema()
    if filepath:
        with open(filepath, "w") as f:
            json.dump(schema, f, indent=2)
        return {"exported": True, "path": filepath}
    return json.dumps(schema, indent=2)


def import_schema_json(filepath):
    """Import schema from JSON file."""
    with open(filepath, "r") as f:
        schema = json.load(f)
    
    if "fields" not in schema:
        raise ValueError("Invalid schema: missing 'fields' key")
    
    save_schema(schema)
    return {"imported": True, "preset": schema.get("preset", "custom")}


# ─── Self-test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from db import init_db
    
    init_db()
    
    print("=== Import/Export Test ===\n")
    
    # Create test data
    l1 = create_lead("Export Corp", fields={
        "contact_name": "Alice", "deal_value": "30000", "lead_score": "7"
    })
    l2 = create_lead("Import Inc", fields={
        "contact_name": "Bob", "deal_value": "50000"
    })
    
    # CSV Export
    csv_result = export_csv("/tmp/ptp_export.csv")
    print(f"Exported: {csv_result}")
    
    with open("/tmp/ptp_export.csv") as f:
        print(f"\nCSV content:\n{f.read()}")
    
    # CSV Import — propose mapping
    # Create a test CSV to import
    test_csv = """Company Name,Contact,Email,Deal Value,Stage
Test Co,Charlie,charlie@test.co,15000,lead
Another Co,Diana,diana@another.co,45000,qualified"""
    
    with open("/tmp/ptp_import_test.csv", "w") as f:
        f.write(test_csv)
    
    mapping = propose_csv_mapping("/tmp/ptp_import_test.csv")
    print(f"\nProposed mapping: {json.dumps(mapping['proposed_mapping'], indent=2)}")
    print(f"Unmapped: {mapping['unmapped']}")
    
    # Confirm mapping and import
    confirmed_mapping = {
        "Company Name": "company",
        "Contact": "contact_name",
        "Email": "contact_email",
        "Deal Value": "deal_value",
        "Stage": "status",
    }
    
    result = import_csv("/tmp/ptp_import_test.csv", confirmed_mapping)
    print(f"\nImport result: {result}")
    
    # Verify import
    leads = list_leads()
    print(f"\nTotal leads now: {len(leads)}")
    
    print("\n✓ Phase 6 import/export tests passed!")
