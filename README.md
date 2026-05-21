# snack-bot

매주 금요일 오전 11시(KST)에 쿠팡에서 과자를 검색해 가성비 좋은 상품을 Slack DM으로 추천해 주는 자동화 봇입니다.

## 동작 방식

1. 쿠팡에서 "신상 과자", "인기 과자" 검색 → 상위 20개씩 수집
2. 10g당 가격 180원 이하 필터 적용
3. Notion DB에서 최근 30일 이내 등록된 URL 중복 제거
4. 리뷰 수 × 리뷰 점수 기준 상위 5개를 Slack DM으로 발송

## 설치

```bash
# 의존성 설치
pip install -r requirements.txt

# Playwright 브라우저 설치
playwright install chromium
```

## 환경변수 설정

```bash
cp .env.example .env
# .env 파일을 열어 아래 값을 채워주세요.
```

| 변수명 | 설명 |
|--------|------|
| `NOTION_TOKEN` | Notion Integration 시크릿 키 |
| `SLACK_BOT_TOKEN` | Slack 봇 OAuth 토큰 (`xoxb-...`) |

## Slack 봇 생성 방법

1. [api.slack.com/apps](https://api.slack.com/apps) 접속 후 **Create New App** 클릭
2. **From scratch** 선택 → 앱 이름 입력 → 워크스페이스 선택
3. **OAuth & Permissions** 메뉴에서 **Bot Token Scopes** 추가:
   - `users:read` — 유저 목록 조회
   - `users:read.email` — 유저 이메일 조회
   - `im:write` — DM 채널 생성
   - `chat:write` — 메시지 발송
4. **Install to Workspace** 클릭 후 **Bot User OAuth Token** 복사
5. `.env`의 `SLACK_BOT_TOKEN`에 붙여넣기

## Notion Integration 설정

1. [notion.so/my-integrations](https://www.notion.so/my-integrations) 에서 Integration 생성
2. 시크릿 키 복사 → `.env`의 `NOTION_TOKEN`에 붙여넣기
3. 연동할 Notion 데이터베이스 페이지에서 **연결 추가(Connect to)** → 생성한 Integration 선택

## 실행

```bash
python -m src.main
```

## GitHub Actions 자동 실행

`.github/workflows/snack-bot.yml`에 설정된 대로 **매주 금요일 오전 11시(KST)**에 자동 실행됩니다.

GitHub 저장소 **Settings → Secrets and variables → Actions**에서 아래 시크릿을 등록하세요:

- `NOTION_TOKEN`
- `SLACK_BOT_TOKEN`

수동 실행은 **Actions → snack-bot → Run workflow** 버튼으로 가능합니다.
