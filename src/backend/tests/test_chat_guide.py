"""상담 정책 답변 아래 정책 카드 · 비슷한 정책 비교 · 다음에 할 일 (app/services/chat_guide.py)."""

from datetime import date

import pytest

from tests.factories import doc, make_policy, make_user
from tests.test_chat_api import _chat, llm  # noqa: F401  (fixture)
from tests.test_search_api import rag  # noqa: F401  (fixture)


def _guide(api, user, rag, *keys, message="자립수당 알려줘"):
    rag.answer_with(*[(k, f"[출처: 복지로]\n[지원내용]\n{k} 근거 원문") for k in keys])
    res = _chat(api, user.id, message=message)
    assert res.status_code == 200, res.text
    return res.json()["guide"]


@pytest.fixture
def policy_llm(llm):
    llm.intent = "policy"
    return llm


def test_card_has_summary_conditions_verdict_and_evidence(api, db_session, policy_llm, rag):
    user = make_user(db_session)  # 만 21세, 서울, 퇴소 후
    make_policy(db_session, policy_key="T501", name="자립준비청년 생활 지원", agency="보건복지부", age_min=18, age_max=24,
                support_content="매달 생활비를 지원합니다", support_amount="월 50만 원", support_period="5년")

    guide = _guide(api, user, rag, "T501")

    card = guide["cards"][0]
    assert card["name"] == "자립준비청년 생활 지원" and card["agency"] == "보건복지부"
    assert card["summary"] == "매달 생활비를 지원합니다"
    assert card["amount_text"] == "월 50만 원" and card["period"] == "5년"
    assert {"text": "나이 만 18~24세", "state": "ok"} in card["conditions"]
    assert {"text": "지역 전국", "state": "ok"} in card["conditions"]
    assert card["verdict_state"] == "match" and card["verdict"] == "등록된 정보로는 조건이 맞아요"
    assert card["evidence"] == [{"source": "복지로", "text": "T501 근거 원문"}]


def test_next_steps_are_three_short_rows(api, db_session, policy_llm, rag):
    user = make_user(db_session)
    p = make_policy(db_session, policy_key="T502", agency="서울시", contact="서울시 다산콜 02-120-1234",
                    required_docs=["신분증", doc("통장 사본"), doc("위임장", "대리 신청 시")])

    steps = _guide(api, user, rag, "T502")["next_steps"]

    assert len(steps) == 3
    assert steps[0] == {"kind": "docs", "title": "준비 서류 3가지 챙기기", "detail": "체크리스트로 정리해요",
                        "action": "checklist", "policy_id": p.id, "form_id": None, "phone": None}
    assert steps[1]["kind"] == "apply" and steps[1]["action"] == "policy" and steps[1]["policy_id"] == p.id
    assert steps[2] == {"kind": "contact", "title": "서울시에 묻기", "detail": "전화 02-120-1234",
                        "action": "call", "policy_id": None, "form_id": None, "phone": "02-120-1234"}


def test_education_first_when_not_done(api, db_session, policy_llm, rag):
    user = make_user(db_session)
    make_policy(db_session, policy_key="T503", name="가 자립정착금 지원", required_docs=["사용계획서", "의무교육확인서"])

    guide = _guide(api, user, rag, "T503", message="정착금")

    assert guide["next_steps"][0]["kind"] == "education"
    assert guide["next_steps"][0]["title"] == "자립정착금 의무교육 듣기"
    assert guide["next_steps"][0]["detail"] == "확인서를 내야 정착금이 나와요"
    assert guide["next_steps"][0]["action"] == "credentials"
    assert {"text": "자립정착금 의무교육 이수", "state": "check"} in guide["cards"][0]["conditions"]
    assert guide["cards"][0]["verdict_state"] == "check"


def test_same_kind_compare_points_to_better_policy(api, db_session, policy_llm, rag):
    user = make_user(db_session)
    small = make_policy(db_session, policy_key="T504", name="가 자립정착금 지원", support_amount="500만 원", support_period=None)
    big = make_policy(db_session, policy_key="T505", name="나 자립정착금 지원", support_amount="1,500만 원", support_period=None)

    guide = _guide(api, user, rag, "T504", message="정착금")

    compare = guide["compare"]
    assert compare["kind"] == "same_kind" and compare["title"].startswith("같은 종류 자립정착금 2개")
    assert compare["rows"][0]["policy_id"] == big.id and compare["rows"][0]["best"] is True
    assert compare["rows"][1]["policy_id"] == small.id
    assert guide["compare"]["reason"]  # 고른 까닭 (앱은 큰 글씨 한 줄로)


def test_similar_compare_between_answered_policies(api, db_session, policy_llm, rag):
    user = make_user(db_session)
    a = make_policy(db_session, policy_key="T506", name="주거 지원 가", support_amount="월 20만 원")
    b = make_policy(db_session, policy_key="T507", name="주거 지원 나", support_amount="월 30만 원")

    guide = _guide(api, user, rag, "T506", "T507", message="주거 지원")

    assert [c["policy_id"] for c in guide["cards"]] == [a.id, b.id]
    compare = guide["compare"]
    assert compare["kind"] == "similar"
    assert [(r["policy_id"], r["amount_text"], r["eligibility"]) for r in compare["rows"]] == [
        (a.id, "월 20만 원", "match"), (b.id, "월 30만 원", "match")]


def test_receiving_policy(api, db_session, policy_llm, rag):
    user = make_user(db_session)
    got = make_policy(db_session, policy_key="T508", name="자립준비청년 자립수당 지급")
    api.post(f"/api/users/{user.id}/saved-policies", json={"policy_id": got.id, "status": "receiving"})

    guide = _guide(api, user, rag, "T508")

    assert guide["cards"][0]["verdict_state"] == "receiving"
    assert guide["next_steps"][0] == {"kind": "receiving", "title": "지원이 끝나는 날 보기", "detail": "지금 받고 있는 지원이에요",
                                      "action": "timeline", "policy_id": None, "form_id": None, "phone": None}
    assert all(s["kind"] not in ("docs", "apply") for s in guide["next_steps"])


def test_missing_leave_date_suggests_my_info(api, db_session, policy_llm, rag):
    user = make_user(db_session, status="leaving_soon", d_date=None)
    make_policy(db_session, policy_key="T509")

    steps = _guide(api, user, rag, "T509")["next_steps"]

    # 서류(1) · 신청 방법(2) 다음 세 번째
    assert steps[2]["kind"] == "my_info" and steps[2]["title"] == "퇴소 예정일 넣기" and steps[2]["action"] == "my_conditions"


def test_no_evidence_still_gives_next_steps(api, db_session, policy_llm, rag):
    user = make_user(db_session)
    make_policy(db_session, policy_key="T510")

    guide = _chat(api, user.id, message="지원 알려줘").json()["guide"]

    assert guide["cards"] == [] and guide["compare"] is None
    assert [s["action"] for s in guide["next_steps"]] == ["policies", "call"]
    assert guide["next_steps"][1]["phone"] == "1855-2455"


def test_counsel_has_no_guide(api, db_session, llm, rag):
    user = make_user(db_session)
    assert _chat(api, user.id, message="요즘 너무 힘들어").json()["guide"] is None


def test_guide_failure_keeps_answer(api, db_session, policy_llm, rag, monkeypatch):
    from app.services import chat_guide

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(chat_guide, "build", boom)
    user = make_user(db_session)
    make_policy(db_session, policy_key="T511")
    rag.answer_with(("T511", "근거"))

    data = _chat(api, user.id, message="자립수당").json()

    assert data["type"] == "policy" and data["search"]["answer"] and data["guide"] is None


def test_guide_texts_have_no_middle_dot(api, db_session, policy_llm, rag):
    """앱 카드에 그대로 보이는 글은 가운데 점(·) 없이"""
    user = make_user(db_session, status="leaving_soon", d_date=None)
    make_policy(db_session, policy_key="T512", name="가 자립정착금 지원", required_docs=["의무교육확인서"])
    make_policy(db_session, policy_key="T513", name="나 자립정착금 지원", support_amount="1,500만 원")

    guide = _guide(api, user, rag, "T512", message="정착금")

    assert guide["compare"]["title"] == "같은 종류 자립정착금 2개"
    texts = [guide["cards"][0]["verdict"], guide["compare"]["title"], guide["compare"]["reason"] or ""]
    texts += [c["text"] for c in guide["cards"][0]["conditions"]]
    texts += [s["title"] + (s["detail"] or "") for s in guide["next_steps"]]
    assert all("·" not in t for t in texts), texts
