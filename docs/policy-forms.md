# 정책 신청 서류 양식 (서버 양식 · 연결표)

정책 신청 때 내는 서류 중 **공식 양식이 있는 것**을 서버(`data/forms/`)에 두고, 앱에서 바로 작성할 수 있게 하려는 데이터입니다.
백엔드 · 앱 연결까지 되어 있습니다 (아래 '백엔드 연결', 앱: 신청 준비 서류마다 양식 쓰기, 서류 작성 화면의 공통 양식).

**쓰는 곳: 정책 추천 → 정책을 골라 "지원하기"(신청) 화면의 필요 서류 작성에만** (팀 결정 11/26).
진로 로드맵 · 맞춤 신청 로드맵 · 상담 화면에는 넣지 않는다 (그쪽의 `has_form` · "신청서 쓰기"는 지금처럼 `find_form` 그대로).

## 들어 있는 것

| 파일 | 내용 |
|---|---|
| `data/forms/{form_id}.json` · `.pdf` · `.source.txt` · `.extracted.json` | 양식 35개 (정책 31개에 연결). formguide.build 로 만든 칸 · 값 자리(`box`)와 원본 PDF (기존 `P001-apply` 와 같은 형식) |
| `data/forms/sources.json` | 양식마다 공식 출처(법령 · 고시 · 지침, 서식 번호, 주소)와 정책 연결 규칙 (사람이 고침) |
| `data/forms/index.json` | `python -m collector.forms_index` 가 만드는 연결표 (양식 ↔ 정책 ↔ 필요 서류) |
| `src/collector/forms_index.py` · `tests/test_forms_index.py` | 연결표 만들기 · 테스트 |

양식 출처: 국가법령정보센터 별표 · 서식(아동복지법 시행규칙, 국토부 훈령, 사회보장급여 공통서식 고시)과
보건복지부 「2026년 아동분야 사업안내」 1 · 2권 서식. 모두 공공 서식이라 서버에 두고 내려받게 해도 된다.

| 양식 | 출처 | 연결 정책 |
|---|---|---|
| 자립정착금 사용계획서 `mohw-settle-plan` | 사업안내 2권 Ⅰ-4호 | G009 G012 G015 G021 G024 G030 G041 G042 G044 G046 G048 G080 |
| 사회보장급여 신청(변경)서 `welfare-apply` (**자립정착금 신청서 대신**) | 공통서식 고시 별지 1 | G024 G035 G041 G042 G048 G080 G030 |
| 디딤씨앗통장 지원 신청서 · 적립 및 사용계획서 · 적립금 사용 신청서 | 사업안내 2권 Ⅱ-1 · 12 · 8호 | G084 |
| 자립지원계획서 `mohw-independence-plan` | 사업안내 2권 Ⅰ-1호 | G030 |
| 자립수당 위임장 `mohw-allowance-proxy` · 복지급여 계좌 변경 신청서 `mohw-account-change` | 사업안내 2권 Ⅳ-6 · 2호 | P001 (계좌 변경은 G007 G034 도) |
| 보호종료 후 사후관리 동의서 `mohw-aftercare-consent` | 사업안내 2권 Ⅴ-5 · 5-1호 | G018 |
| 가정위탁보호동의서 · 가정위탁 가족 동의서 · 아동통합정보시스템 조회 동의서 | 사업안내 1권 Ⅲ-2 · 3 · 3의1호 | G053 |
| 가정위탁보호 신청서 `child-foster-apply` · 범죄경력 조회 동의서 `child-crime-consent` | 아동복지법 시행규칙 별지 1 · 9호 | G057 G075 / G053 |
| 퇴소 신청서 · 재보호조치 신청서 · 보호기간 연장 승인신청서 | 아동복지법 시행규칙 별지 10의3 · 10의5 · 25호 | 정책 공통 (`scope: common`) |
| 전세주택지원 신청서 2종 · 전세임대주택 공급신청서 | 국토부 훈령 | W001 / G031 |
| (기존) 자립수당 신청서 `P001-apply` | 서현 등록 | P001 · G034 (연결표에만 추가, 파일은 그대로) |
| 금융정보 등 제공 동의서 `welfare-finance-consent` | 공통서식 고시 별지 1의3 | 정책 공통 (사회보장급여 신청과 함께) |
| 진도 만원주택 별첨: 개인정보 · 금융정보 동의서, 중복선정 불가 확인서, 우선공급 청년 신청 · 세대구성 확인서, 취창업 입주 동의서, 위임장 `jindo-*` | 전남개발공사 공고(2026. 11. 17.) 별첨 2~6 · 11 · 12 | G032 |
| 청년도전 참여 신청서 · 개인정보 동의서(청년용) `youth-apply` · `youth-privacy-consent` | 고용노동부 2026 청년도전지원사업 시행지침 서식 1 | G028 G033 (+ '현장 작성'만 적힌 G019 G023 G026) |
| 상담원 문답표 · 중장기 적합판단 질문지 `youth-counsel-survey` · `youth-program-fit` | 〃 붙임 1 · 별지 2 | G025 G028 G033 / G033 |
| 취(창)업 인센티브 지급 신청서 `youth-incentive-apply` (참여 뒤 내는 부수 서류) | 〃 서식 7 | 청년도전 5개 |
| 부동산 중개보수 청구서 · 개인정보 동의서 `gg-*` | 경기부동산포털 서식 | G029 |

- 자립정착금 신청서는 지자체 자체 양식이라 공개된 곳이 없어(정부24 · 자치법규 · 지자체 누리집 11/26 확인) 행정복지센터 공통 신청서로 대신한다 (팀 결정).
  연결표에 `substitute: true` 와 `notice`("지자체마다 자체 신청서를 쓸 수 있어 … 창구에서 다른 양식을 주면 옮겨 적어요")가 있다
- 공고 첨부 양식(진도 · 경기)은 공고가 새로 나오면 바뀔 수 있다 (`sources.json` 에 공고 날짜 · 주소). 진도 만원주택은 정부24 온라인 신청만 받아
  입주 신청서는 정부24 화면에서 쓰고, 앱 양식은 첨부할 확인서 · 동의서용
- **보완 필요 (연결표에서 뺌)**: 진도 입주 신청서(별첨 1)와 경기 중개보수 대리수령 신청서는 formguide 가 칸을 거의 못 뽑았다
  (칸 이름이 세로로 갈라진 표 · 같은 이름 칸이 신청자 / 대리수령자로 두 번 → 검사가 "원문에 없는 칸"으로 버림, 5개 · 3개만 남음).
  formguide 칸 이름 검사를 보완하면 다시 넣는다 (원본: 진도 공고 별첨서식.zip, 경기부동산포털 서식)
- 모두 `checked: false` (사람이 원본과 대조 전). 디딤씨앗 적립금 사용 신청서 · 적립 및 사용계획서는 체크칸 기호 `❏` 를 formguide 가
  체크박스로 못 읽어 값 자리가 적다 (못 찾은 칸은 내보낼 때 별지에 적힘)

## 지금 앱에 영향 없음

지금 `ai_content.find_form(policy_key)` 는 `policy_key` 가 같은 양식을 그 정책의 "신청서"로 바로 연다 (정책 하나에 양식 하나).
새 양식 JSON 의 `policy_key` 는 실제 정책 키가 아닌 **`form:{form_id}`** 로 두어 지금 화면(정책 상세 · 상담 · 로드맵의 `has_form`)은
그대로다 (정책 99개 모두 `find_form` 결과가 전과 같음: P001 → P001-apply 만). 정책과의 연결은 `index.json` 에만 있다.

## index.json 형식

```json
{
  "forms": {
    "mohw-settle-plan": {
      "title": "자립정착금 사용계획서", "scope": "policy", "checked": false, "fields": 17,
      "source": {"kind": "guideline", "name": "2026년 아동분야 사업안내(2권)", "form_no": "Ⅰ. 보호아동 자립지원 서식 4호", "url": "…"},
      "policy_keys": ["G009", "G012", "…"],
      "docs": [{"policy_key": "G012", "doc_name": "자립정착금 사용계획서(1차, 2차)"}, "…"]
    },
    "welfare-apply": {"…": "…", "substitute": true, "notice": "행정복지센터 복지 신청에 쓰는 공통 신청서예요. …"}
  },
  "by_policy": {"G012": [{"form_id": "mohw-settle-plan", "doc_name": "자립정착금 사용계획서(1차, 2차)"}]},
  "unmatched_docs": ["작성 양식처럼 보이는데 아직 서버 양식이 없는 서류 이름", "…"]
}
```

- `by_policy[정책키]`: 그 정책의 서버 양식들. `doc_name` 은 그 정책 `required_docs[].name` 과 **글자 그대로 같다** (null 이면 서류 목록에는
  없지만 그 정책에 쓰는 양식 — 예: G084 디딤씨앗통장은 원문 서류 칸이 비어 있음)
- `scope: common`: 특정 정책 서류는 아니지만 보호 중 · 퇴소 사용자가 직접 내는 서류 (`policy_keys` 비어 있음)

## 백엔드 연결

1. **양식 찾기** (`app/ai_content.py`): `policy_forms(policy_key)` 가 `index.json` 의 `by_policy` 를 읽어
   `[{form_id, title, doc_name, checked, notice}]` 를 준다 (양식 파일이 없는 것은 뺌). 양식 파일은 `load_form(form_id)` 로 `{form_id}.json` 을 읽는다.
   기존 `find_form(policy_key)` 는 그대로 (P001 → P001-apply)
2. **체크리스트(신청 준비) 응답** (`GET /checklists/{id}`): 서류 항목마다 `forms` (서류 이름이 `doc_name` 과 같은 양식),
   응답에 `extra_forms` (`doc_name: null` 인 양식). 정책이 노출 대상이 아니면 둘 다 비어 있다.
   로드맵 · 상담의 `has_form` 은 바꾸지 않았다
3. **서류 작성 시작** (`POST /documents`): `source_type: policy_form` 에 `form_id` 를 보내면 그 양식으로 시작한다.
   그 정책에 연결된 양식(또는 그 정책의 기존 신청서)이 아니면 404 `FORM_NOT_FOUND`. `form_id` 가 없으면 지금처럼 정책 신청서.
   연결표 양식은 여러 정책 · 여러 서류(1차 · 2차 사용계획서)에 같이 쓰여서 문서 `source_id` 를 `{form_id}@i{체크리스트 항목 ID}`
   (항목 없이 시작하면 `{form_id}@p{정책 ID}`)로 저장해 서류마다 따로 쓴다. 그 정책의 기존 신청서(P001-apply)는 지금처럼 `form_id` 그대로.
   내보내기는 `@` 앞의 `form_id` 로 `data/forms/{form_id}.pdf` 위에 채운다
4. **안내**: `substitute` 양식으로 만든 문서는 `notices` 맨 앞에 연결표의 `notice`, `checked: false` 는 지금처럼 "원본과 대조하지 않은" 안내
5. 테스트: `tests/test_writer_api.py` (서류별 `forms` · `extra_forms`, `form_id` 로 시작, 다른 정책 양식 404, P001 기존 흐름)

## 공통 양식 (정책 없이)

연결표에서 `scope: common` 인 양식(퇴소 신청서 · 재보호조치 신청서 · 보호기간 연장 승인신청서 · 금융정보 등 제공 동의서 · 사후관리 동의서 · 계좌 변경 신청서 · 디딤씨앗 적립금 사용 신청서)은
특정 정책 서류가 아니라 신청 준비 화면에 안 나올 수 있다. 그래서 앱의 서류 작성 화면에 따로 보여 준다.

- `GET /forms/common`: `{forms: [{form_id, title, checked, notice}]}` (양식 파일이 있는 것만)
- 시작: `POST /documents` 에 `source_type: policy_form`, `form_id` 만 (`policy_id` 없이). 공통 양식이 아니면 404 `FORM_NOT_FOUND`.
  문서 `source_id` 는 `{form_id}@u` (사용자마다 하나), `policy_id` 는 null. 내보내기는 다른 양식처럼 `data/forms/{form_id}.pdf` 위에 채운다

## 값 자리 보완 (`formguide.fill_missing`)

`layout.py` 는 표 칸 기준이라 줄글 양식("성 명 : ____") · □ 체크 줄 · 문답표에서 값 자리를 많이 놓친다 (11/27 기준 227칸).
`python -m formguide.fill_missing` 이 칸 이름 글자 위치로 다시 찾는다 (글자 칸은 이름 오른쪽 빈 자리, □ · ① 선택은 선택지마다 표시 자리 `marks`,
서명은 "(인)" 앞). 자동으로 찾은 자리는 틀릴 수 있어서 **원본 PDF 위에 겹쳐 보고 맞다고 확인한 칸만**
`data/forms/fill_missing_review.json` 에 적어 두고 그것만 저장한다 (틀린 자리에 쓰는 것보다 별지가 낫다). 찾은 칸 box 에는 `found_by: fill_missing`.

- 11/27 확인해 넣은 것: 진도 위임장 · 확인서 · 동의서 이름/주소/주민번호/연락처, 청년도전 문답표 12문항 · 참여유형, 자립지원계획서 체크 13줄,
  경기 중개보수 계약유형 · 동의 2개, 퇴소 · 전세주택 신청서 서명 등 (61칸)
- 아직 별지로 가는 칸: 칸 이름과 자리가 멀거나 한 칸에 여러 칸이 섞인 표 (디딤씨앗 신청서 · 사용계획서, 진도 개인정보 · 금융정보 동의서, 사후관리 동의서 등).
  `--all --dry-run` 으로 찾은 자리를 보고 맞으면 review 에 더한다

## 검수한 칸 배치 (`formguide.layout_spec`) — 11/28

자동 추출(`layout.py` · `fill_missing`)은 제목 · 안내문 · 장식선을 칸으로 잡거나, 한 칸에 두 값이 섞이거나, 같은 줄 옆 칸을 침범하는 일이 많았다.
그래서 **양식마다 사람이 원본 PDF 와 대조해 적은 배치 파일** `data/forms/layout/{form_id}.json` 을 두고, 이것으로 양식 JSON 의 칸 목록 · 자리를 통째로 만든다
(P001-apply 는 이미 사람이 확인한 칸이라 배치 파일 없음 → 그대로). 35개 양식, 칸 약 550 → 920.

```
cd src
python -m formguide.layout_spec                 # 배치 파일 있는 양식 모두 다시 만들기
python -m formguide.layout_spec welfare-apply   # 하나만
python -m formguide.audit welfare-apply         # 입력 자리 후보(빈 칸 · □ · 밑줄 · 20 . . .)와 칸 비교: 빠진 자리 · 엉뚱한 자리 찾기
```

배치 파일 형식 (칸 하나):

```json
{"id": "stay_start", "label": "체류기간(시작)", "input_type": "date", "at": {"date": "체류기간", "pad": 2}}
```

- 배치 파일이 기준: `input_type`(기본 text) · `value_source`(기본 user) · `required`(기본 true)는 여기서 정한다. 예전 JSON 의 설명 · 예시는 타입이 같을 때만 물려받는다
- `at` 으로 자리 찾기. 글자는 `"신청인#2"`(두 번째) · `"#-1"`(마지막)로 고른다 (같은 y 의 글자 조각은 한 줄로 합쳐서 찾음)
  - `rect` 좌표 직접 · `right_of` 이름 오른쪽 빈 자리(다음 칸 이름이나 세로선 앞까지, `to` · `x0` · `pad` · `rows`) · `cell_right` 오른쪽 칸 · `under` / `below` 아래 칸
  - `date` "년 월 일" · "20 . . ." 날짜 자리, `choices` ①②③ · 1·2·3 선택지 줄, `marks` □ 앞 표시 자리, `marks_xy` 좌표로, `words` "(있음, 없음)" 처럼 글자에 ○
  - `around` · `mark` 한 글자 둘레
- 기간 "~" 은 시작 · 끝 두 칸으로 나눈다 (`*_start` / `*_end`). 선택지 이름의 쉼표는 "·" 로 (여러 개 고른 값 "가, 나" 와 헷갈림)
- 칸 플래그: `cover`(칸 안 예시 글자 000000-0000000 · ○○ 를 지우고 씀) · `sign_mark` · `align`
- 만든 칸 box 에 `found_by: layout_spec`

내보내기(`doc_export.render_overlay`)가 함께 바뀐 것:
"20 . . ." · ". . ." 날짜는 점 앞에 숫자, "2026년" 이 찍혀 있으면 월 · 일만, "20  년" 은 뒤 두 자리,
"( )    -" 전화칸은 괄호 · 줄표 사이에 나눠 씀, `circles` 가 있는 선택은 ○, 글자 크기 10→6pt 까지 줄여서도 안 들어가면 별지.

확인: `formguide/tests/test_layout_spec.py`(배치 파일과 저장된 JSON 이 같은지 · 칸 겹침 · 선택지) ·
`backend/tests/test_doc_export_forms.py`(점 날짜 · 찍힌 연도 · 괄호 전화 · ○ · 예시 덮기).
배치를 고치면 `layout_spec` 으로 다시 만들고, 견본 값으로 내보낸 PDF 를 원본 위에서 눈으로 본다.

### 11/29 전수 검수로 더한 배치 키 (`docs/form-audit-1129.md`)

- `multi: true` 여러 개 고르는 체크 칸 (앱 칩 더하기 · 빼기, 아니면 하나만)
- `choices: [...]` 정해진 말 중에서 고르는 글 칸 (성별 남 · 여), `write_as: {선택지: 양식에 쓰는 글}` ("① 학자금" → "①")
- `same_as: "다른 칸 id"` 같은 서류의 다른 칸 값을 그대로 (묻지 않음)
- `profile_key: "age"` 생년월일로 만 나이
- 칸칸이 네모(□□□□□□-□□□□□□□ · □□□□년)는 `layout_spec` 이 원본 PDF 에서 찾아 box `cells` 로 넣는다 (`"cells": false` 로 끔). 한 칸에 한 글자
- 주소 앞 `( )` 는 우편번호 칸 (label "우편번호", 숫자 5자리)

## 다시 만들기 · 양식 추가

```
cd src
python -m formguide.build "양식.pdf" --policy-key G012 --form-id 새-양식-id   # 칸 · 값 자리 (OPENAI_API_KEY, 양식 하나 약 100~200원)
# data/forms/sources.json 에 출처 · 연결 규칙(match: 서류 이름 정규식 / policies: 정책 키) 추가
python -m collector.forms_index        # 연결표 다시 만들기 + 양식 JSON 의 policy_key 를 form:{id} · source 를 출처 주소로 맞춤
```
