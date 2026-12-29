"""Оффлайн-тесты клиента полигонального видео (без сети)."""
from __future__ import annotations

import base64
import unittest

from songbot import config, video_poly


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

        def fake_render(space, token, audio_b64, style, seed, max_seconds, vertical, watermark):
            calls.update(
                space=space,
                style=style,
                vertical=vertical,
                watermark=watermark,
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
                b"mp3", style="rock", seed=5, watermark="@Bot", max_seconds=20.0
            )
            self.assertEqual(out, b"mp4-bytes")
            self.assertTrue(calls["vertical"])
            self.assertEqual(calls["watermark"], "@Bot")
            self.assertEqual(calls["space"], "MoleHistory/ace-step-jam-ru")

            config.POLY_VIDEO_VERTICAL = False
            await video_poly.make_poly_video(b"mp3", style="rock", seed=5, watermark="")
            self.assertFalse(calls["vertical"])
        finally:
            video_poly._render_sync = old_render
            config.ACESTEP_HF_SPACES = old_spaces
            config.POLY_VIDEO_SPACE = old_space
            config.POLY_VIDEO_VERTICAL = old_vert


if __name__ == "__main__":
    unittest.main()
