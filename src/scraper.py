"""
쿠팡 스크래핑 모듈.
Playwright를 사용해 과자 상품을 검색하고 필터링합니다.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from playwright.async_api import BrowserContext, Page, async_playwright
from pycookiecheat import chrome_cookies

logger = logging.getLogger(__name__)


def _load_coupang_cookies() -> list[dict]:
    """Chrome에서 쿠팡 쿠키를 읽어 Playwright 형식으로 변환합니다."""
    try:
        raw = chrome_cookies("https://www.coupang.com")
        cookies = [
            {"name": k, "value": v, "domain": ".coupang.com", "path": "/"}
            for k, v in raw.items()
        ]
        logger.info("Chrome 쿠키 %d개 로드 완료", len(cookies))
        return cookies
    except Exception as exc:
        logger.warning("Chrome 쿠키 로드 실패 (쿠키 없이 진행): %s", exc)
        return []

SEARCH_QUERIES = ["신상 과자", "인기 과자"]
TOP_N = 20
MAX_PRICE_PER_10G = 180.0
COUPANG_BASE_URL = "https://www.coupang.com"
SEARCH_URL = "https://www.coupang.com/np/search?q={query}&channel=user&component=&eventCategory=SRP&trcid=&traid=&sorter=scoreDesc&minPrice=&maxPrice=&priceRange=&filterType=&listSize=72&filter=&isPriceRange=false&brand=&offerCondition=&rating=0&page=1&rocketAll=false&searchIndexingToken=&backgroundColor="

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

WEIGHT_PATTERN = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(?:kg|KG|킬로그램)",
    re.IGNORECASE,
)
GRAM_PATTERN = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(?:g|G|그램|gr)",
    re.IGNORECASE,
)


@dataclass
class Product:
    name: str
    url: str
    price: int
    weight_g: float
    review_count: int
    review_score: float
    price_per_10g: float = field(init=False)

    def __post_init__(self) -> None:
        self.price_per_10g = round(self.price / (self.weight_g / 10), 2)

    @property
    def score(self) -> float:
        return self.review_count * self.review_score


def _parse_weight_grams(text: str) -> float | None:
    """상품명 또는 용량 텍스트에서 그램 단위 무게를 추출합니다."""
    kg_match = WEIGHT_PATTERN.search(text)
    if kg_match:
        kg_value = float(kg_match.group(1).replace(",", ""))
        return kg_value * 1000

    g_match = GRAM_PATTERN.search(text)
    if g_match:
        return float(g_match.group(1).replace(",", ""))

    return None


def _parse_price(text: str) -> int | None:
    """가격 텍스트에서 숫자를 추출합니다."""
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else None


def _parse_review_count(text: str) -> int:
    """리뷰 수 텍스트에서 숫자를 추출합니다."""
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else 0


def _parse_review_score(text: str) -> float:
    """리뷰 점수 텍스트에서 float를 추출합니다."""
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    return float(match.group(1)) if match else 0.0


async def _apply_stealth(page: Page) -> None:
    """기본 봇 탐지 우회 설정을 적용합니다."""
    await page.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
        Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
        Object.defineProperty(navigator, 'languages', { get: () => ['ko-KR', 'ko', 'en-US', 'en'] });
        window.chrome = { runtime: {} };
    """)


async def _search_via_homepage(page: Page, query: str) -> None:
    """홈페이지 검색창에 타이핑해서 검색 결과 페이지로 이동합니다."""
    await page.goto("https://www.coupang.com", wait_until="domcontentloaded", timeout=30000)
    await page.wait_for_timeout(3000)  # Akamai JS 쿠키 세팅 대기

    search_input = await page.query_selector("input#headerSearchKeyword, input[name='q'], input[placeholder*='검색']")
    if not search_input:
        raise RuntimeError("홈페이지에서 검색창을 찾지 못했습니다.")

    await search_input.click()
    await page.wait_for_timeout(500)
    await search_input.type(query, delay=80)  # 사람처럼 천천히 타이핑
    await page.wait_for_timeout(500)
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(3000)


async def _scrape_query(page: Page, query: str) -> list[Product]:
    """단일 검색어로 상품 목록을 스크래핑합니다."""
    products: list[Product] = []

    try:
        await _search_via_homepage(page, query)

        if "Access Denied" in await page.title():
            logger.error("검색어 '%s': Access Denied 발생", query)
            return products

        items = await page.query_selector_all(
            "li.search-product:not(.search-product--ad)"
        )
        items = items[:TOP_N]

        for item in items:
            product = await _parse_item(item)
            if product is not None:
                products.append(product)

    except Exception as exc:
        logger.error("쿼리 '%s' 스크래핑 실패: %s", query, exc)

    return products


async def _parse_item(item) -> Product | None:
    """개별 상품 엘리먼트에서 Product 객체를 파싱합니다."""
    try:
        name_el = await item.query_selector("div.name")
        name = (await name_el.inner_text()).strip() if name_el else ""

        link_el = await item.query_selector("a.search-product-link")
        href = await link_el.get_attribute("href") if link_el else ""
        url = f"{COUPANG_BASE_URL}{href}" if href and href.startswith("/") else href

        price_el = await item.query_selector("strong.price-value")
        price_text = (await price_el.inner_text()).strip() if price_el else ""
        price = _parse_price(price_text)

        if not price:
            logger.debug("가격 파싱 실패, 상품 스킵: %s", name)
            return None

        # 용량은 상품명에서 우선 파싱, 없으면 스킵
        weight_g = _parse_weight_grams(name)
        if weight_g is None:
            logger.debug("용량 파싱 실패, 상품 스킵: %s", name)
            return None

        review_count_el = await item.query_selector("span.rating-total-count")
        review_count_text = (
            await review_count_el.inner_text()
        ).strip() if review_count_el else "0"
        review_count = _parse_review_count(review_count_text)

        review_score_el = await item.query_selector("em.rating")
        review_score_text = (
            await review_score_el.inner_text()
        ).strip() if review_score_el else "0"
        review_score = _parse_review_score(review_score_text)

        return Product(
            name=name,
            url=url,
            price=price,
            weight_g=weight_g,
            review_count=review_count,
            review_score=review_score,
        )

    except Exception as exc:
        logger.warning("상품 파싱 오류 (스킵): %s", exc)
        return None


def _deduplicate(products: list[Product]) -> list[Product]:
    """URL 기준으로 중복 상품을 제거합니다."""
    seen: set[str] = set()
    unique: list[Product] = []
    for p in products:
        if p.url not in seen:
            seen.add(p.url)
            unique.append(p)
    return unique


def _filter_and_sort(products: list[Product]) -> list[Product]:
    """10g당 가격 필터 및 리뷰 기준 정렬을 적용합니다."""
    filtered = [p for p in products if p.price_per_10g <= MAX_PRICE_PER_10G]
    return sorted(filtered, key=lambda p: p.score, reverse=True)


async def scrape_products() -> list[Product]:
    """모든 검색어로 상품을 스크래핑하고 필터/정렬된 결과를 반환합니다."""
    all_products: list[Product] = []

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            headless=False,
            ignore_default_args=["--enable-automation"],
            args=[
                "--no-first-run",
                "--no-default-browser-check",
                "--window-position=2000,2000",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            locale="ko-KR",
            user_agent=USER_AGENT,
        )
        # Chrome 실제 세션 쿠키 주입
        cookies = _load_coupang_cookies()
        if cookies:
            await context.add_cookies(cookies)

        page = await context.new_page()
        await _apply_stealth(page)

        for i, query in enumerate(SEARCH_QUERIES):
            logger.info("검색어 '%s' 스크래핑 시작", query)
            results = await _scrape_query(page, query)
            logger.info("검색어 '%s': %d개 파싱 완료", query, len(results))
            all_products.extend(results)
            if i < len(SEARCH_QUERIES) - 1:
                await asyncio.sleep(3)

        await browser.close()

    deduped = _deduplicate(all_products)
    final = _filter_and_sort(deduped)
    logger.info("최종 후보 상품: %d개 (필터 전: %d개)", len(final), len(deduped))
    return final
