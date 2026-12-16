"""Export and restore one university, so restoring it never means restoring the whole database.

An export is a zip file:
    manifest.json          {"format": "unibots-university", "version": 1, tenant_id, slug, name,
                            exported_at, tables: [the table order below], files: [file names]}
    tables/<table>.json    that university's rows of the table, one JSON object per row
    files/...              its uploaded documents folder (data/tenants/<slug>/; GIU's data/raw/)

The tables are universities.delete's, with `tenants` itself: an export holds exactly what
"Delete university" removes. Rows are written and read by PostgreSQL itself (to_jsonb and
jsonb_populate_recordset), so every value (uuids, arrays, timestamps, JSON) comes back as it was.

A restore first checks the whole file (every row must belong to the university in the
manifest, every file name must stay inside its folder). Then, in ONE transaction with the
database's tenant setting fixed to that university (row-level security keeps the others out
too): its current rows are deleted with universities.delete, the saved rows are inserted parents
first, and the saved files replace its folder. If anything fails, the transaction is rolled back
and the folder put back: nothing changes. Another university's rows are never touched.

    python -m scripts.export_university <slug>     -> <slug>-<date>.zip
    python -m scripts.restore_university <file.zip>
"""
import io
import json
import shutil
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from psycopg import sql
from psycopg.types.json import Jsonb

from app import db, tenants, universities

FORMAT = "unibots-university"
VERSION = 1
# Parents first (the reverse of universities.DELETE_ORDER, which is children first)
TABLES = ("tenants", *reversed(universities.DELETE_ORDER))
# Tables whose rows have a numeric id from a sequence (moved on past the restored ids)
SEQUENCE_TABLES = ("usage", "chunks", "conversations", "messages", "feedback")


class RestoreError(Exception):
    """The file is not a valid export of one university; nothing was changed."""


def rows_of(table: str) -> sql.Composed:
    """The query for one university's rows of `table` (the same rows universities.delete removes)."""
    if table == "tenants":
        where = sql.SQL("id = %(t)s")
    elif table == "checkouts":  # also the payment pages of its sign-ups
        where = sql.SQL("tenant_id = %(t)s OR signup_id IN (SELECT id FROM signups WHERE tenant_id = %(t)s)")
    else:
        where = sql.SQL("tenant_id = %(t)s")
    return sql.SQL("SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]'::jsonb) FROM {} AS x WHERE ").format(
        sql.Identifier(table)) + where


def export_rows(conn, tenant_id) -> dict[str, list[dict]]:
    """Every row of the university, per table (as JSON objects)."""
    db.set_tenant(conn, tenant_id)
    return {table: conn.execute(rows_of(table), {"t": str(tenant_id)}).fetchone()[0] for table in TABLES}


def folder_of(tenant_id, slug: str, name: str = "") -> Path:
    return tenants.data_dir(tenants.Tenant(uuid.UUID(str(tenant_id)), slug, name))


def export_zip(conn, tenant_id) -> tuple[bytes, dict]:
    """(the zip file's bytes, its manifest) for the university `tenant_id`."""
    tables = export_rows(conn, tenant_id)
    if not tables["tenants"]:
        raise LookupError("University not found.")
    university = tables["tenants"][0]
    folder = folder_of(tenant_id, university["slug"], university["name"])
    files = sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
    manifest = {"format": FORMAT, "version": VERSION, "tenant_id": str(tenant_id), "slug": university["slug"],
                "name": university["name"], "exported_at": datetime.now(timezone.utc).isoformat(),
                "tables": list(TABLES), "files": [p.relative_to(folder).as_posix() for p in files]}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        for table, rows in tables.items():
            archive.writestr(f"tables/{table}.json", json.dumps(rows, ensure_ascii=False))
        for path, name in zip(files, manifest["files"]):
            archive.write(path, f"files/{name}")
    return buffer.getvalue(), manifest


def file_name(slug: str) -> str:
    return f"{slug}-{datetime.now():%Y%m%d-%H%M%S}.zip"


def save_export(conn, tenant_id, folder: Path) -> Path:
    """Write the university's export into `folder`; returns the file."""
    data, manifest = export_zip(conn, tenant_id)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / file_name(manifest["slug"])
    out.write_bytes(data)
    return out


# ---------------------------------------------------------------- restore

def read_export(source) -> tuple[dict, dict[str, list[dict]], dict[str, bytes]]:
    """(manifest, rows per table, files) from an export (a path, bytes or a file object),
    checked completely before anything is changed: RestoreError if anything is wrong."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source)
        with archive:
            manifest = json.loads(archive.read("manifest.json"))
            if manifest.get("format") != FORMAT or manifest.get("version") != VERSION:
                raise RestoreError("This is not a university export (or one of a newer version).")
            tenant_id = str(uuid.UUID(manifest["tenant_id"]))
            tables = {table: json.loads(archive.read(f"tables/{table}.json")) for table in TABLES}
            files = {}
            for name in manifest.get("files", []):
                path = PurePosixPath(name)
                if path.is_absolute() or ".." in path.parts or not path.parts or ":" in name:
                    raise RestoreError(f"The file name {name!r} would leave the university's folder.")
                files[path.as_posix()] = archive.read(f"files/{name}")
    except RestoreError:
        raise
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError, OSError) as error:
        raise RestoreError(f"The export cannot be read: {error}") from error
    # Every row must be the university's own: never a row of another university
    if [str(row.get("id")) for row in tables["tenants"]] != [tenant_id]:
        raise RestoreError("The export must hold exactly the university in its manifest.")
    if tables["tenants"][0].get("slug") != manifest.get("slug"):
        raise RestoreError("The university's address in the export does not match its manifest.")
    signups = {str(row.get("id")) for row in tables["signups"]}
    for table in TABLES[1:]:
        for row in tables[table]:
            if not isinstance(row, dict):
                raise RestoreError(f"A row of {table} is not a row.")
            own = str(row.get("tenant_id")) == tenant_id
            if table == "checkouts" and row.get("tenant_id") is None:
                own = str(row.get("signup_id")) in signups  # the payment page of its sign-up
            if not own:
                raise RestoreError(f"A row of {table} belongs to another university.")
    return manifest, tables, files


def insert_rows(conn, table: str, rows: list[dict]) -> None:
    """Insert the saved rows (only the columns they have and the table can take)."""
    if not rows:
        return
    columns = [name for (name,) in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s "
        "AND is_generated = 'NEVER' ORDER BY ordinal_position", (table,)).fetchall()]
    saved = set().union(*(row.keys() for row in rows))
    names = sql.SQL(", ").join(sql.Identifier(c) for c in columns if c in saved)
    conn.execute(sql.SQL("INSERT INTO {t} ({c}) SELECT {c} FROM jsonb_populate_recordset(NULL::{t}, %s)").format(
        t=sql.Identifier(table), c=names), (Jsonb(rows),))


def move_sequences_on(conn, tables: dict[str, list[dict]]) -> None:
    """The id sequences continue after the restored ids (for an export restored into a new database)."""
    for table in SEQUENCE_TABLES:
        top = max((int(row["id"]) for row in tables[table] if row.get("id") is not None), default=0)
        if top:
            conn.execute("SELECT setval(s, greatest(%s, coalesce(pg_sequence_last_value(s::regclass), 1))) "
                         "FROM pg_get_serial_sequence(%s, 'id') AS s", (top, table))


def stage_files(files: dict[str, bytes], target: Path) -> Path:
    """The saved files written to a new folder next to `target` (not yet in its place)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = target.parent / f".restore-{target.name}-{uuid.uuid4().hex[:8]}"
    staged.mkdir()
    for name, data in files.items():
        path = staged / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return staged


def restore(conn, source) -> dict:
    """Replace the university in the export `source` with the saved one (rows and files), all or
    nothing. `conn`: an admin connection; the restore is one transaction on it (a savepoint when
    a transaction is already open). Returns {"slug", "tenant_id", "rows": {table: count}}."""
    manifest, tables, files = read_export(source)
    tenant_id = manifest["tenant_id"]
    target = folder_of(tenant_id, manifest["slug"], manifest.get("name", ""))
    staged = stage_files(files, target)
    aside = None  # the folder as it was, kept until the transaction has committed
    try:
        with conn.transaction():
            db.set_tenant(conn, tenant_id)  # row-level security: only this university's rows
            universities.delete(conn, tenant_id)
            for table in TABLES:
                insert_rows(conn, table, tables[table])
            move_sequences_on(conn, tables)
            # The files last, still inside the transaction: a failure here undoes the rows too
            if target.exists():
                aside = target.parent / f".replaced-{target.name}-{uuid.uuid4().hex[:8]}"
                target.rename(aside)
            staged.rename(target)
            staged = None
    except BaseException:
        if staged is None:  # the new files were in place: take them out again
            shutil.rmtree(target, ignore_errors=True)
        else:
            shutil.rmtree(staged, ignore_errors=True)
        if aside is not None:
            aside.rename(target)
        raise
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)
    return {"slug": manifest["slug"], "tenant_id": tenant_id, "rows": {t: len(r) for t, r in tables.items() if r}}


def exported_by(path: Path) -> dict:
    """The manifest of an export file (to show what a restore would replace)."""
    return read_export(path)[0]
