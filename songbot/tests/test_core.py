"""Быстрые оффлайн-тесты ядра SongBot (без Telegram и без интернета).

Запуск:  python -m unittest discover -s songbot/tests -v
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
import unittest

from aiohttp import web

from songbot import audio_utils, config, db, llm, pipeline
from songbot.providers import suno
from songbot.providers.base import ProviderUnavailable, SongResult, TaskCancelled
from songbot.providers.local_synth import parse_key, synthesize


class LocalSynthTests(unittest.TestCase):
    def test_parse_key(self) -> None:
        self.assertEqual(parse_key("A minor"), (9, True))
        self.assertEqual(parse_key("C major"), (0, False))
        self.assertEqual(parse_key("F# minor"), (6, True))
        self.assertEqual(parse_key("Bb"), (10, True))

    def test_synthesize_returns_playable_audio(self) -> None:
        plan = llm.fallback_plan("кот съел пельмени", "fun", "metal", "male")
        data, ext = synthesize(plan)
        self.assertIn(ext, ("mp3", "wav"))
        self.assertGreater(len(data), 50_000)
        if ext == "wav":
            self.assertEqual(data[:4], b"RIFF")
        else:
            self.assertTrue(data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"))

    def test_thumbnail(self) -> None:
        thumb = audio_utils.make_thumbnail("Тестовая песня про кота", "SongBot")
        self.assertIsNotNone(thumb)
        assert thumb is not None
        self.assertTrue(thumb[:2] == b"\xff\xd8")
        self.assertLessEqual(len(thumb), 200_000)

    def test_normalize_wav_to_audio(self) -> None:
        plan = llm.fallback_plan("тест", "auto", "pop", "auto")
        data, _ext = synthesize(plan)
        ext, out = audio_utils.normalize_audio(data)
        self.assertIn(ext, ("mp3", "wav"))
        self.assertGreater(len(out), 50_000)


class LyricsTests(unittest.TestCase):
    def test_fallback_plan_has_sections(self) -> None:
        plan = llm.fallback_plan("кот в дэт-метале", "absurd", "metal", "male")
        self.assertEqual(plan.preset, "metal")
        self.assertIn("[Verse 1]", plan.lyrics)
        self.assertIn("[Chorus]", plan.lyrics)
        self.assertFalse(plan.instrumental)

    def test_fallback_instrumental(self) -> None:
        plan = llm.fallback_plan("дождь", "sad", "lofi", "instrumental")
        self.assertTrue(plan.instrumental)
        self.assertEqual(plan.lyrics, "")
        self.assertIn("instrumental", plan.style)

    def test_disallowed(self) -> None:
        self.assertIsNotNone(llm.is_disallowed("как сделать бомбу из подручных средств"))
        self.assertIsNone(llm.is_disallowed("кот съел пельмени"))

    def test_normalize_russian_section_tags(self) -> None:
        raw = "[Куплет 1]\nРаз\n[Предприпев]\nДва\n[Припев]\nТри\n[Бридж]\nЧетыре\n[Аутро]\nПять"
        out = llm._normalize_section_tags(raw)
        self.assertIn("[Verse 1]", out)
        self.assertIn("[Pre-Chorus]", out)
        self.assertIn("[Chorus]", out)
        self.assertIn("[Bridge]", out)
        self.assertIn("[Outro]", out)
        self.assertNotIn("Куплет", out)
        self.assertNotIn("Припев", out)

    def test_normalize_keeps_english_tags(self) -> None:
        raw = "[Intro]\n(soft piano)\n[Verse 1]\nСтрока\n[Chorus]\nХук\n[Outro]"
        self.assertEqual(llm._normalize_section_tags(raw), raw)

    def test_strip_syllable_notes(self) -> None:
        raw = "Сосед в шесть утра (10)\nГремит (11)\n(О-о-о)\n(hey!)"
        out = llm._strip_syllable_notes(raw)
        self.assertEqual(out, "Сосед в шесть утра\nГремит\n(О-о-о)\n(hey!)")


class FakeSuno:
    """Мок Suno (Clerk + studio API) на aiohttp-сервере."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.captcha = False
        self.billing = {"total_credits_left": 40}
        self.feed_polls = 0
        self.fail_auth = False
        self.image = b"\xff\xd8\xff\xe0" + b"0" * 100

    async def clerk_client(self, request: web.Request) -> web.Response:
        self.calls.append("client")
        if self.fail_auth:
            return web.json_response({"error": "unauthorized"}, status=401)
        return web.json_response({"response": {"last_active_session_id": "sess_123"}})

    async def clerk_token(self, request: web.Request) -> web.Response:
        self.calls.append("token")
        return web.json_response({"jwt": "jwt_abc"})

    async def captcha_check(self, request: web.Request) -> web.Response:
        self.calls.append("c_check")
        return web.json_response({"required": self.captcha})

    async def generate(self, request: web.Request) -> web.Response:
        self.calls.append("generate")
        body = await request.json()
        assert request.headers.get("Authorization") == "Bearer jwt_abc"
        if self.captcha and not body.get("token"):
            return web.json_response({"detail": "captcha required"}, status=400)
        return web.json_response({"clips": [{"id": "clip_1"}, {"id": "clip_2"}]})

    async def feed(self, request: web.Request) -> web.Response:
        self.calls.append("feed")
        self.feed_polls += 1
        if self.feed_polls == 1:
            return web.json_response({"clips": [{"id": "clip_1", "status": "streaming", "audio_url": ""}]})
        base = str(request.url.origin())
        return web.json_response(
            {
                "clips": [
                    {
                        "id": "clip_1",
                        "status": "complete",
                        "audio_url": f"{base}/audio.mp3",
                        "image_url": f"{base}/cover.jpg",
                        "title": "Тест",
                        "metadata": {"duration": 60},
                    }
                ]
            }
        )

    async def billing_info(self, request: web.Request) -> web.Response:
        self.calls.append("billing")
        return web.json_response(self.billing)

    async def audio(self, request: web.Request) -> web.Response:
        self.calls.append("audio")
        # Минимальный валидный MP3-заголовок + данные.
        return web.Response(body=b"ID3" + b"\x00" * 64, content_type="audio/mpeg")

    async def cover(self, request: web.Request) -> web.Response:
        self.calls.append("cover")
        return web.Response(body=self.image, content_type="image/jpeg")


class SunoClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.fake = FakeSuno()
        app = web.Application()
        app.router.add_get("/v1/client", self.fake.clerk_client)
        app.router.add_post("/v1/client/sessions/{sid}/tokens", self.fake.clerk_token)
        app.router.add_post("/api/c/check", self.fake.captcha_check)
        app.router.add_post("/api/generate/v2/", self.fake.generate)
        app.router.add_get("/api/feed/v2", self.fake.feed)
        app.router.add_get("/api/billing/info/", self.fake.billing_info)
        app.router.add_get("/audio.mp3", self.fake.audio)
        app.router.add_get("/cover.jpg", self.fake.cover)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        self.base = f"http://127.0.0.1:{port}"

    async def asyncTearDown(self) -> None:
        await self.runner.cleanup()

    def _client(self, cookie: str = "__client=abc; ajs_anonymous_id=dev1") -> suno.SunoClient:
        return suno.SunoClient(
            cookie,
            studio_base=self.base,
            auth_base=self.base,
            two_captcha_key="",
        )

    async def test_full_generation_flow(self) -> None:
        client = self._client()
        try:
            ids = await client.generate_custom(
                title="Кот", lyrics="[Куплет 1]\nМяу", style="metal", instrumental=False
            )
            self.assertEqual(ids, ["clip_1", "clip_2"])
            clip = await client.wait_for_audio(ids, timeout=10, poll=0.01)
            self.assertEqual(clip["status"], "complete")
            audio = await client.download(clip["audio_url"])
            self.assertTrue(audio.startswith(b"ID3"))
            image = await client.download(clip["image_url"])
            self.assertTrue(image.startswith(b"\xff\xd8"))
            info = await client.billing_info()
            self.assertEqual(info["credits_left"], 40)
            self.assertIn("client", self.fake.calls)
            self.assertIn("token", self.fake.calls)
        finally:
            await client.close()

    async def test_missing_client_cookie_is_auth_error(self) -> None:
        client = self._client("foo=bar")
        try:
            with self.assertRaises(suno.SunoError) as ctx:
                await client.generate_custom(title="x", lyrics="y", style="z")
            self.assertEqual(ctx.exception.kind, "auth")
        finally:
            await client.close()

    async def test_captcha_without_solver(self) -> None:
        self.fake.captcha = True
        client = self._client()
        try:
            with self.assertRaises(suno.SunoError) as ctx:
                await client.generate_custom(title="x", lyrics="y", style="z")
            self.assertEqual(ctx.exception.kind, "captcha")
        finally:
            await client.close()

    async def test_auth_failure_kind(self) -> None:
        self.fake.fail_auth = True
        client = self._client()
        try:
            with self.assertRaises(suno.SunoError) as ctx:
                await client.generate_custom(title="x", lyrics="y", style="z")
            self.assertEqual(ctx.exception.kind, "auth")
        finally:
            await client.close()

    async def test_cookie_parsing(self) -> None:
        parsed = suno.parse_cookie_header("a=1; b=2=3; ; c=4")
        self.assertEqual(parsed, {"a": "1", "b": "2=3", "c": "4"})


class DbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = config.DB_PATH
        config.DB_PATH = os.path.join(self.tmp.name, "test.db")
        await db.init_db(config.DB_PATH)

    async def asyncTearDown(self) -> None:
        await db.close_db()
        config.DB_PATH = self.old_db
        self.tmp.cleanup()

    async def test_task_lifecycle_and_quota(self) -> None:
        uid = 111
        self.assertEqual(await db.count_user_tasks_today(uid), 0)
        tid = await db.create_task(uid, uid, "кот", "fun", "pop", "male")
        row = await db.get_task(tid)
        assert row is not None
        self.assertEqual(row["status"], "pending")
        active = await db.get_active_task(uid)
        self.assertIsNotNone(active)
        assert active is not None
        self.assertEqual(active["id"], tid)
        self.assertEqual(await db.count_user_tasks_today(uid), 1)
        self.assertEqual(await db.queue_size(), 1)
        self.assertEqual(await db.queue_position(tid), 1)

        claimed = await db.claim_next_task()
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(claimed["status"], "processing")
        self.assertIsNone(await db.claim_next_task())

        await db.finish_task(tid, "done", provider="local-synth")
        self.assertIsNone(await db.get_active_task(uid))
        last = await db.get_last_task(uid)
        assert last is not None
        self.assertEqual(last["status"], "done")
        self.assertEqual(await db.count_user_tasks_today(uid), 1)

    async def test_cancel_pending_and_processing(self) -> None:
        uid = 222
        tid = await db.create_task(uid, uid, "тема", "auto", "auto", "auto")
        self.assertEqual(await db.cancel_task(tid), "cancelled")
        self.assertEqual(await db.count_user_tasks_today(uid), 0)

        tid2 = await db.create_task(uid, uid, "тема2", "auto", "auto", "auto")
        await db.claim_next_task()
        self.assertEqual(await db.cancel_task(tid2), "cancel_requested")
        self.assertTrue(await db.is_cancel_requested(tid2))
        self.assertEqual(await db.requeue_stale_tasks(), 1)
        row2 = await db.get_task(tid2)
        assert row2 is not None
        self.assertEqual(row2["status"], "pending")

    async def test_suno_pool_sync_and_cooldown(self) -> None:
        old_cookie, old_cookies = config.SUNO_COOKIE, config.SUNO_COOKIES_RAW
        try:
            config.SUNO_COOKIE = "__client=a"
            config.SUNO_COOKIES_RAW = json.dumps(["__client=b", "__client=c"])
            self.assertEqual(await db.sync_suno_accounts(), 3)
            accs = await db.get_available_suno_accounts(limit=2)
            self.assertEqual(len(accs), 2)
            await db.cooldown_suno_account(accs[0]["id"], 3600, "auth: test")
            summary = await db.suno_pool_summary()
            self.assertEqual(summary["active"], 3)
            self.assertEqual(summary["available"], 2)
            self.assertEqual(summary["cooling"], 1)
            await db.touch_suno_account(accs[1]["id"])
            summary = await db.suno_pool_summary()
            self.assertEqual(summary["available"], 2)
        finally:
            config.SUNO_COOKIE, config.SUNO_COOKIES_RAW = old_cookie, old_cookies

    async def test_stats(self) -> None:
        uid = 333
        tid = await db.create_task(uid, uid, "тема", "auto", "auto", "auto")
        await db.finish_task(tid, "done", provider="suno")
        stats = await db.today_stats()
        self.assertEqual(stats["done"], 1)
        self.assertEqual(await db.provider_counts(), {"suno": 1})

    async def test_update_dedupe(self) -> None:
        # Первый показ апдейта — True, повторная доставка того же update_id — False.
        self.assertTrue(await db.mark_update_seen(100500))
        self.assertFalse(await db.mark_update_seen(100500))
        self.assertTrue(await db.mark_update_seen(100501))
        # Старые записи вычищаются по возрасту.
        await db.close_db()
        import sqlite3

        con = sqlite3.connect(config.DB_PATH)
        con.execute("UPDATE processed_updates SET seen_at = ?", (time.time() - 30 * 86400,))
        con.commit()
        con.close()
        await db.init_db(config.DB_PATH)
        pruned = await db.prune_processed_updates()
        self.assertEqual(pruned, 2)
        # После очистки тот же update_id снова считается новым.
        self.assertTrue(await db.mark_update_seen(100500))

    async def test_defer_task_and_resume(self) -> None:
        uid = 444
        tid = await db.create_task(uid, uid, "кот", "fun", "pop", "male", sid="sid-1")
        future = time.time() + 3600
        await db.defer_task(tid, future, note="ждём квоту")
        row = await db.get_task(tid)
        assert row is not None
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 1)
        self.assertAlmostEqual(row["not_before"], future, places=1)
        # Отложенная задача не берётся воркером и не держит Render бодрым.
        self.assertIsNone(await db.claim_next_task())
        self.assertEqual(await db.runnable_tasks_count(), 0)
        self.assertEqual(await db.active_tasks_count(), 1)
        self.assertEqual(await db.queue_position(tid), 0)

        # Созревшая задача снова доступна.
        await db.defer_task(tid, time.time() - 1, note="срок пришёл")
        self.assertEqual(await db.runnable_tasks_count(), 1)
        claimed = await db.claim_next_task()
        assert claimed is not None
        self.assertEqual(claimed["id"], tid)
        self.assertEqual(claimed["attempts"], 2)

        # Возврат из Worker'а: дубликат по sid не создаётся, новый — создаётся.
        self.assertIsNone(
            await db.add_resumed_task(
                sid="sid-1", user_id=uid, chat_id=uid, topic="кот",
                mood="fun", genre="pop", vocal="male",
            )
        )
        new_id = await db.add_resumed_task(
            sid="sid-2", user_id=uid, chat_id=uid, topic="пёс",
            mood="auto", genre="auto", vocal="auto",
        )
        self.assertIsNotNone(new_id)
        new_row = await db.get_task(int(new_id))
        assert new_row is not None
        self.assertEqual(new_row["sid"], "sid-2")
        self.assertEqual(new_row["status"], "pending")


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = config.DB_PATH
        config.DB_PATH = os.path.join(self.tmp.name, "pipe.db")
        await db.init_db(config.DB_PATH)
        self.old_cookie = config.SUNO_COOKIE
        config.SUNO_COOKIE = ""
        self.old_ace_url = getattr(config, "ACESTEP_API_URL", "")
        config.ACESTEP_API_URL = ""
        self.old_ace_hf = getattr(config, "ACESTEP_HF_ENABLED", True)
        config.ACESTEP_HF_ENABLED = False
        pipeline.reset_cooldowns()

    async def asyncTearDown(self) -> None:
        await db.close_db()
        config.DB_PATH = self.old_db
        config.SUNO_COOKIE = self.old_cookie
        config.ACESTEP_API_URL = self.old_ace_url
        config.ACESTEP_HF_ENABLED = self.old_ace_hf
        pipeline.reset_cooldowns()
        self.tmp.cleanup()

    async def test_waterfall_falls_back_to_local(self) -> None:
        plan = llm.fallback_plan("пельмени", "fun", "pop", "male")
        # Без Suno-аккаунтов и без HF-токена (если HF_TOKEN пуст в .env) → локальный синтез.
        old_hf = config.HF_TOKEN
        config.HF_TOKEN = ""
        try:
            result = await pipeline.generate_song(plan)
            self.assertEqual(result.provider, "local-synth")
            self.assertIn(result.audio_ext, ("mp3", "wav"))
            self.assertGreater(len(result.audio_bytes), 50_000)
        finally:
            config.HF_TOKEN = old_hf

    async def test_waterfall_honours_cancellation(self) -> None:
        plan = llm.fallback_plan("пельмени", "fun", "pop", "male")

        async def cancelled() -> bool:
            return True

        with self.assertRaises(TaskCancelled):
            await pipeline.generate_song(plan, cancel_check=cancelled)


class FakeBot:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []
        self.audios: list[dict] = []
        self.videos: list[dict] = []

    async def send_message(self, chat_id: int, text: str, **kwargs):  # noqa: ANN003
        self.messages.append((chat_id, text))
        return None

    async def send_audio(self, chat_id: int, **kwargs):  # noqa: ANN003
        self.audios.append({"chat_id": chat_id, **kwargs})
        return None

    async def send_video(self, chat_id: int, **kwargs):  # noqa: ANN003
        self.videos.append({"chat_id": chat_id, **kwargs})
        return None


class WorkerFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        from unittest.mock import patch

        from songbot import bot as songbot_bot

        self._patch = patch
        self.songbot_bot = songbot_bot
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = config.DB_PATH
        config.DB_PATH = os.path.join(self.tmp.name, "flow.db")
        await db.init_db(config.DB_PATH)
        self.old_cookie, self.old_hf = config.SUNO_COOKIE, config.HF_TOKEN
        self.old_ace_url = getattr(config, "ACESTEP_API_URL", "")
        self.old_ace_hf = getattr(config, "ACESTEP_HF_ENABLED", True)
        self.old_router = getattr(config, "ROUTER_URL", "")
        self.old_poly = getattr(config, "POLY_VIDEO_ENABLED", True)
        config.SUNO_COOKIE, config.HF_TOKEN, config.ACESTEP_API_URL = "", "", ""
        config.ACESTEP_HF_ENABLED = False
        config.ROUTER_URL = ""  # не ходить в Worker из тестов
        config.POLY_VIDEO_ENABLED = False  # видео тестируем отдельным тестом
        pipeline.reset_cooldowns()

    async def asyncTearDown(self) -> None:
        await db.close_db()
        config.DB_PATH = self.old_db
        config.SUNO_COOKIE, config.HF_TOKEN = self.old_cookie, self.old_hf
        config.ACESTEP_API_URL = self.old_ace_url
        config.ACESTEP_HF_ENABLED = self.old_ace_hf
        config.ROUTER_URL = self.old_router
        config.POLY_VIDEO_ENABLED = self.old_poly
        pipeline.reset_cooldowns()
        self.tmp.cleanup()

    async def test_process_task_delivers_audio_and_marks_done(self) -> None:
        uid = 555
        tid = await db.create_task(uid, uid, "кот съел пельмени", "fun", "pop", "male")
        task = await db.claim_next_task()
        assert task is not None
        fake = FakeBot()

        async def fake_plan(topic: str, mood: str, genre: str, vocal: str) -> llm.SongPlan:
            return llm.fallback_plan(topic, mood, genre, vocal)

        with self._patch("songbot.llm.generate_plan", side_effect=fake_plan):
            await self.songbot_bot.process_task(fake, task)  # type: ignore[arg-type]

        row = await db.get_task(tid)
        assert row is not None
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["provider"], "local-synth")
        self.assertTrue(row["title"])
        self.assertTrue(row["lyrics"])
        self.assertEqual(len(fake.audios), 1)
        audio_kw = fake.audios[0]
        self.assertIn("audio", audio_kw)
        self.assertIsNotNone(audio_kw.get("thumbnail"))
        self.assertIn("SongBot", audio_kw.get("performer", ""))
        # Сообщения: «придумал» + текст песни.
        self.assertTrue(any("Текст песни" in m[1] for m in fake.messages))

    async def test_process_task_cancelled_before_start(self) -> None:
        uid = 556
        tid = await db.create_task(uid, uid, "тема", "auto", "auto", "auto")
        task = await db.claim_next_task()
        assert task is not None
        await db.cancel_task(tid)
        fake = FakeBot()
        await self.songbot_bot.process_task(fake, task)  # type: ignore[arg-type]
        row = await db.get_task(tid)
        assert row is not None
        self.assertEqual(row["status"], "cancelled")
        self.assertEqual(fake.audios, [])
        self.assertTrue(any("отменена" in m[1].lower() for m in fake.messages))

    async def test_process_task_refusal(self) -> None:
        uid = 557
        tid = await db.create_task(uid, uid, "запрещённая тема", "auto", "auto", "auto")
        task = await db.claim_next_task()
        assert task is not None
        fake = FakeBot()

        async def refuse(*_a, **_kw):
            raise llm.PlanRefusal("Такие темы я не берусь сочинять.")

        with self._patch("songbot.llm.generate_plan", side_effect=refuse):
            await self.songbot_bot.process_task(fake, task)  # type: ignore[arg-type]
        row = await db.get_task(tid)
        assert row is not None
        self.assertEqual(row["status"], "failed")
        self.assertIn("refusal", row["error"])
        self.assertEqual(fake.audios, [])

    async def test_process_task_vocal_retry_defers_with_eta(self) -> None:
        uid = 558
        tid = await db.create_task(uid, uid, "кот в космосе", "fun", "pop", "male", sid="sid-def")
        task = await db.claim_next_task()
        assert task is not None
        fake = FakeBot()

        async def fake_plan(topic: str, mood: str, genre: str, vocal: str) -> llm.SongPlan:
            return llm.fallback_plan(topic, mood, genre, vocal)

        async def deferred(plan, cancel_check=None, **kwargs):  # noqa: ANN001, ANN003
            raise pipeline.VocalRetry(600.0, "ace-hf: квота ZeroGPU исчерпана")

        with self._patch("songbot.llm.generate_plan", side_effect=fake_plan), self._patch(
            "songbot.pipeline.generate_song", side_effect=deferred
        ):
            await self.songbot_bot.process_task(fake, task)  # type: ignore[arg-type]

        row = await db.get_task(tid)
        assert row is not None
        self.assertEqual(row["status"], "pending", "задача отложена, не провалена")
        self.assertEqual(row["attempts"], 1)
        self.assertGreater(row["not_before"], time.time() + 300)
        self.assertEqual(fake.audios, [])
        text = "\n".join(m[1] for m in fake.messages)
        self.assertIn("Вокал-генератор", text)
        self.assertIn("~10 мин", text)
        self.assertIn("/cancel", text)
        # Отложенная задача не подхватывается воркером, пока срок не наступил.
        self.assertIsNone(await db.claim_next_task())

    async def test_process_task_passes_custom_lyrics(self) -> None:
        uid = 561
        lyrics = "[Куплет]\nГорит завод\n[Припев]\nГремит металл"
        tid = await db.create_task(
            uid, uid, "Горит завод", "auto", "auto", "auto", custom_lyrics=lyrics
        )
        task = await db.claim_next_task()
        assert task is not None
        fake = FakeBot()
        seen: dict = {}

        async def fake_plan(topic, mood, genre, vocal, *, custom_lyrics=""):
            seen["custom_lyrics"] = custom_lyrics
            base = llm.fallback_plan(topic, mood, genre, vocal)
            return llm._apply_custom_lyrics(base, custom_lyrics)

        with self._patch("songbot.llm.generate_plan", side_effect=fake_plan):
            await self.songbot_bot.process_task(fake, task)  # type: ignore[arg-type]
        self.assertEqual(seen["custom_lyrics"], lyrics)
        row = await db.get_task(tid)
        assert row is not None
        self.assertEqual(row["status"], "done")
        self.assertIn("[Verse]", row["lyrics"])
        self.assertIn("Горит завод", row["lyrics"])

    async def test_status_text_shows_wait_eta(self) -> None:
        uid = 559
        tid = await db.create_task(uid, uid, "кот", "auto", "auto", "auto")
        await db.defer_task(tid, time.time() + 3600, note="квота")
        row = await db.get_task(tid)
        assert row is not None
        text = self.songbot_bot._status_text(row)
        self.assertIn("ждёт вокал-генератор", text)
        self.assertIn("МСК", text)

    async def test_process_task_sends_poly_video(self) -> None:
        config.POLY_VIDEO_ENABLED = True
        uid = 560
        tid = await db.create_task(uid, uid, "кот", "auto", "auto", "auto")
        task = await db.claim_next_task()
        assert task is not None
        fake = FakeBot()

        async def fake_plan(topic: str, mood: str, genre: str, vocal: str) -> llm.SongPlan:
            return llm.fallback_plan(topic, mood, genre, vocal)

        async def fake_video(audio_bytes: bytes, **kwargs):  # noqa: ANN003
            self.assertGreater(len(audio_bytes), 1000)
            self.assertIn("style", kwargs)
            self.assertIn("hook", kwargs)
            return b"\x00\x00\x00\x18ftypisom" + b"\x00" * 16

        with self._patch("songbot.llm.generate_plan", side_effect=fake_plan), self._patch(
            "songbot.video_poly.make_poly_video", side_effect=fake_video
        ):
            await self.songbot_bot.process_task(fake, task)  # type: ignore[arg-type]
        row = await db.get_task(tid)
        assert row is not None
        self.assertEqual(row["status"], "done")
        self.assertEqual(len(fake.audios), 1)
        self.assertEqual(len(fake.videos), 1)
        texts = "\n".join(m[1] for m in fake.messages)
        self.assertIn("полигональное видео", texts.lower())


class BotDiagTests(unittest.TestCase):
    def test_seconds_since_handles_datetime_and_int(self) -> None:
        from datetime import datetime, timedelta, timezone

        from songbot import bot as songbot_bot

        now = datetime.now(timezone.utc)
        age = songbot_bot._seconds_since(now - timedelta(seconds=120))
        self.assertGreaterEqual(age, 118)
        self.assertLessEqual(age, 125)
        age_int = songbot_bot._seconds_since(time.time() - 60)
        self.assertGreaterEqual(age_int, 58)
        self.assertEqual(songbot_bot._seconds_since(None), 0)
        self.assertEqual(songbot_bot._seconds_since(0), 0)
        self.assertEqual(songbot_bot._seconds_since("мусор"), 0)

    def test_fmt_wait_and_clock(self) -> None:
        from songbot import bot as songbot_bot

        self.assertEqual(songbot_bot._fmt_wait(30), "~30 с")
        self.assertEqual(songbot_bot._fmt_wait(600), "~10 мин")
        self.assertIn("ч", songbot_bot._fmt_wait(2 * 3600 + 10 * 60))
        self.assertIn("д", songbot_bot._fmt_wait(26 * 3600))
        self.assertIn("МСК", songbot_bot._msk_clock(3600))

    def test_humanize_reason(self) -> None:
        from songbot import bot as songbot_bot

        self.assertIn(
            "ZeroGPU",
            songbot_bot._humanize_reason(
                "ace-hf: квота ZeroGPU исчерпана (You have exceeded your ZeroGPU quota)"
            ),
        )
        self.assertIn(
            "Suno-cookie",
            songbot_bot._humanize_reason("suno: все попытки не удались (abc:auth)"),
        )
        self.assertEqual(
            songbot_bot._humanize_reason(""), "вокальный генератор временно недоступен"
        )

    def test_looks_like_lyrics(self) -> None:
        from songbot import bot as songbot_bot

        self.assertFalse(songbot_bot._looks_like_lyrics("песня про кота"))
        self.assertFalse(songbot_bot._looks_like_lyrics(""))
        self.assertFalse(songbot_bot._looks_like_lyrics("а\nб"))
        self.assertTrue(songbot_bot._looks_like_lyrics("Горит завод\nГремит металл"))
        self.assertTrue(
            songbot_bot._looks_like_lyrics("Текст без переносов [Куплет 1] и припев [Припев]")
        )

    def test_looks_like_smalltalk(self) -> None:
        from songbot import bot as songbot_bot

        for t in (
            "привет",
            "Привет!",
            "здравствуйте",
            "привет, как дела?",
            "привет еще раз",
            "Привет ещё раз!",
            "привет снова",
            "ну привет",
            "спасибо",
            "пока",
        ):
            self.assertTrue(songbot_bot._looks_like_smalltalk(t), t)
        for t in (
            "песня про кота",
            "привет кот",
            "кот\nпёс",
            "дракон на даче",
            "я иду домой",
            "",
        ):
            self.assertFalse(songbot_bot._looks_like_smalltalk(t), t)

    def test_video_hook_from_chorus_or_title(self) -> None:
        from songbot import bot as songbot_bot

        plan = llm.fallback_plan("кот", "fun", "pop", "male")
        plan.lyrics = "[Verse 1]\nСтрока куплета\n[Chorus]\nДумсдэй уже близко (эй!)\nЕщё строка\n[Outro]\nКонец"
        self.assertEqual(songbot_bot._video_hook(plan), "Думсдэй уже близко")
        plan.lyrics = "[Verse 1]\nТолько куплет"
        plan.title = "Мой заголовок"
        self.assertEqual(songbot_bot._video_hook(plan), "Мой заголовок")

    def test_draft_parse_and_card(self) -> None:
        from songbot import bot as songbot_bot

        draft, err = songbot_bot._parse_draft_input("кот на заводе")
        self.assertIsNone(err)
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft["topic"], "кот на заводе")
        self.assertEqual(draft["custom_lyrics"], "")
        self.assertIn("Черновик", songbot_bot._draft_card(draft))
        kb = songbot_bot._draft_kb()
        datas = [b.callback_data for row in kb.inline_keyboard for b in row]
        # Генерация — только явной кнопкой «Создать песню» (go), не текстом.
        self.assertIn("go", datas)
        self.assertIn("edit:mood", datas)
        self.assertIn("edit:genre", datas)
        self.assertIn("edit:vocal", datas)

        lyrics = "Горит завод\nГремит металл"
        draft2, err2 = songbot_bot._parse_draft_input(lyrics)
        self.assertIsNone(err2)
        assert draft2 is not None
        self.assertEqual(draft2["custom_lyrics"], lyrics)
        self.assertEqual(draft2["topic"], "Горит завод")

        edit_kb = songbot_bot._edit_kb(songbot_bot.MOODS, "mood")
        edit_datas = [b.callback_data for row in edit_kb.inline_keyboard for b in row]
        self.assertTrue(any(d.startswith("mood:") for d in edit_datas))
        self.assertIn("back", edit_datas)

        bad_draft, bad_err = songbot_bot._parse_draft_input("а")
        self.assertIsNone(bad_draft)
        self.assertIsNotNone(bad_err)
        long_draft, long_err = songbot_bot._parse_draft_input("я" * 5000)
        self.assertIsNone(long_draft)
        self.assertIsNotNone(long_err)

    def test_ref_link_and_share_kb(self) -> None:
        from songbot import bot as songbot_bot

        link = songbot_bot._ref_link(42)
        self.assertIn("start=ref_42", link)
        self.assertIn("t.me/", link)
        tagged = songbot_bot._ref_link(42, source="rd")
        self.assertIn("start=ref_42_rd", tagged)
        self.assertEqual(songbot_bot._parse_ref_payload("ref_42_rd"), (42, "rd"))
        self.assertEqual(songbot_bot._parse_ref_payload("ref_42"), (42, ""))
        self.assertEqual(songbot_bot._parse_ref_payload("ref_bad_rd"), (0, "rd"))
        self.assertEqual(songbot_bot._parse_ref_payload("other"), (0, ""))
        kb = songbot_bot._share_kb(42, "Кот")
        buttons = kb.inline_keyboard[0]
        self.assertEqual(len(buttons), 2)
        self.assertTrue(all(getattr(b, "url", None) for b in buttons))
        self.assertIn("share/url", buttons[0].url)
        self.assertIn("ref_42", buttons[1].url)


class CustomLyricsTests(unittest.TestCase):
    def test_apply_custom_lyrics_overrides_text_lang_duration(self) -> None:
        plan = llm.fallback_plan("кот", "fun", "pop", "male")
        custom = "[Куплет 1]\nГорит завод, гремит металл\n[Припев]\nЭто тест, это металл (5)"
        out = llm._apply_custom_lyrics(plan, custom)
        self.assertIn("[Verse 1]", out.lyrics)
        self.assertIn("[Chorus]", out.lyrics)
        self.assertIn("Горит завод", out.lyrics)
        self.assertNotIn("(5)", out.lyrics)
        self.assertEqual(out.language, "ru")
        self.assertGreaterEqual(out.duration, 35.0)

    def test_apply_custom_lyrics_empty_keeps_plan(self) -> None:
        plan = llm.fallback_plan("кот", "fun", "pop", "male")
        before = plan.lyrics
        out = llm._apply_custom_lyrics(plan, "   ")
        self.assertEqual(out.lyrics, before)


class CustomLyricsDbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = config.DB_PATH
        config.DB_PATH = os.path.join(self.tmp.name, "cl.db")
        await db.init_db(config.DB_PATH)

    async def asyncTearDown(self) -> None:
        await db.close_db()
        config.DB_PATH = self.old_db
        self.tmp.cleanup()

    async def test_custom_lyrics_persist_and_resume(self) -> None:
        uid = 445
        tid = await db.create_task(
            uid, uid, "кот", "auto", "auto", "auto", custom_lyrics="[Куплет]\nМяу"
        )
        row = await db.get_task(tid)
        assert row is not None
        self.assertEqual(row["custom_lyrics"], "[Куплет]\nМяу")
        new_id = await db.add_resumed_task(
            sid="sid-cl", user_id=uid, chat_id=uid, topic="кот",
            mood="auto", genre="auto", vocal="auto", custom_lyrics="строка1\nстрока2",
        )
        self.assertIsNotNone(new_id)
        row2 = await db.get_task(int(new_id))
        assert row2 is not None
        self.assertEqual(row2["custom_lyrics"], "строка1\nстрока2")

    async def test_start_source_counts_from_events(self) -> None:
        await db.log_event("start", 1, "ref_10_rd")
        await db.log_event("start", 2, "ref_10_rd")
        await db.log_event("start", 3, "ref_10_vk")
        await db.log_event("start", 4, "ref_10")
        await db.log_event("start", 5, "")
        await db.log_event("start", 6, "tgpost")
        counts = await db.start_source_counts()
        self.assertEqual(counts["rd"], 2)
        self.assertEqual(counts["vk"], 1)
        self.assertEqual(counts["(реф-ссылка)"], 1)
        self.assertEqual(counts["(напрямую)"], 1)
        self.assertEqual(counts["tgpost"], 1)

    async def test_referral_bonus_and_funnel_events(self) -> None:
        self.assertFalse(await db.register_referral(10, 10))
        self.assertTrue(await db.register_referral(10, 20))
        self.assertFalse(await db.register_referral(30, 20))
        self.assertEqual(await db.get_bonus(10), 0)
        await db.add_bonus(10, 2)
        await db.add_bonus(10, 1)
        self.assertEqual(await db.get_bonus(10), 3)
        await db.log_event("start", 10, "ref_1")
        await db.log_event("start", 20)
        await db.log_event("song_done", 10, "ace-hf")
        c = await db.funnel_counts()
        self.assertEqual(c.get("start"), 2)
        self.assertEqual(c.get("song_done"), 1)
        self.assertEqual(c.get("referrals"), 1)


class WebhookHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = config.DB_PATH
        config.DB_PATH = os.path.join(self.tmp.name, "wh.db")
        await db.init_db(config.DB_PATH)

    async def asyncTearDown(self) -> None:
        await db.close_db()
        config.DB_PATH = self.old_db
        self.tmp.cleanup()

    async def test_dedupe_handler_handles_none_json_loads(self) -> None:
        """Регрессия: aiogram 3.34 отдаёт session.json_loads=None."""
        from songbot import bot as songbot_bot

        class SessionStub:
            json_loads = None
            json_dumps = staticmethod(json.dumps)

        class BotStub:
            session = SessionStub()
            id = 1

        class RequestStub:
            def __init__(self, raw: bytes) -> None:
                self._raw = raw
                self.headers = {"X-Telegram-Bot-Api-Secret-Token": "s"}

            async def read(self) -> bytes:
                return self._raw

        class DispatcherStub:
            def __init__(self) -> None:
                self.got: list[dict] = []

            async def feed_raw_update(self, *, bot, update, **kwargs) -> None:  # noqa: ANN001, ANN003
                self.got.append(update)

        disp = DispatcherStub()
        handler = songbot_bot.DedupeWebhookHandler(
            dispatcher=disp, bot=BotStub(), secret_token="s"
        )
        raw = json.dumps({"update_id": 424242, "message": {"message_id": 1}}).encode()

        resp = await handler.handle(RequestStub(raw))
        self.assertEqual(resp.status, 200)
        for task in list(handler._background_feed_update_tasks):
            await task
        self.assertEqual(len(disp.got), 1)
        self.assertEqual(disp.got[0]["update_id"], 424242)

        # Повторная доставка того же update_id не диспатчится.
        await handler.handle(RequestStub(raw))
        for task in list(handler._background_feed_update_tasks):
            await task
        self.assertEqual(len(disp.got), 1)

    async def test_dedupe_handler_rejects_bad_secret(self) -> None:
        from songbot import bot as songbot_bot

        class RequestStub:
            headers = {"X-Telegram-Bot-Api-Secret-Token": "wrong"}

            async def read(self) -> bytes:
                return b"{}"

        class BotStub:
            class session:  # noqa: N801
                json_loads = None
                json_dumps = staticmethod(json.dumps)

            id = 1

        class DispatcherStub:
            async def feed_raw_update(self, **kwargs) -> None:  # noqa: ANN003
                raise AssertionError("should not dispatch")

        handler = songbot_bot.DedupeWebhookHandler(
            dispatcher=DispatcherStub(), bot=BotStub(), secret_token="s"
        )
        resp = await handler.handle(RequestStub())
        self.assertEqual(resp.status, 401)


if __name__ == "__main__":
    unittest.main()
