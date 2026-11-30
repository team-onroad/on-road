"""문서 AI 실제 함수 (docwriter.llm). OpenAI 대신 가짜 LLM 을 쓴다.

실행 (src 폴더에서): backend\\.venv\\Scripts\\python -m pytest docwriter/tests
"""

import json

import pytest

from docwriter.llm import DocwriterFormatError, assist_field, extract_answer, read_form, read_risk, route_message


class FakeLLM:
    def __init__(self, output):
        self.output = output
        self.calls: list[list[dict]] = []

    def __call__(self, messages):
        self.calls.append(list(messages))
        return self.output


FIELD = {"label": "지원 동기", "guide": "지원한 이유를 써요", "outline": ["계기", "준비", "계획"], "essay": True}


def req(**kw):
    base = {"document_title": "입사지원서", "field": FIELD, "current_text": "", "prompt": "예시 써 줘",
            "stage": "youth", "status": "left_care", "context": None, "other_fields": []}
    base.update(kw)
    return base


# --- 라우터 ---


@pytest.mark.parametrize("out,expected", [
    ({"route": "document", "doc_hint": "이력서"}, {"route": "document", "doc_hint": "이력서"}),
    ({"route": "document", "doc_hint": ""}, {"route": "document", "doc_hint": None}),
    ({"route": "other", "doc_hint": "이력서"}, {"route": "other", "doc_hint": None}),
    ({"route": "모름"}, {"route": "other", "doc_hint": None}),
    ([], {"route": "other", "doc_hint": None}),
])
def test_route_chat(out, expected):
    assert route_message("이력서 써 줘", [], {"screen": "chat"}, generate=FakeLLM(out)) == expected


@pytest.mark.parametrize("out,expected", [
    ({"route": "policy"}, "policy"), ({"route": "counsel"}, "counsel"), ({"route": "field"}, "field"),
    ({"route": "document"}, "field"), ({}, "field"),
])
def test_route_document(out, expected):
    fake = FakeLLM(out)
    ctx = {"screen": "document", "document_title": "장학금 신청서", "field_label": "신청 사유"}
    assert route_message("소득 기준이 뭐야?", [], ctx, generate=fake)["route"] == expected
    assert "장학금 신청서" in fake.calls[0][0]["content"] and "신청 사유" in fake.calls[0][0]["content"]


# --- 칸 작성 도우미 ---


def test_assist_prompt_has_field_and_rules():
    fake = FakeLLM({"action": "draft", "text": "저는 [회사 이름]에 지원합니다."})
    out = assist_field(req(other_fields=[{"label": "자기소개", "text": "성실합니다."}]), generate=fake)
    system, user = fake.calls[0][0]["content"], json.loads(fake.calls[0][1]["content"])

    assert out == {"action": "draft", "text": "저는 [회사 이름]에 지원합니다."}
    assert "지원 동기" in system and "계기 → 준비 → 계획" in system and "지어내지 않는다" in system
    assert "「자기소개」: 성실합니다." in system
    assert user == {"지금_쓴_내용": "(비어 있음)", "요청": "예시 써 줘"}


def test_assist_prompt_has_my_facts_and_intent():
    """내 정보는 [내 정보]로 넘기고 써도 된다고 알린다. 말귀로 정한 요청 종류(intent)도 못 박는다"""
    fake = FakeLLM({"action": "draft", "text": "보호종료 후 1년 5개월이 지났습니다."})
    assist_field(req(my_facts=["나이: 만 19세", "상황: 보호종료 후 1년 5개월"], intent="draft"), generate=fake)
    system = fake.calls[0][0]["content"]
    assert "[내 정보]" in system and "- 상황: 보호종료 후 1년 5개월" in system
    assert '이번 요청 종류는 "draft"다' in system


@pytest.mark.parametrize("out", [{"action": "x", "text": "a"}, {"action": "draft", "text": "  "}, [], {"action": "tip"}])
def test_assist_bad_output_raises(out):
    with pytest.raises(DocwriterFormatError):
        assist_field(req(), generate=FakeLLM(out))


def test_revise_on_empty_is_draft():
    out = assist_field(req(), generate=FakeLLM({"action": "revise", "text": "문장"}))
    assert out["action"] == "draft"


def test_revise_keeps_user_placeholders():
    fake = FakeLLM({"action": "revise", "text": "OO고등학교에서 공부했습니다."})
    out = assist_field(req(current_text="[학교 이름]에서 공부했습니다.", prompt="다듬어 줘"), generate=fake)
    assert out["action"] == "tip"
    assert "[학교 이름]" in out["text"]


def test_text_is_capped():
    out = assist_field(req(max_chars=10), generate=FakeLLM({"action": "draft", "text": "가" * 50}))
    assert out["text"] == "가" * 10


def test_force_action_for_interview():
    fake = FakeLLM({"action": "outline", "text": "혼자 살며 등록금이 부담되어 신청합니다."})
    out = assist_field(req(prompt="이 칸에 들어갈 문장을 써 줘. 내가 넣고 싶은 내용: 등록금 부담", force_action="draft"),
                       generate=fake)
    assert out["action"] == "draft"  # 대화형 작성은 바로 칸에 들어갈 글
    assert '"draft"로 정해져 있다' in fake.calls[0][0]["content"]
    tip = assist_field(req(force_action="draft"), generate=FakeLLM({"action": "tip", "text": "안내"}))
    assert tip["action"] == "tip"  # 안내만 온 경우는 그대로 (백엔드가 칸을 바꾸지 않음)


def test_extract_answer():
    fake = FakeLLM({"answer": "이모"})
    out = extract_answer("우리 이모가 대신 내 줄 거예요", {"label": "대상아동과의 관계", "guide": "관계"}, generate=fake)
    assert out == {"answer": "이모"}
    assert "대상아동과의 관계" in fake.calls[0][0]["content"]
    assert extract_answer("날씨 좋다", {"label": "관계"}, generate=FakeLLM({"answer": None})) == {"answer": None}
    assert extract_answer("x", {"label": "관계"}, generate=FakeLLM([])) == {"answer": None}


def test_read_form_photo_and_text():
    fake = FakeLLM({"title": "신청서", "fields": [{"label": "성명"}, {"label": ""}, "x"]})
    out = read_form(None, ["data:image/jpeg;base64,AAA"], generate=fake)
    assert out == {"title": "신청서", "fields": [{"label": "성명"}]}
    assert fake.calls[0][1]["content"][0]["image_url"]["url"] == "data:image/jpeg;base64,AAA"

    fake = FakeLLM({"title": "", "fields": [{"label": "주소"}]})
    read_form("주소 칸이 있는 양식", [], generate=fake)
    assert fake.calls[0][1]["content"] == "주소 칸이 있는 양식"
    with pytest.raises(DocwriterFormatError):
        read_form("x", [], generate=FakeLLM([]))


RISK_RULES = {"doc_type": "labor", "rules": [{"id": "LAB-01"}, {"id": "LAB-04"}]}


def test_read_risk_keeps_known_rules_and_statuses():
    fake = FakeLLM({
        "values": {"hourly_wage": 9000},
        "findings": [
            {"rule_id": "LAB-01", "status": "danger", "evidence": " 시급 9,000원 "},
            {"rule_id": "LAB-04", "status": "maybe"},
            {"rule_id": "LAB-99", "status": "danger"},
            "x",
        ],
    })
    out = read_risk(RISK_RULES, "시급 9,000원", [], generate=fake)
    assert out["values"] == {"hourly_wage": 9000}
    assert out["findings"] == [
        {"rule_id": "LAB-01", "status": "danger", "evidence": "시급 9,000원"},
        {"rule_id": "LAB-04", "status": "unknown", "evidence": None},
    ]
    assert "LAB-04" in fake.calls[0][1]["content"] and "시급 9,000원" in fake.calls[0][1]["content"]


def test_read_risk_photo_and_format_error():
    fake = FakeLLM({"values": "x", "findings": None})
    out = read_risk(RISK_RULES, None, ["data:image/jpeg;base64,AAA"], generate=fake)
    assert out == {"values": {}, "findings": []}
    content = fake.calls[0][1]["content"]
    assert content[0]["type"] == "text" and content[1]["image_url"]["url"] == "data:image/jpeg;base64,AAA"
    with pytest.raises(DocwriterFormatError):
        read_risk(RISK_RULES, "x", [], generate=FakeLLM([]))


def test_read_form_tokens_follow_form_size():
    from docwriter.llm import READ_FORM_TOKENS_MAX, READ_FORM_TOKENS_MIN, estimate_fields, read_form_tokens

    small = "신청서\n성명\n연락처"
    big = "신청서\n\n[표 구조]\n" + "\n".join(f"관계 | 성명 | 생년월일 | 직업 | 동거여부 {i}" for i in range(12))
    underline = "1. 성명: ______  2. 학교명: ______\n3. 연락처: ___-___-___"
    assert read_form_tokens(small) == READ_FORM_TOKENS_MIN
    assert READ_FORM_TOKENS_MIN < read_form_tokens(big) <= READ_FORM_TOKENS_MAX
    assert estimate_fields(underline) == 3
    assert read_form_tokens(None, 3) > read_form_tokens(None, 1)  # 사진은 쪽 수로


def test_form_generate_retries_with_bigger_limit_when_cut(monkeypatch):
    import types

    from docwriter import llm

    calls = []

    def create(**kw):
        calls.append(kw["max_tokens"])
        cut = len(calls) == 1
        msg = types.SimpleNamespace(content='{"title": "신청서", "fie' if cut else '{"title": "신청서", "fields": []}')
        return types.SimpleNamespace(choices=[types.SimpleNamespace(finish_reason="length" if cut else "stop", message=msg)])

    client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
    client.with_options = lambda **_: client
    monkeypatch.setattr("rag.openai_client._client", lambda: client)
    monkeypatch.setattr("rag.settings.get_rag_settings", lambda: types.SimpleNamespace(form_read_model="m"))
    out = llm._form_generate([], 2000)
    assert out == {"title": "신청서", "fields": []}
    assert calls == [2000, 4000]  # 잘리면 한도를 두 배로
