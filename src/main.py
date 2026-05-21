"""
snack-bot 진입점.
Safari(AppleScript) 기반: 스크래핑 → Notion 중복 체크 → 장바구니 담기
"""
from __future__ import annotations

import logging
import sys

from dotenv import load_dotenv

from src.browser import close_browser
from src.cart import (
    MAX_CART_ITEMS,
    _get_credentials,
    _login,
    _navigate,
    add_products_to_cart,
)
from src.notion_client import (
    fetch_registered_items,
    fetch_requested_snacks,
    filter_new_products,
)
from src.safari_scraper import scrape_products

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def run() -> int:
    """메인 파이프라인을 실행하고 종료 코드를 반환합니다."""
    logger.info("=== snack-bot 시작 ===")

    # 0단계: 쿠팡 로그인 (로그인 상태여야 다중 페이지 스크래핑 가능)
    logger.info("[0/3] 쿠팡 로그인")
    try:
        email, password = _get_credentials()
        _navigate("https://www.coupang.com", wait_sec=2.0)
        _login(email, password)
    except Exception as exc:
        logger.warning("로그인 실패 (1페이지만 수집됩니다): %s", exc)

    # 1단계: 쿠팡 스크래핑
    logger.info("[1/3] 쿠팡 상품 스크래핑 시작")
    try:
        products = scrape_products()
    except Exception as exc:
        logger.error("스크래핑 오류: %s", exc, exc_info=True)
        products = []

    if not products:
        logger.warning("스크래핑된 상품이 없습니다.")
        return 1

    logger.info("스크래핑 완료: %d개", len(products))

    # 2단계: Notion 중복 체크 + 간식신청 탭 조회
    logger.info("[2/3] Notion 중복 체크 및 간식신청 조회 시작")
    try:
        product_ids, snack_names = fetch_registered_items()
        new_products = filter_new_products(products, product_ids, snack_names)
    except Exception as exc:
        logger.error("Notion 중복 체크 오류: %s", exc, exc_info=True)
        new_products = products

    try:
        requested_snacks = fetch_requested_snacks()
    except Exception as exc:
        logger.error("간식신청 조회 오류: %s", exc, exc_info=True)
        requested_snacks = []

    logger.info("신규 스크래핑 후보: %d개 / 간식신청 항목: %d개", len(new_products), len(requested_snacks))

    if not new_products and not requested_snacks:
        logger.info("담을 상품 없음 (스크래핑 신규 없음, 간식신청도 없음).")
        return 0

    # 3단계: 장바구니 담기 — 간식신청 항목 우선, 이후 스크래핑 신규 상품
    logger.info("[3/3] 장바구니 담기 시작")
    combined = list(requested_snacks) + new_products
    max_items = len(requested_snacks) + MAX_CART_ITEMS
    try:
        cart_results = add_products_to_cart(combined, max_items=max_items)
    except Exception as exc:
        logger.error("장바구니 담기 오류: %s", exc, exc_info=True)
        cart_results = {}

    success_count = sum(cart_results.values()) if cart_results else 0
    logger.info("=== snack-bot 완료: 장바구니 %d개 성공 ===", success_count)

    close_browser()
    return 0 if success_count > 0 else 1


def main() -> None:
    sys.exit(run())


if __name__ == "__main__":
    main()
