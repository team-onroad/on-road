"""사용자 요청·응답 스키마 (docs/api.md 3.2, 3.3, 3.12)."""

import re
import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.codes import USER_CARE_TYPES, USER_REGIONS, USER_STAGES, USER_STATUSES, USER_WORKS

Region = Literal[USER_REGIONS]
Status = Literal[USER_STATUSES]
Stage = Literal[USER_STAGES]
Work = Literal[USER_WORKS]
CareType = Literal[USER_CARE_TYPES]

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PHONE_RE = re.compile(r"^01[0-9]{8,9}$")
NAME_MAX = 50


def _date_string_only(v: Any) -> Any:
    # 날짜는 YYYY-MM-DD 문자열만 받는다 (숫자 타임스탬프·시각 포함 문자열 거부)
    if v is None:
        return v
    if not isinstance(v, str) or not _DATE_RE.match(v):
        raise ValueError("날짜는 YYYY-MM-DD 형식이어야 합니다.")
    return v


def _normalize_name(v: str | None) -> str | None:
    if v is None:
        return v
    v = v.strip()
    if not 1 <= len(v) <= NAME_MAX:
        raise ValueError(f"이름은 공백을 제외하고 1~{NAME_MAX}자여야 합니다.")
    return v


def _empty_phone_to_none(v: Any) -> Any:
    return None if v == "" else v


def _check_phone(v: str | None) -> str | None:
    if v is not None and not _PHONE_RE.match(v):
        raise ValueError("휴대폰 번호는 하이픈 없이 01로 시작하는 숫자 10~11자리여야 합니다.")
    return v


_DISTRICT_RE = re.compile(r"^\S{1,19}(시|군|구)$")
FAMILY_MAX = 10


def _check_district(v: str | None) -> str | None:
    """시 · 군 · 구 이름 하나 ("서초구", "수원시", "단양군"). 빈 문자열은 null"""
    if v is None:
        return v
    v = v.strip()
    if v == "":
        return None
    if not _DISTRICT_RE.match(v):
        raise ValueError("시 · 군 · 구 이름은 '서초구'처럼 시 · 군 · 구로 끝나야 합니다.")
    return v


_INTEREST_RE = re.compile(r"^[RIASEC]{1,3}$")
INTEREST_TAGS_MAX = 3
INTEREST_TAG_LEN = 20


def _check_interest_code(v: str | None) -> str | None:
    if v is None:
        return v
    v = v.strip().upper()
    if v == "":
        return None
    if not _INTEREST_RE.match(v):
        raise ValueError("흥미 유형은 R · I · A · S · E · C 중 1~3글자여야 합니다.")
    return v


def _check_interest_tags(v: list[str] | None) -> list[str] | None:
    """앞뒤 공백 · '#' 을 떼고, 빈 값 · 중복은 뺀다. 최대 3개, 하나에 20자까지"""
    if v is None:
        return v
    tags: list[str] = []
    for t in v:
        t = t.strip().lstrip("#").strip()
        if not t or t in tags:
            continue
        if len(t) > INTEREST_TAG_LEN:
            raise ValueError(f"관심 분야는 {INTEREST_TAG_LEN}자까지 넣을 수 있습니다.")
        tags.append(t)
    if len(tags) > INTEREST_TAGS_MAX:
        raise ValueError(f"관심 분야는 {INTEREST_TAGS_MAX}개까지 고를 수 있습니다.")
    return tags


class FamilyMemberIn(BaseModel):
    """자녀 · 동생 한 명. 아동 대상 정책을 이 나이로 판정한다"""

    model_config = ConfigDict(extra="forbid")

    relation: Literal["child", "sibling"]
    gender: Literal["male", "female"] | None = None
    birth_date: date
    name: str | None = Field(default=None, max_length=20)  # 서류 가족 칸에 쓰는 이름 (선택)

    _dates = field_validator("birth_date", mode="before")(_date_string_only)


def _check_family(v: list | None) -> list | None:
    if v is not None and len(v) > FAMILY_MAX:
        raise ValueError(f"가족은 {FAMILY_MAX}명까지 넣을 수 있습니다.")
    return v


class FamilyMemberOut(BaseModel):
    relation: Literal["child", "sibling"]
    gender: Literal["male", "female"] | None
    birth_date: date
    age: int
    name: str | None = None


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    birth_date: date
    phone: str | None = None
    region: Region
    status: Status
    d_date: date | None = None
    district: str | None = None
    family: list[FamilyMemberIn] = []
    care_type: CareType | None = None  # 보호받던 곳. 모르면 null

    _dates = field_validator("birth_date", "d_date", mode="before")(_date_string_only)
    _district = field_validator("district")(_check_district)
    _family = field_validator("family")(_check_family)
    _phone_empty = field_validator("phone", mode="before")(_empty_phone_to_none)
    _phone = field_validator("phone")(_check_phone)
    _name = field_validator("name")(_normalize_name)


class UserUpdate(BaseModel):
    """보낸 필드만 바꾼다. phone, d_date, work 는 null 이면 지우고, 나머지는 null 불가."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    birth_date: date | None = None
    phone: str | None = None
    region: Region | None = None
    status: Status | None = None
    d_date: date | None = None
    left_on: date | None = None  # 퇴소한 날. null 이면 지운다
    work: Work | None = None
    district: str | None = None  # null · 빈 문자열이면 지운다
    family: list[FamilyMemberIn] | None = None  # 보낸 목록으로 통째로 바꾼다 (빈 목록이면 모두 지움)
    care_type: CareType | None = None  # 보호받던 곳. null 이면 지운다 (모름)
    interest_code: str | None = None  # 흥미 탐색 상위 유형. null · 빈 문자열이면 지운다
    interest_tags: list[str] | None = None  # 관심 분야 (최대 3개). 보낸 목록으로 통째로 바꾼다

    _interest_code = field_validator("interest_code")(_check_interest_code)
    _interest_tags = field_validator("interest_tags")(_check_interest_tags)
    _district = field_validator("district")(_check_district)
    _family = field_validator("family")(_check_family)
    _dates = field_validator("birth_date", "d_date", "left_on", mode="before")(_date_string_only)
    _phone_empty = field_validator("phone", mode="before")(_empty_phone_to_none)
    _phone = field_validator("phone")(_check_phone)
    _name = field_validator("name")(_normalize_name)

    @field_validator("name", "birth_date", "region", "status", "family", "interest_tags")
    @classmethod
    def _not_null(cls, v: Any) -> Any:
        # 기본값(None)은 검증하지 않으므로 이 검사는 요청에 null 을 직접 보낸 경우에만 걸린다.
        if v is None:
            raise ValueError("null 로 보낼 수 없는 필드입니다.")
        return v

    @model_validator(mode="after")
    def _has_any_field(self) -> "UserUpdate":
        if not self.model_fields_set:
            raise ValueError("바꿀 필드가 없습니다.")
        return self


class UserResponse(BaseModel):
    user_id: uuid.UUID
    name: str
    birth_date: date
    age: int
    phone: str | None
    region: Region
    status: Status
    stage: Stage
    d_date: date | None
    d_day: int | None
    left_on: date | None = None  # 퇴소한 날
    work: Work | None
    district: str | None
    family: list[FamilyMemberOut]
    care_type: CareType | None = None
    interest_code: str | None = None
    interest_tags: list[str] = []
    created_at: datetime
    updated_at: datetime
