"""Fair use of the shared model API keys (app/limits.py), on the test database (TEST_DB_NAME;
skipped without it). No model is called: the chat's work is stubbed.

University A at its limit gets 429 while university B still gets answers; one visitor at the
limit does not block another visitor of the same university, also behind the same address
(campus Wi-Fi): visitors are counted by the chat's browser id; a much higher limit per address
stops bots; a voice question counts once; the limits reset after a minute; the parallel limit
makes extra requests wait, then 429; only chat requests count; behind a proxy (Caddy) the
visitor's real address is counted, not the proxy's.
"""
import threading
import time
from unittest import mock

from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app import config, limits
from app.agents.base import AgentResponse
from app.main import app
from app import db
from app.routers import chat, speech
from tests.test_tenants import TestDatabaseCase

PLAN = "test_fair_use"


class FairUse(TestDatabaseCase):
    def setUp(self):
        super().setUp()
        self.use_app_code()
        self.conn.execute("INSERT INTO plans (key, name, requests_per_minute, parallel_requests) VALUES (%s, 'Test', 3, 2)",
                          (PLAN,))
        self.conn.execute("UPDATE tenants SET plan = %s WHERE id IN (%s, %s)", (PLAN, self.a.id, self.b.id))
        db.set_tenant(self.conn, self.b.id)
        self.b_conversation = self.insert("INSERT INTO conversations (tenant_id, agent_id, user_type) "
                                          "VALUES (%s, %s, 'student') RETURNING id", (self.b.id, self.b_agent))
        db.set_tenant(self.conn, None)
        self.answered = []  # tenant of each chat request that reached the (stubbed) work
        self.gate = None    # a threading.Event the work waits for (parallel tests)
        self.now = 1000.0   # limits.clock, moved on by hand

        def work(body):
            self.answered.append(body.conversation_id)
            if self.gate is not None:
                self.gate.wait(10)
            return chat.Outcome(AgentResponse("stub answer", []))

        for target, name, value in [(chat, "answer_question", work), (chat, "save_messages", lambda body, answer: 1),
                                    (limits, "clock", lambda: self.now),
                                    (config, "VISITOR_REQUESTS_PER_MINUTE", 100),
                                    (config, "VISITOR_IP_REQUESTS_PER_MINUTE", 1000),
                                    (config, "CHAT_SLOT_WAIT_SECONDS", 0.5)]:
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def visitor(self, tenant, ip: str = "198.51.100.1", browser: str | None = None) -> TestClient:
        """A visitor at `ip`, with the chat's browser id `browser` (None: an old page without one)."""
        client = TestClient(app, base_url=f"http://{tenant.slug}.test:8000", client=(ip, 50000))
        if browser:
            client.headers[limits.VISITOR_HEADER] = browser
        return client

    def ask(self, tenant, ip: str = "198.51.100.1", browser: str | None = None):
        conversation = self.a_conversation if tenant is self.a else self.b_conversation
        return self.visitor(tenant, ip, browser).post("/chat", json={"conversation_id": conversation, "query": "hello"})

    def voice(self, tenant, ip: str = "198.51.100.1", browser: str | None = None):
        return self.visitor(tenant, ip, browser).post("/transcribe", json={"audio_base64": "AAAA", "mime_type": "audio/webm"})

    def assert_busy(self, answer):
        self.assertEqual(answer.status_code, 429, answer.text)
        self.assertEqual(answer.json()["detail"], limits.BUSY)
        self.assertGreaterEqual(int(answer.headers["Retry-After"]), 1)

    def test_a_university_at_its_limit_does_not_stop_another(self):
        # Page loads and starting a chat are not chat requests: they do not count
        for _ in range(10):
            self.assertEqual(self.visitor(self.a).get("/tenant").status_code, 200)
        for ip in ("198.51.100.1", "198.51.100.2", "198.51.100.3"):  # three visitors: the university's limit
            self.assertEqual(self.ask(self.a, ip).status_code, 200)
        before = len(self.answered)
        refused = self.ask(self.a, "198.51.100.4")
        self.assert_busy(refused)
        self.assertEqual(len(self.answered), before)  # refused before any work (and model call)
        self.assertLessEqual(int(refused.headers["Retry-After"]), 60)
        self.assertEqual(self.ask(self.b).status_code, 200)  # B is not slowed down by A
        self.assertEqual(self.ask(self.b).json()["answer"], "stub answer")

    def test_one_visitor_does_not_block_another(self):
        self.conn.execute("UPDATE plans SET requests_per_minute = 100 WHERE key = %s", (PLAN,))
        campus = "198.51.100.1"  # one public address for a whole campus Wi-Fi
        with mock.patch.object(config, "VISITOR_REQUESTS_PER_MINUTE", 2):
            self.assertEqual(self.ask(self.a, campus, "student-one-0001").status_code, 200)
            self.assertEqual(self.ask(self.a, campus, "student-one-0001").status_code, 200)
            self.assert_busy(self.ask(self.a, campus, "student-one-0001"))
            # Another student on the same Wi-Fi (another browser id): counted separately
            self.assertEqual(self.ask(self.a, campus, "student-two-0002").status_code, 200)
            self.assertEqual(self.ask(self.a, campus, "student-two-0002").status_code, 200)
            self.assertEqual(self.ask(self.b, campus, "student-one-0001").status_code, 200)  # the same visitor elsewhere
            # Without a browser id (an old page, a script) the address is the visitor
            self.assertEqual(self.ask(self.a, "198.51.100.9").status_code, 200)
            self.assertEqual(self.ask(self.a, "198.51.100.9").status_code, 200)
            self.assert_busy(self.ask(self.a, "198.51.100.9"))
            self.assertEqual(self.ask(self.a, "198.51.100.9", "student-three-03").status_code, 200)
            for bad in ("short", "has spaces in it", "x" * 65):  # not a browser id: counted by address
                self.assert_busy(self.ask(self.a, "198.51.100.9", bad))

    def test_the_address_limit_stops_bots(self):
        self.conn.execute("UPDATE plans SET requests_per_minute = 100 WHERE key = %s", (PLAN,))
        with mock.patch.object(config, "VISITOR_IP_REQUESTS_PER_MINUTE", 4):
            for n in range(4):  # a bot with a new browser id every time
                self.assertEqual(self.ask(self.a, "203.0.113.66", f"bot-id-{n:05d}").status_code, 200)
            self.assert_busy(self.ask(self.a, "203.0.113.66", "bot-id-99999"))
            self.assertEqual(self.ask(self.a, "198.51.100.1", "student-one-0001").status_code, 200)  # others still answered

    def test_a_voice_question_counts_once(self):
        self.conn.execute("UPDATE plans SET requests_per_minute = 100 WHERE key = %s", (PLAN,))
        student = ("198.51.100.1", "student-voice-01")
        with mock.patch.object(config, "VISITOR_REQUESTS_PER_MINUTE", 2), \
             mock.patch.object(speech, "transcribe", lambda audio, filename: ("hello", "en")):
            for _ in range(2):  # two voice questions: transcription + question each
                self.assertEqual(self.voice(self.a, *student).status_code, 200)
                self.assertEqual(self.ask(self.a, *student).status_code, 200)
            # At the limit: a third voice question is refused before its transcription
            self.assert_busy(self.voice(self.a, *student))
            self.assert_busy(self.ask(self.a, *student))

    def test_behind_caddy_the_real_address_is_counted(self):
        """As in Docker: Uvicorn with --proxy-headers --forwarded-allow-ips "*", the request
        coming from Caddy's container address with X-Forwarded-For set by Caddy."""
        self.conn.execute("UPDATE plans SET requests_per_minute = 100 WHERE key = %s", (PLAN,))
        behind_caddy = ProxyHeadersMiddleware(app, trusted_hosts="*")

        def ask_through_caddy(real_ip: str):
            client = TestClient(behind_caddy, base_url=f"http://{self.a.slug}.test:8000", client=("172.18.0.4", 41000))
            return client.post("/chat", json={"conversation_id": self.a_conversation, "query": "hello"},
                               headers={"X-Forwarded-For": real_ip, "X-Forwarded-Proto": "https"})

        with mock.patch.object(config, "VISITOR_REQUESTS_PER_MINUTE", 1):
            self.assertEqual(ask_through_caddy("203.0.113.50").status_code, 200)
            self.assertEqual(ask_through_caddy("203.0.113.51").status_code, 200)  # another visitor, same proxy
            self.assert_busy(ask_through_caddy("203.0.113.50"))
        counted = {key[2] for key in limits._visitors if key[0] == self.a.id}
        self.assertEqual(counted, {"203.0.113.50", "203.0.113.51"})  # never Caddy's 172.18.0.4

    def test_the_limits_reset_after_a_minute(self):
        for _ in range(3):
            self.assertEqual(self.ask(self.a).status_code, 200)
            self.now += 10
        self.assert_busy(self.ask(self.a))  # 3 in the last 30 s
        self.now += 25  # the first is 55 s old: still in the window
        refused = self.ask(self.a)
        self.assert_busy(refused)
        self.assertEqual(int(refused.headers["Retry-After"]), 5)
        self.now += 6  # the first is now older than a minute
        self.assertEqual(self.ask(self.a).status_code, 200)
        self.assert_busy(self.ask(self.a))
        self.now += 61  # all of them
        for _ in range(3):
            self.assertEqual(self.ask(self.a).status_code, 200)

    def test_parallel_limit(self):
        self.conn.execute("UPDATE plans SET requests_per_minute = 100 WHERE key = %s", (PLAN,))
        self.gate = threading.Event()
        results = {}

        def ask_in_thread(name, tenant=self.a):
            results[name] = self.ask(tenant, f"198.51.100.{len(results) + 10}").status_code

        running = [threading.Thread(target=ask_in_thread, args=(n,)) for n in ("first", "second")]
        for thread in running:
            thread.start()
        deadline = time.monotonic() + 5
        while len(self.answered) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(self.answered), 2)  # A's two slots are taken
        # A third request of A waits CHAT_SLOT_WAIT_SECONDS for a slot, then 429
        started = time.monotonic()
        self.assert_busy(self.ask(self.a, "198.51.100.30"))
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        self.assertEqual(len(self.answered), 2)
        # B has its own slots
        b_thread = threading.Thread(target=ask_in_thread, args=("b", self.b))
        b_thread.start()
        while len(self.answered) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(self.answered), 3)  # B started while A was full
        # A request that waits gets the slot when one is given back in time
        with mock.patch.object(config, "CHAT_SLOT_WAIT_SECONDS", 5):
            waiting = threading.Thread(target=ask_in_thread, args=("waiting",))
            waiting.start()
            time.sleep(0.3)
            self.assertEqual(len(self.answered), 3)  # still waiting for a slot
            self.gate.set()
            for thread in [*running, b_thread, waiting]:
                thread.join(10)
        self.assertEqual(results, {"first": 200, "second": 200, "b": 200, "waiting": 200})
        self.assertEqual(limits._busy, {})  # every slot given back
