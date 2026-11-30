"""상담 정책 답변 아래에 붙는 정책 카드 · 비슷한 정책 비교 · 다음에 할 일 (규칙, AI 없음).

답변 문장(RAG)은 질문에 대한 결론과 설명을 맡고, 자세한 내용은 여기서 정책 DB · 앱 판정으로 만든다.
숫자(금액 · 기간 · 날짜)는 모두 DB · 로드맵 값이라 AI 가 틀리게 쓸 일이 없다.

- 정책 카드 (답변 근거 정책, 최대 MAX_CARDS): 정책명 · 주요 내용 · 금액 · 기간 · 내 적용 결과 · 적용 조건(내 판정) ·
  받을 수 없는 경우 · 신청 시기 · 답변 근거 발췌
- 비슷한 정책 비교: 첫 카드 정책이 '같은 종류'(자립수당 · 정착금처럼 하나만 받는 지원)면 그 종류 전체를,
  아니면 답변의 다른 정책 · 비슷한 정책을 금액 · 지역 · 내 판정으로 견준다
- 다음에 할 일 (항상 하나 이상): 의무교육 · 신청 시기 · 준비 서류(체크리스트) · 신청서 쓰기 · 등록 안 된 정보 ·
  문의처 · 다른 지원 보기
"""

import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import ai_content
from app.money import policy_amount
from app.rules import policy_district
from app.schemas.chat import (
    ChatGuide, CompareRow, GuideCondition, GuideEvidence, NextStep, PolicyCard, PolicyCompare,
)
from app.schemas.policies import SearchResponse, SearchResult
from app.services.credentials import EDUCATIONS, done_educations, required_education
from app.services.my_check import _conditions, short_name
from app.services.policies import policy_forms
from app.services.saved_policies import receiving
from db.models import Policy, User

MAX_CARDS = 2
MAX_STEPS = 3  # 앱은 앞에서부터 3개만 (중요한 순서로 쌓는다)
MAX_COMPARE = 4
MAX_DOCS = 5
EVIDENCE_MAX = 140
SUMMARY_MAX = 120
HELP_PHONE = "1855-2455"  # 자립준비청년 상담센터 (홈 '도움이 필요할 때'와 같은 번호)
_PHONE_RE = re.compile(r"(?<!\d)(0\d{1,2}-\d{3,4}-\d{4}|1\d{3}-\d{4}|1\d{2})(?!\d)")
_SOURCE_RE = re.compile(r"^\[출처:\s*([^\]]+)\]\s*")


def _clip(text: str | None, n: int) -> str | None:
    t = " ".join((text or "").split())
    if not t:
        return None
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _age_text(p: Policy) -> str | None:
    if p.age_min is not None and p.age_max is not None:
        return f"만 {p.age_min}~{p.age_max}세"
    if p.age_min is not None:
        return f"만 {p.age_min}세 이상"
    if p.age_max is not None:
        return f"만 {p.age_max}세 이하"
    return None


def _conditions_for(r: SearchResult, p: Policy, user: User, done: dict) -> list[GuideCondition]:
    e = r.eligibility
    out: list[GuideCondition] = []
    age = _age_text(p)
    if r.for_family:
        out.append(GuideCondition(text=f"{age or '아동'} 대상 (가족 나이로 봄)", state="ok"))
    elif age:
        out.append(GuideCondition(text=f"나이 {age}", state="ok" if e.age == "match" else "check"))
    region = p.region if p.region == "전국" else " ".join(x for x in (p.region, _district(p)) if x)
    out.append(GuideCondition(
        text=f"지역 {region}",
        state="ok" if e.region == "match" else "check",
    ))
    if e.leave == "after_leave":
        out.append(GuideCondition(text="보호가 끝난 뒤 신청", state="check"))
    elif e.leave == "now":
        out.append(GuideCondition(text="보호종료 후 대상", state="ok"))
    if e.care == "match":
        out.append(GuideCondition(text="보호받던 곳 조건", state="ok"))
    if not r.for_family:
        for c in _conditions(p):
            out.append(GuideCondition(text=c, state="check"))
        code = required_education(p)
        if code:
            name = EDUCATIONS[code][0]
            out.append(GuideCondition(text=f"{name} 이수", state="ok" if code in done else "check"))
    return out


def _district(p: Policy) -> str | None:
    return policy_district(p.agency)


def _verdict(r: SearchResult, got: bool, conditions: list[GuideCondition]) -> tuple[str, str]:
    if got:
        return "지금 받고 있는 지원이에요", "receiving"
    if r.for_family:
        return "가족(자녀, 동생) 나이로 보는 정책이에요", "family"
    checks = [c.text for c in conditions if c.state == "check"]
    if r.eligibility.status == "match" and not checks:
        return "등록된 정보로는 조건이 맞아요", "match"
    if r.eligibility.status == "match":
        return f"나이와 지역은 맞아요. {len(checks)}가지는 확인이 필요해요", "check"
    return "나이나 지역 조건을 더 확인해야 해요", "check"


def _evidence(r: SearchResult) -> list[GuideEvidence]:
    out = []
    for ev in r.evidences[:2]:
        m = _SOURCE_RE.match(ev.content)
        source = m.group(1).strip() if m else "공식 원문"
        body = ev.content[m.end():] if m else ev.content
        text = _clip(re.sub(r"\[[^\]]{1,20}\]", " ", body), EVIDENCE_MAX)
        if text:
            out.append(GuideEvidence(source=source, text=text))
    return out


def _card(r: SearchResult, p: Policy, user: User, done: dict, got: bool, item) -> PolicyCard:
    conditions = _conditions_for(r, p, user, done)
    verdict, state = _verdict(r, got, conditions)
    _, _, amount_text = policy_amount(p)
    return PolicyCard(
        policy_id=p.id,
        name=p.name,
        agency=p.agency,
        category=p.category,
        summary=ai_content.policy_benefit(p.policy_key) or _clip(p.support_content, SUMMARY_MAX),
        amount_text=amount_text,
        period=_clip(p.support_period, 60),
        verdict=verdict,
        verdict_state=state,
        conditions=conditions,
        exceptions=ai_content.policy_section(p.policy_key, "exclusion")[:3],
        apply_note=getattr(item, "apply_note", None),
        evidence=_evidence(r),
    )


# ---------------- 비슷한 정책 비교 ----------------


def _same_kind(policy_id: int, roadmap) -> PolicyCompare | None:
    for item in (i for g in roadmap.stages for i in g.items):
        if not item.alternatives or item.kind_title is None:
            continue
        ids = [item.policy_id] + [a.policy_id for a in item.alternatives]
        if policy_id not in ids:
            continue
        rows = [CompareRow(policy_id=item.policy_id, name=short_name(item.name), region=item.region,
                           amount_text=item.amount_text, eligibility=item.eligibility, best=True,
                           note="지금 받고 있어요" if item.receiving else None)]
        rows += [CompareRow(policy_id=a.policy_id, name=short_name(a.name), region=a.region,
                            amount_text=a.amount_text, eligibility=a.eligibility)
                 for a in item.alternatives][: MAX_COMPARE - 1]
        return PolicyCompare(kind="same_kind", title=f"같은 종류 {item.kind_title} {len(ids)}개",
                             reason=item.pick_reason, rows=rows)
    return None


def _similar(main: SearchResult, results: list[SearchResult], by_id: dict[int, Policy]) -> PolicyCompare | None:
    others = [r for r in results if r.policy_id != main.policy_id and r.policy_id in by_id][: MAX_COMPARE - 1]
    if not others:
        return None
    rows = []
    for r in [main, *others]:
        p = by_id[r.policy_id]
        _, _, amount = policy_amount(p)
        note = ai_content.policy_benefit(p.policy_key) or _clip(p.support_content, 50)
        rows.append(CompareRow(policy_id=p.id, name=short_name(p.name), region=p.region, amount_text=amount,
                               eligibility=r.eligibility.status, best=False, note=_clip(note, 50)))
    return PolicyCompare(kind="similar", title="비슷한 정책과 비교", reason=None, rows=rows)


# ---------------- 다음에 할 일 ----------------


def _last_sentence(text: str) -> str:
    """마지막 문장만 ("…교육이에요. 이수증을 내야 자립수당을 신청할 수 있어요" 에서 뒤 문장)"""
    return text.split(". ")[-1].strip()


def _steps(user: User, r: SearchResult | None, p: Policy | None, item, got: bool, done: dict,
           compare: PolicyCompare | None, today: date) -> list[NextStep]:
    """앱 '이어서 해 보기' 줄처럼 짧은 할 일 이름 + 한 줄 설명. 중요한 순서로 쌓고 앞에서 MAX_STEPS 개.
    앱 카드에 그대로 보이는 글이라 가운데 점(·) 없이 쓴다"""
    steps: list[NextStep] = []
    if p is None:
        return [
            NextStep(kind="more", title="조건에 맞는 지원 찾아보기", detail="정책 찾기", action="policies"),
            NextStep(kind="contact", title="자립준비청년 상담센터에 묻기", detail=f"전화 {HELP_PHONE}",
                     action="call", phone=HELP_PHONE),
        ]
    if got:
        steps.append(NextStep(kind="receiving", title="지원이 끝나는 날 보기", detail="지금 받고 있는 지원이에요",
                              action="timeline"))
    else:
        code = required_education(p) if not r.for_family else None
        if code and code not in done:
            steps.append(NextStep(kind="education", title=f"{EDUCATIONS[code][0]} 듣기",
                                  detail=_last_sentence(EDUCATIONS[code][1]), action="credentials"))
        start = getattr(item, "apply_from", None)
        if start is not None and start > today:
            steps.append(NextStep(kind="schedule", title=f"{start.month}월 {start.day}일부터 신청",
                                  detail=getattr(item, "apply_note", None), action="timeline"))
        docs = [((d.get("name") if isinstance(d, dict) else str(d)) or "").strip() for d in (p.required_docs or [])]
        docs = [d for d in docs if d]
        if docs:
            steps.append(NextStep(kind="docs", title=f"준비 서류 {len(docs)}가지 챙기기", detail="체크리스트로 정리해요",
                                  action="checklist", policy_id=p.id))
        else:
            steps.append(NextStep(kind="checklist", title="신청 준비 체크리스트 만들기",
                                  detail="대상 확인부터 신청까지 정리해요", action="checklist", policy_id=p.id))
        forms = policy_forms(p.policy_key)
        if forms:
            steps.append(NextStep(kind="form", title="신청서 미리 써 두기", detail=_clip(forms[0].title, 40),
                                  action="form", policy_id=p.id, form_id=forms[0].form_id))
        steps.append(NextStep(kind="apply", title="신청 방법 보기", detail=_clip(p.apply_method, 40),
                              action="policy", policy_id=p.id))
    if r.eligibility.region == "needs_check" and not user.district:
        steps.append(NextStep(kind="my_info", title="시군구 등록하기", detail="이 지역 정책인지 바로 알려 드려요",
                              action="my_conditions"))
    elif user.status in ("in_care", "leaving_soon") and user.d_date is None:
        steps.append(NextStep(kind="my_info", title="퇴소 예정일 넣기", detail="신청 시작일을 날짜로 알려 드려요",
                              action="my_conditions"))
    phone = _PHONE_RE.search(p.contact or "")
    if phone:
        steps.append(NextStep(kind="contact", title=f"{p.agency}에 묻기", detail=f"전화 {phone.group(1)}",
                              action="call", phone=phone.group(1)))
    if compare is not None and compare.kind == "same_kind" and compare.rows[0].policy_id != p.id:
        best = compare.rows[0]
        steps.append(NextStep(kind="more", title=f"더 유리한 {best.name} 보기", detail=compare.reason,
                              action="policy", policy_id=best.policy_id))
    else:
        steps.append(NextStep(kind="more", title="함께 받을 수 있는 지원 보기", detail="정책 찾기", action="policies"))
    return steps[:MAX_STEPS]


def build(db: Session, user: User, found: SearchResponse | None, today: date, roadmap) -> ChatGuide:
    results = [r for r in (found.results if found else []) if not r.related]
    related = [r for r in (found.results if found else []) if r.related]
    ids = [r.policy_id for r in results + related]
    by_id = {p.id: p for p in db.scalars(select(Policy).where(Policy.id.in_(ids)))} if ids else {}
    got = receiving(db, user)
    done = done_educations(db, user)
    items = {i.policy_id: i for g in (roadmap.stages if roadmap is not None else []) for i in g.items}

    cards = [
        _card(r, by_id[r.policy_id], user, done, r.policy_id in got, items.get(r.policy_id))
        for r in results[:MAX_CARDS] if r.policy_id in by_id
    ]
    main = next((r for r in results if r.policy_id in by_id), None)
    compare = None
    if main is not None:
        compare = (_same_kind(main.policy_id, roadmap) if roadmap is not None else None) \
            or _similar(main, results[1:] + related, by_id)
    p = by_id.get(main.policy_id) if main else None
    steps = _steps(user, main, p, items.get(main.policy_id) if main else None,
                   bool(main and main.policy_id in got), done, compare, today)
    return ChatGuide(cards=cards, compare=compare, next_steps=steps)
