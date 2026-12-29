"""Тесты роутера pipeline: ACE-Step → ACE-HF → Suno, cooldown, ожидание вокала."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from songbot import config, db, llm, pipeline
from songbot.providers import ace_hf
from songbot.providers.base import ProviderError, ProviderUnavailable, SongResult


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = config.DB_PATH
        config.DB_PATH = os.path.join(self.tmp.name, "route.db")
        await db.init_db(config.DB_PATH)
        self.old = {
            "ACESTEP_API_URL": getattr(config, "ACESTEP_API_URL", ""),
            "ACESTEP_ENABLED": getattr(config, "ACESTEP_ENABLED", True),
            "ACESTEP_HF_ENABLED": getattr(config, "ACESTEP_HF_ENABLED", True),
            "ACESTEP_HF_SPACES": getattr(config, "ACESTEP_HF_SPACES", []),
            "VOCAL_WAIT_ENABLED": getattr(config, "VOCAL_WAIT_ENABLED", True),
            "VOCAL_POLL_SECONDS": getattr(config, "VOCAL_POLL_SECONDS", 1800),
            "SUNO_COOKIE": config.SUNO_COOKIE,
            "SUNO_COOKIES_RAW": config.SUNO_COOKIES_RAW,
            "HF_TOKEN": config.HF_TOKEN,
        }
        config.ACESTEP_API_URL = "https://ace.example.test"
        config.ACESTEP_ENABLED = True
        config.ACESTEP_HF_ENABLED = False  # офлайн-тесты: ZeroGPU не трогаем
        config.VOCAL_WAIT_ENABLED = True
        config.SUNO_COOKIE = ""
        config.SUNO_COOKIES_RAW = ""
        config.HF_TOKEN = ""
        pipeline.reset_cooldowns()
        ace_hf._reset_space_cooldowns()
        self.plan = llm.fallback_plan("тест", "fun", "industrial", "male")

    async def asyncTearDown(self) -> None:
        await db.close_db()
        config.DB_PATH = self.old_db
        for k, v in self.old.items():
            setattr(config, k, v)
        pipeline.reset_cooldowns()
        ace_hf._reset_space_cooldowns()
        self.tmp.cleanup()

    async def test_ace_step_is_preferred(self) -> None:
        called = {"ace": 0, "local": 0}
        expected = SongResult(audio_bytes=b"MP3DATA", audio_ext="mp3", provider="ace-step")

        async def fake_ace(plan, cancel_check=None):
            called["ace"] += 1
            self.assertEqual(plan.style_key, "rammstein")
            return expected

        def fake_local(plan):
            called["local"] += 1
            return b"LOCAL", "mp3"

        with patch.object(pipeline.ace, "generate_ace", fake_ace), patch.object(
            pipeline.local_synth, "synthesize", fake_local
        ):
            result = await pipeline.generate_song(self.plan)
        self.assertEqual(result.provider, "ace-step")
        self.assertEqual(called, {"ace": 1, "local": 0})

    async def test_ace_error_cools_down_and_waits_for_vocal(self) -> None:
        called = {"ace": 0, "local": 0}

        async def failing_ace(plan, cancel_check=None):
            called["ace"] += 1
            raise ProviderError("ace: boom")

        def fake_local(plan):
            called["local"] += 1
            return b"LOCAL", "mp3"

        with patch.object(pipeline.ace, "generate_ace", failing_ace), patch.object(
            pipeline.local_synth, "synthesize", fake_local
        ):
            # Вокальные провайдеры настроены, но упали → не демо, а VocalRetry.
            with self.assertRaises(pipeline.VocalRetry) as ctx:
                await pipeline.generate_song(self.plan)
            self.assertGreater(ctx.exception.eta_seconds, 0)
            # Повторный вызов: ACE на cooldown, второй раз не дёргается.
            with self.assertRaises(pipeline.VocalRetry):
                await pipeline.generate_song(self.plan)
            # Форс-фолбэк (срок ожидания вышел) — отдаём локальный синтез.
            result = await pipeline.generate_song(self.plan, force_fallback=True)

        self.assertEqual(result.provider, "local-synth")
        self.assertEqual(called, {"ace": 1, "local": 1})

    async def test_no_providers_falls_back_to_local(self) -> None:
        config.ACESTEP_API_URL = ""
        called = {"ace": 0}

        async def fake_ace(plan, cancel_check=None):
            called["ace"] += 1
            return SongResult(audio_bytes=b"x", audio_ext="mp3", provider="ace-step")

        def fake_local(plan):
            return b"LOCAL", "mp3"

        with patch.object(pipeline.ace, "generate_ace", fake_ace), patch.object(
            pipeline.local_synth, "synthesize", fake_local
        ):
            result = await pipeline.generate_song(self.plan)
        self.assertEqual(result.provider, "local-synth")
        self.assertEqual(called["ace"], 0)

    async def test_provider_health_reports_states(self) -> None:
        health = pipeline.provider_health()
        self.assertEqual(health["ace-step"], "ready")
        self.assertEqual(health["suno"], "off")
        self.assertEqual(health["ace-hf"], "off")
        pipeline._set_cooldown("ace-step", 60)
        self.assertEqual(pipeline.provider_health()["ace-step"], "cooldown")

    async def test_ace_hf_level_runs_after_ace(self) -> None:
        config.ACESTEP_HF_ENABLED = True
        called = {"ace": 0, "ace_hf": 0}

        async def failing_ace(plan, cancel_check=None):
            called["ace"] += 1
            raise ProviderError("ace: boom")

        async def fake_ace_hf(plan, cancel_check=None):
            called["ace_hf"] += 1
            return SongResult(audio_bytes=b"HFDATA", audio_ext="mp3", provider="ace-hf")

        with patch.object(pipeline.ace, "generate_ace", failing_ace), patch.object(
            pipeline.ace_hf, "generate_ace_hf", fake_ace_hf
        ):
            first = await pipeline.generate_song(self.plan)
            second = await pipeline.generate_song(self.plan)
        self.assertEqual(first.provider, "ace-hf")
        self.assertEqual(second.provider, "ace-hf")
        self.assertEqual(called, {"ace": 1, "ace_hf": 2})

    async def test_ace_hf_quota_unavailable_waits(self) -> None:
        config.ACESTEP_HF_ENABLED = True
        config.ACESTEP_API_URL = ""
        called = {"ace_hf": 0}

        async def quota_ace_hf(plan, cancel_check=None):
            called["ace_hf"] += 1
            raise ProviderUnavailable("ace-hf: квота ZeroGPU исчерпана")

        with patch.object(pipeline.ace_hf, "generate_ace_hf", quota_ace_hf):
            with self.assertRaises(pipeline.VocalRetry) as ctx:
                await pipeline.generate_song(self.plan)
        self.assertEqual(called["ace_hf"], 1)
        # Фейк не выставил cooldown → ETA берётся из VOCAL_POLL_SECONDS.
        self.assertEqual(int(ctx.exception.eta_seconds), int(config.VOCAL_POLL_SECONDS))
        self.assertIn("квота", ctx.exception.reason)

    async def test_ace_hf_cooldown_gives_eta_and_health(self) -> None:
        config.ACESTEP_HF_ENABLED = True
        config.ACESTEP_API_URL = ""
        for space in config.ACESTEP_HF_SPACES:
            ace_hf._cooldown_space(space, 600)
        self.assertIn("cooldown", pipeline.provider_health()["ace-hf"])
        eta = await pipeline.vocal_wait_eta()
        self.assertGreater(eta, 500)
        self.assertLessEqual(eta, 600)

        async def should_not_call(plan, cancel_check=None):
            raise AssertionError("generate_ace_hf shouldn't be called while cooling")

        with patch.object(pipeline.ace_hf, "generate_ace_hf", should_not_call):
            with self.assertRaises(pipeline.VocalRetry) as ctx:
                await pipeline.generate_song(self.plan)
        self.assertGreater(ctx.exception.eta_seconds, 500)

    async def test_suno_auth_error_does_not_shorten_quota_eta(self) -> None:
        config.ACESTEP_HF_ENABLED = True
        config.ACESTEP_API_URL = ""
        for space in config.ACESTEP_HF_SPACES:
            ace_hf._cooldown_space(space, 30000)
        old_cookie = config.SUNO_COOKIE
        config.SUNO_COOKIE = "__client=dead"
        try:
            await db.sync_suno_accounts()

            async def auth_fail(**kwargs):  # noqa: ANN003
                raise ProviderError("suno: 401 no __client (auth)")

            with patch.object(pipeline.suno, "generate_via_pool", auth_fail):
                with self.assertRaises(pipeline.VocalRetry) as ctx:
                    await pipeline.generate_song(self.plan)
            # ETA — точный сброс квоты ZeroGPU (~30000с), а не 6ч cooldown Suno.
            self.assertGreater(ctx.exception.eta_seconds, 25000)
        finally:
            config.SUNO_COOKIE = old_cookie

    async def test_vocal_wait_eta_zero_when_ready(self) -> None:
        config.ACESTEP_HF_ENABLED = True
        config.ACESTEP_API_URL = ""
        ace_hf._reset_space_cooldowns()
        self.assertEqual(await pipeline.vocal_wait_eta(), 0.0)
        self.assertEqual(pipeline.provider_health()["ace-hf"], "ready")


if __name__ == "__main__":
    unittest.main()
