"""
undetected-chromedriver 기반 쿠팡 장바구니 담기 모듈.
Windows/macOS 모두 지원합니다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from urllib.parse import quote as url_quote

from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from src.browser import get_driver

logger = logging.getLogger(__name__)

MAX_CART_ITEMS = 5


# ────────────────────────────────────────────────────────────────
# Selenium 유틸리티
# ────────────────────────────────────────────────────────────────

def _normalize_url(url: str) -> str:
    """URL에 스킴이 없으면 https://를 붙여 반환합니다."""
    url = url.strip()
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _navigate(url: str, wait_sec: float = 3.0) -> None:
    url = _normalize_url(url)
    if not url:
        raise ValueError("빈 URL은 이동할 수 없습니다.")
    get_driver().get(url)
    time.sleep(wait_sec)


def _run_js(js: str) -> str:
    """현재 페이지에서 JS를 실행하고 결과를 문자열로 반환합니다."""
    # Selenium execute_script는 최상위 레벨에 return이 필요합니다.
    script = js if js.strip().startswith("return") else f"return {js}"
    result = get_driver().execute_script(script)
    return str(result) if result is not None else ""


def _current_url() -> str:
    return get_driver().current_url


# ────────────────────────────────────────────────────────────────
# 로그인
# ────────────────────────────────────────────────────────────────

def _get_credentials() -> tuple[str, str]:
    email = os.environ.get("COUPANG_EMAIL", "")
    password = os.environ.get("COUPANG_PASSWORD", "")
    if not email or not password:
        raise EnvironmentError(
            "COUPANG_EMAIL 또는 COUPANG_PASSWORD 환경변수가 없습니다. "
            ".env 파일을 확인하세요."
        )
    return email, password


def _is_logged_in() -> bool:
    js = (
        "return document.querySelector("
        "'.header-my-account__user-name, .user-name, [class*=userName]'"
        ") ? 'yes' : 'no';"
    )
    try:
        return get_driver().execute_script(js) == "yes"
    except Exception:
        return False


def _login(email: str, password: str) -> bool:
    logger.info("쿠팡 로그인 시도")
    _navigate("https://login.coupang.com/login/login.pang", wait_sec=3.0)

    encoded_email = url_quote(email)
    encoded_pw = url_quote(password)

    login_js = (
        "(function(){"
        "var e=document.querySelector('input[type=email],input[name=email]');"
        "var p=document.querySelector('input[type=password],input[name=password]');"
        "if(!e||!p){return 'no_form';}"
        f"e.value=decodeURIComponent('{encoded_email}');"
        "e.dispatchEvent(new Event('input',{bubbles:true}));"
        f"p.value=decodeURIComponent('{encoded_pw}');"
        "p.dispatchEvent(new Event('input',{bubbles:true}));"
        "var b=document.querySelector('button[type=submit]');"
        "if(b){b.click();return 'submitted';}"
        "return 'no_button';"
        "})()"
    )

    try:
        result = get_driver().execute_script(login_js)
        logger.info("로그인 폼 입력 결과: %s", result)
    except Exception as exc:
        logger.error("로그인 JS 실행 실패: %s", exc)
        return False

    time.sleep(3)
    if "login" not in _current_url():
        logger.info("로그인 성공")
        return True

    logger.error("로그인 실패: 여전히 로그인 페이지 (%s)", _current_url())
    return False


# ────────────────────────────────────────────────────────────────
# 주문 이력 조회
# ────────────────────────────────────────────────────────────────

ORDER_HISTORY_MONTHS = 3

_ORDER_EXTRACT_JS = (
    "(function(){"
    "var links=Array.from(document.querySelectorAll('a[href]'));"
    "var ids=links.map(function(a){"
    "var m=a.href.match(/\\/(?:vp|np)\\/products\\/([0-9]+)/);"
    "return m?m[1]:null;"
    "}).filter(Boolean);"
    "var dateEls=Array.from(document.querySelectorAll("
    "'[class*=orderDate],[class*=order-date],[class*=OrderDate]'"
    "));"
    "var dates=dateEls.map(function(el){"
    "var m=el.textContent.trim().match(/(\\d{4})[.\\-](\\d{2})[.\\-](\\d{2})/);"
    "return m?m[1]+'-'+m[2]+'-'+m[3]:null;"
    "}).filter(Boolean);"
    "if(dates.length===0){"
    "var all=document.body.innerText;"
    "var ms=all.match(/\\d{4}[.\\-]\\d{2}[.\\-]\\d{2}/g)||[];"
    "dates=[...new Set(ms)];"
    "}"
    "return JSON.stringify({ids:[...new Set(ids)],dates:dates});"
    "})()"
)


def _get_ordered_product_ids() -> set[str]:
    cutoff = datetime.now() - timedelta(days=ORDER_HISTORY_MONTHS * 30)
    ordered_ids: set[str] = set()

    for page_num in range(1, 11):
        url = (
            f"https://www.coupang.com/my/orders/list.pang"
            f"?pageSize=50&pageIndex={page_num}"
        )
        try:
            _navigate(url, wait_sec=3.0)
        except Exception as exc:
            logger.warning("주문 이력 페이지 이동 실패 (p%d): %s", page_num, exc)
            break

        if "login" in _current_url():
            logger.info("주문 이력 조회 중 로그인 필요 — 로그인 시도")
            email, password = _get_credentials()
            if not _login(email, password):
                logger.error("로그인 실패 — 주문 이력 조회 중단")
                break
            try:
                _navigate(url, wait_sec=3.0)
            except Exception as exc:
                logger.warning("로그인 후 이동 실패: %s", exc)
                break

        try:
            raw = _run_js(_ORDER_EXTRACT_JS)
            data: dict = json.loads(raw) if raw else {"ids": [], "dates": []}
        except Exception as exc:
            logger.warning("주문 이력 p%d 추출 실패: %s", page_num, exc)
            break

        page_ids: list[str] = data.get("ids") or []
        if not page_ids:
            logger.info("주문 이력 p%d: 상품 없음 — 종료", page_num)
            break

        ordered_ids.update(page_ids)

        dates: list[str] = data.get("dates") or []
        has_old = any(
            datetime.strptime(d, "%Y-%m-%d") < cutoff
            for d in dates
            if re.match(r"\d{4}-\d{2}-\d{2}$", d)
        )
        if has_old:
            logger.info(
                "주문 이력 p%d: %d개월 이전 주문 발견 — 조회 완료",
                page_num, ORDER_HISTORY_MONTHS,
            )
            break

    logger.info("최근 %d개월 주문 이력 상품 ID: %d개", ORDER_HISTORY_MONTHS, len(ordered_ids))
    return ordered_ids


# ────────────────────────────────────────────────────────────────
# 장바구니 현황 조회
# ────────────────────────────────────────────────────────────────

_CART_IDS_JS = (
    "(function(){"
    "var links=Array.from(document.querySelectorAll('a[href]'));"
    "var ids=links.map(function(a){"
    "var m=a.href.match(/\\/(?:vp|np)\\/products\\/([0-9]+)/);"
    "return m?m[1]:null;"
    "}).filter(Boolean);"
    "return JSON.stringify([...new Set(ids)]);"
    "})()"
)


def _get_cart_product_ids() -> set[str]:
    try:
        _navigate("https://www.coupang.com/cartView.pang", wait_sec=3.0)
        raw = _run_js(_CART_IDS_JS)
        ids: list[str] = json.loads(raw) if raw else []
        logger.info("현재 장바구니 상품 ID: %d개", len(ids))
        return set(ids)
    except Exception as exc:
        logger.warning("장바구니 조회 실패 (중복 체크 생략): %s", exc)
        return set()


def _extract_product_id(url: str) -> str | None:
    m = re.search(r"/(?:vp|np)/products/(\d+)", url)
    return m.group(1) if m else None


# ────────────────────────────────────────────────────────────────
# 장바구니 담기
# ────────────────────────────────────────────────────────────────

_CART_BTN_JS = (
    "(function(){"
    "var btns=Array.from(document.querySelectorAll('button'));"
    "var cb=btns.find(function(b){"
    "return b.textContent.trim().indexOf('장바구니') >= 0 && b.offsetParent !== null;"
    "});"
    "if(cb){cb.click();return 'clicked';}"
    "var b2=document.querySelector('button.prod-cart-btn,#cart-btn');"
    "if(b2&&b2.offsetParent!==null){b2.click();return 'clicked';}"
    "return 'not_found';"
    "})()"
)

_OPTION_POPUP_JS = (
    "return document.querySelector("
    "'.prod-option-popup, .layer-option, [class*=optionLayer]'"
    ") ? 'yes' : 'no';"
)


def _add_one_to_cart(url: str, name: str) -> bool:
    try:
        _navigate(url, wait_sec=4.0)
    except Exception as exc:
        logger.warning("페이지 이동 실패, 스킵: %s — %s", name, exc)
        return False

    if "login" in _current_url():
        logger.info("로그인 필요 감지 — 로그인 시도")
        email, password = _get_credentials()
        if not _login(email, password):
            return False
        _navigate(url, wait_sec=4.0)

    # 장바구니 버튼이 렌더링될 때까지 최대 10초 대기
    try:
        WebDriverWait(get_driver(), 10).until(
            EC.presence_of_element_located(
                (By.XPATH, "//button[contains(text(),'장바구니')]")
            )
        )
    except Exception:
        pass  # 버튼 없으면 JS 시도로 계속 진행

    try:
        result = _run_js(_CART_BTN_JS)
    except Exception as exc:
        logger.warning("장바구니 버튼 JS 실패: %s", exc)
        return False

    if result != "clicked":
        logger.warning("장바구니 버튼 없음, 스킵: %s", name)
        return False

    time.sleep(2)

    try:
        has_popup = _run_js(_OPTION_POPUP_JS) == "yes"
    except Exception:
        has_popup = False

    if has_popup:
        logger.warning("옵션 선택 필요, 자동 담기 불가 — 스킵: %s", name)
        return False

    logger.info("장바구니 담기 성공: %s", name)
    return True


# ────────────────────────────────────────────────────────────────
# 공개 진입점
# ────────────────────────────────────────────────────────────────

def add_products_to_cart(
    products: list,
    max_items: int = MAX_CART_ITEMS,
) -> dict[str, bool]:
    """
    상품을 쿠팡 장바구니에 담습니다.
    이미 장바구니에 있거나 최근 3개월 내 주문한 상품은 스킵합니다.

    Args:
        products: 장바구니에 담을 상품 목록. .name과 .url 속성이 필요합니다.
        max_items: 담을 최대 상품 수 (기본값: MAX_CART_ITEMS).

    Returns:
        {상품명: 성공여부} 딕셔너리
    """
    existing_ids = _get_cart_product_ids()
    ordered_ids = _get_ordered_product_ids()

    top = products[:max_items]
    results: dict[str, bool] = {}

    for product in top:
        product_id = _extract_product_id(product.url)
        if product_id and product_id in existing_ids:
            logger.info("이미 장바구니에 있음, 스킵: %s", product.name)
            results[product.name] = False
            continue
        if product_id and product_id in ordered_ids:
            logger.info(
                "최근 %d개월 내 주문한 상품, 스킵: %s",
                ORDER_HISTORY_MONTHS,
                product.name,
            )
            results[product.name] = False
            continue

        success = _add_one_to_cart(product.url, product.name)
        results[product.name] = success
        if success and product_id:
            existing_ids = existing_ids | {product_id}
        time.sleep(2)

    success_count = sum(results.values())
    logger.info("장바구니 담기 완료: %d/%d개 성공", success_count, len(top))
    return results
