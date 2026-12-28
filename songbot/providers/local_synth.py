"""Локальный процедурный синтезатор песни (последний уровень водопада).

Чистый numpy, без внешних сервисов и GPU: строит аранжировку по жанру/настроению
(BPM, тональность из плана LLM), синтезирует барабаны, бас, аккорды, мелодию,
сводит, добавляет эхо и кодирует в MP3 (lameenc) или WAV. Звучит как lo-fi
демо/чиптюн — зато работает всегда и бесплатно.
"""
from __future__ import annotations

import hashlib
import logging
import math
import random
import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from .. import config
from ..audio_utils import pcm16_to_mp3, pcm16_to_wav
from ..llm import SongPlan

log = logging.getLogger("songbot.synth")

NOTE_PC = {"C": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3, "E": 4, "F": 5,
           "F#": 6, "GB": 6, "G": 7, "G#": 8, "AB": 8, "A": 9, "A#": 10, "BB": 10, "B": 11}

MINOR = [0, 2, 3, 5, 7, 8, 10]
MAJOR = [0, 2, 4, 5, 7, 9, 11]

# Настройки жанровых пресетов.
PRESET_CFG: dict[str, dict[str, Any]] = {
    "pop": dict(
        bpm=112, minor=True, prog_m=[0, 5, 2, 6], prog_M=[0, 4, 5, 3],
        kick=[0, 8, 10], snare=[4, 12], hat=[0, 2, 4, 6, 8, 10, 12, 14],
        clap=[], ohat=[], bass="8th", chords="pad", lead="saw", arp=0,
        drums_g=0.9, bass_g=0.75, chords_g=0.45, lead_g=0.5, arp_g=0.0, swing=0.0,
    ),
    "rock": dict(
        bpm=132, minor=True, prog_m=[0, 5, 2, 6], prog_M=[0, 4, 5, 3],
        kick=[0, 6, 8, 11], snare=[4, 12], hat=[0, 2, 4, 6, 8, 10, 12, 14],
        clap=[], ohat=[14], bass="8th", chords="power", lead="saw", arp=0,
        drums_g=1.0, bass_g=0.8, chords_g=0.5, lead_g=0.55, arp_g=0.0, swing=0.0,
    ),
    "metal": dict(
        bpm=150, minor=True, prog_m=[0, 5, 3, 6], prog_M=[0, 4, 5, 3],
        kick=[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
        snare=[4, 12], hat=[0, 2, 4, 6, 8, 10, 12, 14], clap=[], ohat=[],
        bass="16th", chords="power", lead="saw", arp=0,
        drums_g=1.0, bass_g=0.8, chords_g=0.5, lead_g=0.55, arp_g=0.0, swing=0.0,
    ),
    "rap": dict(
        bpm=140, minor=True, prog_m=[0, 5, 3, 4], prog_M=[0, 4, 5, 3],
        kick=[0, 7, 8, 14], snare=[4, 12], hat=[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
        clap=[12], ohat=[], bass="808", chords="pad", lead="bell", arp=0,
        drums_g=0.85, bass_g=0.85, chords_g=0.35, lead_g=0.35, arp_g=0.0, swing=0.0,
    ),
    "chanson": dict(
        bpm=100, minor=True, prog_m=[0, 5, 3, 4], prog_M=[0, 4, 5, 3],
        kick=[0, 8], snare=[4, 12], hat=[0, 2, 4, 6, 8, 10, 12, 14],
        clap=[], ohat=[], bass="whole", chords="pluck", lead="flute", arp=8,
        drums_g=0.55, bass_g=0.65, chords_g=0.45, lead_g=0.45, arp_g=0.22, swing=0.03,
    ),
    "electronic": dict(
        bpm=120, minor=True, prog_m=[0, 5, 2, 6], prog_M=[0, 4, 5, 3],
        kick=[0, 4, 8, 12], snare=[], hat=[2, 6, 10, 14], clap=[4, 12],
        ohat=[2, 6, 10, 14], bass="8th", chords="pad", lead="saw", arp=16,
        drums_g=0.95, bass_g=0.75, chords_g=0.4, lead_g=0.4, arp_g=0.28, swing=0.0,
    ),
    "folk": dict(
        bpm=96, minor=True, prog_m=[0, 5, 2, 6], prog_M=[0, 4, 5, 3],
        kick=[0, 8], snare=[], hat=[0, 2, 4, 6, 8, 10, 12, 14],
        clap=[4, 12], ohat=[], bass="half", chords="pluck", lead="flute", arp=8,
        drums_g=0.5, bass_g=0.6, chords_g=0.45, lead_g=0.45, arp_g=0.3, swing=0.0,
    ),
    "disco": dict(
        bpm=122, minor=True, prog_m=[0, 5, 2, 6], prog_M=[0, 4, 5, 3],
        kick=[0, 4, 8, 12], snare=[], hat=[0, 2, 4, 6, 8, 10, 12, 14], clap=[4, 12],
        ohat=[2, 6, 10, 14], bass="funk", chords="strings", lead="saw", arp=16,
        drums_g=0.9, bass_g=0.8, chords_g=0.4, lead_g=0.42, arp_g=0.25, swing=0.0,
    ),
    "lofi": dict(
        bpm=82, minor=True, prog_m=[0, 5, 2, 6], prog_M=[0, 4, 5, 3],
        kick=[0, 7, 10], snare=[4, 12], hat=[0, 2, 4, 6, 8, 10, 12, 14],
        clap=[], ohat=[], bass="half", chords="pad", lead="bell", arp=8,
        drums_g=0.65, bass_g=0.7, chords_g=0.45, lead_g=0.38, arp_g=0.18, swing=0.06,
    ),
}


def _rng_seed(*parts: Any) -> int:
    h = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).digest()
    return int.from_bytes(h[:8], "little")


def parse_key(key: str) -> tuple[int, bool]:
    """'A minor' -> (pc 9, True); 'C major' -> (0, False)."""
    k = (key or "").strip()
    m = re.match(r"^\s*([A-Ga-g])([#b]?)(.*)$", k)
    pc = 0
    rest = "minor"
    if m:
        name = (m.group(1) + m.group(2)).upper()
        pc = NOTE_PC.get(name, 9)
        rest = m.group(3).lower()
    is_minor = not any(x in rest for x in ("maj", "маж", "dur", "major"))
    return pc, is_minor


# --------------------------------------------------------------------- синтез


def _freq(midi: float) -> float:
    return 440.0 * 2.0 ** ((midi - 69.0) / 12.0)


def _env(n: int, sr: int, attack: float, release: float, decay: float = 0.0, sustain: float = 1.0) -> np.ndarray:
    env = np.ones(n, dtype=np.float32)
    a = min(n, int(attack * sr))
    if a > 0:
        env[:a] = np.linspace(0.0, 1.0, a, dtype=np.float32)
    r = min(n, int(release * sr))
    if r > 0:
        env[-r:] *= np.linspace(1.0, 0.0, r, dtype=np.float32)
    if decay > 0:
        t = np.arange(n, dtype=np.float32) / sr
        env *= (sustain + (1.0 - sustain) * np.exp(-t * decay)).astype(np.float32)
    return env


def _additive(
    freq: float,
    dur: float,
    sr: int,
    *,
    harmonics: int = 8,
    power: float = 1.0,
    odd_only: bool = False,
    attack: float = 0.01,
    release: float = 0.05,
    decay: float = 0.0,
    sustain: float = 1.0,
    vibrato_rate: float = 0.0,
    vibrato_depth: float = 0.0,
    detune_cents: float = 0.0,
    phase: float = 0.0,
) -> np.ndarray:
    n = max(1, int(dur * sr))
    t = np.arange(n, dtype=np.float32) / sr
    f = freq * 2.0 ** (detune_cents / 1200.0)
    if vibrato_rate > 0 and vibrato_depth > 0:
        inst = f * (1.0 + vibrato_depth * np.sin(2 * math.pi * vibrato_rate * t))
        ph = 2 * math.pi * np.cumsum(inst) / sr + phase
    else:
        ph = 2 * math.pi * f * t + phase
    sig = np.zeros(n, dtype=np.float32)
    for k in range(1, harmonics + 1):
        if odd_only and k % 2 == 0:
            continue
        if freq * k >= sr * 0.46:
            break
        sig += (np.sin(k * ph) / (k ** power)).astype(np.float32)
    sig *= _env(n, sr, attack, release, decay, sustain)
    return sig


def _drum_samples(sr: int, rng: random.Random) -> dict[str, np.ndarray]:
    r = np.random.default_rng(rng.randrange(1 << 30))

    # Kick
    n = int(0.26 * sr)
    t = np.arange(n, dtype=np.float32) / sr
    f = 44.0 + (135.0 - 44.0) * np.exp(-t * 32.0)
    kick = np.sin(2 * math.pi * np.cumsum(f) / sr) * np.exp(-t * 11.0)
    kick[: int(0.004 * sr)] += np.linspace(0.25, 0.0, int(0.004 * sr), dtype=np.float32)
    kick = kick.astype(np.float32)

    # Snare
    n = int(0.22 * sr)
    t = np.arange(n, dtype=np.float32) / sr
    noise = r.standard_normal(n).astype(np.float32)
    noise = np.diff(noise, prepend=0.0)
    snare = 0.75 * noise * np.exp(-t * 19.0) + 0.4 * np.sin(2 * math.pi * 185 * t) * np.exp(-t * 24.0)
    snare = snare.astype(np.float32) * 0.55

    # Hats
    def hat(length: float, decay: float) -> np.ndarray:
        n = int(length * sr)
        t = np.arange(n, dtype=np.float32) / sr
        noise = r.standard_normal(n).astype(np.float32)
        noise = np.diff(np.diff(noise, prepend=0.0), prepend=0.0)
        return (0.35 * noise * np.exp(-t * decay)).astype(np.float32)

    hat_c = hat(0.055, 85.0)
    hat_o = hat(0.22, 16.0)

    # Clap
    n = int(0.18 * sr)
    t = np.arange(n, dtype=np.float32) / sr
    clap = np.zeros(n, dtype=np.float32)
    for delay in (0.0, 0.011, 0.023, 0.036):
        start = int(delay * sr)
        m = n - start
        tt = np.arange(m, dtype=np.float32) / sr
        clap[start:] += 0.35 * r.standard_normal(m).astype(np.float32) * np.exp(-tt * 38.0)
    clap += 0.18 * r.standard_normal(n).astype(np.float32) * np.exp(-t * 16.0)
    clap = (clap * 0.6).astype(np.float32)
    return {"kick": kick, "snare": snare, "hat": hat_c, "ohat": hat_o, "clap": clap}


def _add(mix: np.ndarray, pos: int, sig: np.ndarray, sr: int, gain: float = 1.0, pan: float = 0.0) -> None:
    if pos >= len(mix) or pos < 0:
        return
    end = min(len(mix), pos + len(sig))
    seg = sig[: end - pos]
    if seg.ndim == 1:
        ang = (max(-1.0, min(1.0, pan)) + 1.0) * math.pi / 4.0
        gl = gain * math.cos(ang)
        gr = gain * math.sin(ang)
        mix[pos:end, 0] += seg * gl
        mix[pos:end, 1] += seg * gr
    else:
        mix[pos:end, 0] += seg[:, 0] * gain
        mix[pos:end, 1] += seg[:, 1] * gain


def _lead_note(freq: float, dur: float, sr: int, style: str, rng: random.Random) -> np.ndarray:
    if style == "pluck":
        return _additive(freq, dur, sr, harmonics=10, power=1.1, decay=4.5, sustain=0.0,
                         attack=0.005, release=0.04, detune_cents=rng.uniform(-4, 4)) * 0.8
    if style == "bell":
        sig = _additive(freq, dur, sr, harmonics=1, attack=0.004, decay=3.2, sustain=0.0, release=0.05)
        sig += 0.35 * _additive(freq * 2.01, dur, sr, harmonics=1, attack=0.004, decay=5.0, sustain=0.0, release=0.05)
        sig += 0.18 * _additive(freq * 3.03, dur, sr, harmonics=1, attack=0.004, decay=7.0, sustain=0.0, release=0.05)
        return (sig * 0.75).astype(np.float32)
    if style == "flute":
        return _additive(freq, dur, sr, harmonics=3, power=1.8, attack=0.05, release=0.08,
                         decay=0.6, sustain=0.8, vibrato_rate=5.2, vibrato_depth=0.007) * 0.8
    # saw
    return _additive(freq, dur, sr, harmonics=12, power=1.05, attack=0.008, release=0.06,
                     decay=2.2, sustain=0.45, vibrato_rate=5.6, vibrato_depth=0.005,
                     detune_cents=rng.uniform(-3, 3)) * 0.7


def synthesize(plan: SongPlan) -> tuple[bytes, str]:
    """Возвращает (аудио-байты, расширение)."""
    sr = config.SONGBOT_SR
    cfg = PRESET_CFG.get(plan.preset, PRESET_CFG["pop"])
    seed = _rng_seed(plan.title, plan.preset, plan.bpm, plan.key, plan.style)
    rng = random.Random(seed)
    bpm = max(60, min(190, int(plan.bpm or cfg["bpm"])))
    beat = 60.0 / bpm
    bar = 4.0 * beat
    step = bar / 16.0
    swing = float(cfg["swing"]) * beat

    key_pc, is_minor = parse_key(plan.key)
    scale = MINOR if is_minor else MAJOR
    prog = cfg["prog_m"] if is_minor else cfg["prog_M"]

    root_pad = 48 + key_pc  # C3..B3
    root_bass = root_pad - 24  # C1..B1 (32.7..61.7 Гц)
    root_lead = 60 + key_pc  # C4..B4

    def scale_step(deg: int, base_midi: int) -> int:
        octv, idx = divmod(deg, 7)
        return base_midi + scale[idx] + 12 * octv

    # Структура: 26 тактов.
    sections: list[tuple[str, int]] = [
        ("intro", 2), ("verse", 4), ("chorus", 4), ("verse2", 4),
        ("chorus2", 4), ("bridge", 2), ("chorus3", 4), ("outro", 2),
    ]
    total_bars = sum(n for _, n in sections)
    tail = 1.6
    total_samples = int(total_bars * bar * sr + tail * sr)
    mix = np.zeros((total_samples, 2), dtype=np.float32)

    drums = _drum_samples(sr, rng)
    kick_pos = [s * step for s in cfg["kick"]]
    snare_pos = [s * step for s in cfg["snare"]]
    hat_pos = [s * step for s in cfg["hat"]]
    clap_pos = [s * step for s in cfg["clap"]]
    ohat_pos = [s * step for s in cfg["ohat"]]

    def put(bar_idx: int, beat_offset: float, sig: np.ndarray, gain: float, pan: float = 0.0) -> None:
        pos = int((bar_idx * bar + beat_offset) * sr)
        _add(mix, pos, sig, sr, gain, pan)

    def chord_midi(deg: int) -> list[int]:
        return [scale_step(deg + k, root_pad) for k in (0, 2, 4)]

    # Мелодические ритмы (доли): (начало, длительность).
    rhythms = [
        [(0.0, 0.5), (0.5, 0.5), (1.0, 1.0), (2.0, 0.5), (2.5, 0.5), (3.0, 1.0)],
        [(0.0, 1.0), (1.0, 0.5), (1.5, 0.5), (2.0, 1.5), (3.5, 0.5)],
        [(0.0, 0.75), (0.75, 0.75), (1.5, 0.5), (2.0, 1.0), (3.0, 1.0)],
        [(0.0, 0.5), (0.5, 1.0), (1.5, 0.5), (2.0, 0.5), (2.5, 1.5)],
    ]
    chorus_motif: list[tuple[float, float, int]] = []

    def build_motif() -> list[tuple[float, float, int]]:
        mrng = random.Random(_rng_seed(seed, "hook"))
        notes: list[tuple[float, float, int]] = []
        deg = 4
        for beat0, dur in rhythms[0]:
            deg = max(0, min(10, deg + mrng.choice([-2, -1, -1, 1, 1, 2, 0, 3])))
            notes.append((beat0, dur, deg))
        return notes

    chorus_motif = build_motif()

    bar_global = 0
    for sec_name, sec_bars in sections:
        is_chorus = sec_name.startswith("chorus")
        is_bridge = sec_name == "bridge"
        drums_on = sec_name not in ("intro", "outro", "bridge")
        full = is_chorus or is_bridge or sec_name == "verse2"
        sec_rng = random.Random(_rng_seed(seed, sec_name))

        for b in range(sec_bars):
            gi = bar_global + b
            deg = prog[(gi) % len(prog)]
            tones = chord_midi(deg)
            bass_midi = scale_step(deg, root_bass)

            # --- Барабаны ---
            if drums_on:
                g = float(cfg["drums_g"]) * (1.0 if full else 0.85)
                # В бридже — облегчённая перкуссия.
                if is_bridge:
                    for p in hat_pos:
                        put(gi, p + (swing if int(round(p / step)) % 2 else 0.0), drums["hat"], 0.35 * g, 0.15)
                    for p in [0.0, 2.0]:
                        put(gi, p, drums["kick"], 0.65 * g, 0.0)
                else:
                    for p in kick_pos:
                        put(gi, p, drums["kick"], 0.95 * g, 0.0)
                    for p in snare_pos:
                        put(gi, p, drums["snare"], 1.0 * g, 0.05)
                    for p in clap_pos:
                        put(gi, p, drums["clap"], 0.75 * g, -0.05)
                    for p in ohat_pos:
                        put(gi, p, drums["ohat"], 0.5 * g, 0.25)
                    hat_g = 0.55 if not is_chorus else 0.65
                    for i, p in enumerate(hat_pos):
                        vel = hat_g * g * (0.75 if i % 2 else 1.0)
                        put(gi, p + (swing if i % 2 else 0.0), drums["hat"], vel, 0.3)
                    # Трэп-роллы/быстрые хэты в припеве для electronic/rap.
                    if is_chorus and plan.preset in ("rap", "electronic") and b % 2 == 1:
                        for k in range(4):
                            put(gi, 3.5 + k * 0.125, drums["hat"], 0.3 * g, 0.3)

            # --- Бас ---
            bass_style = cfg["bass"]
            bass_harm = 2 if bass_style == "808" else 7
            bass_pow = 1.0 if bass_style == "808" else 1.15

            def bass_note(midi: float, start_beat: float, dur: float, gain: float = 1.0) -> None:
                f = _freq(midi)
                if bass_style == "808":
                    sig = _additive(f, dur, sr, harmonics=2, power=1.0, attack=0.006, release=0.06,
                                    decay=1.3, sustain=0.15)
                    sig = np.tanh(sig * 1.4).astype(np.float32)
                elif plan.preset in ("rock", "metal"):
                    sig = _additive(f, dur, sr, harmonics=8, power=0.95, attack=0.004, release=0.04,
                                    decay=2.8, sustain=0.55)
                    sig = np.tanh(sig * 1.5).astype(np.float32)
                else:
                    sig = _additive(f, dur, sr, harmonics=bass_harm, power=bass_pow, attack=0.008, release=0.04,
                                    decay=2.0, sustain=0.6)
                put(gi, start_beat, sig, float(cfg["bass_g"]) * gain, 0.0)

            if drums_on or True:
                if bass_style == "8th":
                    for k in range(8):
                        oct_jump = 12 if (k == 7 and plan.preset in ("pop", "disco")) else 0
                        bass_note(bass_midi + oct_jump, k * 0.5, 0.42)
                elif bass_style == "16th":
                    for k in range(16):
                        bass_note(bass_midi, k * 0.25, 0.22)
                elif bass_style == "funk":
                    for k in (0, 2, 3, 6, 8, 10, 11, 14):
                        oct_jump = 12 if k in (6, 14) else 0
                        bass_note(bass_midi + oct_jump, k * 0.25, 0.22)
                elif bass_style == "half":
                    bass_note(bass_midi, 0.0, 1.8, 0.95)
                    bass_note(bass_midi, 2.0, 1.8, 0.85)
                elif bass_style == "whole":
                    bass_note(bass_midi, 0.0, 3.7, 0.95)
                elif bass_style == "808":
                    bass_note(bass_midi, 0.0, 2.2, 1.0)
                    bass_note(bass_midi, 2.5, 1.2, 0.85)

            # --- Аккорды / пэд / гитары ---
            chord_style = cfg["chords"]
            chord_gain = float(cfg["chords_g"]) * (1.0 if full else 0.85)

            if chord_style == "power":
                # Квинт-аккорды с перегрузом: короткие удары.
                power = [root_pad, root_pad + 7, root_pad + 12]
                if is_bridge:
                    power = [root_pad, root_pad + 7]
                for note in power:
                    f = _freq(note)
                    sig = _additive(f, bar * 0.96, sr, harmonics=14, power=0.9, attack=0.004,
                                    release=0.06, decay=2.6, sustain=0.5)
                    sig = np.tanh(sig * 1.6).astype(np.float32)
                    put(gi, 0.0, sig, chord_gain * 0.55, 0.0)
                    if plan.preset == "metal" and not is_bridge:
                        # Чанковые удары на каждую восьмую.
                        for k in range(1, 8):
                            st = _additive(f, 0.22 * beat, sr, harmonics=12, power=0.9, attack=0.003,
                                           release=0.04, decay=4.0, sustain=0.2)
                            put(gi, k * 0.5, np.tanh(st * 1.6).astype(np.float32), chord_gain * 0.45, 0.0)
            elif chord_style == "pluck":
                for i, note in enumerate(tones):
                    f = _freq(note + 12)
                    pan = (-0.35, 0.0, 0.35)[i]
                    if drums_on or sec_name in ("intro", "outro"):
                        # Аккорд короткими щипками на 1 и 3 долю.
                        for start_b in (0.0, 2.0) if not is_chorus else (0.0, 1.5, 2.5):
                            sig = _additive(f, min(1.6, bar * 0.5), sr, harmonics=8, power=1.2, attack=0.004,
                                            release=0.08, decay=3.2, sustain=0.0)
                            put(gi, start_b, sig, chord_gain * 0.42, pan)
            else:
                # pad / strings
                harm = 5 if chord_style == "strings" else 6
                atk = 0.12 if chord_style == "pad" else 0.18
                for i, note in enumerate(tones):
                    f = _freq(note)
                    pan = (-0.4, 0.0, 0.4)[i]
                    sig = _additive(f, bar * 1.02, sr, harmonics=harm, power=1.25, attack=atk,
                                    release=0.35, decay=0.0, sustain=1.0,
                                    detune_cents=(-5, 0, 5)[i])
                    if chord_style == "strings":
                        sig = _additive(f, bar * 1.02, sr, harmonics=8, power=1.15, attack=0.08,
                                        release=0.3, vibrato_rate=5.0, vibrato_depth=0.004,
                                        detune_cents=(-7, 0, 7)[i])
                    put(gi, 0.0, sig, chord_gain * 0.28, pan)

            # --- Арпеджио ---
            arp_n = int(cfg["arp"] or 0)
            if arp_n:
                arp_gain = float(cfg["arp_g"])
                notes_pool = [scale_step(deg + k, root_pad) + 12 for k in (0, 2, 4, 7, 4, 2)]
                step_dur = bar / arp_n
                for k in range(arp_n):
                    if not full and k % 2 == 1:
                        continue
                    midi_n = notes_pool[k % len(notes_pool)]
                    sig = _additive(_freq(midi_n), step_dur * 1.6, sr, harmonics=6, power=1.3,
                                    attack=0.004, release=0.03, decay=5.0, sustain=0.0)
                    put(gi, k * step_dur, sig, arp_gain * 0.6, 0.25 if k % 2 else -0.25)

            # --- Мелодия / лид ---
            lead_style = cfg["lead"]
            if lead_style != "none" and (is_chorus or is_bridge or sec_name == "verse2" or sec_name == "outro"):
                lead_gain = float(cfg["lead_g"]) * (1.0 if is_chorus else 0.72)
                if sec_name == "outro":
                    # Финальная нота.
                    sig = _lead_note(_freq(scale_step(prog[gi % len(prog)], root_lead)), bar * 0.9, sr, lead_style, sec_rng)
                    put(gi, 0.0, sig, lead_gain * 0.8, 0.0)
                elif is_chorus:
                    # Один и тот же хук во всех припевах.
                    for beat0, dur, deg_n in chorus_motif:
                        note_midi = scale_step(deg_n, root_lead)
                        sig = _lead_note(_freq(note_midi), dur * beat * 0.95, sr, lead_style, sec_rng)
                        put(gi, beat0, sig, lead_gain, 0.1)
                else:
                    mrng = random.Random(_rng_seed(seed, "mel", sec_name, b))
                    rhythm = rhythms[mrng.randrange(len(rhythms))]
                    deg_n = 3 if sec_name != "verse2" else 4
                    for beat0, dur in rhythm:
                        if mrng.random() < 0.12:
                            continue
                        deg_n = max(0, min(11, deg_n + mrng.choice([-2, -1, -1, 0, 1, 1, 2])))
                        note_midi = scale_step(deg_n, root_lead)
                        sig = _lead_note(_freq(note_midi), dur * beat * 0.95, sr, lead_style, sec_rng)
                        put(gi, beat0, sig, lead_gain, 0.1)
            bar_global += 1

    # --- Мастеринг ---
    # Лёгкое стерео-эхо.
    for delay_s, att, swap in ((0.28, 0.16, True), (0.56, 0.09, False)):
        d = int(delay_s * sr)
        if d < len(mix):
            src = mix[:-d]
            if swap:
                mix[d:, 0] += src[:, 1] * att
                mix[d:, 1] += src[:, 0] * att
            else:
                mix[d:, 0] += src[:, 0] * att
                mix[d:, 1] += src[:, 1] * att

    # Фейды.
    fade_in = min(len(mix), int(0.05 * sr))
    mix[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)[:, None]
    fade_out = min(len(mix), int(2.2 * sr))
    if fade_out > 0:
        mix[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)[:, None]

    # Мягкое ограничение и нормализация.
    peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
    if peak > 0:
        mix = mix / peak
    mix = np.tanh(mix * 1.35).astype(np.float32)
    peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
    if peak > 0:
        mix *= 0.92 / peak
    pcm = np.clip(mix * 32767.0, -32768, 32767).astype("<i2").tobytes()

    mp3 = pcm16_to_mp3(pcm, sr, 2, config.SONGBOT_MP3_BITRATE)
    if mp3:
        return mp3, "mp3"
    return pcm16_to_wav(pcm, sr, 2), "wav"
