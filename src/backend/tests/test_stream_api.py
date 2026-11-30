"""스트리밍: POST /chat/stream, POST /coach/roleplay/{id}/reply/stream (text/event-stream)."""

import json
import uuid

import pytest

from app import llm_mock
from app.crisis import CRISIS_MESSAGE
from app.llm_client import Llm, get_llm
from app.main import app
from app.services.chat import _quick_intent, _quick_route
from tests.factories import make_policy, make_user
from tests.test_search_api import rag  # noqa: F401  (fixture)

OPENING = {"role": "assistant", "content": "다음 분 오세요. 무슨 일로 오셨어요?"}


def _content(res) -> list[tuple[str, dict]]:
    """지금 하는 일(status)을 뺀 이벤트"""
    return [e for e in _events(res) if e[0] != "status"]


def _stages(res) -> list[str]:
    return [d["stage"] for n, d in _events(res) if n == "status"]


def _events(res) -> list[tuple[str, dict]]:
    """SSE 본문 → [(이벤트 이름, data JSON)]"""
    out = []
    for block in res.text.split("\n\n"):
        if not block.strip():
            continue
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


class FakeLlm:
    def __init__(self):
        self.intent = "counsel"
        self.counsel_events: list[dict] | None = [{"delta": "첫 문장이에요."}, {"delta": "둘째 문장이에요."},
                                                  {"final": "첫 문장이에요. 둘째 문장이에요.", "replace": False}]
        self.roleplay_events: list[dict] | None = [{"delta": "아, 네."}, {"delta": "신분증 있으세요?"},
                                                   {"final": "아, 네. 신분증 있으세요?", "is_finished": False, "replace": False}]
        self.fail_after: int | None = None
        self.calls: list[str] = []

    def classify_intent(self, message, history):
        self.calls.append("classify_intent")
        return self.intent

    def counsel_reply(self, message, history, profile):
        self.calls.append("counsel_reply")
        return "한 번에 온 답"

    def roleplay_reply(self, scenario, history, message):
        self.calls.append("roleplay_reply")
        return {"reply": "한 번에 온 대사", "is_finished": False}

    def _stream(self, events):
        for i, ev in enumerate(events):
            if self.fail_after is not None and i >= self.fail_after:
                raise RuntimeError("끊김")
            yield ev

    def counsel_stream(self, message, history, profile):
        self.calls.append("counsel_stream")
        return self._stream(self.counsel_events)

    def roleplay_stream(self, scenario, history, message):
        self.calls.append("roleplay_stream")
        return self._stream(self.roleplay_events)

    def as_llm(self) -> Llm:
        return Llm(
            self.classify_intent, self.counsel_reply, self.roleplay_reply, lambda *a: [], llm_mock.judge_checks,
            self.counsel_stream if self.counsel_events is not None else None,
            self.roleplay_stream if self.roleplay_events is not None else None,
        )


@pytest.fixture
def llm(api):
    fake = FakeLlm()
    app.dependency_overrides[get_llm] = fake.as_llm
    yield fake
    app.dependency_overrides.pop(get_llm, None)


def _chat(api, user_id, message="요즘 너무 막막해요", history=None):
    return api.post("/api/chat/stream", json={"user_id": str(user_id), "message": message, "history": history or []})


def _reply(api, user_id, message="통장 만들러 왔어요", scenario="bank"):
    body = {"user_id": str(user_id), "history": [OPENING], "message": message}
    return api.post(f"/api/coach/roleplay/{scenario}/reply/stream", json=body)


# ------------------------------------------------------------------ 상담


def test_counsel_streams_sentences_then_done(api, db_session, llm, rag):
    user = make_user(db_session)
    res = _chat(api, user.id)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")
    assert "gzip" not in res.headers.get("content-encoding", "")
    ev = _content(res)
    assert ev[:2] == [("delta", {"text": "첫 문장이에요."}), ("delta", {"text": "둘째 문장이에요."})]
    name, done = ev[2]
    assert name == "done" and len(ev) == 3
    assert done == {
        "type": "counsel", "message": "첫 문장이에요. 둘째 문장이에요.", "search": None, "contacts": [],
        "handoff": None, "profile_changes": [], "plan": None, "guide": None, "replace": False,
    }
    # 마음 이야기는 규칙으로 정해서 질문 종류를 AI 에게 묻지 않는다
    assert "classify_intent" not in llm.calls


def test_counsel_replace_when_unsafe(api, db_session, llm, rag):
    user = make_user(db_session)
    llm.counsel_events = [{"delta": "괜찮아요."}, {"final": "고정 안내", "replace": True}]
    ev = _content(_chat(api, user.id))
    assert ev[-1][0] == "done"
    assert ev[-1][1]["message"] == "고정 안내" and ev[-1][1]["replace"] is True


def test_counsel_falls_back_without_stream(api, db_session, llm, rag):
    user = make_user(db_session)
    llm.counsel_events = None
    ev = _content(_chat(api, user.id))
    assert ev == [
        ("delta", {"text": "한 번에 온 답"}),
        ("done", {"type": "counsel", "message": "한 번에 온 답", "search": None, "contacts": [], "handoff": None,
                  "profile_changes": [], "plan": None, "guide": None, "replace": False}),
    ]


def test_counsel_error_mid_stream(api, db_session, llm, rag):
    user = make_user(db_session)
    llm.fail_after = 1
    ev = _content(_chat(api, user.id))
    assert ev[0] == ("delta", {"text": "첫 문장이에요."})
    assert ev[-1] == ("error", {"error": {"code": "AI_UNAVAILABLE", "message": ev[-1][1]["error"]["message"]}})
    assert len(ev) == 2


def test_counsel_missing_final_is_error(api, db_session, llm, rag):
    user = make_user(db_session)
    llm.counsel_events = [{"delta": "끝이 없어요."}]
    ev = _content(_chat(api, user.id))
    assert ev[-1][0] == "error"


def test_crisis_is_single_done(api, db_session, llm, rag):
    user = make_user(db_session)
    ev = _content(_chat(api, user.id, message="죽고 싶어"))
    assert len(ev) == 1 and ev[0][0] == "done"
    assert ev[0][1]["type"] == "crisis" and ev[0][1]["message"] == CRISIS_MESSAGE
    assert llm.calls == []


def test_policy_question_is_single_done_without_ai_routing(api, db_session, llm, rag):
    user = make_user(db_session)
    make_policy(db_session, policy_key="P001", name="자립수당")
    rag.answer_with(("P001", "근거"))
    ev = _content(_chat(api, user.id, message="자립수당 신청 자격이 궁금해요"))
    assert len(ev) == 1 and ev[0][0] == "done"
    assert ev[0][1]["type"] == "policy" and ev[0][1]["search"] is not None
    assert "classify_intent" not in llm.calls and "counsel_stream" not in llm.calls


def test_unknown_user_is_http_404(api, db_session, llm, rag):
    res = _chat(api, uuid.uuid4())
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "USER_NOT_FOUND"


def test_validation_is_http_422(api, db_session, llm, rag):
    user = make_user(db_session)
    res = _chat(api, user.id, message="   ")
    assert res.status_code == 422


def test_mock_llm_streams(api, db_session, rag):
    """LLM_MODE=mock: 목 함수도 문장마다 나눠 보낸다"""
    user = make_user(db_session)
    ev = _content(_chat(api, user.id))
    assert [n for n, _ in ev].count("delta") == len(llm_mock._split(llm_mock.COUNSEL_MESSAGE))
    assert ev[-1][1]["message"] == llm_mock.COUNSEL_MESSAGE


def test_status_before_answer(api, db_session, llm, rag):
    """'답변 준비 중' 대신 지금 하는 일을 먼저 보낸다"""
    user = make_user(db_session)
    make_policy(db_session, policy_key="P001", name="자립수당")
    rag.answer_with(("P001", "근거"))
    res = _chat(api, user.id, message="자립수당 신청 자격이 궁금해요")
    ev = _events(res)
    assert ev[0] == ("status", {"stage": "search", "text": "관련 정책을 찾는 중"})
    assert ev[-1][0] == "done"
    stages = [d["stage"] for n, d in ev if n == "status"]
    assert stages[0] == "search" and stages[-1] == "check"

    counsel = _events(_chat(api, user.id))
    assert counsel[0] == ("status", {"stage": "counsel", "text": "답을 생각하는 중"})


def test_status_route_when_ai_decides(api, db_session, llm, rag):
    user = make_user(db_session)
    ev = _events(_chat(api, user.id, message="내일 뭐 하지"))
    assert ev[0] == ("status", {"stage": "route", "text": "질문을 살펴보는 중"})


def test_rag_error_is_stream_error(api, db_session, llm, rag):
    user = make_user(db_session)
    make_policy(db_session, policy_key="P001", name="자립수당")
    rag.error = RuntimeError("검색 서버 꺼짐")
    ev = _events(_chat(api, user.id, message="자립수당 신청 자격이 궁금해요"))
    assert ev[0][0] == "status"
    assert ev[-1][0] == "error" and ev[-1][1]["error"]["code"] == "RAG_UNAVAILABLE"


def test_chip_questions_skip_ai_routing():
    """상담 질문 칩은 모두 규칙으로 바로 정책 검색 (AI 분류 기다리지 않게)"""
    from app.services.chat import _quick_intent

    chips = [
        "자립수당 받으면 생계급여 줄어드나요?", "서리풀과 자립수당 중복 수혜되나요?", "전입 1년 미만도 서리풀 지원되나요?",
        "동생 디딤씨앗 매칭액은 얼마인가요?", "서리풀 교육비 등록금은 얼마인가요?", "임대주택은 미혼만 신청할 수 있나요?",
        "자립지원전담기관은 무엇을 돕나요?", "의료비 지원 범위는 어디까지인가요?", "학원비도 교육비로 지원되나요?",
        "생활보조수당 소득 기준은 얼마인가요?", "전세임대 주택은 직접 구하나요?", "디딤씨앗통장 추가 적립 한도는?",
        "자립정착금은 분할 지급인가요?", "보호종료 전 사전 신청 제도는?", "보호연장 시 자립수당도 받나요?",
        "대학 진학 시 등록금 지원은?", "보호종료확인서 발급처는 어디인가요?", "임대주택은 최장 몇 년 거주하나요?",
        "재보호 중에도 자립수당이 나오나요?", "자립수당 지급일은 언제인가요?", "서리풀과 자립수당 중복 수혜되나요?",
    ]
    assert [q for q in chips if _quick_intent(q, [{"role": "user", "content": "앞 질문"}]) != "policy"] == []


# ------------------------------------------------------------------ 실전 연습


def test_roleplay_streams_then_done(api, db_session, llm):
    res = _reply(api, make_user(db_session).id)
    assert res.status_code == 200
    ev = _events(res)
    assert ev == [
        ("delta", {"text": "아, 네."}),
        ("delta", {"text": "신분증 있으세요?"}),
        ("done", {"reply": "아, 네. 신분증 있으세요?", "is_finished": False, "replace": False}),
    ]


def test_roleplay_fallback(api, db_session, llm):
    llm.roleplay_events = None
    ev = _events(_reply(api, make_user(db_session).id))
    assert ev == [
        ("delta", {"text": "한 번에 온 대사"}),
        ("done", {"reply": "한 번에 온 대사", "is_finished": False, "replace": False}),
    ]


def test_roleplay_error_mid_stream(api, db_session, llm):
    llm.fail_after = 1
    ev = _events(_reply(api, make_user(db_session).id))
    assert ev[0] == ("delta", {"text": "아, 네."})
    assert ev[-1][0] == "error" and ev[-1][1]["error"]["code"] == "AI_UNAVAILABLE"


def test_roleplay_crisis_and_404(api, db_session, llm):
    user = make_user(db_session)
    ev = _events(_reply(api, user.id, message="죽고 싶어요"))
    assert ev == [("done", {"reply": CRISIS_MESSAGE, "is_finished": True, "replace": False})]
    assert llm.calls == []
    assert _reply(api, user.id, scenario="nope").json()["error"]["code"] == "SCENARIO_NOT_FOUND"
    assert _reply(api, uuid.uuid4()).json()["error"]["code"] == "USER_NOT_FOUND"


# ------------------------------------------------------------------ 규칙 판단


@pytest.mark.parametrize("msg,expected", [
    ("요즘 너무 힘들어요", "counsel"),
    ("자립수당 신청 방법 알려줘", "policy"),
    ("월세 지원 받을 수 있어?", "policy"),
    ("안녕", "counsel"),
    ("자격증 공부를 시작했는데 걱정돼요", "counsel"),
    ("월세 지원 때문에 너무 막막해", None),  # 둘 다 → AI
    ("취업 준비는 뭐부터 해야 할까?", None),  # 애매 → AI
])
def test_quick_intent(msg, expected):
    assert _quick_intent(msg, []) == expected


def test_quick_intent_follow_up_goes_to_ai():
    history = [{"role": "user", "content": "힘들어"}, {"role": "assistant", "content": "그랬군요."}]
    assert _quick_intent("더 쉽게 말해 줘", history) is None


@pytest.mark.parametrize("msg,expected", [
    ("자립수당 신청서 써 줘", None),
    ("이력서 작성 도와줘", None),
    ("자립수당 받으려면 무슨 서류 필요해?", "other"),
    ("요즘 너무 힘들어", "other"),
])
def test_quick_route(msg, expected):
    assert _quick_route(msg) == expected


def test_route_thread_uses_own_session(api, db_session, llm, rag, monkeypatch):
    """정책 검색 스레드는 요청 세션을 쓰지 않는다 (앱이 멈추면 요청 세션이 먼저 닫혀도 부딪히지 않게)"""
    from app.services import chat as chat_service

    user = make_user(db_session)
    make_policy(db_session, policy_key="P001", name="자립수당")
    rag.answer_with(("P001", "근거"))
    seen = {}
    real = chat_service._route

    def spy(db, *args, **kwargs):
        seen["db"] = db
        return real(db, *args, **kwargs)

    request_sessions = []
    real_stream = chat_service._stream

    def stream_spy(db, *args, **kwargs):
        request_sessions.append(db)
        return real_stream(db, *args, **kwargs)

    monkeypatch.setattr(chat_service, "_route", spy)
    monkeypatch.setattr(chat_service, "_stream", stream_spy)
    ev = _content(_chat(api, user.id, message="자립수당 신청 자격이 궁금해요"))
    assert ev[-1][0] == "done" and ev[-1][1]["type"] == "policy"
    assert seen["db"] is not request_sessions[0]



def test_pointing_follow_up_waits_for_ai():
    """앞 대화를 가리키는 질문은 정책 낱말이 있어도 AI 가 앞 대화를 보고 판단한다"""
    from app.services.chat import _quick_intent

    history = [{"role": "user", "content": "서리풀 생활보조수당 알려줘"}]
    for q in ("그거 지원 얼마야?", "그건 소득 기준이 어떻게 돼요?", "거기도 지원되나요?", "이거 정착금이랑 같이 받아요?"):
        assert _quick_intent(q, history) is None, q
    # 대화 처음이면 가리킬 앞 말이 없으니 그대로 정책 검색
    assert _quick_intent("그거 지원 얼마야?", []) == "policy"
