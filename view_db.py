"""
view_db.py - Simple database viewer for Smart Alpha
Run: python view_db.py
"""

import sqlite3
import os

DB_PATH = "smart_alpha.db"

if not os.path.exists(DB_PATH):
    print(f"❌ Database file not found: {DB_PATH}")
    print("   Run this first: python core/database/db.py")
    exit(1)

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
c = conn.cursor()

# Get all tables
c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
tables = [t[0] for t in c.fetchall()]

print("\n" + "=" * 70)
print("  SMART ALPHA DATABASE VIEWER")
print("=" * 70)
print(f"  Database: {os.path.abspath(DB_PATH)}")
print(f"  Total tables: {len(tables)}")
print("=" * 70)

# Show summary of every table
print("\n📊 SUMMARY - Row counts per table:\n")
for table in tables:
    try:
        c.execute(f"SELECT COUNT(*) FROM {table}")
        count = c.fetchone()[0]
        marker = "✅" if count > 0 else "  "
        print(f"  {marker} {table:35s} {count:>6} rows")
    except Exception as e:
        print(f"  ⚠️  {table:35s} error: {e}")

# Show first 3 rows of tables that have data
print("\n" + "=" * 70)
print("📋 DATA PREVIEW (first 3 rows of non-empty tables)")
print("=" * 70)

for table in tables:
    try:
        c.execute(f"SELECT COUNT(*) FROM {table}")
        count = c.fetchone()[0]
        if count == 0:
            continue

        print(f"\n--- {table.upper()} ({count} rows) ---")
        c.execute(f"SELECT * FROM {table} LIMIT 3")
        rows = c.fetchall()
        for i, row in enumerate(rows, 1):
            print(f"\n  Row {i}:")
            row_dict = dict(row)
            for key, val in row_dict.items():
                val_str = str(val)[:100] if val is not None else "NULL"
                print(f"    {key}: {val_str}")
    except Exception as e:
        print(f"  Error reading {table}: {e}")

conn.close()
print("\n" + "=" * 70)
print("Done. To see all data, install DB Browser for SQLite:")
print("  https://sqlitebrowser.org/dl/")
print("=" * 70 + "\n")
