"""Живой тест ACE-Step через провайдер songbot (Modal CPU): Рамштайн и Сердючка.

Запуск: python songbot/scripts/test_ace_live.py [rammstein|serdyuchka]
"""
from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from songbot import llm, styles  # noqa: E402
from songbot.providers import ace  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

SAMPLES = {
    "rammstein": {
        "title": "Рамштайн на даче",
        "topic": "сосед включает перфоратор в шесть утра",
        "mood": "angry",
        "genre": "industrial",
        "bpm": 128,
        "key": "D minor",
        "duration": 60.0,
        "lyrics": (
            "[Куплет 1]\n"
            "Шесть утра, стена дрожит,\n"
            "Бетон поёт, стекло звенит,\n"
            "Сосед встаёт, в руках металл,\n"
            "Он этот дом давно достал.\n\n"
            "[Припев]\n"
            "Дрожи, стена! Гуди, бетон!\n"
            "Перфоратор — это звон!\n"
            "Дрожи, стена! Гуди, бетон!\n"
            "Мы поднимаем этот дом!\n"
        ),
    },
    "serdyuchka": {
        "title": "Сердючка на рынке",
        "topic": "поход на рынок за помидорами",
        "mood": "fun",
        "genre": "chansonpop",
        "bpm": 125,
        "key": "A minor",
        "duration": 60.0,
        "lyrics": (
            "[Куплет 1]\n"
            "Я на рынок выхожу, кошелёк в руке держу,\n"
            "Помидоры, огурцы — молодцы и храбрецы,\n"
            "Тётя Валя у прилавка улыбается мне сладко,\n"
            "Всё свежайшее бери, только деньги не сори!\n\n"
            "[Припев]\n"
            "Ах, помидоры, огурцы,\n"
            "Мы ребята-молодцы!\n"
            "Раз, два, три — и в пакет,\n"
            "Лучше рынка в мире нет!\n"
        ),
    },
}


async def main() -> None:
    style_key = (sys.argv[1] if len(sys.argv) > 1 else "rammstein").lower()
    s = SAMPLES.get(style_key, SAMPLES["rammstein"])
    plan = llm.SongPlan(
        title=s["title"],
        style=styles.build_ace_caption(
            style_key=style_key,
            mood=s["mood"],
            vocal="male",
            language="ru",
            bpm=s["bpm"],
        ),
        lyrics=s["lyrics"],
        preset="metal" if style_key == "rammstein" else "chanson",
        bpm=s["bpm"],
        key=s["key"],
        instrumental=False,
        source="test",
        ace_caption=styles.build_ace_caption(
            style_key=style_key,
            mood=s["mood"],
            vocal="male",
            language="ru",
            bpm=s["bpm"],
        ),
        language="ru",
        duration=s["duration"],
        style_key=style_key,
    )
    print("caption:", plan.ace_caption)
    print("duration:", plan.duration, "bpm:", plan.bpm, "key:", plan.key)
    t0 = time.time()
    result = await ace.generate_ace(plan)
    dt = time.time() - t0
    out_dir = ROOT / "songbot" / "test_output"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{style_key}_test.mp3"
    out.write_bytes(result.audio_bytes)
    print(f"OK provider={result.provider} bytes={len(result.audio_bytes)} time={dt:.1f}s file={out}")


if __name__ == "__main__":
    asyncio.run(main())
