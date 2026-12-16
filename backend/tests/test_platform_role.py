"""giu_platform (migration 015), the console's, sign-up's, billing's and logins' database role,
on the test database (TEST_DB_NAME; skipped without it).

It is refused when it tries to read documents, chats, ratings, single usage rows, assistants'
settings or password hashes, or to delete a university; the console still gets its numbers
from the narrow functions; the console pages not covered elsewhere work as giu_platform.
(Sign-up, payments, subscriptions and the rest of the console run as giu_platform in
test_billing.py and test_tenants.py.)
"""
from unittest import mock

import psycopg

from app import config, db
from app.billing import service
from app.routers import billing, console, signup
from app import auth
from tests.test_tenants import RoleConnection, SharedConnection, TestDatabaseCase


class PlatformRole(TestDatabaseCase):
    def setUp(self):
        super().setUp()
        self.use_app_code()
        self.platform = RoleConnection(self.conn, "giu_platform")
        shared = SharedConnection(self.conn)
        for target, name, value in [*((m, "get_platform_connection", self.platform) for m in (console, auth, service, billing, signup)),
                                    (console, "get_admin_connection", lambda *a, **k: shared()),
                                    (config, "APP_ENV", "development")]:  # the console opens without a login
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        # A's activity: a question in its chat and a model call
        db.set_tenant(self.conn, self.a.id)
        self.conn.execute("INSERT INTO messages (tenant_id, conversation_id, role, content) VALUES (%s, %s, 'user', 'A question')",
                          (self.a.id, self.a_conversation))
        self.conn.execute("INSERT INTO usage (tenant_id, agent_id, model, kind, prompt_tokens, completion_tokens, total_tokens, "
                          "cost_usd) VALUES (%s, %s, 'test/model', 'chat', 100, 23, 123, 0.5)", (self.a.id, self.a_agent))
        db.set_tenant(self.conn, None)

    def test_the_role_has_no_powers_beyond_its_tables(self):
        self.assertEqual(self.rows("SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles "
                                   "WHERE rolname = 'giu_platform'"), [(False, False, False, False)])
        self.assertEqual(self.rows("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = 'giu_platform'"),
                         [(0,)])

    def test_it_is_refused_documents_chats_and_secrets(self):
        refused = [
            "SELECT * FROM messages", "SELECT content FROM messages", "SELECT count(*) FROM messages",
            "SELECT * FROM conversations", "SELECT * FROM chunks", "SELECT content FROM chunks", "SELECT * FROM feedback",
            "SELECT * FROM usage", "SELECT agent_id, model FROM usage",
            "SELECT password_hash FROM users", "SELECT * FROM users",
            "SELECT instructions FROM agents", "SELECT * FROM agents",
            "SELECT * FROM schema_migrations",
            "INSERT INTO chunks (tenant_id, source, content) VALUES (gen_random_uuid(), 'x', 'x')",
            "DELETE FROM tenants", "DELETE FROM users", "DELETE FROM agents", "DELETE FROM subscriptions",
            "DELETE FROM signups", "DELETE FROM billing_events",
            "UPDATE tenants SET slug = 'taken'", "UPDATE users SET password_hash = 'x'", "UPDATE users SET role = 'platform_owner'",
            "UPDATE agents SET instructions = 'x'", "UPDATE checkouts SET amount_egp = 0",
            "ALTER TABLE messages DISABLE ROW LEVEL SECURITY",
            "SELECT tenant_of_host('x.test')", "SELECT domain_in_use('x.test')",
        ]
        for sql in refused:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=sql), self.platform() as conn:
                conn.execute(sql)
        # Also with a university's tenant setting (as giu_app has), nothing of its chats is readable
        for sql in ("SELECT content FROM messages", "SELECT content FROM chunks"):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=sql), self.platform(self.a.id) as conn:
                conn.execute(sql)

    def test_the_app_role_cannot_use_the_platform_functions(self):
        app_role = RoleConnection(self.conn, "giu_app")
        for sql in ("SELECT * FROM platform_owner_login('owner@platform.example')", "SELECT * FROM platform_university_activity()",
                    "SELECT * FROM platform_model_usage()", "SELECT * FROM platform_monthly_usage()"):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=sql), app_role(self.a.id) as conn:
                conn.execute(sql)

    def test_the_functions_give_only_numbers(self):
        with self.platform() as conn:
            activity = conn.execute("SELECT conversations, questions_30d, tokens_month, tokens_total, cost_30d "
                                    "FROM platform_university_activity() WHERE tenant_id = %s", (self.a.id,)).fetchone()
            self.assertEqual(activity[:4], (1, 1, 123, 123))
            self.assertEqual(float(activity[4]), 0.5)
            columns = [c.name for c in conn.execute("SELECT * FROM platform_university_activity() LIMIT 0").description]
            self.assertEqual(columns, ["tenant_id", "conversations", "questions_30d", "tokens_month", "tokens_total",
                                       "tokens_30d", "cost_30d"])  # no text of any chat
            self.assertIsNone(conn.execute("SELECT * FROM platform_owner_login(%s)", ("no-one@platform.example",)).fetchone())

    def test_console_pages_work_as_the_platform_role(self):
        page = self.client(self.a)
        universities = {u["slug"]: u for u in page.get("/console/universities").json()}
        self.assertEqual((universities[self.a.slug]["conversations"], universities[self.a.slug]["questions_30d"],
                          universities[self.a.slug]["tokens_total"]), (1, 1, 123))
        models = page.get("/console/models")
        self.assertEqual(models.status_code, 200, models.text)
        self.assertIn({"model": "test/model", "kind": "chat", "calls": 1, "tokens": 123, "cost": 0.5}, models.json()["usage_30d"])
        usage = page.get("/console/usage")
        self.assertEqual(usage.status_code, 200, usage.text)
        self.assertIn(self.a.name, [row["university"] for row in usage.json()])
        templates = page.get("/console/templates")
        self.assertEqual(templates.status_code, 200, templates.text)
        self.assertIn("labs_research", [t["key"] for t in templates.json()])

    def test_cancel_and_resume_as_the_platform_role(self):
        self.conn.execute("INSERT INTO subscriptions (tenant_id, plan_key, status, provider, current_period_end) "
                          "VALUES (%s, 'standard', 'active', 'simulated', now() + interval '1 month')", (self.a.id,))
        admin = self.client(self.a, "tenant_admin")
        self.assertEqual(admin.post("/admin/billing/cancel").status_code, 200)
        self.assertTrue(admin.get("/admin/billing").json()["subscription"]["cancel_at_period_end"])
        self.assertEqual(admin.post("/admin/billing/resume").status_code, 200)
        self.assertFalse(admin.get("/admin/billing").json()["subscription"]["cancel_at_period_end"])
        self.assertEqual(admin.post("/admin/billing/resume").status_code, 400)  # nothing left to undo
