"""
undetected-chromedriver 기반 쿠팡 스크래핑 모듈.
Windows/macOS 모두 지원하며 Akamai 봇 탐지를 우회합니다.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from urllib.parse import quote

from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from src.browser import get_driver

logger = logging.getLogger(__name__)

SEARCH_QUERIES = ["신상 과자", "인기 과자"]
MAX_PAGES = 5
TOP_N = 20
MAX_PRICE_PER_10G = 180.0

WEIGHT_KG_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*kg", re.IGNORECASE)
WEIGHT_G_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:g|gr|그램)(?!\w)", re.IGNORECASE)
QUANTITY_RE = re.compile(r",\s*(\d+)\s*개")


@dataclass
class Product:
    name: str
    url: str
    price: int
    weight_g: float
    review_count: int
    review_score: float
    source_query: str = ""
    search_rank: int = 0
    quantity: int = 1
    price_per_10g: float = field(init=False)

    def __post_init__(self) -> None:
        self.price_per_10g = round(self.price / (self.weight_g / 10), 2)

    @property
    def score(self) -> float:
        return self.review_count * self.review_score

    @property
    def quantity_priority(self) -> int:
        return 0 if self.quantity in (3, 4) else 1


# ────────────────────────────────────────────────────────────────
# Selenium 유틸리티
# ────────────────────────────────────────────────────────────────

def _navigate(url: str, wait_sec: float = 4.0, *, use_js: bool = False) -> None:
    """페이지를 이동하고 로드 완료까지 대기합니다.

    Args:
        use_js: True이면 window.location.href로 이동 (Referer 유지, 로그인 세션 보존).
    """
    driver = get_driver()
    if use_js:
        safe = url.replace('"', "%22")
        driver.execute_script(f'window.location.href="{safe}"')
    else:
        driver.get(url)
    time.sleep(wait_sec)


def _run_js(js: str) -> str:
    """현재 페이지에서 JS를 실행하고 결과를 문자열로 반환합니다."""
    # Selenium execute_script는 최상위 레벨에 return이 필요합니다.
    script = js if js.strip().startswith("return") else f"return {js}"
    result = get_driver().execute_script(script)
    return str(result) if result is not None else ""


def _wait_for_selector(css: str, max_wait: int = 15) -> bool:
    """css 셀렉터 요소가 나타날 때까지 최대 max_wait초 대기합니다."""
    try:
        WebDriverWait(get_driver(), max_wait).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, css))
        )
        return True
    except Exception:
        return False


def _current_url() -> str:
    return get_driver().current_url


# ────────────────────────────────────────────────────────────────
# 상품 데이터 추출 JS
# ────────────────────────────────────────────────────────────────

_EXTRACT_JS = (
    "(function(){"
    "var items=Array.from(document.querySelectorAll('li[class*=ProductUnit]'));"
    "var results=[];"
    "for(var i=0;i<items.length;i++){"
    "var el=items[i];"
    "var linkEl=el.querySelector('a');"
    "if(!linkEl) continue;"
    "var href=linkEl.href;"
    "if(href.indexOf('srp_product_ads')>=0||href.indexOf('korePlacement')>=0) continue;"
    "var nameEl=el.querySelector('[class*=productName]');"
    "var name=nameEl?nameEl.textContent.trim():'';"
    "if(!name) continue;"
    "var priceSpans=el.querySelectorAll('[class*=PriceArea] span');"
    "var priceText='';"
    "var price10gText='';"
    "for(var j=0;j<priceSpans.length;j++){"
    "var t=priceSpans[j].textContent.trim();"
    "if(t.indexOf('10g')>=0) price10gText=t;"
    "else if(t.indexOf('원')>=0) priceText=t;"
    "}"
    "if(!priceText) continue;"
    "var ratingEl=el.querySelector('[class*=ProductRating] [aria-label]');"
    "var rating=ratingEl?ratingEl.getAttribute('aria-label'):'0';"
    "var reviewEl=el.querySelector('[class*=ProductRating] span');"
    "var reviewCount=reviewEl?reviewEl.textContent.replace(/[^0-9]/g,''):'0';"
    "var isRocket=el.querySelector('[data-badge-id*=ROCKET]')!==null?'true':'false';"
    "results.push({name:name,price:priceText.replace(/[^0-9]/g,''),price10g:price10gText,"
    "rating:rating,reviewCount:reviewCount,url:href,isRocket:isRocket});"
    "if(results.length>=72) break;"
    "}"
    "return JSON.stringify(results);"
    "})()"
)


# ────────────────────────────────────────────────────────────────
# 파싱 유틸리티
# ────────────────────────────────────────────────────────────────

def _parse_weight(text: str) -> float | None:
    kg = WEIGHT_KG_RE.search(text)
    if kg:
        return float(kg.group(1).replace(",", "")) * 1000
    g = WEIGHT_G_RE.search(text)
    if g:
        return float(g.group(1).replace(",", ""))
    return None


def _parse_quantity(name: str) -> int:
    m = QUANTITY_RE.search(name)
    return int(m.group(1)) if m else 1


_PRICE_10G_RE = re.compile(r"10g당\s*(\d[\d,]*)")


def _parse_price_per_10g(text: str) -> float | None:
    m = _PRICE_10G_RE.search(text)
    return float(m.group(1).replace(",", "")) if m else None


def _parse_raw_items(
    raw: list[dict],
    source_query: str = "",
    rank_offset: int = 0,
) -> list[Product]:
    products: list[Product] = []
    for idx, item in enumerate(raw):
        try:
            price = int(item.get("price") or 0)
            if price == 0:
                continue

            p10g = _parse_price_per_10g(item.get("price10g", ""))
            if p10g is None:
                weight = _parse_weight(item.get("name", ""))
                if weight is None:
                    logger.debug("용량/10g가격 없음, 스킵: %s", item.get("name"))
                    continue
                p10g = price / (weight / 10)
            else:
                weight = price / p10g * 10

            if item.get("isRocket") != "true":
                logger.debug("로켓배송 아님, 스킵: %s", item.get("name"))
                continue

            products.append(Product(
                name=item["name"],
                url=item["url"],
                price=price,
                weight_g=round(weight, 1),
                review_count=int(item.get("reviewCount") or 0),
                review_score=float(item.get("rating") or 0),
                source_query=source_query,
                search_rank=rank_offset + idx + 1,
                quantity=_parse_quantity(item["name"]),
            ))
        except (ValueError, KeyError) as exc:
            logger.debug("파싱 스킵: %s", exc)
    return products


# ────────────────────────────────────────────────────────────────
# 스크래핑 파이프라인
# ────────────────────────────────────────────────────────────────

def _scrape_page(query: str, page: int, rank_offset: int) -> list[Product]:
    url = (
        f"https://www.coupang.com/np/search?q={quote(query)}"
        f"&sorter=scoreDesc&listSize=72&page={page}"
    )
    logger.info("'%s' %d페이지 스크래핑", query, page)
    # 2페이지부터는 JS 이동으로 로그인 세션·Referer 유지
    _navigate(url, wait_sec=5.0, use_js=(page > 1))

    if not _wait_for_selector("li[class*=ProductUnit]", max_wait=20):
        logger.warning("'%s' %d페이지: 상품 목록 로드 실패", query, page)
        return []

    try:
        raw_json = _run_js(_EXTRACT_JS)
        raw: list[dict] = json.loads(raw_json)
        products = _parse_raw_items(raw, source_query=query, rank_offset=rank_offset)
        logger.info("  → %d개 파싱", len(products))
        return products
    except Exception as exc:
        logger.error("'%s' %d페이지 추출 실패: %s", query, page, exc)
        return []


def _scrape_query(query: str) -> list[Product]:
    all_products: list[Product] = []
    rank_offset = 0
    for page_num in range(1, MAX_PAGES + 1):
        page_products = _scrape_page(query, page_num, rank_offset)
        all_products.extend(page_products)
        if not page_products:
            logger.info("'%s' %d페이지 결과 없음 — 순회 종료", query, page_num)
            break
        rank_offset += len(page_products)
        time.sleep(1.5)
    logger.info("'%s' 전체 수집: %d개", query, len(all_products))
    return all_products


TOP_N_PER_QUERY = TOP_N // len(SEARCH_QUERIES)

# 가중치 샘플링 풀 크기: TOP_N_PER_QUERY의 몇 배에서 뽑을지
_POOL_MULTIPLIER = 4


def _filter_by_price(products: list[Product]) -> list[Product]:
    return [p for p in products if p.price_per_10g <= MAX_PRICE_PER_10G]


def _rank_for_query(products: list[Product], query: str) -> list[Product]:
    """1차 정렬만 수행합니다. 최종 선택은 가중치 샘플링으로 결정됩니다."""
    if query == "신상 과자":
        return sorted(products, key=lambda p: (p.quantity_priority, p.search_rank))
    return sorted(products, key=lambda p: (p.quantity_priority, -p.score))


def _weighted_sample(pool: list[Product], n: int) -> list[Product]:
    """순위 기반 가중치 비복원 샘플링.

    상위권 상품이 뽑힐 확률이 높지만, 하위권도 뽑힐 수 있어
    매번 같은 상품만 나오지 않도록 다양성을 확보합니다.

    가중치: 1등=len(pool), 2등=len(pool)-1, ... (선형 역순)
    """
    if len(pool) <= n:
        return list(pool)

    # 역순위 가중치 (높을수록 상위권)
    weights = list(range(len(pool), 0, -1))

    selected: list[Product] = []
    remaining = list(pool)
    remaining_weights = list(weights)

    for _ in range(n):
        if not remaining:
            break
        (chosen,) = random.choices(remaining, weights=remaining_weights, k=1)
        idx = remaining.index(chosen)
        selected.append(chosen)
        remaining.pop(idx)
        remaining_weights.pop(idx)

    return selected


def scrape_products() -> list[Product]:
    """모든 검색어를 스크래핑하고 가중치 샘플링으로 다양한 결과를 반환합니다."""
    per_query: dict[str, list[Product]] = {}
    for query in SEARCH_QUERIES:
        per_query[query] = _scrape_query(query)
        time.sleep(2)

    final: list[Product] = []
    seen_urls: set[str] = set()

    for query in SEARCH_QUERIES:
        candidates = _filter_by_price(per_query[query])
        ranked = _rank_for_query(candidates, query)

        # 풀을 넓게 잡고 가중치 샘플링으로 선택
        pool_size = TOP_N_PER_QUERY * _POOL_MULTIPLIER
        pool = [p for p in ranked if p.url not in seen_urls][:pool_size]
        sampled = _weighted_sample(pool, TOP_N_PER_QUERY)

        for p in sampled:
            seen_urls.add(p.url)
            final.append(p)

        logger.info("'%s' 최종 선택: %d개 (풀 %d개)", query, len(sampled), len(pool))

    logger.info("전체 최종 후보: %d개", len(final))
    return final
