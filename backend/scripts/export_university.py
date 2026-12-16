"""Export one university: its rows of every table and its uploaded documents, in one zip file
(app/university_backup.py describes the file). Restore it with scripts.restore_university.

Run from the backend folder (connects as the owner, DB_ADMIN_USER):
    python -m scripts.export_university <slug>                 -> <slug>-<date>.zip here
    python -m scripts.export_university <slug> --out D:/Download/db-backups
"""
import argparse
import sys
from pathlib import Path

from app import university_backup
from app.db import get_admin_connection, use_admin_login


def main() -> None:
    parser = argparse.ArgumentParser(description="Export one university to a zip file.")
    parser.add_argument("slug", help="the university's address, e.g. giu or auc")
    parser.add_argument("--out", default=".", help="the folder for the zip file (default: here)")
    args = parser.parse_args()
    use_admin_login()
    with get_admin_connection() as conn:
        row = conn.execute("SELECT id FROM tenants WHERE slug = %s", (args.slug.strip().lower(),)).fetchone()
        if row is None:
            sys.exit(f"No university with the address {args.slug!r}.")
        out = university_backup.save_export(conn, row[0], Path(args.out))
    manifest = university_backup.exported_by(out)
    print(f"Exported {manifest['name']} ({manifest['slug']}) with {len(manifest['files'])} file(s) to {out.resolve()}")


if __name__ == "__main__":
    main()
