"""문서 AI LLM 함수 연결 지점 (라우터·칸 작성 도우미).

.env 의 LLM_MODE 로 고른다. mock(기본)은 app/llm_mock.py, real 은 src/docwriter/llm.py (OPENAI_API_KEY 필요).
예외·형식 오류 처리는 app/llm_client.call_llm 을 같이 쓴다 (503 AI_UNAVAILABLE).
"""

import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from app import llm_mock
from app.config import PROJECT_ROOT, get_settings
from app.pii import masked


@dataclass(frozen=True)
class DocLlm:
    route_message: Callable[..., dict]
    assist_field: Callable[..., dict]
    # 대화 문장에서 일반 칸(기관명·관계·은행 등)의 답만 뽑기. {"answer": str | None}
    extract_answer: Callable[..., dict] = llm_mock.extract_answer
    # 올린 양식(사진·PDF) → 칸 목록. {"title", "form_text", "fields"}
    read_form: Callable[..., dict] = llm_mock.read_form
    # 서류 속 위험 찾기: (규칙, PDF 글자, 쪽 이미지) → {"values": {...}, "findings": [{"rule_id", "status", "evidence"}]}
    read_risk: Callable[..., dict] = llm_mock.read_risk
    # 칸에 대한 질문에 답하기: (질문, 칸 정보) → {"answer": str, "value": str | None}
    answer_field: Callable[..., dict] = llm_mock.answer_field


@lru_cache
def _real_doc_llm() -> DocLlm:
    src = str(PROJECT_ROOT / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from docwriter import llm

    # 대화 문장(길 찾기 · 일반 칸 답 뽑기)은 개인정보를 가린 뒤 보낸다 (app/pii.py)
    return DocLlm(masked(llm.route_message), llm.assist_field, masked(llm.extract_answer), llm.read_form, llm.read_risk,
                  masked(llm.answer_field))


def get_doc_llm() -> DocLlm:
    """FastAPI 의존성. 테스트에서는 dependency_overrides 로 교체"""
    if get_settings().llm_mode == "real":
        return _real_doc_llm()
    return DocLlm(
        llm_mock.route_message, llm_mock.assist_field, llm_mock.extract_answer, llm_mock.read_form, llm_mock.read_risk,
        llm_mock.answer_field,
    )
