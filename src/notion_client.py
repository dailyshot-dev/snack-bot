"""
Notion API 연동 모듈.
최근 90일 이내 등록된 쿠팡 링크를 조회해 중복을 체크합니다.
URL 정규화(상품 ID 추출) 및 간식이름 기반 중복 탐지를 지원합니다.
"""
from __future__ import annotations

import logging
import os
import re
import warnings
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import requests

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class RequestedSnack:
    """Notion '간식신청' 탭에서 가져온 구매 요청 항목."""
    name: str
    url: str


NOTION_API_VERSION = "2022-06-28"
NOTION_BASE_URL = "https://api.notion.com/v1"
DATABASE_ID = "99cdb006-092c-4b6e-8ce8-e8b916701ce5"
LOOKBACK_DAYS = 90
URL_PROPERTY_NAME = "쿠팡 링크"
SNACK_NAME_PROPERTY_NAME = "간식이름"

# 쿠팡 상품 ID 추출 정규식: /vp/products/{id} 또는 /np/products/{id}
_COUPANG_PRODUCT_ID_RE = re.compile(r"(?:vp|np)/products/(\d+)")


def _get_token() -> str:
    token = os.environ.get("NOTION_TOKEN")
    if not token:
        raise EnvironmentError(
            "환경변수 NOTION_TOKEN이 설정되지 않았습니다. "
            ".env 파일 또는 환경변수를 확인하세요."
        )
    return token


def _build_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_API_VERSION,
        "Content-Type": "application/json",
    }


def _build_filter(since_iso: str) -> dict:
    """최근 LOOKBACK_DAYS 이내 생성된 항목 필터를 반환합니다."""
    return {
        "filter": {
            "timestamp": "created_time",
            "created_time": {
                "after": since_iso,
            },
        }
    }


def extract_coupang_product_id(url: str) -> str | None:
    """
    쿠팡 URL에서 상품 ID를 추출합니다.

    반환값:
        상품 ID 문자열 (예: "8603854666"), URL이 아니거나 상품 경로가 없으면 None.
    """
    match = _COUPANG_PRODUCT_ID_RE.search(url)
    return match.group(1) if match else None


def _normalize_snack_name(name: str) -> str:
    """간식이름을 소문자로 변환하고 공백을 제거한 정규화 문자열을 반환합니다."""
    return name.lower().replace(" ", "")


def _extract_items_from_results(
    results: list[dict],
) -> tuple[set[str], set[str]]:
    """
    Notion 쿼리 결과에서 쿠팡 상품 ID 집합과 간식이름 집합을 추출합니다.

    반환값:
        (product_ids, snack_names) 튜플
        - product_ids: 쿠팡 상품 ID 집합 (URL에서 추출)
        - snack_names: 간식이름 집합 (소문자, 공백 제거)
    """
    product_ids: set[str] = set()
    snack_names: set[str] = set()

    for page in results:
        props = page.get("properties", {})

        # 쿠팡 링크 → 상품 ID 추출
        url_prop = props.get(URL_PROPERTY_NAME, {})
        prop_type = url_prop.get("type")

        if prop_type == "url":
            raw_url = url_prop.get("url") or ""
            pid = extract_coupang_product_id(raw_url)
            if pid:
                product_ids.add(pid)
        elif prop_type == "rich_text":
            for rt in url_prop.get("rich_text", []):
                raw_url = rt.get("plain_text", "")
                pid = extract_coupang_product_id(raw_url)
                if pid:
                    product_ids.add(pid)

        # 간식이름 추출
        name_prop = props.get(SNACK_NAME_PROPERTY_NAME, {})
        title_items = name_prop.get("title", [])
        for title_rt in title_items:
            text = title_rt.get("plain_text", "").strip()
            if text:
                snack_names.add(_normalize_snack_name(text))

    return product_ids, snack_names


def _extract_urls_from_results(results: list[dict]) -> set[str]:
    """
    Notion 쿼리 결과에서 쿠팡 링크 URL 집합을 추출합니다.

    .. deprecated::
        fetch_registered_items() 사용을 권장합니다.
    """
    urls: set[str] = set()
    for page in results:
        props = page.get("properties", {})
        url_prop = props.get(URL_PROPERTY_NAME, {})
        prop_type = url_prop.get("type")

        if prop_type == "url":
            value = url_prop.get("url")
            if value:
                urls.add(value)
        elif prop_type == "rich_text":
            for rt in url_prop.get("rich_text", []):
                text = rt.get("plain_text", "")
                if text:
                    urls.add(text)

    return urls


def _query_notion_pages(
    headers: dict[str, str],
    endpoint: str,
    payload: dict,
) -> list[dict]:
    """Notion DB를 페이지네이션하며 전체 결과를 반환합니다."""
    all_results: list[dict] = []
    has_more = True
    start_cursor: str | None = None

    while has_more:
        body = dict(payload)
        if start_cursor:
            body["start_cursor"] = start_cursor

        try:
            resp = requests.post(endpoint, headers=headers, json=body, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except requests.HTTPError as exc:
            logger.error("Notion API HTTP 오류: %s — %s", exc, resp.text)
            break
        except requests.RequestException as exc:
            logger.error("Notion API 요청 실패: %s", exc)
            break

        all_results.extend(data.get("results", []))
        has_more = data.get("has_more", False)
        start_cursor = data.get("next_cursor")

    return all_results


def fetch_registered_items() -> tuple[set[str], set[str]]:
    """
    Notion DB에서 최근 LOOKBACK_DAYS 이내 등록된 항목을 조회합니다.

    반환값:
        (product_ids, snack_names) 튜플
        - product_ids: 쿠팡 상품 ID 집합 (URL에서 추출)
        - snack_names: 간식이름 집합 (소문자, 공백 제거)

    API 오류 발생 시 빈 집합 튜플을 반환하고 로그를 남깁니다.
    """
    try:
        token = _get_token()
    except EnvironmentError as exc:
        logger.error("%s", exc)
        return set(), set()

    headers = _build_headers(token)
    since = (datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)).isoformat()
    payload = _build_filter(since)
    endpoint = f"{NOTION_BASE_URL}/databases/{DATABASE_ID}/query"

    results = _query_notion_pages(headers, endpoint, payload)
    product_ids, snack_names = _extract_items_from_results(results)

    logger.info(
        "Notion 기등록 항목 조회 완료 — 상품 ID: %d개, 간식이름: %d개",
        len(product_ids),
        len(snack_names),
    )
    return product_ids, snack_names


def fetch_registered_urls() -> set[str]:
    """
    Notion DB에서 최근 LOOKBACK_DAYS 이내에 등록된 쿠팡 링크 URL 집합을 반환합니다.

    .. deprecated::
        fetch_registered_items() 사용을 권장합니다.
        이 함수는 하위 호환성 유지를 위해 잔존합니다.
    """
    warnings.warn(
        "fetch_registered_urls()는 deprecated입니다. "
        "fetch_registered_items()를 사용하세요.",
        DeprecationWarning,
        stacklevel=2,
    )
    try:
        token = _get_token()
    except EnvironmentError as exc:
        logger.error("%s", exc)
        return set()

    headers = _build_headers(token)
    since = (datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)).isoformat()
    payload = _build_filter(since)
    endpoint = f"{NOTION_BASE_URL}/databases/{DATABASE_ID}/query"

    results = _query_notion_pages(headers, endpoint, payload)
    all_urls = _extract_urls_from_results(results)

    logger.info("Notion에서 기등록 URL %d개 조회 완료", len(all_urls))
    return all_urls


def fetch_requested_snacks() -> list[RequestedSnack]:
    """
    Notion '간식신청' 탭 항목을 반환합니다.

    조건: 구매여부(정리용)가 비어 있고 쿠팡 링크가 존재하는 항목.
    API 오류 발생 시 빈 목록을 반환하고 로그를 남깁니다.
    """
    try:
        token = _get_token()
    except EnvironmentError as exc:
        logger.error("%s", exc)
        return []

    headers = _build_headers(token)
    payload = {
        "filter": {
            "and": [
                {
                    "property": "구매여부(정리용)",
                    "select": {"is_empty": True},
                },
                {
                    "property": "쿠팡 링크",
                    "url": {"is_not_empty": True},
                },
            ]
        }
    }
    endpoint = f"{NOTION_BASE_URL}/databases/{DATABASE_ID}/query"

    results = _query_notion_pages(headers, endpoint, payload)
    snacks: list[RequestedSnack] = []

    for page in results:
        props = page.get("properties", {})

        name_prop = props.get(SNACK_NAME_PROPERTY_NAME, {})
        name = "".join(
            t.get("plain_text", "") for t in name_prop.get("title", [])
        ).strip()
        if not name:
            continue

        url_prop = props.get(URL_PROPERTY_NAME, {})
        url = url_prop.get("url") or ""
        if not url:
            continue

        # 쿠팡 도메인 URL만 허용
        if "coupang.com" not in url:
            logger.debug("쿠팡 URL 아님, 스킵: %s (%s)", name, url[:60])
            continue

        snacks.append(RequestedSnack(name=name, url=url))

    logger.info("간식신청 탭 조회 완료 — %d개", len(snacks))
    return snacks


def filter_new_products(
    products: list,
    product_ids: set[str],
    snack_names: set[str],
) -> list:
    """
    이미 Notion에 등록된 상품을 두 가지 기준으로 제외합니다.

    제외 조건 (하나라도 해당하면 제외):
    1. 상품 URL에서 추출한 쿠팡 상품 ID가 product_ids에 존재
    2. 정규화된 상품명이 snack_names의 어느 항목을 포함(in)

    반환값:
        신규 상품 목록 (불변 — 원본 products 리스트 수정 없음)
    """
    new_products: list = []

    for product in products:
        pid = extract_coupang_product_id(product.url)
        if pid and pid in product_ids:
            logger.debug("상품 ID 중복 제외: %s (ID: %s)", product.name, pid)
            continue

        normalized_name = _normalize_snack_name(product.name)
        if any(registered in normalized_name for registered in snack_names):
            logger.debug("이름 중복 제외: %s", product.name)
            continue

        new_products.append(product)

    excluded = len(products) - len(new_products)
    if excluded:
        logger.info("중복 제외: %d개 → 신규 후보: %d개", excluded, len(new_products))

    return new_products
