"""휴대폰에만 있던 사용자 기록 (조건 확인 답 · 신청 결과 · 진로 계획). 다른 휴대폰 · 다시 설치해도 남게 서버에 둔다"""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ConditionAnswerItem(BaseModel):
    condition: str  # 조건 문장 (사용자가 본 그대로)
    answer: bool  # 맞다 true · 아니다 false


class ConditionAnswerList(BaseModel):
    answers: list[ConditionAnswerItem]


class ConditionAnswerPut(BaseModel):
    """answer 가 null 이거나 없으면 답을 지운다"""

    model_config = ConfigDict(extra="forbid")

    condition: str = Field(min_length=1, max_length=1000)
    answer: bool | None = None


class ApplyResultItem(BaseModel):
    policy_id: int
    result: Literal["selected", "rejected"]


class ApplyResultList(BaseModel):
    results: list[ApplyResultItem]


class ApplyResultPut(BaseModel):
    """result 가 null 이거나 없으면 지운다 (결과를 기다리는 중으로)"""

    model_config = ConfigDict(extra="forbid")

    result: Literal["selected", "rejected"] | None = None


class CareerPlanBody(BaseModel):
    """앱이 만든 모양 그대로 (plan: 일정에 넣은 방향, exams: 일정에 넣은 시험). plan 이 null 이면 방향 없음"""

    model_config = ConfigDict(extra="forbid")

    plan: dict[str, Any] | None = None
    exams: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
