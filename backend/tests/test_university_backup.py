"""Export and restore of one university (app/university_backup.py) on the test database
(TEST_DB_NAME; skipped without it). Everything runs in the test's transaction and is rolled back.

University A gets rows in every table and a documents folder; it is exported, changed (rows
changed, deleted and added, files changed) and restored: A must be exactly as exported and
university B never touched. A broken export (not a zip, a row of another university, a file name
leaving the folder, a row the database refuses) must change nothing.
"""
import io
import json
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path
from unittest import mock

import psycopg

from app import config, db, university_backup
from app.university_backup import RestoreError, export_rows, export_zip, restore
from tests.test_tenants import TestDatabaseCase


class UniversityBackup(TestDatabaseCase):
    def setUp(self):
        super().setUp()
        self.files = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.files, True)
        patch = mock.patch.object(config, "TENANTS_DATA_DIR", self.files)
        patch.start()
        self.addCleanup(patch.stop)
        a, conn = self.a, self.conn
        db.set_tenant(conn, a.id)
        conn.execute("INSERT INTO users (tenant_id, email, name, role, password_hash) VALUES (%s, %s, 'Admin', 'tenant_admin', 'x')",
                     (a.id, f"admin@{a.slug}.test"))
        conn.execute("INSERT INTO feedback (tenant_id, message_id, rating) VALUES (%s, %s, 5)", (a.id, self.a_message))
        conn.execute("INSERT INTO usage (tenant_id, agent_id, model, kind, prompt_tokens, completion_tokens, total_tokens, cost_usd) "
                     "VALUES (%s, %s, 'test-model', 'chat', 10, 5, 15, 0.0001)", (a.id, self.a_agent))
        conn.execute("INSERT INTO subscriptions (tenant_id, plan_key, status, provider) VALUES (%s, 'standard', 'active', 'simulated')", (a.id,))
        conn.execute("INSERT INTO billing_events (id, tenant_id, kind, plan_key, amount_egp, data) "
                     "VALUES (%s, %s, 'payment', 'standard', 7500, '{\"note\": \"ok\"}')", (f"test-{uuid.uuid4().hex}", a.id))
        signup = self.insert("INSERT INTO signups (email, email_domain, person, password_hash, plan_key, tenant_id, draft) "
                             "VALUES (%s, %s, 'Person', 'x', 'standard', %s, '{\"colour\": \"#123456\"}') RETURNING id",
                             (f"p@{a.slug}.test", f"{a.slug}.test", a.id))
        conn.execute("INSERT INTO checkouts (purpose, signup_id, plan_key, amount_egp, provider, status) "
                     "VALUES ('signup', %s, 'standard', 7500, 'simulated', 'paid')", (signup,))
        conn.execute("UPDATE tenants SET campus = '{\"buildings\": [], \"places\": []}', intro = 'Hello' WHERE id = %s", (a.id,))
        db.set_tenant(conn, None)
        self.folder = self.files / a.slug
        (self.folder / "labs_research").mkdir(parents=True)
        (self.folder / "labs_research" / "lab.md").write_text("The Zebra Lab is in Z901.", encoding="utf-8")
        (self.folder / "logo.png").write_bytes(b"\x89PNG not really")

    def snapshot(self, tenant) -> dict:
        """Every row of the university, sorted, to compare."""
        tables = export_rows(self.conn, tenant.id)
        db.set_tenant(self.conn, None)
        return {table: sorted(json.dumps(row, sort_keys=True) for row in rows) for table, rows in tables.items()}

    def folder_files(self) -> dict:
        return {p.relative_to(self.folder).as_posix(): p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}

    def test_export_has_every_table_and_only_the_university(self):
        data, manifest = export_zip(self.conn, self.a.id)
        self.assertEqual((manifest["slug"], manifest["files"]), (self.a.slug, ["labs_research/lab.md", "logo.png"]))
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for table in university_backup.TABLES:
                rows = json.loads(archive.read(f"tables/{table}.json"))
                self.assertTrue(rows, f"{table} has rows of A")
                text = json.dumps(rows)
                self.assertNotIn(str(self.b.id), text, table)
                self.assertNotIn("Owl Lab", text)
            self.assertEqual(archive.read("files/labs_research/lab.md"), b"The Zebra Lab is in Z901.")

    def test_restore_brings_back_exactly_a_and_never_touches_b(self):
        a_before, b_before, files_before = self.snapshot(self.a), self.snapshot(self.b), self.folder_files()
        data, _ = export_zip(self.conn, self.a.id)
        # Change A: rows changed, deleted and added, and its files
        conn = self.conn
        db.set_tenant(conn, self.a.id)
        conn.execute("UPDATE agents SET name = 'Renamed' WHERE id = %s", (self.a_agent,))
        conn.execute("UPDATE tenants SET name = 'Changed', campus = NULL WHERE id = %s", (self.a.id,))
        conn.execute("DELETE FROM feedback WHERE tenant_id = %s", (self.a.id,))
        conn.execute("DELETE FROM messages WHERE id = %s", (self.a_message,))
        conn.execute("DELETE FROM usage WHERE tenant_id = %s", (self.a.id,))
        conn.execute("INSERT INTO conversations (tenant_id, agent_id, user_type) VALUES (%s, %s, 'staff')", (self.a.id, self.a_agent))
        conn.execute("INSERT INTO tenant_domains (host, tenant_id) VALUES (%s, %s)", (f"extra-{self.a.slug}.test", self.a.id))
        db.set_tenant(conn, None)
        (self.folder / "logo.png").unlink()
        (self.folder / "labs_research" / "lab.md").write_text("changed", encoding="utf-8")
        (self.folder / "new.md").write_text("new", encoding="utf-8")
        self.assertNotEqual(self.snapshot(self.a), a_before)

        result = restore(conn, data)
        db.set_tenant(conn, None)
        self.assertEqual(result["slug"], self.a.slug)
        self.assertEqual(self.snapshot(self.a), a_before)        # A exactly as exported
        self.assertEqual(self.snapshot(self.b), b_before)        # B never touched
        self.assertEqual(self.folder_files(), files_before)      # its documents too
        self.assertEqual([p.name for p in self.files.iterdir()], [self.a.slug])  # no folders left behind
        # New rows get new ids after the restored ones
        db.set_tenant(conn, self.a.id)
        new = self.insert("INSERT INTO conversations (tenant_id, agent_id, user_type) VALUES (%s, %s, 'staff') RETURNING id",
                          (self.a.id, self.a_agent))
        self.assertGreater(new, self.a_conversation)

    def test_a_deleted_university_comes_back(self):
        a_before, b_before = self.snapshot(self.a), self.snapshot(self.b)
        data, _ = export_zip(self.conn, self.a.id)
        from app import universities
        universities.delete(self.conn, self.a.id)
        shutil.rmtree(self.folder)
        self.assertEqual(self.rows("SELECT count(*) FROM tenants WHERE id = %s", (self.a.id,))[0][0], 0)
        restore(self.conn, data)
        db.set_tenant(self.conn, None)
        self.assertEqual(self.snapshot(self.a), a_before)
        self.assertEqual(self.snapshot(self.b), b_before)
        self.assertEqual(self.folder_files(), {"labs_research/lab.md": b"The Zebra Lab is in Z901.", "logo.png": b"\x89PNG not really"})

    def broken(self, change) -> bytes:
        """A's export with `change(manifest, tables)` applied."""
        data, _ = export_zip(self.conn, self.a.id)
        source = zipfile.ZipFile(io.BytesIO(data))
        manifest = json.loads(source.read("manifest.json"))
        tables = {t: json.loads(source.read(f"tables/{t}.json")) for t in university_backup.TABLES}
        change(manifest, tables)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            for table, rows in tables.items():
                archive.writestr(f"tables/{table}.json", json.dumps(rows))
            for name in source.namelist():
                if name.startswith("files/"):
                    archive.writestr(name, source.read(name))
            if manifest["files"] and manifest["files"][-1] == "../outside.md":
                archive.writestr("files/../outside.md", "x")
        return out.getvalue()

    def test_a_broken_export_changes_nothing(self):
        b_id = str(self.b.id)

        def other_universitys_row(manifest, tables):
            tables["messages"][0]["tenant_id"] = b_id

        def leaving_the_folder(manifest, tables):
            manifest["files"].append("../outside.md")

        def refused_by_the_database(manifest, tables):  # read correctly, refused while inserting (after the delete)
            tables["messages"].append({**tables["messages"][0], "id": 2_000_000_000, "conversation_id": 2_000_000_000})

        def missing_table(manifest, tables):
            manifest["format"] = "something else"

        cases = {"not a zip": b"this is not a zip file", "a row of B": self.broken(other_universitys_row),
                 "a file outside": self.broken(leaving_the_folder), "another format": self.broken(missing_table),
                 "refused by the database": self.broken(refused_by_the_database)}
        a_before, b_before, files_before = self.snapshot(self.a), self.snapshot(self.b), self.folder_files()
        for case, data in cases.items():
            with self.subTest(case):
                expected = psycopg.Error if case == "refused by the database" else RestoreError
                with self.assertRaises(expected):
                    restore(self.conn, data)
                db.set_tenant(self.conn, None)
                self.assertEqual(self.snapshot(self.a), a_before)
                self.assertEqual(self.snapshot(self.b), b_before)
                self.assertEqual(self.folder_files(), files_before)
                self.assertEqual(sorted(p.name for p in self.files.iterdir()), [self.a.slug])  # nothing staged left
                self.assertFalse((self.files / "outside.md").exists())

    def test_folder_put_back_when_the_last_step_fails(self):
        a_before = self.snapshot(self.a)
        data, _ = export_zip(self.conn, self.a.id)
        (self.folder / "added-after-export.md").write_text("still here after the failed restore", encoding="utf-8")
        files_before = self.folder_files()
        rename = Path.rename

        def failing(path, target):  # the old folder is moved aside, then putting the new one in place fails
            if path.name.startswith(".restore-"):
                raise OSError("disk full")
            return rename(path, target)
        with mock.patch.object(Path, "rename", failing), self.assertRaises(OSError):
            restore(self.conn, data)
        db.set_tenant(self.conn, None)
        self.assertEqual(self.folder_files(), files_before)            # the folder as it was
        self.assertEqual(self.snapshot(self.a), a_before)              # and the rows (rolled back)
        self.assertEqual(sorted(p.name for p in self.files.iterdir()), [self.a.slug])
