"""Оффлайн-тесты ACE-Step провайдера (локальный мок-сервер, без сети).

Запуск:  python -m unittest songbot.tests.test_ace_provider -v
"""
from __future__ import annotations

import json
import unittest

from aiohttp import web

from songbot import config, llm
from songbot.providers import ace
from songbot.providers.base import (
    ProviderError,
    ProviderUnavailable,
    TaskCancelled,
)

_MISSING = object()
_MP3_BYTES = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 64

_ACESTEP_DEFAULTS = {
    "ACESTEP_ENABLED": True,
    "ACESTEP_API_URL": "",
    "ACESTEP_API_KEY": "ace-secret",
    "ACESTEP_MODEL": "acestep-v15-turbo",
    "ACESTEP_TIMEOUT": 5.0,
    "ACESTEP_POLL_SECONDS": 0.01,
    "ACESTEP_BATCH_SIZE": 1,
    "ACESTEP_THINKING": False,
    "ACESTEP_STEPS": 8,
}


class FakeAce:
    """Мок REST API ACE-Step на aiohttp-сервере."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.auth_headers: list[str] = []
        self.release_payloads: list[dict] = []
        self.query_payloads: list[dict] = []
        self.release_status = 200
        self.release_task_id = "task_1"
        self.poll_count = 0
        # Список ответов data для /query_result; последний повторяется.
        self.poll_items: list[list[dict]] = []
        # key (значение query-параметра path) -> (status, body, content_type)
        self.files: dict[str, tuple[int, bytes, str]] = {}
        self.health_status = 200
        self.health_body: dict = {"status": "ok"}

    async def release_task(self, request: web.Request) -> web.Response:
        self.calls.append("release_task")
        self.auth_headers.append(request.headers.get("Authorization", ""))
        body = await request.json()
        self.release_payloads.append(body)
        if self.release_status != 200:
            return web.json_response(
                {"data": None, "code": self.release_status, "error": "mock error"},
                status=self.release_status,
            )
        return web.json_response(
            {"data": {"task_id": self.release_task_id}, "code": 200, "error": None}
        )

    async def query_result(self, request: web.Request) -> web.Response:
        self.calls.append("query_result")
        self.auth_headers.append(request.headers.get("Authorization", ""))
        body = await request.json()
        self.query_payloads.append(body)
        if self.poll_items:
            idx = min(self.poll_count, len(self.poll_items) - 1)
            items = self.poll_items[idx]
        else:
            items = []
        self.poll_count += 1
        return web.json_response({"data": items, "code": 200, "error": None})

    async def audio(self, request: web.Request) -> web.Response:
        self.calls.append("audio")
        self.auth_headers.append(request.headers.get("Authorization", ""))
        path = request.query.get("path", "")
        status, body, ctype = self.files.get(
            path, (404, b'{"error":"not found"}', "application/json")
        )
        return web.Response(body=body, status=status, content_type=ctype)

    async def health(self, request: web.Request) -> web.Response:
        self.calls.append("health")
        return web.json_response(self.health_body, status=self.health_status)


class AceProviderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.fake = FakeAce()
        app = web.Application()
        app.router.add_post("/release_task", self.fake.release_task)
        app.router.add_post("/query_result", self.fake.query_result)
        app.router.add_get("/v1/audio", self.fake.audio)
        app.router.add_get("/health", self.fake.health)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        self.base = f"http://127.0.0.1:{port}"

        self._saved: dict[str, object] = {}
        for name, value in _ACESTEP_DEFAULTS.items():
            self._saved[name] = getattr(config, name, _MISSING)
            setattr(config, name, value)
        config.ACESTEP_API_URL = self.base

    async def asyncTearDown(self) -> None:
        await self.runner.cleanup()
        for name, value in self._saved.items():
            if value is _MISSING:
                if hasattr(config, name):
                    delattr(config, name)
            else:
                setattr(config, name, value)

    def _plan(
        self,
        *,
        instrumental: bool = False,
        ace_caption: str = "energetic rock anthem",
        duration: float = 0.0,
    ) -> llm.SongPlan:
        plan = llm.SongPlan(
            title="Кот",
            style="rock",
            lyrics="[Куплет 1]\nМяу",
            preset="anthem",
            bpm=128,
            key="A minor",
            instrumental=instrumental,
        )
        # Поля могли ещё не появиться в dataclass — ставим динамически.
        setattr(plan, "ace_caption", ace_caption)
        setattr(plan, "language", "ru")
        setattr(plan, "duration", duration)
        return plan

    async def test_success_flow(self) -> None:
        self.fake.poll_items = [
            [{"task_id": "task_1", "status": 0, "result": ""}],
            [
                {
                    "task_id": "task_1",
                    "status": 1,
                    "result": json.dumps(
                        [{"file": "/v1/audio?path=%2Ftmp%2Fsong.mp3", "status": 1}]
                    ),
                }
            ],
        ]
        self.fake.files["/tmp/song.mp3"] = (200, _MP3_BYTES, "audio/mpeg")

        result = await ace.generate_ace(self._plan(duration=95.0))

        self.assertEqual(result.provider, "ace-step")
        self.assertEqual(result.audio_ext, "mp3")
        self.assertEqual(result.audio_bytes, _MP3_BYTES)

        # Запрос release_task корректен и с Authorization Bearer.
        self.assertEqual(self.fake.calls[0], "release_task")
        self.assertTrue(all(h == "Bearer ace-secret" for h in self.fake.auth_headers))
        payload = self.fake.release_payloads[0]
        self.assertEqual(payload["prompt"], "energetic rock anthem")
        self.assertEqual(payload["lyrics"], "[Куплет 1]\nМяу")
        self.assertEqual(payload["thinking"], False)
        self.assertEqual(payload["vocal_language"], "ru")
        self.assertEqual(payload["audio_format"], "mp3")
        self.assertEqual(payload["bpm"], 128)
        self.assertEqual(payload["key_scale"], "A minor")
        self.assertEqual(payload["time_signature"], "4")
        self.assertEqual(payload["audio_duration"], 95.0)
        self.assertEqual(payload["model"], "acestep-v15-turbo")
        self.assertEqual(payload["inference_steps"], 8)
        self.assertEqual(payload["batch_size"], 1)
        self.assertIs(payload["use_random_seed"], True)

        # Опрос: два раза, со списком task_id_list.
        self.assertEqual(self.fake.calls.count("query_result"), 2)
        self.assertEqual(self.fake.query_payloads[0], {"task_id_list": ["task_1"]})
        self.assertEqual(self.fake.calls[-1], "audio")
        self.assertEqual(self.fake.auth_headers[-1], "Bearer ace-secret")

    async def test_instrumental_lyrics(self) -> None:
        self.fake.poll_items = [
            [
                {
                    "task_id": "task_1",
                    "status": 1,
                    "result": json.dumps(
                        [{"file": "/v1/audio?path=%2Ftmp%2Finst.mp3", "status": 1}]
                    ),
                }
            ]
        ]
        self.fake.files["/tmp/inst.mp3"] = (200, _MP3_BYTES, "audio/mpeg")

        await ace.generate_ace(self._plan(instrumental=True, ace_caption=""))

        payload = self.fake.release_payloads[0]
        self.assertEqual(payload["lyrics"], "[Instrumental]")
        self.assertIn("instrumental", payload["prompt"])
        self.assertNotIn("audio_duration", payload)

    async def test_release_401_raises_unavailable(self) -> None:
        self.fake.release_status = 401
        with self.assertRaises(ProviderUnavailable):
            await ace.generate_ace(self._plan())

    async def test_status_2_raises_provider_error(self) -> None:
        self.fake.poll_items = [
            [{"task_id": "task_1", "status": 2, "result": "boom"}]
        ]
        with self.assertRaises(ProviderError) as ctx:
            await ace.generate_ace(self._plan())
        self.assertIn("ace", str(ctx.exception))

    async def test_timeout_raises_provider_error(self) -> None:
        config.ACESTEP_TIMEOUT = 0.15
        config.ACESTEP_POLL_SECONDS = 0.01
        self.fake.poll_items = [
            [{"task_id": "task_1", "status": 0, "result": ""}]
        ]
        with self.assertRaises(ProviderError) as ctx:
            await ace.generate_ace(self._plan())
        self.assertIn("таймаут", str(ctx.exception).lower())

    async def test_cancel_raises_task_cancelled(self) -> None:
        calls = 0

        async def cancel_check() -> bool:
            nonlocal calls
            calls += 1
            return True

        with self.assertRaises(TaskCancelled):
            await ace.generate_ace(self._plan(), cancel_check=cancel_check)
        self.assertGreaterEqual(calls, 1)
        # Отмена до отправки — лишних запросов на сервер нет.
        self.assertEqual(self.fake.calls, [])

    async def test_cancel_during_poll(self) -> None:
        self.fake.poll_items = [
            [{"task_id": "task_1", "status": 0, "result": ""}]
        ]
        checks = 0

        async def cancel_check() -> bool:
            nonlocal checks
            checks += 1
            # 1-я проверка — до отправки, 2-я — перед первым опросом,
            # 3-я — на следующей итерации после первого query_result.
            return checks >= 3

        with self.assertRaises(TaskCancelled):
            await ace.generate_ace(self._plan(), cancel_check=cancel_check)
        self.assertEqual(self.fake.calls.count("release_task"), 1)
        self.assertEqual(self.fake.calls.count("query_result"), 1)

    async def test_empty_api_url_raises_unavailable(self) -> None:
        config.ACESTEP_API_URL = ""
        with self.assertRaises(ProviderUnavailable):
            await ace.generate_ace(self._plan())

    async def test_disabled_raises_unavailable(self) -> None:
        config.ACESTEP_ENABLED = False
        with self.assertRaises(ProviderUnavailable):
            await ace.generate_ace(self._plan())

    async def test_download_falls_back_to_next_file(self) -> None:
        result = json.dumps(
            [
                {"file": "/v1/audio?path=%2Ftmp%2Fbad.mp3", "status": 1},
                {"file": "/v1/audio?path=%2Ftmp%2Fgood.mp3", "status": 1},
            ]
        )
        self.fake.poll_items = [
            [{"task_id": "task_1", "status": 1, "result": result}]
        ]
        self.fake.files["/tmp/bad.mp3"] = (200, b"<html>error</html>", "text/html")
        self.fake.files["/tmp/good.mp3"] = (200, _MP3_BYTES, "audio/mpeg")

        song = await ace.generate_ace(self._plan())
        self.assertEqual(song.audio_bytes, _MP3_BYTES)
        self.assertEqual(self.fake.calls.count("audio"), 2)

    async def test_health(self) -> None:
        self.assertTrue(await ace.ace_health(timeout=2.0))
        self.fake.health_status = 500
        self.assertFalse(await ace.ace_health(timeout=2.0))
        config.ACESTEP_API_URL = ""
        self.assertFalse(await ace.ace_health(timeout=2.0))


if __name__ == "__main__":
    unittest.main()
