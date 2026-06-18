#!/usr/bin/env python3
"""Headed Playwright login flow for Sber CRM.

Run this when the cached cookies in ``~/.sbercrm/auth.json`` expire
(typically every few weeks). A visible browser window opens so you can
complete the Sber ID flow (SMS / authenticator approval).

Usage:
    python scripts/sbercrm_login.py
    python scripts/sbercrm_login.py --auth-path custom/path.json

Requirements:
    pip install playwright
    python -m playwright install chromium

After login succeeds the script saves the browser state (cookies +
localStorage) to the auth path, which ``src/crm_client.py`` then loads.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# Make `from src.* import ...` work regardless of cwd / how the script is launched.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sys.stderr.write(
        "playwright is not installed.\n"
        "Install it with:\n"
        "    pip install playwright\n"
        "    python -m playwright install chromium\n"
    )
    sys.exit(2)

from src.crm_client import BASE_URL, DEFAULT_AUTH_PATH

LOGIN_URL = f"{BASE_URL}/#/login"

# Cookies that prove we're past the Sber ID auth flow.
AUTH_COOKIE_NAMES = ("prom_crm_token", "crm_token")

# How long to wait for user to complete login (5 min default).
DEFAULT_TIMEOUT_SECONDS = 5 * 60

# How often to poll URL / print progress.
POLL_INTERVAL_SECONDS = 1.0
PROGRESS_EVERY_SECONDS = 10.0


def is_past_login(context, url: str) -> bool:
    """Return True if auth cookies are set OR URL clearly points to an app page.

    Cookie-based check is the source of truth — URL is a fallback.
    """
    try:
        cookies = context.cookies(BASE_URL)
    except Exception:
        cookies = []
    for cookie in cookies:
        if cookie.get("name") in AUTH_COOKIE_NAMES and cookie.get("value"):
            return True

    if not url:
        return False
    if url.startswith(LOGIN_URL):
        return False
    login_markers = ("/#/login", "/auth/", "login.sber", "id.sber", "/signin")
    if any(marker in url for marker in login_markers):
        return False
    # URL has no login markers AND has app.sbercrm.com host — assume logged in.
    return "app.sbercrm.com" in url and "/#/login" not in url


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--auth-path",
        default=str(DEFAULT_AUTH_PATH),
        help=f"Where to save auth state (default: {DEFAULT_AUTH_PATH}).",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run headless (NOT recommended — Sber ID requires manual 2FA).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Max wait in seconds (default: {DEFAULT_TIMEOUT_SECONDS}).",
    )
    args = parser.parse_args()

    auth_path = Path(args.auth_path).expanduser()
    auth_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"Открываю Sber CRM. После входа состояние сохранится в: {auth_path}")
    print("Пройдите вход (Sber ID, SMS, приложение) в открывшемся окне.")
    print("После успешного входа браузер закроется автоматически.\n")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=args.headless)
        context = browser.new_context()
        page = context.new_page()

        try:
            page.goto(LOGIN_URL, wait_until="domcontentloaded")
        except Exception as exc:
            print(f"Не удалось открыть страницу входа: {exc}")
            browser.close()
            return 1

        start = time.monotonic()
        last_progress = 0.0
        last_url = ""

        try:
            while True:
                elapsed = time.monotonic() - start

                # Browser closed manually by user — abort cleanly.
                try:
                    current_url = page.url
                except Exception:
                    print("\nБраузер закрыт вручную. Сохранение отменено.")
                    browser.close()
                    return 130

                if not current_url:
                    print("\nБраузер закрыт вручную. Сохранение отменено.")
                    browser.close()
                    return 130

                if current_url != last_url:
                    print(f"  [{elapsed:5.1f}s] URL → {current_url}")
                    last_url = current_url

                if is_past_login(context, current_url):
                    print(f"\n✓ Вход обнаружен (URL: {current_url})")
                    break

                if elapsed > args.timeout:
                    print(f"\n✗ Превышен таймаут {args.timeout} сек. Сохранение отменено.")
                    browser.close()
                    return 1

                # Periodic progress so user knows script is alive.
                if elapsed - last_progress >= PROGRESS_EVERY_SECONDS:
                    cookies_now = len(context.cookies(BASE_URL))
                    print(
                        f"  ...жду входа, прошло {elapsed:.0f}с "
                        f"(cookies: {cookies_now}, url: {current_url[:80]})"
                    )
                    last_progress = elapsed

                time.sleep(POLL_INTERVAL_SECONDS)

            # Give SPA a moment to settle and persist local/session storage.
            print("  Сохраняю auth state...")
            page.wait_for_timeout(2500)

            context.storage_state(path=str(auth_path))
            print(f"\n✓ Сохранено: {auth_path}")
            print(f"  Финальный URL: {page.url}")
            print("  Закрываю браузер...")
        except KeyboardInterrupt:
            print("\nПрервано пользователем. Сохранение отменено.")
            browser.close()
            return 130

        browser.close()
        print("✓ Готово. Можно закрывать это окно терминала.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
