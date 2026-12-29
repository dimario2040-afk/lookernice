"""Оффлайн-тесты ACE-HF провайдера (ZeroGPU Space'ы, мок gradio_client, без сети).

Запуск:  python -m unittest songbot.tests.test_ace_hf_provider -v
"""
from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path

from songbot import config, llm
from songbot.providers import ace_hf
from songbot.providers.base import (
    ProviderError,
    ProviderUnavailable,
    TaskCancelled,
)

_MISSING = object()

_ACE_HF_DEFAULTS = {
    "ACESTEP_HF_ENABLED": True,
    "ACESTEP_HF_SPACES": ["space/one", "space/two"],
    "ACESTEP_HF_MODEL": "acestep-v15-xl-turbo",
    "ACESTEP_HF_TOKEN": "hf_test_token",
    "ACESTEP_HF_TIMEOUT": 30.0,
    "ACESTEP_HF_COOLDOWN": 1800,
    "ACESTEP_HF_QUOTA_COOLDOWN": 3600,
    "ACESTEP_STEPS": 8,
    "HF_TOKEN": "",
}

_MP3_BYTES = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x01" * 128


def _make_result(audio_path: str | None, status: str = "✅ Done") -> list[object]:
    """Выход /generation_wrapper: 38 элементов, аудио в 0..7, статус в 10."""
    result: list[object] = [None] * 38
    if audio_path:
        result[0] = audio_path
    result[10] = status
    return result


class FakePredictor:
    def __init__(self, result=None, exc: Exception | None = None) -> None:
        self.result = result
        self.exc = exc
        self.calls: list[tuple] = []

    def predict(self, *args, **kwargs):  # noqa: ANN002, ANN003
        self.calls.append((args, kwargs))
        if self.exc is not None:
            raise self.exc
        return self.result


class FakeClient:
    def __init__(self, predictor: FakePredictor, token: str | None) -> None:
        self.predictor = predictor
        self.token = token

    def predict(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return self.predictor.predict(*args, **kwargs)


class FakeClientFactory:
    """Подменяет ace_hf._GradioClient: dict space -> (result, exc)."""

    def __init__(self, plan: dict[str, tuple]) -> None:
        self.plan = plan
        self.created: list[tuple[str, str | None]] = []
        self.predictors: list[FakePredictor] = []

    def __call__(self, space: str, token: str | None = None, verbose: bool = False):
        self.verbose = verbose
        self.created.append((space, token))
        result, exc = self.plan[space]
        predictor = FakePredictor(result=result, exc=exc)
        self.predictors.append(predictor)
        return FakeClient(predictor, token)


class AceHfProviderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._saved: dict[str, object] = {}
        for name, value in _ACE_HF_DEFAULTS.items():
            self._saved[name] = getattr(config, name, _MISSING)
            setattr(config, name, value)

        self._old_client_src = getattr(ace_hf, "_GradioClient", _MISSING)
        ace_hf._GradioClient = None  # на время setUp — выставит каждый тест

        self.tmp = tempfile.TemporaryDirectory()
        self.audio_path = str(Path(self.tmp.name) / "song.mp3")
        Path(self.audio_path).write_bytes(_MP3_BYTES)

    async def asyncTearDown(self) -> None:
        if self._old_client_src is _MISSING:
            delattr(ace_hf, "_GradioClient")
        else:
            ace_hf._GradioClient = self._old_client_src
        for name, value in self._saved.items():
            if value is _MISSING:
                if hasattr(config, name):
                    delattr(config, name)
            else:
                setattr(config, name, value)
        ace_hf._reset_space_cooldowns()
        self.tmp.cleanup()

    def _install(self, plan: dict[str, tuple]) -> FakeClientFactory:
        factory = FakeClientFactory(plan)
        ace_hf._GradioClient = factory
        ace_hf._reset_space_cooldowns()
        return factory

    def _plan(
        self,
        *,
        instrumental: bool = False,
        ace_caption: str = "industrial metal, male baritone vocal",
        duration: float = 130.0,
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
        setattr(plan, "ace_caption", ace_caption)
        setattr(plan, "language", "ru")
        setattr(plan, "duration", duration)
        return plan

    async def test_disabled_raises_unavailable(self) -> None:
        config.ACESTEP_HF_ENABLED = False
        with self.assertRaises(ProviderUnavailable):
            await ace_hf.generate_ace_hf(self._plan())

    async def test_success_first_space(self) -> None:
        factory = self._install(
            {
                "space/one": (_make_result(self.audio_path), None),
                "space/two": (_make_result(self.audio_path), None),
            }
        )
        result = await ace_hf.generate_ace_hf(self._plan())
        self.assertEqual(result.provider, "ace-hf")
        self.assertEqual(result.audio_bytes, _MP3_BYTES)
        self.assertEqual(result.audio_ext, "mp3")
        # Обращались только к первому Space, токен передан.
        self.assertEqual(factory.created, [("space/one", "hf_test_token")])

        # Контракт аргументов /generation_wrapper (49 штук, порядок как в UI).
        built = ace_hf._build_args(self._plan())
        self.assertEqual(len(built), 49)
        self.assertEqual(built[0], "acestep-v15-xl-turbo")
        self.assertEqual(built[1], "custom")
        self.assertEqual(built[4], "industrial metal, male baritone vocal")
        self.assertEqual(built[5], "[Куплет 1]\nМяу")
        self.assertEqual(built[6], 128)
        self.assertEqual(built[7], "A minor")
        self.assertEqual(built[9], "ru")
        self.assertIs(built[32], False)  # thinking: LM-планировщик Space выключен
        self.assertEqual(built[15], 130.0)  # duration
        self.assertEqual(built[16], 1)  # batch size

    async def test_instrumental_lyrics_marker(self) -> None:
        built = ace_hf._build_args(self._plan(instrumental=True))
        self.assertEqual(built[5], "[Instrumental]")

    async def test_broken_space_falls_to_second(self) -> None:
        factory = self._install(
            {
                "space/one": (
                    _make_result(None, status="❌ Model not fully initialized. Missing components"),
                    None,
                ),
                "space/two": (_make_result(self.audio_path), None),
            }
        )
        result = await ace_hf.generate_ace_hf(self._plan())
        self.assertEqual(result.provider, "ace-hf")
        self.assertEqual(result.audio_bytes, _MP3_BYTES)
        self.assertEqual([s for s, _ in factory.created], ["space/one", "space/two"])
        # Сломанный Space ушёл на длинный cooldown (6ч).
        self.assertGreater(ace_hf.spaces_health()["space/one"], 5 * 3600)
        self.assertEqual(ace_hf.spaces_health()["space/two"], 0)

    async def test_quota_exhaustion_cooldowns_all(self) -> None:
        quota_msg = (
            "You have exceeded your ZeroGPU quota (180s requested vs. 178s left). "
            "Try again in 23:41:34. Authenticate with a Hugging Face token"
        )
        factory = self._install(
            {
                "space/one": (None, Exception(quota_msg)),
                "space/two": (None, Exception(quota_msg)),
            }
        )
        with self.assertRaises(ProviderUnavailable) as ctx:
            await ace_hf.generate_ace_hf(self._plan())
        self.assertIn("квота", str(ctx.exception))
        # Только один Space опрошен: квота общая, дальше нет смысла.
        self.assertEqual([s for s, _ in factory.created], ["space/one"])
        # Оба Space на cooldown до сброса квоты (~23ч41м+60с).
        health = ace_hf.spaces_health()
        self.assertGreater(health["space/one"], 20 * 3600)
        self.assertGreater(health["space/two"], 20 * 3600)
        # Повторный вызов сразу уходит в ProviderUnavailable без сети.
        with self.assertRaises(ProviderUnavailable) as ctx2:
            await ace_hf.generate_ace_hf(self._plan())
        self.assertIn("cooldown", str(ctx2.exception))

    async def test_all_spaces_fail_provider_error(self) -> None:
        factory = self._install(
            {
                "space/one": (None, Exception("Connection error")),
                "space/two": (None, Exception("500 Internal")),
            }
        )
        with self.assertRaises(ProviderError) as ctx:
            await ace_hf.generate_ace_hf(self._plan())
        self.assertIn("space/one", str(ctx.exception))
        self.assertIn("space/two", str(ctx.exception))
        self.assertEqual(len(factory.created), 2)

    async def test_cancel_before_start(self) -> None:
        self._install({"space/one": (_make_result(self.audio_path), None)})

        async def cancelled() -> bool:
            return True

        with self.assertRaises(TaskCancelled):
            await ace_hf.generate_ace_hf(self._plan(), cancel_check=cancelled)

    async def test_no_gradio_client_unavailable(self) -> None:
        ace_hf._GradioClient = None
        with self.assertRaises(ProviderUnavailable):
            await ace_hf.generate_ace_hf(self._plan())

    async def test_spaces_health_shape(self) -> None:
        self._install({"space/one": (_make_result(self.audio_path), None)})
        health = ace_hf.spaces_health()
        self.assertEqual(set(health), {"space/one", "space/two"})
        self.assertEqual(health["space/one"], 0)

    async def test_next_attempt_in(self) -> None:
        ace_hf._reset_space_cooldowns()
        self.assertEqual(ace_hf.next_attempt_in(), 0.0)
        ace_hf._cooldown_space("space/one", 120)
        self.assertEqual(ace_hf.next_attempt_in(), 0.0, "второй Space ещё жив")
        ace_hf._cooldown_space("space/two", 300)
        eta = ace_hf.next_attempt_in()
        self.assertGreater(eta, 100)
        self.assertLessEqual(eta, 120)

    def test_split_space_protocols(self) -> None:
        self.assertEqual(ace_hf._split_space("a/b"), ("a/b", "playground"))
        self.assertEqual(ace_hf._split_space("a/b#jam"), ("a/b", "jam"))
        self.assertEqual(ace_hf._split_space(" a/b#JAM "), ("a/b", "jam"))

    async def test_jam_protocol_success(self) -> None:
        config.ACESTEP_HF_SPACES = ["space/jam#jam"]
        wav = b"RIFF\x00\x00\x00\x00WAVE" + b"\x02" * 32
        payload = "data:audio/wav;base64," + base64.b64encode(wav).decode()
        factory = self._install({"space/jam": (payload, None)})

        result = await ace_hf.generate_ace_hf(self._plan(duration=130.0))

        self.assertEqual(result.provider, "ace-hf")
        self.assertEqual(result.audio_ext, "wav")
        self.assertEqual(result.audio_bytes, wav)
        self.assertEqual(factory.created, [("space/jam", "hf_test_token")])
        args, kwargs = factory.predictors[0].calls[0]
        self.assertEqual(args, ())
        self.assertEqual(kwargs["api_name"], "/generate")
        self.assertEqual(kwargs["prompt"], "industrial metal, male baritone vocal")
        self.assertEqual(kwargs["lyrics"], "[Куплет 1]\nМяу")
        self.assertEqual(kwargs["audio_duration"], 130.0)
        self.assertEqual(kwargs["infer_step"], 8)
        self.assertNotIn("hf_token", kwargs)

    async def test_jam_bad_result_is_provider_error(self) -> None:
        config.ACESTEP_HF_SPACES = ["space/jam#jam"]
        self._install({"space/jam": ("not an audio payload", None)})
        with self.assertRaises(ProviderError):
            await ace_hf.generate_ace_hf(self._plan())


if __name__ == "__main__":
    unittest.main()
