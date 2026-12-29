"""Оркестратор SongBot: Modal (ACE-Step) + Render env + health-check.

Один скрипт, который «сам собирает» облачную схему:
  1. проверяет логин Modal (`modal token new`, если нет);
  2. создаёт/обновляет Modal-секрет `songbot-ace` со случайным ACESTEP_API_KEY
     (или берёт уже заданный в env/.env);
  3. скачивает веса ACE-Step 1.5 на Modal Volume (`download_models`);
  4. деплоит `songbot/cloud/ace_modal.py` → получает HTTPS-URL;
  5. прописывает ACESTEP_API_URL / ACESTEP_API_KEY в локальный .env;
  6. пушит эти env-переменные в Render-сервис Songbot и триггерит деплой;
  7. проверяет /healthz бота и /health ACE-Step.

Всё бесплатно: Modal Starter даёт $30/мес кредитов, Render Free — 750ч/мес
на workspace. Скрипт не тратит деньги и ничего не платит.

Запуск (PowerShell, из корня репозитория):
    python songbot/scripts/orchestrate.py --all
    python songbot/scripts/orchestrate.py --modal-download
    python songbot/scripts/orchestrate.py --modal-deploy
    python songbot/scripts/orchestrate.py --render-push
    python songbot/scripts/orchestrate.py --check
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "songbot"
ENV_PATH = ROOT / ".env"
MODAL_APP = PKG / "cloud" / "ace_modal.py"
SECRET_NAME = "songbot-ace"
RENDER_API = "https://api.render.com/v1"
SERVICE_NAME_HINT = "Songbot"


# ------------------------------------------------------------------ env file


def _read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _upsert_env(key: str, value: str, path: Path = ENV_PATH) -> None:
    """Обновляет/добавляет KEY=value в .env, сохраняя остальные строки."""
    if not value:
        return
    lines: list[str] = []
    found = False
    if path.exists():
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for i, line in enumerate(lines):
        if re.match(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=", line):
            lines[i] = f"{key}={value}"
            found = True
            break
    if not found:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _json_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _api_request(
    method: str,
    url: str,
    *,
    token: str,
    payload: dict | None = None,
    timeout: float = 60.0,
) -> tuple[int, str]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=_json_headers(token))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


# ------------------------------------------------------------------ modal


def _child_env() -> dict[str, str]:
    """UTF-8 окружение для дочерних процессов (иначе Rich/CLI падает на ✓ в cp1251 Windows)."""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("NO_COLOR", "1")
    return env


def _run(cmd: list[str], *, check: bool = False, timeout: float = 3600.0) -> subprocess.CompletedProcess:
    print("$", " ".join(cmd))
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_child_env(),
        timeout=timeout,
    )
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr)
    if check and proc.returncode != 0:
        raise SystemExit(f"Команда не удалась ({proc.returncode}): {' '.join(cmd)}")
    return proc


def _find_modal() -> str:
    """Находит исполняемый файл modal (в PATH или в ~/.local/bin)."""
    exe = shutil.which("modal")
    if exe:
        return exe
    for cand in (
        Path.home() / ".local" / "bin" / "modal.exe",
        Path.home() / ".local" / "bin" / "modal",
    ):
        if cand.exists():
            return str(cand)
    raise SystemExit(
        "modal CLI не найден. Установи: `uv tool install modal` (или pip install modal), затем `modal token new`."
    )


def ensure_modal_auth() -> str:
    modal = _find_modal()
    proc = subprocess.run(
        [modal, "profile", "current"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_child_env(),
        timeout=60,
    )
    if proc.returncode != 0 or "error" in (proc.stderr or "").lower():
        raise SystemExit(
            "Нет логина Modal. Выполни в терминале: `modal token new` "
            "(откроет браузер, войди в аккаунт один раз) и повтори скрипт."
        )
    print(f"Modal: {proc.stdout.strip() or 'authenticated'}")
    return modal


def ensure_api_key() -> str:
    """Берёт ACESTEP_API_KEY из окружения/.env или генерирует новый."""
    key = (
        os.getenv("ACESTEP_API_KEY")
        or _read_env_file(ENV_PATH).get("ACESTEP_API_KEY")
        or ""
    ).strip()
    if not key:
        key = "sb_" + secrets.token_urlsafe(24)
        print("Сгенерирован новый ACESTEP_API_KEY")
    _upsert_env("ACESTEP_API_KEY", key)
    return key


def ensure_modal_secret(modal: str, api_key: str) -> None:
    _run(
        [modal, "secret", "create", "--force", SECRET_NAME, f"ACESTEP_API_KEY={api_key}"],
        check=True,
        timeout=120,
    )


def modal_download_models(modal: str) -> None:
    _run([modal, "run", f"{MODAL_APP}::download_models"], check=True, timeout=7200)


def modal_deploy(modal: str) -> str:
    proc = _run([modal, "deploy", str(MODAL_APP)], check=True, timeout=1800)
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    urls = re.findall(r"https://[A-Za-z0-9._-]+\.modal\.run[^\s\"']*", text)
    # Берём первый URL web-эндпоинта; если их несколько — первый уникальный.
    urls = list(dict.fromkeys(u.rstrip(".,)") for u in urls))
    if not urls:
        raise SystemExit(
            "Не нашёл URL Modal в выводе deploy. Посмотри вывод выше и положи "
            "ACESTEP_API_URL в .env вручную."
        )
    url = urls[0]
    print(f"ACE-Step endpoint: {url}")
    _upsert_env("ACESTEP_API_URL", url)
    return url


def modal_health(url: str, api_key: str, timeout: float = 30.0) -> bool:
    if not url:
        return False
    req = urllib.request.Request(url.rstrip("/") + "/health")
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")[:200]
            print(f"ACE {url}/health -> {resp.status} {body}")
            return resp.status == 200
    except Exception as exc:  # noqa: BLE001
        print(f"ACE {url}/health -> ошибка: {exc}")
        return False


# ------------------------------------------------------------------ render


def _render_service_id(api_key: str) -> str:
    sid = os.getenv("RENDER_SERVICE_ID") or _read_env_file(ENV_PATH).get("RENDER_SERVICE_ID", "")
    if sid:
        return sid.strip()
    status, body = _api_request("GET", f"{RENDER_API}/services?limit=100", token=api_key)
    if status != 200:
        raise SystemExit(f"Render API {status}: {body[:300]}")
    try:
        items = json.loads(body)
    except ValueError:
        raise SystemExit("Render API вернул не JSON")
    for item in items:
        svc = item.get("service", item)
        if (svc.get("name") or "").lower() == SERVICE_NAME_HINT.lower():
            return str(svc["id"])
    raise SystemExit(
        f"Render-сервис «{SERVICE_NAME_HINT}» не найден. Задай RENDER_SERVICE_ID в .env."
    )


def render_set_env(api_key: str, service_id: str, values: dict[str, str]) -> None:
    for key, value in values.items():
        status, body = _api_request(
            "PUT",
            f"{RENDER_API}/services/{service_id}/env-vars/{key}",
            token=api_key,
            payload={"value": value},
        )
        if status not in (200, 201):
            raise SystemExit(f"Render env {key}: {status} {body[:300]}")
        print(f"Render env {key}: ok")


def render_trigger_deploy(api_key: str, service_id: str) -> str:
    status, body = _api_request(
        "POST",
        f"{RENDER_API}/services/{service_id}/deploys",
        token=api_key,
        payload={"clearCache": "do_not_clear"},
    )
    if status not in (200, 201, 202):
        # Некоторые версии API не любят тело — пробуем без него.
        status, body = _api_request(
            "POST", f"{RENDER_API}/services/{service_id}/deploys", token=api_key, payload={}
        )
    if status not in (200, 201, 202):
        raise SystemExit(f"Render deploy: {status} {body[:300]}")
    try:
        deploy_id = json.loads(body).get("id", "")
    except ValueError:
        deploy_id = ""
    print(f"Render deploy запущен: {deploy_id or body[:120]}")
    return deploy_id


def render_push() -> None:
    env = _read_env_file(ENV_PATH)
    api_key = os.getenv("RENDER_API_KEY") or env.get("RENDER_API_KEY", "")
    if not api_key:
        raise SystemExit("RENDER_API_KEY не задан в .env")
    ace_url = os.getenv("ACESTEP_API_URL") or env.get("ACESTEP_API_URL", "")
    ace_key = os.getenv("ACESTEP_API_KEY") or env.get("ACESTEP_API_KEY", "")
    if not ace_url:
        raise SystemExit("ACESTEP_API_URL пуст — сначала задеплой Modal (--modal-deploy).")
    values: dict[str, str] = {"ACESTEP_API_URL": ace_url}
    if ace_key:
        values["ACESTEP_API_KEY"] = ace_key
    if env.get("ACESTEP_MODEL"):
        values["ACESTEP_MODEL"] = env["ACESTEP_MODEL"]
    # CPU-режим ACE-Step на Modal: генерация дольше, поэтому ждём до 25 мин.
    values["ACESTEP_TIMEOUT"] = env.get("ACESTEP_TIMEOUT", "1500")
    values["ACESTEP_POLL_SECONDS"] = env.get("ACESTEP_POLL_SECONDS", "6")
    values["ACESTEP_BATCH_SIZE"] = env.get("ACESTEP_BATCH_SIZE", "1")
    values["ACESTEP_THINKING"] = env.get("ACESTEP_THINKING", "0")
    values["ACESTEP_COOLDOWN"] = env.get("ACESTEP_COOLDOWN", "180")
    if env.get("SUNO_COOKIE"):
        # Пробрасываем Suno-cookie как запасной вокальный уровень (не обязательно).
        values["SUNO_COOKIE"] = env["SUNO_COOKIE"]
    # Качество текстов: для SongBot предпочитаем gpt-oss-120b (с редактором),
    # qwen оставляем запасным — у него жёсткий лимит output-токенов в минуту.
    for key in ("SONGBOT_GROQ_MODELS", "SONGBOT_LLM_TIMEOUT", "SONGBOT_LLM_DEADLINE"):
        if env.get(key):
            values[key] = env[key]
    service_id = _render_service_id(api_key)
    print(f"Render service: {service_id}")
    render_set_env(api_key, service_id, values)
    render_trigger_deploy(api_key, service_id)


# ------------------------------------------------------------------ check


def check_all() -> None:
    env = _read_env_file(ENV_PATH)
    ace_url = os.getenv("ACESTEP_API_URL") or env.get("ACESTEP_API_URL", "")
    ace_key = os.getenv("ACESTEP_API_KEY") or env.get("ACESTEP_API_KEY", "")
    modal_ok = bool(ace_url) and modal_health(ace_url, ace_key, timeout=120)

    bot_url = (
        os.getenv("SONGBOT_URL")
        or env.get("SONGBOT_URL")
        or "https://songbot-sne5.onrender.com"
    )
    bot_ok = False
    try:
        req = urllib.request.Request(bot_url.rstrip("/") + "/healthz")
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode("utf-8", "replace")[:600]
            print(f"Bot {bot_url}/healthz -> {resp.status} {body}")
            bot_ok = resp.status == 200
    except Exception as exc:  # noqa: BLE001
        print(f"Bot {bot_url}/healthz -> ошибка: {exc}")
    print(f"\nИТОГО: modal={'ok' if modal_ok else 'нет'} bot={'ok' if bot_ok else 'нет'}")


# ------------------------------------------------------------------ main


def main() -> None:
    parser = argparse.ArgumentParser(description="SongBot cloud orchestrator (Modal + Render)")
    parser.add_argument("--all", action="store_true", help="download + deploy Modal + push Render")
    parser.add_argument("--modal-download", action="store_true", help="скачать веса ACE-Step на Modal Volume")
    parser.add_argument("--modal-deploy", action="store_true", help="задеплоить ACE-Step на Modal")
    parser.add_argument("--render-push", action="store_true", help="прописать env в Render и задеплоить бота")
    parser.add_argument("--check", action="store_true", help="проверить health бота и ACE-Step")
    args = parser.parse_args()
    if not any(vars(args).values()):
        args.all = True

    if args.check and not (args.all or args.modal_download or args.modal_deploy or args.render_push):
        check_all()
        return

    if args.all or args.modal_download or args.modal_deploy:
        modal = ensure_modal_auth()
        api_key = ensure_api_key()
        ensure_modal_secret(modal, api_key)
        if args.all or args.modal_download:
            modal_download_models(modal)
        if args.all or args.modal_deploy:
            modal_deploy(modal)
    if args.all or args.render_push:
        render_push()
    if args.all or args.check:
        time.sleep(5)
        check_all()


if __name__ == "__main__":
    main()
