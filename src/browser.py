"""
undetected-chromedriver 기반 브라우저 싱글턴 모듈.
Windows/macOS 모두 지원하며 Akamai 봇 탐지를 우회합니다.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess

import undetected_chromedriver as uc
from selenium.webdriver.remote.webdriver import WebDriver

logger = logging.getLogger(__name__)

SESSION_FILE = os.path.join(os.path.dirname(__file__), "..", ".session.json")

_driver: WebDriver | None = None


def _detect_chrome_version() -> int | None:
    """설치된 Chrome 메이저 버전을 반환합니다. 탐지 실패 시 None."""
    candidates = [
        # macOS
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        # Windows (일반 경로)
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                out = subprocess.check_output(
                    [path, "--version"], stderr=subprocess.DEVNULL, text=True
                )
                m = re.search(r"(\d+)\.", out)
                if m:
                    return int(m.group(1))
            except Exception:
                pass
    return None


def _launch_driver() -> WebDriver:
    """새 ChromeDriver 인스턴스를 생성합니다."""
    version = _detect_chrome_version()
    logger.info("감지된 Chrome 버전: %s", version)

    options = uc.ChromeOptions()
    options.add_argument("--lang=ko-KR")
    options.add_argument("--window-size=1280,900")

    driver = uc.Chrome(options=options, headless=False, version_main=version)
    logger.info("undetected-chromedriver 브라우저 기동 완료")
    return driver


def _is_alive(driver: WebDriver) -> bool:
    """드라이버의 창이 살아있는지 확인합니다."""
    try:
        _ = driver.current_url
        return True
    except Exception:
        return False


def get_driver() -> WebDriver:
    """공유 WebDriver를 반환합니다.
    최초 호출 또는 창이 닫혔을 때 자동으로 재기동합니다.
    """
    global _driver
    if _driver is not None and _is_alive(_driver):
        return _driver

    if _driver is not None:
        logger.warning("브라우저 창이 닫혔습니다. 재기동합니다.")
        try:
            _driver.quit()
        except Exception:
            pass
        _driver = None

    _driver = _launch_driver()
    return _driver


def close_browser() -> None:
    """브라우저를 종료합니다."""
    global _driver
    if _driver is not None:
        try:
            _driver.quit()
        except Exception as exc:
            logger.debug("브라우저 종료 오류: %s", exc)
        _driver = None
        logger.info("브라우저 종료 완료")
