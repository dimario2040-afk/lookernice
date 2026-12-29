"""Тесты «живых» реакций на НЕУЮТНОЕ и авто-разбора темы."""
from __future__ import annotations

import unittest

from songbot import banter
from songbot import bot as songbot_bot


class BanterTests(unittest.TestCase):
    def setUp(self) -> None:
        banter.reset_state()

    def test_uneasy_detection(self) -> None:
        self.assertTrue(banter.is_uneasy("мне стало неуютно от этого"))
        self.assertTrue(banter.is_uneasy("это просто кринж"))
        self.assertTrue(banter.is_uneasy("русский рэп про говно"))
        self.assertFalse(banter.is_uneasy("сделай песню про лето"))
        self.assertFalse(banter.is_uneasy(""))

    def test_should_react_cooldown_and_probability(self) -> None:
        text = "испанский стыд какой-то"
        self.assertFalse(banter.should_react(text, chat_id=1, roll=0.99))
        self.assertTrue(banter.should_react(text, chat_id=1, roll=0.0))
        # Второй раз в том же чате сразу — cooldown.
        self.assertFalse(banter.should_react(text, chat_id=1, roll=0.0))
        # Другой чат — можно.
        self.assertTrue(banter.should_react(text, chat_id=2, roll=0.0))
        # Неуютное с прямым обращением — высокий шанс.
        self.assertTrue(banter.should_react("кринж", chat_id=3, roll=0.8, directly_addressed=True))

    def test_quips_non_empty(self) -> None:
        self.assertGreaterEqual(len(banter.BANTER_QUIPS), 10)
        for q in banter.BANTER_QUIPS:
            self.assertTrue(q.strip())


class InferParamsTests(unittest.TestCase):
    def test_rap_govno(self) -> None:
        p = songbot_bot._infer_song_params("русский рэп про говно")
        self.assertEqual(p["genre"], "rap")
        self.assertEqual(p["mood"], "absurd")

    def test_rammstein(self) -> None:
        p = songbot_bot._infer_song_params("Рамштайн про соседа с перфоратором")
        self.assertEqual(p["genre"], "industrial")
        self.assertEqual(p["mood"], "angry")

    def test_serdyuchka_female(self) -> None:
        p = songbot_bot._infer_song_params("Сердючка поёт про рынок, женский вокал")
        self.assertEqual(p["genre"], "chansonpop")
        self.assertEqual(p["vocal"], "female")

    def test_instrumental(self) -> None:
        p = songbot_bot._infer_song_params("тревожный инструментал для фильма")
        self.assertEqual(p["vocal"], "instrumental")
        self.assertEqual(p["mood"], "auto")


if __name__ == "__main__":
    unittest.main()
