"""A university's own domain, added on its admin page (app/routers/domains.py), on the test
database (TEST_DB_NAME; skipped without it). DNS is stubbed: no lookup leaves the computer.

An unverified domain gets no certificate (Caddy's /tls-check) and opens no chat; once its DNS
points to the server it is verified and opens the right university; another university cannot
add, check or remove it. The routes and the host lookup run as giu_app, so row-level security
(migration 015) is what keeps a university to its own domains, also at the database level.
"""
from unittest import mock

import psycopg

from app import config, db, domains, tenants
from app.routers import domains as domain_routes
from tests.test_tenants import RoleConnection, TestDatabaseCase, client_for

SERVER_IP = "203.0.113.10"
DOMAIN = "chat.a-university.edu"


class OwnDomains(TestDatabaseCase):
    def setUp(self):
        super().setUp()
        self.use_app_code()
        app_role = RoleConnection(self.conn, "giu_app")  # the routes' and the host lookup's role
        self.dns = {}  # host -> its addresses
        for target, name, value in [(domain_routes, "get_connection", app_role), (tenants, "get_connection", app_role),
                                    (domains, "addresses", lambda host: set(self.dns.get(host, ()))),
                                    (config, "SERVER_PUBLIC_IPS", [SERVER_IP]),
                                    (config, "PLATFORM_DOMAIN", "unibots.example.org")]:
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.admin_a = self.client(self.a, "tenant_admin")
        self.admin_b = self.client(self.b, "tenant_admin")

    def certificate(self, host: str) -> int:
        return client_for("localhost:8000").get("/tls-check", params={"domain": host}).status_code

    def opens(self, host: str):
        """(status, the university's slug) of the chat at `host`."""
        answer = client_for(f"{host}:8000").get("/tenant")
        return answer.status_code, answer.json().get("slug")

    def test_unverified_domain_gets_nothing_and_verified_opens_the_right_university(self):
        added = self.admin_a.post("/admin/domains", json={"host": "https://Chat.A-University.edu/"})
        self.assertEqual(added.status_code, 200, added.text)
        self.assertEqual([(d["host"], d["verified"]) for d in added.json()["domains"] if d["custom"]], [(DOMAIN, False)])
        self.assertEqual(added.json()["target"], f"{self.a.slug}.unibots.example.org")
        # Not verified: no certificate, no chat
        self.assertEqual(self.certificate(DOMAIN), 404)
        self.assertEqual(self.opens(DOMAIN)[0], 404)
        # DNS missing, then pointing elsewhere (also only partly here): still not verified
        for addresses in [(), ("198.51.100.7",), (SERVER_IP, "198.51.100.7")]:
            self.dns[DOMAIN] = addresses
            checked = self.admin_a.post(f"/admin/domains/{DOMAIN}/check").json()
            self.assertFalse(checked["verified"], addresses)
            self.assertEqual(self.certificate(DOMAIN), 404)
            self.assertEqual(self.opens(DOMAIN)[0], 404)
        self.assertIn("not to this server", checked["message"])
        # An A record to the server: verified, a certificate, and the chat of A (not B)
        self.dns[DOMAIN] = (SERVER_IP,)
        checked = self.admin_a.post(f"/admin/domains/{DOMAIN}/check").json()
        self.assertTrue(checked["verified"], checked["message"])
        self.assertEqual(self.certificate(DOMAIN), 200)
        self.assertEqual(self.opens(DOMAIN), (200, self.a.slug))
        # Its DNS moved away and it is checked again: not used any more
        self.dns[DOMAIN] = ("198.51.100.7",)
        self.assertFalse(self.admin_a.post(f"/admin/domains/{DOMAIN}/check").json()["verified"])
        self.assertEqual((self.certificate(DOMAIN), self.opens(DOMAIN)[0]), (404, 404))

    def test_a_cname_to_the_university_address_is_verified(self):
        self.admin_a.post("/admin/domains", json={"host": DOMAIN})
        self.dns[f"{self.a.slug}.unibots.example.org"] = ("192.0.2.20",)  # the platform name's address
        self.dns[DOMAIN] = ("192.0.2.20",)                                 # what the CNAME resolves to
        self.assertTrue(self.admin_a.post(f"/admin/domains/{DOMAIN}/check").json()["verified"])
        self.assertEqual(self.opens(DOMAIN), (200, self.a.slug))

    def test_a_domain_belongs_to_one_university(self):
        self.assertEqual(self.admin_a.post("/admin/domains", json={"host": DOMAIN}).status_code, 200)
        taken = self.admin_b.post("/admin/domains", json={"host": DOMAIN.upper()})
        self.assertEqual(taken.status_code, 409)
        self.assertIn("already used", taken.json()["detail"])
        # B can neither check nor remove A's domain, nor take over its platform address
        self.dns[DOMAIN] = (SERVER_IP,)
        self.assertEqual(self.admin_b.post(f"/admin/domains/{DOMAIN}/check").status_code, 404)
        self.assertEqual(self.admin_b.delete(f"/admin/domains/{DOMAIN}").status_code, 404)
        self.assertEqual(self.admin_b.post("/admin/domains", json={"host": f"{self.a.slug}.test"}).status_code, 409)
        self.assertEqual(self.rows("SELECT tenant_id, verified FROM tenant_domains WHERE host = %s", (DOMAIN,)), [(self.a.id, False)])
        self.assertEqual([d["host"] for d in self.admin_b.get("/admin/domains").json()["domains"] if d["custom"]], [])

    def test_remove_and_rules(self):
        self.admin_a.post("/admin/domains", json={"host": DOMAIN})
        self.dns[DOMAIN] = (SERVER_IP,)
        self.admin_a.post(f"/admin/domains/{DOMAIN}/check")
        self.assertEqual(self.opens(DOMAIN)[0], 200)
        removed = self.admin_a.delete(f"/admin/domains/{DOMAIN}")
        self.assertEqual(removed.status_code, 200)
        self.assertEqual((self.certificate(DOMAIN), self.opens(DOMAIN)[0]), (404, 404))
        # The platform's own address of the university cannot be removed here
        self.assertEqual(self.admin_a.delete(f"/admin/domains/{self.a.slug}.test").status_code, 404)
        for bad in ["evil.unibots.example.org", "unibots.example.org", "203.0.113.10", "nodot", "-bad-.edu", "x.localhost"]:
            self.assertEqual(self.admin_a.post("/admin/domains", json={"host": bad}).status_code, 400, bad)
        # Admins only
        self.assertEqual(client_for(f"{self.a.slug}.test:8000").get("/admin/domains").status_code, 401)
        self.assertEqual(self.client(self.a, "editor").post("/admin/domains", json={"host": DOMAIN}).status_code, 403)

    def test_the_database_keeps_a_university_to_its_own_domains(self):
        """As giu_app for university B, straight in SQL (not through the routes): A's domain is
        invisible, cannot be verified or deleted, and B cannot add a verified one of its own."""
        self.assertEqual(self.admin_a.post("/admin/domains", json={"host": DOMAIN}).status_code, 200)
        app_role = RoleConnection(self.conn, "giu_app")
        with app_role(self.b.id) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM tenant_domains WHERE host = %s", (DOMAIN,)).fetchone(), (0,))
            self.assertEqual(conn.execute("SELECT DISTINCT tenant_id FROM tenant_domains").fetchall(), [(self.b.id,)])
            self.assertEqual(conn.execute("UPDATE tenant_domains SET verified = true WHERE host = %s", (DOMAIN,)).rowcount, 0)
            self.assertEqual(conn.execute("DELETE FROM tenant_domains WHERE host = %s", (DOMAIN,)).rowcount, 0)
            self.assertEqual(conn.execute("DELETE FROM tenant_domains WHERE tenant_id = %s", (self.a.id,)).rowcount, 0)
            # Only the true/false function says it is taken; the host lookup gives no other university's rows
            self.assertEqual(conn.execute("SELECT domain_in_use(%s), domain_in_use('free.example.edu')", (DOMAIN,)).fetchone(),
                             (True, False))
            self.assertEqual(conn.execute("SELECT tenant_of_host(%s)", (f"{self.a.slug}.test",)).fetchone(), (self.a.id,))
            self.assertIsNone(conn.execute("SELECT tenant_of_host(%s)", (DOMAIN,)).fetchone()[0])  # not verified
        refused = [("INSERT INTO tenant_domains (host, tenant_id, custom, verified) VALUES ('x.b.edu', %s, true, true)", self.b.id),
                   ("INSERT INTO tenant_domains (host, tenant_id, custom, verified) VALUES ('x.b.edu', %s, true, false)", self.a.id),
                   ("INSERT INTO tenant_domains (host, tenant_id, is_primary, custom, verified) "
                    "VALUES ('x.b.edu', %s, true, true, false)", self.b.id),
                   ("UPDATE tenant_domains SET tenant_id = %s WHERE tenant_id = '" + str(self.b.id) + "'", self.a.id),
                   ("UPDATE tenant_domains SET host = 'renamed.edu' WHERE tenant_id = %s", self.b.id)]
        for sql, value in refused:  # verified by itself, for A, as a primary address, moved to A, renamed
            with self.assertRaises(psycopg.Error, msg=sql), app_role(self.b.id) as conn:
                conn.execute(sql, (value,))
        db.set_tenant(self.conn, None)
        self.assertEqual(self.rows("SELECT tenant_id, verified FROM tenant_domains WHERE host = %s", (DOMAIN,)), [(self.a.id, False)])
