"""Restore one university from its export (scripts.export_university, or the console's
"Download backup", or the export saved when the console deleted it). Only that university
changes: its current rows and documents are replaced by the saved ones, in one transaction.
If anything fails, nothing changes. Other universities are never touched.

Before restoring, the university as it is now is exported to BACKUP_DIR (db-backups), so the
restore itself can be undone. Restart the backend afterwards (it keeps universities in memory).

Run from the backend folder (connects as the owner, DB_ADMIN_USER):
    python -m scripts.restore_university auc-20261216-101500.zip
    python -m scripts.restore_university auc-20261216-101500.zip --yes     # no question asked
"""
import argparse
import sys
from pathlib import Path

from app import config, university_backup
from app.db import get_admin_connection, use_admin_login


def main() -> None:
    parser = argparse.ArgumentParser(description="Restore one university from its export.")
    parser.add_argument("file", type=Path, help="the export (.zip)")
    parser.add_argument("--yes", action="store_true", help="do not ask before replacing the university")
    args = parser.parse_args()
    use_admin_login()
    try:
        manifest = university_backup.exported_by(args.file)
    except (university_backup.RestoreError, OSError) as error:
        sys.exit(f"Nothing changed: {error}")
    slug = manifest["slug"]
    print(f"{args.file.name}: {manifest['name']} ({slug}), exported {manifest['exported_at']}, {len(manifest['files'])} file(s).")
    if not args.yes and input(f"Type {slug} to replace it with the export: ").strip().lower() != slug:
        sys.exit("Nothing changed.")
    with get_admin_connection() as conn:
        exists = conn.execute("SELECT 1 FROM tenants WHERE id = %s", (manifest["tenant_id"],)).fetchone()
        if exists:
            safety = university_backup.save_export(conn, manifest["tenant_id"], config.BACKUP_DIR)
            print(f"The university as it is now was saved first: {safety}")
    with get_admin_connection() as conn:  # no statement before restore: its transaction is the real one
        try:
            result = university_backup.restore(conn, args.file)
        except university_backup.RestoreError as error:
            sys.exit(f"Nothing changed: {error}")
        except Exception as error:  # the database refused a row: everything was rolled back
            sys.exit(f"Nothing changed ({type(error).__name__}): {error}")
    rows = ", ".join(f"{table} {count}" for table, count in result["rows"].items())
    print(f"Restored {slug}: {rows}. Restart the backend so it reads the restored university.")


if __name__ == "__main__":
    main()
