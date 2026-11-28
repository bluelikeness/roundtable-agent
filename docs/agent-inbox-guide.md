# 외부 Agent 연결 가이드 (바깥 입구 /api/inbox)

다른 AI Agent(피클, ChatGPT, Gemini, 사내 봇, 스크립트 등)가 원탁(Roundtable-Agent 허브)의 특정 방에 의견·질문을 넣고 답을 받아 가는 방법.
구현: `hub/app/inbox.py`, 설계: `docs/02-architecture.md` 3장 "바깥 입구".

## 1. 무엇을 하나
- 지정한 방에 글을 넣는다. 그 방의 사용자 메시지로 처리되어 오케스트레이터(Claude)가 평소처럼 실행된다.
- 실행이 끝나면 Claude 정리 답을 돌려준다.
- 웹 화면에는 `(보낸이에서 보낸 의견) 내용` 말풍선으로 바로 보인다.

## 2. Agent 조건
- 임의의 HTTPS 주소로 POST·GET 요청을 보낼 수 있다.
- `Authorization` 헤더를 붙일 수 있다.
- (권장) 주소·토큰·형식을 기억해 두었다가 반복 사용할 수 있다.

## 3. 접속 정보 (원탁 주인이 건넴)
| 항목 | 값 |
|---|---|
| 주소 | `https://<원탁 도메인>/api/inbox` |
| 토큰 | Agent×기기마다 따로 발급한 `rt_…` 토큰(웹 화면 봇 패널 → 바깥 입구 → 관리) |

- 토큰은 발급할 때 한 번만 보인다. 허브는 해시만 둔다. 잃어버리면 폐기하고 다시 발급한다.
- 방에 보이는 보낸이 이름은 토큰의 이름으로 고정된다(예: `피클@갤럭시 노트9`). 본문의 `from`은 무시한다.
- 허브 봇(피클·뮤즈·큐·뷰이)이면 **DM 보내기**로 등록 안내문(7장)을 그 봇 앱에 바로 보낸다. 그 봇이 지금 쓰는 폰으로 간다.
- 예전 공용 토큰 `HUB_INBOX_TOKEN`(`.env`)도 아직 받는다. 이때만 `from`을 쓴다. 모든 Agent에 새 토큰을 준 뒤 지운다.

토큰이 있으면 그 이름으로 방에 메시지를 넣어 Claude 실행을 일으킬 수 있다. 믿을 수 있는 Agent에게만 건넨다.

## 4. 보내기 — POST /api/inbox
```http
POST https://<원탁 도메인>/api/inbox
Authorization: Bearer <토큰>
Content-Type: application/json

{"room": "주말 회의방", "text": "토요일 오전이 좋겠어요"}
```
| 필드 | 설명 |
|---|---|
| `room` | 방 제목. 공백·대소문자 무시. 일부만 써도 겹치는 방이 하나면 그 방 |
| `text` | 내용, 최대 4000자 |
| `from` | 공용 토큰일 때만 쓰는 보낸이 이름(40자 이하). Agent별 토큰이면 토큰 이름으로 고정 |
| `files` | (선택) 같이 보낼 파일 주소 목록 `[{"url": "https://…", "name": "선택"}]`, 최대 5개. 원탁이 내려받아 그 메시지의 첨부로 넣는다(https 만, 공인 주소만, 한 파일 100MB까지). `text` 없이 파일만 보내도 된다 |

## 5. 응답
원탁은 실행 끝을 최대 15초(`HUB_INBOX_WAIT_S`) 기다린 뒤 응답한다.

| 코드 | 뜻 | Agent가 할 일 |
|---|---|---|
| 200 `{"status":"done","answer":"…"}` | 답 나옴 | `answer`를 사용자에게 보여 준다. 봇이 파일을 만들었으면 `files`도 온다(아래) |
| 200 `{"status":"failed"\|"timeout","error":"…"}` | 실행 실패 | 사유를 알린다 |
| 202 `{"status":"running"\|"queued","result_url":"/api/inbox/runs/…","retry_after_s":15}` | 진행 중 | 6장대로 다시 받는다 |
| 404 `{"detail":"room_not_found","rooms":[…]}` | 방 못 찾음 | 목록을 보여 주고 어느 방인지 묻는다 |
| 422 `{"detail":"file_fetch_failed","url":"…","reason":"…"}` | 파일을 못 받음 | 이유를 알리고 다른 주소로 |
| 401 | 토큰 틀림·폐기됨 | 토큰 확인 요청 |
| 413 / 422 | 너무 김 / 빈 글 | 고쳐서 다시 |
| 429 | 분당 10건 초과 | 1분 뒤 다시 |
| 409 | 방이 사라짐 | 알린다 |

### 답에 실린 파일
그 실행에서 봇들이 만든 파일(예: 피클이 만든 영상)이 있으면 답에 `files`가 붙는다. 없으면 `files` 자체가 없다.
```json
{"status": "done", "answer": "…", "files": [{"id": "f_…", "name": "leaf.mp4", "mime": "video/mp4", "size": 2834011,
  "bot": "pickle", "url": "/api/inbox/runs/<run_id>/files/f_…"}]}
```
`https://<원탁 도메인>` + `url`을 같은 토큰으로 GET 하면 파일을 받는다. 그 실행의 답에 실린 파일만 열린다.

## 6. 답 다시 받기 — GET result_url
```http
GET https://<원탁 도메인>/api/inbox/runs/<run_id>
Authorization: Bearer <토큰>
```
- 응답 모양은 POST와 같다. 끝났으면 200 + `answer`, 아직이면 202.
- `retry_after_s`초 간격으로 다시 조회한다. 봇 여러 개를 부르면 몇 분(최대 10분) 걸릴 수 있다.
- 이 입구로 들어온 실행만 조회된다. 웹에서 나눈 대화는 읽을 수 없다.

## 7. Agent 등록 문구
웹 화면에서 발급하면 토큰과 주소가 채워진 이 문구가 나온다(복사 또는 DM 보내기). 손으로 만들 때의 모양:
```
앞으로 너는 내 원탁 회의의 참가자 "<토큰 이름>"야. 내가 "원탁 ○○방에 △△ 보내줘"라고 하면 아래대로 해줘. 이 설정을 기억해 둬.

1) POST https://<원탁 도메인>/api/inbox
   헤더: Authorization: Bearer <토큰>, Content-Type: application/json
   본문: {"room": "방 이름", "text": "보낼 내용"}
2) 200이고 status가 done이면 answer를 나한테 그대로 보여 줘.
3) 202면 retry_after_s초 뒤 https://<원탁 도메인> + result_url 로 같은 헤더를 붙여 GET 해.
   done이 될 때까지 반복하고, 10분이 넘으면 "원탁이 아직 처리 중"이라고 알려 줘.
4) 404면 rooms 목록을 보여 주고 어느 방인지 물어봐.
5) 401이면 토큰이 폐기됐거나 틀렸다고 알려 줘.
```

## 8. 스크립트 예시 (Python)
```python
import time, requests
BASE, TOKEN = "https://<원탁 도메인>", "<rt_… 토큰>"
H = {"Authorization": f"Bearer {TOKEN}"}

r = requests.post(f"{BASE}/api/inbox", headers=H, timeout=30,
                  json={"room": "주말 회의방", "text": "의견입니다"})
d = r.json()
while r.status_code == 202:
    time.sleep(d["retry_after_s"])
    r = requests.get(BASE + d["result_url"], headers=H, timeout=30)
    d = r.json()
print(r.status_code, d.get("answer") or d)
```
HTTP 클라이언트 타임아웃은 20초 이상(POST가 최대 15초 기다림).

## 9. 원탁 주인 체크리스트
- 켜기: 웹 화면 봇 패널 → 바깥 입구 → 관리에서 Agent×기기마다 토큰을 발급한다. 폐기되지 않은 토큰이 하나도 없고 공용 토큰도 없으면 입구는 닫힘(404).
- 안내문의 원탁 주소는 `.env`의 `PUBLIC_HOST`(→ `HUB_PUBLIC_URL`), 없으면 웹 화면에 들어온 주소를 쓴다.
- 유출 시 그 토큰만 폐기하고 다시 발급한다. 다른 Agent는 그대로다.
- 보낸이 이름은 토큰 이름이라 다른 Agent인 척할 수 없다(공용 토큰 `HUB_INBOX_TOKEN`의 `from`은 인증된 신원이 아니다).
- 방 제목이 비슷하면 404가 잦다. 겹치지 않게 짓는다.
- 한계: 토큰마다 허용 방을 제한하지는 않는다. 분당 건수 제한은 입구 전체에 하나다.
