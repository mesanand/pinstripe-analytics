"""Capture every dashboard page as a PNG for the README.

    pip install playwright && python -m playwright install chromium
    python scripts/capture_screenshots.py --warehouse data/warehouse/pinstripe.duckdb --out docs/img

Starts the Streamlit app headlessly on a free port against the given warehouse,
visits each page from the sidebar, and writes ``<out>/<page-slug>.png``.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PAGES = ["Game explorer", "Bullpen leverage", "Model card", "Franchise history"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for(url: str, timeout_s: float = 60) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2):
                return
        except OSError:
            time.sleep(0.5)
    raise TimeoutError(f"Streamlit did not start at {url}")


def _settle(page) -> None:
    """Wait until Streamlit has finished rerunning and charts have drawn."""
    page.wait_for_timeout(500)
    page.wait_for_function(
        "() => !document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=120_000
    )
    page.wait_for_timeout(2500)


def capture(warehouse: Path, out_dir: Path, season: str | None, width: int, height: int) -> list[Path]:
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    env = {**os.environ, "PINSTRIPE_DUCKDB_PATH": str(warehouse.resolve())}
    cmd = [sys.executable, "-m", "streamlit", "run", str(REPO_ROOT / "dashboard" / "app.py"),
           "--server.headless", "true", "--server.port", str(port), "--browser.gatherUsageStats", "false",
           "--theme.base", "light", "--client.toolbarMode", "viewer"]
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    written = []
    try:
        url = f"http://127.0.0.1:{port}"
        _wait_for(url + "/_stcore/health")
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
            page.goto(url)
            page.wait_for_selector('[data-testid="stSidebar"]', timeout=120_000)
            _settle(page)
            if season:
                sidebar = page.locator('[data-testid="stSidebar"]')
                sidebar.locator('[data-testid="stSelectbox"]').first.click()
                page.get_by_role("option", name=season, exact=True).click()
                _settle(page)
            for name in PAGES:
                page.locator('[data-testid="stSidebar"]').get_by_text(name, exact=True).click()
                _settle(page)
                path = out_dir / (name.lower().replace(" ", "-") + ".png")
                page.screenshot(path=str(path), full_page=True)
                written.append(path)
                print(f"wrote {path}")
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=30)
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--warehouse", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=REPO_ROOT / "docs" / "img")
    ap.add_argument("--season", default=None, help="Season to select in the sidebar (default: latest)")
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--height", type=int, default=1350)
    args = ap.parse_args()
    capture(args.warehouse, args.out, args.season, args.width, args.height)
    return 0


if __name__ == "__main__":
    sys.exit(main())
