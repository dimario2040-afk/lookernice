"""Оффлайн-тесты движка стилей songbot.styles (без сети).

Запуск:  python -m unittest songbot.tests.test_styles -v
"""
from __future__ import annotations

import unittest

from songbot import styles


EXPECTED_PRESETS = {
    "rammstein",
    "serdyuchka",
    "pop",
    "rap",
    "rock",
    "metal",
    "chanson",
    "electronic",
    "folk",
    "disco",
    "lofi",
}

REQUIRED_FIELDS = (
    "label",
    "ace_caption",
    "negative",
    "bpm_min",
    "bpm_max",
    "bpm_default",
    "key_default",
    "vocal_default",
    "instructions_ru",
)


class PresetStructureTests(unittest.TestCase):
    def test_all_presets_present(self) -> None:
        self.assertEqual(set(styles.STYLE_PRESETS), EXPECTED_PRESETS)

    def test_preset_fields(self) -> None:
        for key in EXPECTED_PRESETS:
            with self.subTest(style=key):
                preset = styles.STYLE_PRESETS[key]
                for field in REQUIRED_FIELDS:
                    self.assertIn(field, preset, f"{key}: нет поля {field}")
                self.assertIsInstance(preset["label"], str)
                self.assertTrue(preset["label"].strip())
                self.assertIn(preset["vocal_default"], ("male", "female", "auto"))
                self.assertIsInstance(preset["bpm_min"], int)
                self.assertIsInstance(preset["bpm_max"], int)
                self.assertIsInstance(preset["bpm_default"], int)
                self.assertLessEqual(preset["bpm_min"], preset["bpm_default"])
                self.assertLessEqual(preset["bpm_default"], preset["bpm_max"])
                self.assertTrue(str(preset["negative"]).strip())
                self.assertTrue(str(preset["instructions_ru"]).strip())
                self.assertTrue(str(preset["key_default"]).strip())

    def test_ace_caption_length_and_words(self) -> None:
        for key in EXPECTED_PRESETS:
            with self.subTest(style=key):
                caption = styles.STYLE_PRESETS[key]["ace_caption"]
                self.assertIsInstance(caption, str)
                # Английский caption, без кириллицы.
                self.assertIsNone(
                    __import__("re").search(r"[А-Яа-яЁё]", caption),
                    f"{key}: в ace_caption попала кириллица",
                )
                words = caption.split()
                self.assertGreaterEqual(len(words), 15, f"{key}: слишком короткий caption")
                self.assertLessEqual(len(words), 35, f"{key}: слишком длинный caption")

    def test_rammstein_markers(self) -> None:
        caption = styles.STYLE_PRESETS["rammstein"]["ace_caption"].lower()
        for marker in (
            "industrial metal",
            "neue deutsche härte",
            "distorted guitars",
            "drums",
            "synth bass",
            "baritone",
            "130 bpm",
        ):
            self.assertIn(marker, caption)

    def test_serdyuchka_markers(self) -> None:
        caption = styles.STYLE_PRESETS["serdyuchka"]["ace_caption"].lower()
        for marker in (
            "pop-chanson",
            "brass",
            "accordion",
            "synth bass",
            "dance beat",
            "vocals",
            "125 bpm",
        ):
            self.assertIn(marker, caption)


class MappingTests(unittest.TestCase):
    def test_mood_to_en(self) -> None:
        for mood in ("fun", "sad", "angry", "epic", "absurd", "auto"):
            self.assertIn(mood, styles.mood_to_en)
            self.assertTrue(styles.mood_to_en[mood].strip())
        self.assertIn("cheerful", styles.mood_to_en["fun"])
        self.assertIn("angry", styles.mood_to_en["angry"])

    def test_vocal_to_en(self) -> None:
        for vocal in ("male", "female", "instrumental", "auto"):
            self.assertIn(vocal, styles.vocal_to_en)
            self.assertTrue(styles.vocal_to_en[vocal].strip())
        self.assertIn("female", styles.vocal_to_en["female"])
        self.assertIn("instrumental", styles.vocal_to_en["instrumental"])
        self.assertIn("no vocals", styles.vocal_to_en["instrumental"])

    def test_genre_to_style(self) -> None:
        self.assertEqual(styles.GENRE_TO_STYLE["auto"], "")
        self.assertEqual(styles.GENRE_TO_STYLE["industrial"], "rammstein")
        self.assertEqual(styles.GENRE_TO_STYLE["chansonpop"], "serdyuchka")
        self.assertEqual(styles.GENRE_TO_STYLE["metal"], "metal")
        self.assertEqual(styles.GENRE_TO_STYLE["chanson"], "chanson")
        for genre, style_key in styles.GENRE_TO_STYLE.items():
            if style_key:
                self.assertIn(style_key, styles.STYLE_PRESETS, genre)


class DetectStyleTests(unittest.TestCase):
    def test_rammstein_from_topic(self) -> None:
        self.assertEqual(styles.detect_style(topic="Песня в стиле Рамштайн"), "rammstein")
        self.assertEqual(styles.detect_style(topic="Rammstein vibe"), "rammstein")
        self.assertEqual(styles.detect_style(topic="индастриал про завод"), "rammstein")
        self.assertEqual(styles.detect_style(topic="металл-марш"), "rammstein")

    def test_serdyuchka_from_topic(self) -> None:
        self.assertEqual(styles.detect_style(topic="Верка Сердючка поёт про шаурму"), "serdyuchka")
        self.assertEqual(styles.detect_style(topic="Serduchka style"), "serdyuchka")
        self.assertEqual(styles.detect_style(topic="гоп-поп"), "serdyuchka")
        self.assertEqual(styles.detect_style(topic="поп-шансон"), "serdyuchka")

    def test_from_genre(self) -> None:
        self.assertEqual(styles.detect_style(genre="industrial"), "rammstein")
        self.assertEqual(styles.detect_style(genre="chansonpop"), "serdyuchka")
        self.assertEqual(styles.detect_style(genre="metal"), "metal")
        self.assertEqual(styles.detect_style(genre="chanson"), "chanson")
        self.assertEqual(styles.detect_style(genre="lofi"), "lofi")

    def test_genre_beats_topic(self) -> None:
        self.assertEqual(
            styles.detect_style(topic="про Рамштайн", genre="disco"),
            "disco",
        )

    def test_llm_style_priority(self) -> None:
        self.assertEqual(
            styles.detect_style(topic="про Рамштайн", genre="industrial", llm_style="lofi"),
            "lofi",
        )
        self.assertEqual(styles.detect_style(llm_style="rammstein"), "rammstein")
        # Невалидный llm_style игнорируется.
        self.assertEqual(styles.detect_style(genre="metal", llm_style="something"), "metal")

    def test_fallback_pop(self) -> None:
        self.assertEqual(styles.detect_style(), "pop")
        self.assertEqual(styles.detect_style(topic="кот съел пельмени"), "pop")
        self.assertEqual(styles.detect_style(genre="auto", topic=""), "pop")

    def test_other_topic_genres(self) -> None:
        self.assertEqual(styles.detect_style(topic="рэп про район"), "rap")
        self.assertEqual(styles.detect_style(topic="тяжёлый метал"), "metal")
        self.assertEqual(styles.detect_style(topic="рок-н-ролл"), "rock")
        self.assertEqual(styles.detect_style(topic="диско 80-х"), "disco")
        self.assertEqual(styles.detect_style(topic="lo-fi для учёбы"), "lofi")
        self.assertEqual(styles.detect_style(topic="русский фолк"), "folk")
        self.assertEqual(styles.detect_style(topic="электроника ночью"), "electronic")


class BuildCaptionTests(unittest.TestCase):
    def test_rammstein_caption(self) -> None:
        caption = styles.build_ace_caption(style_key="rammstein")
        self.assertIn("industrial metal", caption.lower())
        self.assertIn("Neue Deutsche Härte", caption)
        self.assertIn("130 bpm", caption)
        self.assertIn("russian lyrics", caption.lower())
        self.assertLessEqual(len(caption), 480)
        self.assertLessEqual(len(caption), 512)

    def test_serdyuchka_caption(self) -> None:
        caption = styles.build_ace_caption(style_key="serdyuchka", mood="fun")
        lower = caption.lower()
        self.assertIn("pop-chanson", lower)
        self.assertIn("accordion", lower)
        self.assertIn("dance beat", lower)
        self.assertIn("cheerful", lower)
        self.assertIn("russian lyrics", lower)
        self.assertLessEqual(len(caption), 480)

    def test_language_switch(self) -> None:
        ru = styles.build_ace_caption(style_key="pop", language="ru")
        en = styles.build_ace_caption(style_key="pop", language="en")
        de = styles.build_ace_caption(style_key="pop", language="de")
        self.assertIn("russian lyrics", ru.lower())
        self.assertIn("english lyrics", en.lower())
        self.assertNotIn("russian lyrics", en.lower())
        self.assertIn("german lyrics", de.lower())

    def test_bpm_override(self) -> None:
        caption = styles.build_ace_caption(style_key="rammstein", bpm=142)
        self.assertIn("142 bpm", caption)
        self.assertNotIn("130 bpm", caption)

    def test_vocal_override(self) -> None:
        caption = styles.build_ace_caption(style_key="pop", vocal="female")
        self.assertIn("female", caption.lower())
        instr = styles.build_ace_caption(style_key="pop", vocal="instrumental")
        self.assertIn("instrumental", instr.lower())
        self.assertIn("no vocals", instr.lower())
        self.assertNotIn("russian lyrics", instr.lower())

    def test_vocal_not_duplicated(self) -> None:
        caption = styles.build_ace_caption(style_key="rammstein", vocal="male")
        self.assertEqual(caption.lower().count("male"), 1)
        self.assertEqual(caption.lower().count("vocals"), 1)
        self.assertEqual(caption.lower().count("russian lyrics"), 1)

    def test_extra_and_no_word_duplication(self) -> None:
        caption = styles.build_ace_caption(
            style_key="metal",
            extra="russian lyrics, stadium crowd, stadium crowd",
        )
        lower = caption.lower()
        self.assertIn("stadium crowd", lower)
        self.assertEqual(lower.count("stadium"), 1)
        self.assertEqual(lower.count("russian lyrics"), 1)

    def test_caption_never_exceeds_limit(self) -> None:
        long_extra = ", ".join(f"unique tag number {i}" for i in range(60))
        caption = styles.build_ace_caption(style_key="disco", extra=long_extra)
        self.assertLessEqual(len(caption), 480)
        mismatched = styles.build_ace_caption(style_key="rock", mood="epic", vocal="male")
        self.assertLessEqual(len(mismatched), 480)

    def test_unknown_style_falls_back_to_pop(self) -> None:
        caption = styles.build_ace_caption(style_key="unknown-style")
        self.assertIn("pop", caption.lower())
        self.assertIn("russian lyrics", caption.lower())


class HintTests(unittest.TestCase):
    def test_hint_rammstein(self) -> None:
        hint = styles.style_hint_for_llm(genre="industrial")
        self.assertTrue(hint)
        self.assertEqual(hint, styles.STYLE_PRESETS["rammstein"]["instructions_ru"])
        self.assertIn("императив", hint.lower())

    def test_hint_serdyuchka(self) -> None:
        hint = styles.style_hint_for_llm(topic="Верка Сердючка")
        self.assertTrue(hint)
        self.assertIn("перечислен", hint.lower())

    def test_hint_pop_empty(self) -> None:
        self.assertEqual(styles.style_hint_for_llm(), "")
        self.assertEqual(styles.style_hint_for_llm(genre="auto"), "")
        self.assertEqual(styles.style_hint_for_llm(genre="pop"), "")


class BpmTests(unittest.TestCase):
    def test_defaults(self) -> None:
        self.assertEqual(styles.bpm_for_style("rammstein"), 130)
        self.assertEqual(styles.bpm_for_style("serdyuchka"), 125)
        self.assertEqual(styles.bpm_for_style("lofi"), 80)

    def test_range_and_determinism(self) -> None:
        for key in EXPECTED_PRESETS:
            preset = styles.STYLE_PRESETS[key]
            low = styles.bpm_for_style(key, 0.0)
            mid = styles.bpm_for_style(key, 0.5)
            high = styles.bpm_for_style(key, 1.0)
            self.assertEqual(low, preset["bpm_min"])
            self.assertEqual(high, preset["bpm_max"])
            self.assertGreaterEqual(mid, preset["bpm_min"])
            self.assertLessEqual(mid, preset["bpm_max"])
            self.assertEqual(styles.bpm_for_style(key, 0.37), styles.bpm_for_style(key, 0.37))

    def test_out_of_range_and_unknown(self) -> None:
        self.assertEqual(styles.bpm_for_style("rammstein", -5.0), 110)
        self.assertEqual(styles.bpm_for_style("rammstein", 5.0), 150)
        self.assertEqual(styles.bpm_for_style("nope"), styles.STYLE_PRESETS["pop"]["bpm_default"])


class ClampTests(unittest.TestCase):
    def test_short_unchanged_and_whitespace(self) -> None:
        self.assertEqual(styles.clamp_caption("  a   b  "), "a b")
        self.assertEqual(styles.clamp_caption("short caption", 512), "short caption")

    def test_long_clamped(self) -> None:
        text = ", ".join(f"tag{i}" for i in range(200))
        clamped = styles.clamp_caption(text, 512)
        self.assertLessEqual(len(clamped), 512)
        self.assertFalse(clamped.endswith(","))
        self.assertTrue(clamped)

    def test_custom_limit(self) -> None:
        text = "alpha, beta, gamma, delta, epsilon"
        clamped = styles.clamp_caption(text, 20)
        self.assertLessEqual(len(clamped), 20)
        self.assertEqual(styles.clamp_caption("", 10), "")
        self.assertEqual(styles.clamp_caption("hello", 0), "")


if __name__ == "__main__":
    unittest.main()
