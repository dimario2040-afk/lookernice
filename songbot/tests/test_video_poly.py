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


if __name__ == "__main__":
    unittest.main()
