"""Тесты логического анти-отказывателя (songbot/scripts/failover.py)."""
from __future__ import annotations

import io
import json
import unittest
from unittest.mock import patch

from songbot.scripts import failover


class FakeResponse:
    def __init__(self, payload: bytes, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    def read(self, _n: int = -1) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FailoverPureTests(unittest.TestCase):
    def test_webhook_url(self) -> None:
        self.assertEqual(
            failover.webhook_url_for("https://a.fly.dev/", "s3cret"),
            "https://a.fly.dev/webhook/s3cret",
        )

    def test_decide_prefers_primary(self) -> None:
        name, url = failover.decide_target(
            primary_ok=True, standby_ok=True, primary_url="https://p", standby_url="https://s"
        )
        self.assertEqual((name, url), ("primary", "https://p"))

    def test_decide_falls_back_to_standby(self) -> None:
        name, url = failover.decide_target(
            primary_ok=False, standby_ok=True, primary_url="https://p", standby_url="https://s"
        )
        self.assertEqual((name, url), ("standby", "https://s"))

    def test_decide_none_when_both_dead(self) -> None:
        name, url = failover.decide_target(
            primary_ok=False, standby_ok=False, primary_url="https://p", standby_url="https://s"
        )
        self.assertEqual((name, url), ("", ""))

    def test_decide_force(self) -> None:
        name, _url = failover.decide_target(
            primary_ok=True,
            standby_ok=False,
            primary_url="https://p",
            standby_url="https://s",
            force="standby",
        )
        self.assertEqual(name, "standby")

    def test_check_health_ok(self) -> None:
        payload = json.dumps({"ok": True, "hb_age": 2.0, "queue": 0}).encode()
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            h = failover.check_health("https://p")
        self.assertTrue(h.ok)

    def test_check_health_stale_heartbeat(self) -> None:
        payload = json.dumps({"ok": True, "hb_age": 999}).encode()
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            h = failover.check_health("https://p")
        self.assertFalse(h.ok)
        self.assertIn("stale", h.detail)

    def test_check_health_bad_json(self) -> None:
        with patch("urllib.request.urlopen", return_value=FakeResponse(b"<html>loading</html>")):
            h = failover.check_health("https://p")
        self.assertFalse(h.ok)

    def test_check_health_network_error(self) -> None:
        with patch("urllib.request.urlopen", side_effect=OSError("boom")):
            h = failover.check_health("https://p")
        self.assertFalse(h.ok)


class FailoverRunTests(unittest.TestCase):
    ENV = {
        "SONGBOT_TELEGRAM_TOKEN": "123:ABC",
        "SONGBOT_WEBHOOK_SECRET": "sec",
        "SONGBOT_PRIMARY_URL": "https://p.fly.dev",
        "SONGBOT_STANDBY_URL": "https://s.onrender.com",
    }

    def _run(self, env: dict[str, str], health: dict[str, failover.Health], current: str) -> list[tuple]:
        calls: list[tuple] = []

        def fake_tg(token: str, method: str, params: dict | None = None, timeout: float = 20.0):
            calls.append((method, params))
            if method == "getWebhookInfo":
                return {"url": current}
            return {"ok": True}

        def fake_health(base: str, timeout: float = 10.0, max_hb_age: float = 180.0) -> failover.Health:
            return health.get(base, failover.Health(False, "down"))

        with (
            patch.object(failover, "_tg_call", side_effect=fake_tg),
            patch.object(failover, "check_health", side_effect=fake_health),
        ):
            rc = failover.run(env)
        self.assertEqual(rc, 0)
        return calls

    def test_switches_to_standby_when_primary_dead(self) -> None:
        env = dict(self.ENV)
        calls = self._run(
            env,
            {
                "https://p.fly.dev": failover.Health(False, "down"),
                "https://s.onrender.com": failover.Health(True, "ok"),
            },
            current="https://p.fly.dev/webhook/sec",
        )
        methods = [c[0] for c in calls]
        self.assertEqual(methods, ["getWebhookInfo", "setWebhook"])
        params = calls[1][1]
        assert params is not None
        self.assertEqual(params["url"], "https://s.onrender.com/webhook/sec")
        self.assertEqual(params["secret_token"], "sec")

    def test_switches_back_to_primary(self) -> None:
        calls = self._run(
            self.ENV,
            {"https://p.fly.dev": failover.Health(True, "ok")},
            current="https://s.onrender.com/webhook/sec",
        )
        self.assertEqual([c[0] for c in calls], ["getWebhookInfo", "setWebhook"])
        assert calls[1][1] is not None
        self.assertEqual(calls[1][1]["url"], "https://p.fly.dev/webhook/sec")

    def test_no_change_when_already_on_primary(self) -> None:
        calls = self._run(
            self.ENV,
            {"https://p.fly.dev": failover.Health(True, "ok")},
            current="https://p.fly.dev/webhook/sec",
        )
        self.assertEqual([c[0] for c in calls], ["getWebhookInfo"])

    def test_does_not_wake_standby_when_primary_ok(self) -> None:
        checked: list[str] = []

        def fake_health(base: str, timeout: float = 10.0, max_hb_age: float = 180.0) -> failover.Health:
            checked.append(base)
            return failover.Health(True, "ok")

        with (
            patch.object(failover, "_tg_call", return_value={"url": "https://p.fly.dev/webhook/sec"}),
            patch.object(failover, "check_health", side_effect=fake_health),
        ):
            failover.run(self.ENV)
        self.assertEqual(checked, ["https://p.fly.dev"])

    def test_skips_when_router_enabled(self) -> None:
        env = dict(self.ENV)
        env["SONGBOT_WEBHOOK_URL"] = "https://songbot-router.workers.dev/webhook/sec"
        calls = self._run(env, {}, current="")
        self.assertEqual(calls, [])

    def test_skips_when_not_configured(self) -> None:
        calls = self._run({}, {}, current="")
        self.assertEqual(calls, [])

    def test_both_dead_keeps_webhook(self) -> None:
        calls = self._run(self.ENV, {}, current="https://p.fly.dev/webhook/sec")
        self.assertEqual([c[0] for c in calls], ["getWebhookInfo"])

    def test_dry_run_does_not_call_setwebhook(self) -> None:
        env = dict(self.ENV)
        env["DRY_RUN"] = "1"
        calls = self._run(
            env,
            {
                "https://p.fly.dev": failover.Health(False, "down"),
                "https://s.onrender.com": failover.Health(True, "ok"),
            },
            current="https://p.fly.dev/webhook/sec",
        )
        self.assertEqual([c[0] for c in calls], ["getWebhookInfo"])


if __name__ == "__main__":
    unittest.main()
