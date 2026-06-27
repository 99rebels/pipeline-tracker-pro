"""
schema.py — Schema management for Pipeline Tracker Pro.

Handles: add/hide/rename custom fields, preset schemas,
schema import/export, schema diff.
"""

import sys
import json
import os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import load_schema, save_schema, SCHEMA_PATH

PRESETS_DIR = str(Path(__file__).resolve().parent.parent / "presets")


# ─── Field Management ────────────────────────────────────────────────────────

def add_field(key, label, field_type="text", category="notes", active=True, **extra):
    """
    Add a new custom field to the schema.
    
    Args:
        key: Unique field key (snake_case)
        label: Human-readable label
        field_type: text / number / currency / date / picklist
        category: contact / deal / scoring / notes / win_loss / timeline / custom
        active: Whether field shows by default
        **extra: Additional field properties (options, min, max, etc.)
    
    Returns:
        The created field dict.
    
    Raises:
        ValueError if key already exists.
    """
    schema = load_schema()
    
    # Check for duplicate key
    for cat, fields in schema.get("fields", {}).items():
        for f in fields:
            if f["key"] == key:
                raise ValueError(f"Field '{key}' already exists in category '{cat}'")
    
    # Ensure category exists
    if "fields" not in schema:
        schema["fields"] = {}
    if category not in schema["fields"]:
        schema["fields"][category] = []
    
    field = {"key": key, "label": label, "type": field_type, "active": active}
    field.update(extra)
    
    schema["fields"][category].append(field)
    save_schema(schema)
    
    return field


def hide_field(key):
    """Set a field's active status to False."""
    schema = load_schema()
    for cat, fields in schema.get("fields", {}).items():
        for f in fields:
            if f["key"] == key:
                f["active"] = False
                save_schema(schema)
                return {"key": key, "active": False, "label": f["label"]}
    raise ValueError(f"Field '{key}' not found in schema")


def show_field(key):
    """Set a field's active status to True."""
    schema = load_schema()
    for cat, fields in schema.get("fields", {}).items():
        for f in fields:
            if f["key"] == key:
                f["active"] = True
                save_schema(schema)
                return {"key": key, "active": True, "label": f["label"]}
    raise ValueError(f"Field '{key}' not found in schema")


def rename_field(key, new_label):
    """Rename a field's display label (key stays the same)."""
    schema = load_schema()
    for cat, fields in schema.get("fields", {}).items():
        for f in fields:
            if f["key"] == key:
                old_label = f["label"]
                f["label"] = new_label
                save_schema(schema)
                return {"key": key, "old_label": old_label, "new_label": new_label}
    raise ValueError(f"Field '{key}' not found in schema")


def delete_field(key):
    """
    Remove a field from the schema entirely.
    Note: existing lead_data values for this key are NOT deleted (orphaned).
    """
    schema = load_schema()
    for cat, fields in schema.get("fields", {}).items():
        for i, f in enumerate(fields):
            if f["key"] == key:
                removed = fields.pop(i)
                save_schema(schema)
                return {"deleted": True, "field": removed, "category": cat}
    raise ValueError(f"Field '{key}' not found in schema")


def list_all_fields(active_only=False):
    """List all fields in the schema, optionally filtered to active."""
    schema = load_schema()
    result = []
    for cat, fields in schema.get("fields", {}).items():
        for f in fields:
            if active_only and not f.get("active", True):
                continue
            f_copy = dict(f)
            f_copy["category"] = cat
            result.append(f_copy)
    return result


# ─── Schema Import/Export ────────────────────────────────────────────────────

def export_schema(filepath=None):
    """
    Export the current schema to a JSON file.
    If filepath is None, returns the schema dict instead.
    """
    schema = load_schema()
    if filepath:
        with open(filepath, "w") as f:
            json.dump(schema, f, indent=2)
        return {"exported": True, "path": filepath}
    return schema


def import_schema(schema_data, filepath=None):
    """
    Import a schema from dict or JSON file.
    Replaces the current schema entirely.
    """
    if filepath:
        with open(filepath, "r") as f:
            schema_data = json.load(f)
    
    if not isinstance(schema_data, dict):
        raise ValueError("Schema must be a dict")
    if "fields" not in schema_data:
        raise ValueError("Schema must have 'fields' key")
    
    save_schema(schema_data)
    return {"imported": True, "preset": schema_data.get("preset", "custom")}


# ─── Presets ─────────────────────────────────────────────────────────────────

def list_presets():
    """List available preset names and descriptions."""
    presets = []
    if not os.path.isdir(PRESETS_DIR):
        return presets
    
    for filename in os.listdir(PRESETS_DIR):
        if filename.endswith(".json"):
            name = filename[:-5]
            filepath = os.path.join(PRESETS_DIR, filename)
            try:
                with open(filepath, "r") as f:
                    data = json.load(f)
                presets.append({
                    "name": name,
                    "description": data.get("description", ""),
                    "field_count": sum(len(v) for v in data.get("fields", {}).values()),
                    "active_count": sum(
                        1 for cat_fields in data.get("fields", {}).values()
                        for f in cat_fields if f.get("active", True)
                    ),
                })
            except (json.JSONDecodeError, KeyError):
                pass
    
    return presets


def apply_preset(preset_name):
    """
    Apply a preset schema by name.
    Looks in presets/ directory for {name}.json.
    """
    preset_path = os.path.join(PRESETS_DIR, f"{preset_name}.json")
    if not os.path.exists(preset_path):
        available = list_presets()
        raise FileNotFoundError(
            f"Preset '{preset_name}' not found. Available: "
            f"{', '.join(p['name'] for p in available)}"
        )
    
    with open(preset_path, "r") as f:
        schema_data = json.load(f)
    
    save_schema(schema_data)
    return {"applied": preset_name}


def schema_diff(schema_a=None, schema_b=None):
    """
    Compare two schemas and return differences.
    
    Args:
        schema_a: First schema dict (defaults to current)
        schema_b: Second schema dict (defaults to None — error if not provided)
    
    Returns:
        {
            "added": [field_keys],
            "removed": [field_keys],
            "changed": [{key, field, from, to}],
            "active_changes": [{key, from_active, to_active}],
        }
    """
    if schema_a is None:
        schema_a = load_schema()
    if schema_b is None:
        raise ValueError("schema_b is required")
    
    def flatten(schema):
        flat = {}
        for cat, fields in schema.get("fields", {}).items():
            for f in fields:
                fk = dict(f)
                fk["category"] = cat
                flat[f["key"]] = fk
        return flat
    
    a = flatten(schema_a)
    b = flatten(schema_b)
    
    added = sorted(set(b.keys()) - set(a.keys()))
    removed = sorted(set(a.keys()) - set(b.keys()))
    common = set(a.keys()) & set(b.keys())
    
    changed = []
    active_changes = []
    
    for key in sorted(common):
        fa, fb = a[key], b[key]
        
        if fa.get("active") != fb.get("active"):
            active_changes.append({
                "key": key,
                "from_active": fa.get("active"),
                "to_active": fb.get("active"),
            })
        
        for prop in ["label", "type", "options", "min", "max"]:
            if fa.get(prop) != fb.get(prop):
                changed.append({
                    "key": key,
                    "field": prop,
                    "from": fa.get(prop),
                    "to": fb.get(prop),
                })
    
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "active_changes": active_changes,
    }


def format_diff(diff):
    """Format a schema diff for display."""
    lines = []
    
    if diff["added"]:
        lines.append("  Added fields:")
        for k in diff["added"]:
            lines.append(f"    + {k}")
    
    if diff["removed"]:
        lines.append("  Removed fields:")
        for k in diff["removed"]:
            lines.append(f"    - {k}")
    
    if diff["active_changes"]:
        lines.append("  Visibility changes:")
        for ac in diff["active_changes"]:
            direction = "shown" if ac["to_active"] else "hidden"
            lines.append(f"    ~ {ac['key']}: → {direction}")
    
    if diff["changed"]:
        lines.append("  Modified fields:")
        for c in diff["changed"]:
            lines.append(f"    ~ {c['key']}.{c['field']}: {c['from']} → {c['to']}")
    
    if not lines:
        lines.append("  No changes.")
    
    return "\n".join(lines)


# ─── Self-test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from db import init_db
    
    init_db()
    
    print("=== Schema Management Test ===\n")
    
    # List current fields
    fields = list_all_fields(active_only=True)
    print(f"Active fields: {len(fields)}")
    for f in fields:
        print(f"  {f['key']:25} ({f['type']:10}) [{f['category']}]")
    
    # Add custom field
    custom = add_field("budget_approved", "Budget Approved", field_type="picklist",
                       category="custom", options=["yes", "no", "pending"])
    print(f"\nAdded: {custom}")
    
    # Hide a field
    hidden = hide_field("website")
    print(f"Hidden: {hidden}")
    
    # Rename
    renamed = rename_field("lead_score", "Priority Score (1-10)")
    print(f"Renamed: {renamed}")
    
    # Show it works
    active = list_all_fields(active_only=True)
    print(f"\nActive after changes: {len(active)}")
    
    # Export/import
    exported = export_schema("/tmp/ptp_schema_export.json")
    print(f"\nExported: {exported}")
    
    # List presets
    presets = list_presets()
    print(f"\nPresets: {presets}")
    
    # Diff
    current = load_schema()
    minimal_path = os.path.join(PRESETS_DIR, "minimal.json")
    # Create minimal preset for test if it doesn't exist
    if not os.path.exists(minimal_path):
        minimal_schema = {
            "version": 1,
            "preset": "minimal",
            "fields": {
                "contact": [
                    {"key": "contact_name", "label": "Contact Name", "type": "text", "active": True},
                    {"key": "website", "label": "Website", "type": "text", "active": True},
                ],
                "deal": [
                    {"key": "deal_value", "label": "Deal Value", "type": "currency", "active": True},
                ],
                "notes": [
                    {"key": "next_action", "label": "Next Action", "type": "text", "active": True},
                ],
            },
        }
        os.makedirs(PRESETS_DIR, exist_ok=True)
        with open(minimal_path, "w") as f:
            json.dump(minimal_schema, f, indent=2)
    
    with open(minimal_path) as f:
        minimal = json.load(f)
    
    diff = schema_diff(current, minimal)
    print(f"\nDiff (current → minimal):")
    print(format_diff(diff))
    
    print("\n✓ Phase 5 tests passed!")
