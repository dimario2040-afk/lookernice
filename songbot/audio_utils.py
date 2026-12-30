"""Аудио-утилиты: WAV/PCM → MP3, конвертация фолбэков, обложка-миниатюра."""
from __future__ import annotations

import hashlib
import io
import logging
import os
import subprocess
import tempfile
import wave

log = logging.getLogger("songbot.audio")


def pcm16_to_wav(pcm: bytes, sr: int, channels: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    return buf.getvalue()


def pcm16_to_mp3(pcm: bytes, sr: int, channels: int = 2, bitrate: int = 256) -> bytes | None:
    """Кодирует int16 PCM в MP3 через lameenc. None, если библиотека недоступна."""
    try:
        import lameenc  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    try:
        enc = lameenc.Encoder()
        enc.set_bit_rate(int(bitrate))
        enc.set_in_sample_rate(int(sr))
        enc.set_channels(int(channels))
        enc.set_quality(2)
        out = enc.encode(pcm)
        out += enc.flush()
        return bytes(out)
    except Exception:  # noqa: BLE001
        log.exception("lameenc не смог закодировать")
        return None


def wav_to_mp3(wav_bytes: bytes, bitrate: int = 256) -> bytes | None:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            pcm = wf.readframes(wf.getnframes())
            sr = wf.getframerate()
            ch = wf.getnchannels()
        if wf.getsampwidth() != 2:
            return None
    except Exception:  # noqa: BLE001
        return None
    return pcm16_to_mp3(pcm, sr, ch, bitrate)


def _ffmpeg_convert(data: bytes, out_args: list[str]) -> bytes | None:
    """Конвертация через ffmpeg из imageio-ffmpeg (если установлен)."""
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="songbot_ff_") as td:
            src = os.path.join(td, "in.bin")
            dst = os.path.join(td, "out.bin")
            with open(src, "wb") as f:
                f.write(data)
            cmd = [exe, "-y", "-hide_banner", "-loglevel", "error", "-i", src, *out_args, dst]
            subprocess.run(cmd, check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with open(dst, "rb") as f:
                return f.read()
    except Exception:  # noqa: BLE001
        log.warning("ffmpeg-конвертация не удалась", exc_info=True)
        return None


def normalize_audio(data: bytes, bitrate: int = 256) -> tuple[str, bytes]:
    """Возвращает (расширение, байты), пригодные для отправки в Telegram."""
    if not data:
        return "bin", data
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3", data
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        mp3 = wav_to_mp3(data, bitrate)
        if mp3:
            return "mp3", mp3
        return "wav", data
    if data[:4] == b"fLaC":
        mp3 = _ffmpeg_convert(data, ["-vn", "-f", "mp3", "-b:a", f"{bitrate}k"])
        if mp3:
            return "mp3", mp3
        return "flac", data
    if data[:4] == b"OggS":
        mp3 = _ffmpeg_convert(data, ["-vn", "-f", "mp3", "-b:a", f"{bitrate}k"])
        if mp3:
            return "mp3", mp3
        return "ogg", data
    # Неизвестный формат: пробуем ffmpeg, иначе отдаём как есть.
    mp3 = _ffmpeg_convert(data, ["-vn", "-f", "mp3", "-b:a", f"{bitrate}k"])
    if mp3:
        return "mp3", mp3
    return "bin", data


def _try_font(size: int):
    from PIL import ImageFont

    candidates = [
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    ]
    for path in candidates:
        try:
            if os.path.exists(path):
                return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:  # noqa: BLE001
        return ImageFont.load_default()


def _wrap(text: str, font, max_width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for word in words:
        probe = (cur + " " + word).strip()
        try:
            w = font.getlength(probe)
        except Exception:  # noqa: BLE001
            w = len(probe) * 8
        if w <= max_width or not cur:
            cur = probe
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines[:4] or [""]


def make_thumbnail(title: str, subtitle: str = "SongBot") -> bytes | None:
    """Квадратная JPEG-обложка 320x320 для Telegram thumbnail."""
    try:
        from PIL import Image, ImageDraw
    except Exception:  # noqa: BLE001
        return None
    try:
        size = 320
        digest = hashlib.sha256((title or "song").encode("utf-8")).digest()
        c1 = (20 + digest[0] % 80, 30 + digest[1] % 90, 90 + digest[2] % 120)
        c2 = (140 + digest[3] % 110, 30 + digest[4] % 100, 80 + digest[5] % 120)
        img = Image.new("RGB", (size, size), c1)
        px = img.load()
        for y in range(size):
            for x in range(size):
                # Диагональный градиент + лёгкие «полосы».
                t = (x + y) / (2 * size - 2)
                br = 0.78 + 0.22 * (((x - y) // 24) % 2)
                px[x, y] = (
                    int((c1[0] * (1 - t) + c2[0] * t) * br),
                    int((c1[1] * (1 - t) + c2[1] * t) * br),
                    int((c1[2] * (1 - t) + c2[2] * t) * br),
                )
        draw = ImageDraw.Draw(img)
        font = _try_font(30)
        small = _try_font(16)
        lines = _wrap((title or "Без названия").strip(), font, size - 48)
        line_h = 38
        y = max(24, (size - len(lines) * line_h) // 2 - 10)
        for line in lines:
            try:
                w = font.getlength(line)
            except Exception:  # noqa: BLE001
                w = len(line) * 15
            draw.text(((size - w) / 2, y), line, font=font, fill=(245, 245, 245))
            y += line_h
        try:
            w = small.getlength(subtitle)
        except Exception:  # noqa: BLE001
            w = len(subtitle) * 8
        draw.text(((size - w) / 2, size - 38), subtitle, font=small, fill=(230, 230, 230))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=85)
        data = out.getvalue()
        return data if len(data) <= 200_000 else None
    except Exception:  # noqa: BLE001
        log.debug("make_thumbnail failed", exc_info=True)
        return None


def resize_cover(image_bytes: bytes) -> bytes | None:
    """Сжимает обложку (например, от Suno) до 320x320 JPEG."""
    if not image_bytes:
        return None
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        w, h = img.size
        side = min(w, h)
        img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
        img = img.resize((320, 320))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=85)
        data = out.getvalue()
        return data if len(data) <= 200_000 else None
    except Exception:  # noqa: BLE001
        return None
