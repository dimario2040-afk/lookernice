"""Тесты роутера pipeline: ACE-Step первым, cooldown и фолбэк на local-synth."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from songbot import config, db, llm, pipeline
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
            "SUNO_COOKIE": config.SUNO_COOKIE,
            "SUNO_COOKIES_RAW": config.SUNO_COOKIES_RAW,
            "HF_TOKEN": config.HF_TOKEN,
        }
        config.ACESTEP_API_URL = "https://ace.example.test"
        config.ACESTEP_ENABLED = True
        config.ACESTEP_HF_ENABLED = False  # офлайн-тесты: ZeroGPU не трогаем
        config.SUNO_COOKIE = ""
        config.SUNO_COOKIES_RAW = ""
        config.HF_TOKEN = ""
        pipeline.reset_cooldowns()
        self.plan = llm.fallback_plan("тест", "fun", "industrial", "male")

    async def asyncTearDown(self) -> None:
        await db.close_db()
        config.DB_PATH = self.old_db
        for k, v in self.old.items():
            setattr(config, k, v)
        pipeline.reset_cooldowns()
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

    async def test_ace_error_falls_back_and_cools_down(self) -> None:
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
            first = await pipeline.generate_song(self.plan)
            second = await pipeline.generate_song(self.plan)
        self.assertEqual(first.provider, "local-synth")
        self.assertEqual(second.provider, "local-synth")
        self.assertEqual(called["ace"], 1, "после ошибки ACE должен уйти в cooldown")
        self.assertEqual(called["local"], 2)

    async def test_no_ace_url_skips_provider(self) -> None:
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
        pipeline._set_cooldown("ace-step", 60)
        self.assertEqual(pipeline.provider_health()["ace-step"], "cooldown")


    async def test_ace_hf_level_runs_after_ace_and_cools_down(self) -> None:
        config.ACESTEP_HF_ENABLED = True
        called = {"ace": 0, "ace_hf": 0, "local": 0}
        expected = SongResult(audio_bytes=b"HFDATA", audio_ext="mp3", provider="ace-hf")

        async def failing_ace(plan, cancel_check=None):
            called["ace"] += 1
            raise ProviderError("ace: boom")

        async def fake_ace_hf(plan, cancel_check=None):
            called["ace_hf"] += 1
            return expected

        def fake_local(plan):
            called["local"] += 1
            return b"LOCAL", "mp3"

        with patch.object(pipeline.ace, "generate_ace", failing_ace), patch.object(
            pipeline.ace_hf, "generate_ace_hf", fake_ace_hf
        ), patch.object(pipeline.local_synth, "synthesize", fake_local):
            first = await pipeline.generate_song(self.plan)
            second = await pipeline.generate_song(self.plan)
        self.assertEqual(first.provider, "ace-hf")
        self.assertEqual(second.provider, "ace-hf")
        self.assertEqual(called, {"ace": 1, "ace_hf": 2, "local": 0})

    async def test_ace_hf_quota_unavailable_sends_below(self) -> None:
        config.ACESTEP_HF_ENABLED = True
        called = {"ace_hf": 0, "local": 0}

        async def failing_ace_hf(plan, cancel_check=None):
            called["ace_hf"] += 1
            raise ProviderUnavailable("ace-hf: квота ZeroGPU исчерпана")

        def fake_local(plan):
            called["local"] += 1
            return b"LOCAL", "mp3"

        with patch.object(pipeline.ace, "generate_ace", _ace_disabled), patch.object(
            pipeline.ace_hf, "generate_ace_hf", failing_ace_hf
        ), patch.object(pipeline.local_synth, "synthesize", fake_local):
            first = await pipeline.generate_song(self.plan)
            second = await pipeline.generate_song(self.plan)
        self.assertEqual(first.provider, "local-synth")
        self.assertEqual(called, {"ace_hf": 1, "local": 2})
        self.assertEqual(pipeline.provider_health()["ace-hf"], "cooldown")


async def _ace_disabled(plan, cancel_check=None):  # pragma: no cover - helper
    raise ProviderError("ace: off")


if __name__ == "__main__":
    unittest.main()
