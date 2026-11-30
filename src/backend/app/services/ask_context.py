"""상담 정책 답변 AI 에 주는 [내 조건] (규칙, AI 없음).

답변 AI 가 앱에 등록된 정보로 이 사람에게 맞게 답하도록, 등록된 정보와 앱 규칙 판정을 글로 만든다.
사용자에게 다시 묻지 않게 하고, 등록되지 않은 정보만 '등록 안 됨'으로 알려 준다.

이름 · 전화번호 · 생년월일 · 주소 · 가족 이름은 넣지 않는다 (만 나이 · 시 · 도 · 시 · 군 · 구 · 상황 · 남은 날만).
정책별 판정은 답변 근거로 뽑힌 정책에만 붙는다 (rag 가 근거 정책 key 로 골라 쓴다).
"""

import hashlib
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from app.rules import calc_age
from app.services.credentials import EDUCATIONS, done_educations, required_education
from app.services.my_check import _better_by_policy, _conditions, _family_word, short_name
from app.services.policies import eligibility_for, for_family
from app.services.saved_policies import receiving
from db.models import Policy, User

TITLE = "앱에 등록된 사용자 정보와 앱 규칙 판정"
_STATUS = {"in_care": "보호 중", "leaving_soon": "퇴소 예정", "left_care": "퇴소 후"}
_CARE = {"child_facility": "아동복지시설", "foster": "가정위탁", "youth_facility": "청소년복지시설(청소년쉼터)"}
_WORK = {"student": "학생", "working": "일하는 중", "job_seeking": "일자리 찾는 중", "resting": "쉬는 중"}


@dataclass(frozen=True)
class AskContext:
    profile: str  # 사용자 정보 여러 줄
    policies: dict[str, str] = field(default_factory=dict)  # {policy_key: 앱 판정 한 줄}
    # {policy_key: 정책 요약 (기관 · 대상 · 지원 내용 · 금액 · 기간 · 신청 방법 · 서류 · 문의)}.
    # 검색 조각(청크)에는 정책의 일부만 들어 있어 답이 얕아지므로, 근거로 뽑힌 정책은 요약을 같이 준다
    summaries: dict[str, str] = field(default_factory=dict)

    def for_rag(self) -> dict:
        return {"title": TITLE, "profile": self.profile, "policies": dict(self.policies),
                "summaries": dict(self.summaries)}

    def digest(self) -> str:
        """캐시 키용 (같은 질문이라도 조건이 다르면 다른 답). 정책 요약은 사용자와 상관없고 배포 때만 바뀐다"""
        body = self.profile + "\n" + "\n".join(f"{k}={v}" for k, v in sorted(self.policies.items()))
        return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def _months(start: date, today: date) -> str:
    months = (today.year - start.year) * 12 + today.month - start.month - (today.day < start.day)
    months = max(months, 0)
    years, rest = divmod(months, 12)
    if years and rest:
        return f"{years}년 {rest}개월"
    return f"{years}년" if years else f"{rest}개월"


def _situation(user: User, today: date) -> str:
    label = _STATUS.get(user.status, "등록 안 됨")
    if user.status in ("in_care", "leaving_soon"):
        if user.d_date is None:
            return f"{label} (퇴소 예정일 등록 안 됨)"
        days = (user.d_date - today).days
        return f"{label} (퇴소까지 {days}일)" if days >= 0 else f"{label} (퇴소 예정일이 지남, 퇴소한 것으로 봄)"
    if user.status == "left_care":
        if user.left_on is None:
            return f"{label} (퇴소한 날 등록 안 됨)"
        return f"{label} (퇴소한 지 {_months(user.left_on, today)})"
    return label


def _family(user: User, today: date) -> str:
    members = getattr(user, "family", None) or []
    if not members:
        return "없음"
    names = {"child": "자녀", "sibling": "동생"}
    return ", ".join(
        f"{names.get(m.relation, '가족')} 만 {calc_age(m.birth_date, today)}세" for m in members
    )


def profile_text(db: Session, user: User, today: date, got: dict[int, date | None],
                 by_id: dict[int, Policy], done: dict[str, date | None]) -> str:
    missing: list[str] = []
    place = user.region + (f" {user.district}" if user.district else "")
    if not user.district:
        missing.append("시·군·구")
    care = _CARE.get(user.care_type or "")
    if care is None:
        missing.append("보호받던 곳")
    if user.status in ("in_care", "leaving_soon") and user.d_date is None:
        missing.append("퇴소 예정일")
    if user.status == "left_care" and user.left_on is None:
        missing.append("퇴소한 날")
    getting = [short_name(by_id[pid].name) for pid in got if pid in by_id]
    learned = [EDUCATIONS[c][0] for c in done if c in EDUCATIONS]
    lines = [
        f"- 나이: 만 {calc_age(user.birth_date, today)}세",
        f"- 사는 곳: {place}",
        f"- 상황: {_situation(user, today)}",
        f"- 보호받던 곳: {care or '등록 안 됨'}",
        f"- 지금 하는 일: {_WORK.get(user.work or '', '등록 안 됨')}",
        f"- 가족: {_family(user, today)}",
        f"- 지금 받고 있는 지원: {', '.join(getting) if getting else '없음'}",
        f"- 이수한 정해진 교육: {', '.join(learned) if learned else '없음'}",
    ]
    if missing:
        lines.append(f"- 등록되지 않은 정보: {', '.join(missing)}")
    return "\n".join(lines)


def policy_line(user: User, p: Policy, today: date, got: dict[int, date | None], done: dict[str, date | None],
                better: dict[int, str], items: dict[int, object]) -> str:
    """한 정책의 앱 판정 한 줄. my_check('내 조건으로 보면')와 같은 기준"""
    name = short_name(p.name)
    if p.id in got:
        return f"{name}: 지금 받고 있는 지원"
    parts: list[str] = []
    e = eligibility_for(user, p, today)
    family = for_family(user, p, today)
    if family:
        parts.append(f"{_family_word(user)} 나이로 보는 아동 정책")
    elif e.status == "match":
        parts.append("나이·지역 조건 맞음")
    elif e.region == "needs_check":
        parts.append("시·군·구 정책인데 사용자의 시·군·구가 등록되지 않아 지역 확인 필요")
    else:
        parts.append("나이 또는 지역 조건 확인 필요")
    if e.leave == "after_leave":
        parts.append("보호가 끝난 뒤 신청")
    item = items.get(p.id)
    note = getattr(item, "apply_note", None)
    start = getattr(item, "apply_from", None)
    if note:
        parts.append(f"신청 시기: {note}" + (f" ({start.month}월 {start.day}일부터)" if start else ""))
    if not family:
        cond = _conditions(p)
        if cond:
            parts.append("앱이 판정하지 못한 대상 조건: " + ", ".join(cond))
        code = required_education(p)
        if code:
            parts.append(f"{EDUCATIONS[code][0]}: " + ("이수함" if code in done else "아직 안 들음"))
    if p.id in better:
        parts.append(f"같은 종류 중 더 유리한 정책: {better[p.id]}")
    return f"{name}: " + "; ".join(parts)


SUMMARY_FIELD_MAX = 300  # 항목 하나 글자 수 상한 (답변 AI 입력이 너무 길어지지 않게)
SUMMARY_DOCS_MAX = 8


def _clip(text: str | None) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= SUMMARY_FIELD_MAX else t[: SUMMARY_FIELD_MAX - 1].rstrip() + "…"


def policy_summary(p: Policy) -> str:
    """정책 DB 항목으로 만든 요약 (공식 공고에서 옮긴 값. 비어 있는 항목은 뺀다)"""
    docs = []
    for d in (p.required_docs or [])[:SUMMARY_DOCS_MAX]:
        name = (d.get("name") or "").strip() if isinstance(d, dict) else str(d).strip()
        cond = (d.get("condition") or "").strip() if isinstance(d, dict) else ""
        if name:
            docs.append(f"{name}({cond})" if cond else name)
    rows = [
        ("담당 기관", p.agency + (f" (문의: {p.contact})" if p.contact else "")),
        ("지역", p.region),
        ("지원 대상", p.target_description),
        ("지원 내용", p.support_content),
        ("지원 금액", p.support_amount),
        ("지원 기간", p.support_period),
        ("신청 방법", p.apply_method),
        ("필요 서류", ", ".join(docs)),
    ]
    return "\n".join(f"- {k}: {_clip(v)}" for k, v in rows if v and _clip(v))


def build(db: Session, user: User, candidates: list[Policy], today: date, roadmap) -> AskContext:
    got = receiving(db, user)
    done = done_educations(db, user)
    by_id = {p.id: p for p in candidates}
    better = _better_by_policy(roadmap) if roadmap is not None else {}
    items = {i.policy_id: i for g in (roadmap.stages if roadmap is not None else []) for i in g.items}
    return AskContext(
        profile=profile_text(db, user, today, got, by_id, done),
        policies={p.policy_key: policy_line(user, p, today, got, done, better, items) for p in candidates},
        summaries={p.policy_key: policy_summary(p) for p in candidates},
    )
