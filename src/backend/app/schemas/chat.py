"""AI 상담 채팅 스키마 (api.md 1.6, 3.15, 부록)."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.policies import SearchResponse

MESSAGE_MAX = 500
HISTORY_MAX = 20
CONTENT_MAX = 1000


def strip_within(v: str, max_len: int, field: str) -> str:
    v = v.strip()
    if not 1 <= len(v) <= max_len:
        raise ValueError(f"{field}은 공백을 제외하고 1~{max_len}자여야 합니다.")
    return v


class HistoryTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str

    @field_validator("content")
    @classmethod
    def _content(cls, v: str) -> str:
        return strip_within(v, CONTENT_MAX, "content")


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    message: str
    history: Annotated[list[HistoryTurn], Field(max_length=HISTORY_MAX)] = []

    @field_validator("history", mode="before")
    @classmethod
    def _history_null(cls, v: object) -> object:
        return [] if v is None else v

    @field_validator("message")
    @classmethod
    def _message(cls, v: str) -> str:
        return strip_within(v, MESSAGE_MAX, "message")


class Contact(BaseModel):
    name: str
    phone: str


class ProfileChange(BaseModel):
    """대화에서 찾은 프로필 변경 후보 (app/profile_signal.py). 앱은 확인 카드를 띄우고,
    사용자가 승인하면 PATCH /users/{id} 에 {field: proposed} 를 보낸다. 자동으로 바꾸지 않는다"""

    field: Literal["name", "region", "phone", "birth_date", "status", "d_date", "work"]
    label: str  # 화면에 보일 항목 이름 (예: "사는 지역")
    current: str | None  # 지금 값 (보여 주기용)
    proposed: str  # PATCH 에 그대로 보낼 값 (region 코드, 01012345678, left_care, 2027-02-28, working)
    proposed_label: str  # 보여 주기용 새 값


class HandoffCandidate(BaseModel):
    """POST /documents 에 그대로 보낼 값 (source_type, source_id 또는 policy_id)"""

    source_type: Literal["template", "policy_form"]
    source_id: str | None  # template 일 때 양식 ID
    policy_id: int | None  # policy_form 일 때 정책 ID
    title: str


class Handoff(BaseModel):
    """상담 AI → 문서 AI. candidates 가 1개면 앱이 바로 문서 화면으로, 여러 개면 고르게 한다"""

    context: str  # POST /documents 의 context 로 그대로 보낸다 (문서 AI 가 처음부터 묻지 않게)
    candidates: list[HandoffCandidate]


class PlanItem(BaseModel):
    """내 조건 요약에 보일 정책 한 줄 (맞춤 신청 로드맵 3.32 에서 고름)"""

    policy_id: int
    name: str
    amount_text: str | None  # "월 50만 원"
    benefit: str | None  # 받는 것 한 줄
    apply_from: date | None  # 신청 시작일 (퇴소 예정일 기준). null 이면 지금 신청
    apply_note: str  # "퇴소 30일 전부터 미리 신청"
    has_form: bool  # 신청서 작성 도우미 양식이 있음 → 앱이 "신청서 쓰기" 버튼


class PersonalPlan(BaseModel):
    """'받을 수 있는 게 뭐야' 같은 넓은 정책 질문에 붙는 내 조건 요약 (규칙, AI 없음)"""

    base_date: date | None  # 퇴소 예정일 (퇴소 후면 null)
    d_day: int | None
    monthly_won: int  # 조건이 맞는 정책의 월 금액 합
    once_won: int  # 조건이 맞는 정책의 1회 금액 합
    match_count: int
    items: list[PlanItem]  # 금액이 있는 조건 맞는 정책, 최대 PLAN_ITEMS 개
    notice: str


# ---------------- 정책 답변 아래 카드 · 비교 · 후속 안내 (규칙, AI 없음) ----------------


class GuideCondition(BaseModel):
    """적용 조건 한 줄과 내 판정. state: ok 맞음 · check 확인 필요 · info 참고"""

    text: str
    state: Literal["ok", "check", "info"]


class GuideEvidence(BaseModel):
    source: str  # "복지로" · "정책 요약"
    text: str  # 근거 원문 짧은 발췌


class PolicyCard(BaseModel):
    """답변 근거 정책 카드: 정책명 · 주요 내용 · 적용 조건(내 판정) · 예외 · 근거"""

    policy_id: int
    name: str
    agency: str
    category: str
    summary: str | None  # 주요 내용 한 줄 (받는 것)
    amount_text: str | None  # "월 50만 원"
    period: str | None  # 지원 기간
    verdict: str  # 내 정보로 본 적용 결과 한 줄
    verdict_state: Literal["match", "check", "receiving", "family"]
    conditions: list[GuideCondition]
    exceptions: list[str]  # 받을 수 없는 경우 (공식 자료에 있을 때만)
    apply_note: str | None  # "퇴소 30일 전부터 미리 신청" · "지금 신청"
    evidence: list[GuideEvidence]


class CompareRow(BaseModel):
    policy_id: int
    name: str
    region: str | None
    amount_text: str | None
    eligibility: Literal["match", "needs_check", "excluded"] | None  # 내 조건 판정 (모르면 null)
    best: bool = False  # 내게 가장 유리한 것
    note: str | None = None  # 차이 한 줄


class PolicyCompare(BaseModel):
    """비슷한 정책 비교: 같은 종류(하나만 받는 지원)면 same_kind, 아니면 similar"""

    kind: Literal["same_kind", "similar"]
    title: str
    reason: str | None  # 같은 종류일 때 고른 까닭 ("같은 종류 3개 중 받는 돈이 가장 커요")
    rows: list[CompareRow]


class NextStep(BaseModel):
    """다음에 할 일. action 은 앱이 여는 곳:
    checklist(policy_id) · form(policy_id, form_id) · credentials · timeline · my_conditions · policy(policy_id) ·
    policies · call(phone) · none"""

    kind: Literal["education", "schedule", "apply", "docs", "form", "checklist", "my_info", "contact", "more", "receiving"]
    title: str
    detail: str | None = None
    action: Literal["checklist", "form", "credentials", "timeline", "my_conditions", "policy", "policies", "call", "none"]
    policy_id: int | None = None
    form_id: str | None = None
    phone: str | None = None


class ChatGuide(BaseModel):
    cards: list[PolicyCard]
    compare: PolicyCompare | None
    next_steps: list[NextStep]  # 항상 하나 이상


class ChatResponse(BaseModel):
    type: Literal["policy", "counsel", "crisis", "document"]
    message: str | None  # policy 면 null
    search: SearchResponse | None  # counsel·crisis·document 면 null
    contacts: list[Contact]
    handoff: Handoff | None = None  # document 일 때만
    profile_changes: list[ProfileChange] = []  # 대화에서 찾은 프로필 변경 후보 (확인 카드, crisis 면 비움)
    plan: PersonalPlan | None = None  # policy 이고 넓은 질문일 때만 (내 조건 요약 · 신청 시점)
    guide: ChatGuide | None = None  # policy 일 때만: 정책 카드 · 비슷한 정책 비교 · 다음에 할 일
