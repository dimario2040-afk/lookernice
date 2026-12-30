"""Оффлайн-тесты клиента полигонального видео (без сети)."""
from __future__ import annotations

import base64
import unittest

from songbot import config, mastering, video_poly


class VideoPolyTests(unittest.TestCase):
    def test_extract_mp4_valid_data_url(self) -> None:
        raw = b"\x00\x00\x00\x18ftypisom" + b"\x01" * 32
        res = "data:video/mp4;base64," + base64.b64encode(raw).decode()
        self.assertEqual(video_poly._extract_mp4(res), raw)

    def test_extract_mp4_rejects_garbage(self) -> None:
        with self.assertRaises(ValueError):
            video_poly._extract_mp4("not a video")
        with self.assertRaises(ValueError):
            video_poly._extract_mp4("data:video/mp4;base64,")
        with self.assertRaises(ValueError):
            video_poly._extract_mp4(None)

    def test_video_space_selection(self) -> None:
        old_spaces = config.ACESTEP_HF_SPACES
        old_explicit = getattr(config, "POLY_VIDEO_SPACE", "")
        try:
            config.POLY_VIDEO_SPACE = ""
            config.ACESTEP_HF_SPACES = [
                "ACE-Music/Ace-Step-v1.5",
                "MoleHistory/ace-step-jam-ru#jam",
            ]
            self.assertEqual(video_poly._video_space(), "MoleHistory/ace-step-jam-ru")
            config.POLY_VIDEO_SPACE = "explicit/space"
            self.assertEqual(video_poly._video_space(), "explicit/space")
            config.POLY_VIDEO_SPACE = ""
            config.ACESTEP_HF_SPACES = ["only/playground"]
            self.assertEqual(video_poly._video_space(), "")
        finally:
            config.ACESTEP_HF_SPACES = old_spaces
            config.POLY_VIDEO_SPACE = old_explicit


class VideoVerticalTests(unittest.IsolatedAsyncioTestCase):
    async def test_make_poly_video_passes_vertical_and_watermark(self) -> None:
        calls: dict = {}

        def fake_render(space, token, audio_b64, style, seed, max_seconds, vertical, watermark, hook=""):
            calls.update(
                space=space,
                style=style,
                vertical=vertical,
                watermark=watermark,
                hook=hook,
                max_seconds=max_seconds,
            )
            return b"mp4-bytes"

        old_render = video_poly._render_sync
        old_spaces = config.ACESTEP_HF_SPACES
        old_space = getattr(config, "POLY_VIDEO_SPACE", "")
        old_vert = getattr(config, "POLY_VIDEO_VERTICAL", True)
        try:
            video_poly._render_sync = fake_render
            config.POLY_VIDEO_SPACE = ""
            config.ACESTEP_HF_SPACES = ["MoleHistory/ace-step-jam-ru#jam"]
            config.POLY_VIDEO_VERTICAL = True
            out = await video_poly.make_poly_video(
                b"mp3",
                style="rock",
                seed=5,
                watermark="@Bot",
                hook="Думсдэй уже близко",
                max_seconds=20.0,
            )
            self.assertEqual(out, b"mp4-bytes")
            self.assertTrue(calls["vertical"])
            self.assertEqual(calls["watermark"], "@Bot")
            self.assertEqual(calls["hook"], "Думсдэй уже близко")
            self.assertEqual(calls["space"], "MoleHistory/ace-step-jam-ru")

            config.POLY_VIDEO_VERTICAL = False
            await video_poly.make_poly_video(b"mp3", style="rock", seed=5, watermark="")
            self.assertFalse(calls["vertical"])
        finally:
            video_poly._render_sync = old_render
            config.ACESTEP_HF_SPACES = old_spaces
            config.POLY_VIDEO_SPACE = old_space
            config.POLY_VIDEO_VERTICAL = old_vert


class MasteringTests(unittest.IsolatedAsyncioTestCase):
    def test_extract_mp3_valid_and_bad(self) -> None:
        raw = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x01" * 32
        res = "data:audio/mpeg;base64," + base64.b64encode(raw).decode()
        self.assertEqual(mastering._extract_mp3(res), raw)
        with self.assertRaises(ValueError):
            mastering._extract_mp3("not audio")
        with self.assertRaises(ValueError):
            mastering._extract_mp3("data:audio/mpeg;base64,")

    async def test_master_audio_calls_space_and_returns_bytes(self) -> None:
        old_enabled = config.MASTERING_ENABLED
        old_sync = mastering._master_sync
        old_space = mastering._video_space
        calls: dict = {}

        def fake_sync(space: str, token: str, audio_b64: str, bitrate: int) -> bytes:
            calls.update(space=space, bitrate=bitrate, audio_b64=audio_b64)
            return b"ID3mastered"

        mastering._master_sync = fake_sync  # type: ignore[assignment]
        mastering._video_space = lambda: "space/x"  # type: ignore[assignment]
        config.MASTERING_ENABLED = True
        try:
            out = await mastering.master_audio(b"mp3bytes", bitrate=256, timeout=5.0)
            self.assertEqual(out, b"ID3mastered")
            self.assertEqual(calls["space"], "space/x")
            self.assertEqual(calls["bitrate"], 256)
            self.assertEqual(base64.b64decode(calls["audio_b64"]), b"mp3bytes")
        finally:
            config.MASTERING_ENABLED = old_enabled
            mastering._master_sync = old_sync  # type: ignore[assignment]
            mastering._video_space = old_space  # type: ignore[assignment]

    async def test_master_audio_disabled_returns_none(self) -> None:
        old_enabled = config.MASTERING_ENABLED
        config.MASTERING_ENABLED = False
        try:
            self.assertIsNone(await mastering.master_audio(b"mp3bytes"))
        finally:
            config.MASTERING_ENABLED = old_enabled

    async def test_master_audio_failure_returns_none(self) -> None:
        old_enabled = config.MASTERING_ENABLED
        old_sync = mastering._master_sync
        old_space = mastering._video_space

        def boom(*_a, **_kw):
            raise RuntimeError("space down")

        mastering._master_sync = boom  # type: ignore[assignment]
        mastering._video_space = lambda: "space/x"  # type: ignore[assignment]
        config.MASTERING_ENABLED = True
        try:
            self.assertIsNone(await mastering.master_audio(b"mp3bytes", timeout=2.0))
        finally:
            config.MASTERING_ENABLED = old_enabled
            mastering._master_sync = old_sync  # type: ignore[assignment]
            mastering._video_space = old_space  # type: ignore[assignment]


if __name__ == "__main__":
    unittest.main()
