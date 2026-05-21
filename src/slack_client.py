"""
Slack API 연동 모듈.
'권일' 사용자를 검색해 DM으로 상품 목록을 Block Kit 형태로 발송합니다.
"""
from __future__ import annotations

import logging
import os

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

logger = logging.getLogger(__name__)

TARGET_USER_NAME = "권일"
MAX_PRODUCTS = 5


def _get_token() -> str:
    token = os.environ.get("SLACK_BOT_TOKEN")
    if not token:
        raise EnvironmentError(
            "환경변수 SLACK_BOT_TOKEN이 설정되지 않았습니다. "
            ".env 파일 또는 환경변수를 확인하세요."
        )
    return token


def _find_user_id(client: WebClient, display_name: str) -> str | None:
    """유저 이름으로 Slack 유저 ID를 검색합니다."""
    try:
        resp = client.users_list()
        members = resp.get("members", [])
        for member in members:
            if member.get("deleted"):
                continue
            profile = member.get("profile", {})
            real_name = profile.get("real_name", "")
            display = profile.get("display_name", "")
            if display_name in (real_name, display):
                logger.info("유저 '%s' 찾음: %s", display_name, member["id"])
                return member["id"]
    except SlackApiError as exc:
        logger.error("users.list 호출 실패: %s", exc.response["error"])

    logger.warning("유저 '%s'를 찾지 못했습니다.", display_name)
    return None


def _open_dm_channel(client: WebClient, user_id: str) -> str | None:
    """유저 ID로 DM 채널을 열고 채널 ID를 반환합니다."""
    try:
        resp = client.conversations_open(users=[user_id])
        return resp["channel"]["id"]
    except SlackApiError as exc:
        logger.error("conversations.open 실패: %s", exc.response["error"])
        return None


def _build_product_section(
    product, rank: int, cart_added: bool | None = None
) -> list[dict]:
    """단일 상품에 대한 Block Kit 섹션을 생성합니다."""
    medal = {1: ":first_place_medal:", 2: ":second_place_medal:", 3: ":third_place_medal:"}.get(rank, f"{rank}.")
    review_bar = ":star:" * round(product.review_score)

    if cart_added is True:
        cart_status = " :white_check_mark: 장바구니 담김"
    elif cart_added is False:
        cart_status = " :x: 담기 실패 (수동 확인 필요)"
    else:
        cart_status = ""

    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"{medal} *{product.name}*{cart_status}\n"
                    f"• 가격: *{product.price:,}원* | 용량: {product.weight_g:g}g\n"
                    f"• 10g당 가격: *{product.price_per_10g:.0f}원*\n"
                    f"• 리뷰: {review_bar} {product.review_score} "
                    f"({product.review_count:,}개)\n"
                    f"• <{product.url}|쿠팡 링크>"
                ),
            },
        },
        {"type": "divider"},
    ]


def _build_blocks(products: list, cart_results: dict[str, bool] | None = None) -> list[dict]:
    """전체 메시지 Block Kit 구조를 생성합니다."""
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": ":cookie: 이번 주 간식 추천 목록",
                "emoji": True,
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"10g당 *{180}원 이하*, 리뷰 점수·수 기준 상위 {len(products)}개 상품입니다.\n"
                    "마음에 드는 상품을 신청해 주세요! :raised_hands:"
                ),
            },
        },
        {"type": "divider"},
    ]

    for rank, product in enumerate(products, start=1):
        cart_added = cart_results.get(product.name) if cart_results is not None else None
        blocks.extend(_build_product_section(product, rank, cart_added))

    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": ":robot_face: 자동 발송 | snack-bot",
                }
            ],
        }
    )
    return blocks


def send_snack_recommendations(
    products: list, cart_results: dict[str, bool] | None = None
) -> bool:
    """
    추천 상품 목록을 '권일'에게 Slack DM으로 발송합니다.

    Args:
        products: 추천 상품 목록
        cart_results: {상품명: 장바구니 담기 성공여부} (없으면 상태 표시 생략)

    Returns:
        발송 성공 여부
    """
    try:
        token = _get_token()
    except EnvironmentError as exc:
        logger.error("%s", exc)
        return False

    client = WebClient(token=token)
    top_products = products[:MAX_PRODUCTS]

    if not top_products:
        logger.warning("발송할 상품이 없습니다.")
        return False

    user_id = _find_user_id(client, TARGET_USER_NAME)
    if not user_id:
        return False

    channel_id = _open_dm_channel(client, user_id)
    if not channel_id:
        return False

    blocks = _build_blocks(top_products, cart_results)

    try:
        client.chat_postMessage(
            channel=channel_id,
            text=f"이번 주 간식 추천 목록 ({len(top_products)}개)",
            blocks=blocks,
        )
        logger.info("Slack DM 발송 완료 → %s (%d개 상품)", TARGET_USER_NAME, len(top_products))
        return True
    except SlackApiError as exc:
        logger.error("chat.postMessage 실패: %s", exc.response["error"])
        return False
