"""체크리스트 (api.md 1.5, 3.9~3.11 / db-schema.md 3.3, 3.4)."""

import re
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import ai_content
from app.codes import STEP_KEYS, STEP_LABELS
from app.errors import AppError
from app.ids import parse_id
from app.schemas.checklists import (
    ApplyDetail,
    ChecklistPolicy,
    ChecklistResponse,
    ConditionDetail,
    Document,
    DocumentProgress,
    FormLink,
    ItemToggle,
    NextStep,
    Progress,
    Step,
    TargetDetail,
    ToggledItem,
    ToggleResponse,
)
from app.services.policies import VISIBLE, eligibility_for, policy_not_found
from db.models import Checklist, ChecklistItem, Policy, User
from db.models import Document as WrittenDocument


def checklist_not_found() -> AppError:
    return AppError(404, "CHECKLIST_NOT_FOUND", "체크리스트를 찾을 수 없습니다.")


def document_written() -> AppError:
    return AppError(
        409, "DOCUMENT_WRITTEN",
        "문서 AI로 작성해 내보낸 서류예요. 바꾸려면 서류 작성 화면에서 칸을 다시 고쳐 주세요.",
    )


def linked_documents(db: Session, user_id, item_ids: list[int]) -> dict[int, WrittenDocument]:
    """체크리스트 서류 항목 → 그 항목으로 연결된 문서 AI 문서 (사용자 것만, 가장 최근)"""
    if not item_ids:
        return {}
    docs = db.scalars(
        select(WrittenDocument)
        .where(WrittenDocument.user_id == user_id, WrittenDocument.checklist_item_id.in_(item_ids))
        .order_by(WrittenDocument.updated_at)
    )
    return {d.checklist_item_id: d for d in docs}


def item_not_found() -> AppError:
    return AppError(404, "ITEM_NOT_FOUND", "체크리스트 항목을 찾을 수 없습니다.")


def _find(db: Session, user: User, policy_id: int) -> Checklist | None:
    return db.scalars(
        select(Checklist).where(Checklist.user_id == user.id, Checklist.policy_id == policy_id)
    ).one_or_none()


def _new_items(checklist_id: int, required_docs: list[dict]) -> list[dict]:
    # db-schema.md 3.4 생성 규칙: step 4개 + required_docs 스냅샷
    steps = [
        {"checklist_id": checklist_id, "item_type": "step", "step_key": k, "label": STEP_LABELS[k], "sort_order": i}
        for i, k in enumerate(STEP_KEYS, start=1)
    ]
    docs = [
        {
            "checklist_id": checklist_id,
            "item_type": "document",
            "step_key": "doc_prepare",
            "label": d["name"],
            "condition": d.get("condition"),
            "sort_order": i,
        }
        for i, d in enumerate(required_docs, start=1)
    ]
    return steps + docs


def get_or_create(db: Session, user: User, policy_id: int) -> tuple[Checklist, bool]:
    """(체크리스트, 새로 만들었는지). 기존 것은 정책이 비활성이어도 반환."""
    existing = _find(db, user, policy_id)
    if existing is not None:
        return existing, False

    policy = db.scalars(select(Policy).where(Policy.id == policy_id, VISIBLE)).one_or_none()
    if policy is None:
        raise policy_not_found()

    # 동시 요청 대비: UNIQUE(user_id, policy_id) 충돌이면 먼저 만든 쪽 반환
    new_id = db.scalar(
        insert(Checklist)
        .values(user_id=user.id, policy_id=policy_id)
        .on_conflict_do_nothing(index_elements=[Checklist.user_id, Checklist.policy_id])
        .returning(Checklist.id)
    )
    if new_id is None:
        db.rollback()
        return _find(db, user, policy_id), False

    db.execute(insert(ChecklistItem), _new_items(new_id, list(policy.required_docs)))
    db.commit()
    return db.get(Checklist, new_id), True


def get_owned(db: Session, user: User, checklist_id: str) -> Checklist:
    """없는 ID, 형식 오류, 다른 사용자 것 → 404 CHECKLIST_NOT_FOUND"""
    cid = parse_id(checklist_id)
    checklist = None
    if cid is not None:
        checklist = db.scalars(
            select(Checklist).where(Checklist.id == cid, Checklist.user_id == user.id)
        ).one_or_none()
    if checklist is None:
        raise checklist_not_found()
    return checklist


def delete_checklist(db: Session, checklist: Checklist) -> None:
    """항목은 CASCADE 로 삭제. 여기서 시작한 서류는 남고 checklist_item_id 만 null (FK SET NULL)"""
    db.execute(delete(Checklist).where(Checklist.id == checklist.id))
    db.commit()


def get_item(db: Session, checklist: Checklist, item_id: str) -> ChecklistItem:
    """없는 ID, 형식 오류, 다른 체크리스트 소속 → 404 ITEM_NOT_FOUND"""
    iid = parse_id(item_id)
    item = None
    if iid is not None:
        item = db.scalars(
            select(ChecklistItem).where(ChecklistItem.id == iid, ChecklistItem.checklist_id == checklist.id)
        ).one_or_none()
    if item is None:
        raise item_not_found()
    return item


def _items(db: Session, checklist: Checklist) -> list[ChecklistItem]:
    return list(
        db.scalars(
            select(ChecklistItem)
            .where(ChecklistItem.checklist_id == checklist.id)
            .order_by(ChecklistItem.sort_order, ChecklistItem.id)
        )
    )


def progress(items: list[ChecklistItem]) -> tuple[Progress, DocumentProgress]:
    steps = [i for i in items if i.item_type == "step"]
    docs = [i for i in items if i.item_type == "document"]
    checked = sum(i.is_checked for i in steps)
    return (
        Progress(checked_steps=checked, total_steps=len(STEP_KEYS), percent=checked * 100 // len(STEP_KEYS)),
        # 해당 없음 서류는 분모에서 뺌 (api.md 3.10)
        DocumentProgress(
            checked=sum(i.is_checked for i in docs), total=sum(not i.is_not_applicable for i in docs)
        ),
    )


def next_step(items: list[ChecklistItem]) -> NextStep | None:
    """체크 안 된 첫 단계. 4단계 모두 체크면 None"""
    unchecked = {i.step_key for i in items if i.item_type == "step" and not i.is_checked}
    key = next((k for k in STEP_KEYS if k in unchecked), None)
    return NextStep(step_key=key, label=STEP_LABELS[key]) if key else None


def policy_object(policy: Policy) -> ChecklistPolicy:
    """api.md 1.5 정책 객체. is_active = 노출 여부"""
    return ChecklistPolicy(
        policy_id=policy.id,
        name=policy.name,
        agency=policy.agency,
        category=policy.category,
        contact=policy.contact,
        apply_url=policy.apply_url,
        checked_at=policy.checked_at,
        is_active=policy.is_active and policy.easy_text_verified,
    )


def _detail(step_key: str, policy: Policy, visible: bool, user: User, today: date):
    # db-schema.md 3.4 "단계별 상세 설명 출처". 짧은 요약도 쉬운 말처럼 노출 대상일 때만
    summary = ai_content.checklist_summary(policy.policy_key, step_key) if visible else None
    if step_key == "target_check":
        return TargetDetail(
            target_description=policy.target_description,
            easy_text=policy.easy_text if visible else None,  # 검증 안 된 쉬운 말은 숨김
            summary=summary,
        )
    if step_key == "condition_check":
        return ConditionDetail(
            target_description=policy.target_description,
            eligibility=eligibility_for(user, policy, today),
            summary=summary,
        )
    if step_key == "apply":
        return ApplyDetail(apply_method=policy.apply_method, apply_url=policy.apply_url, summary=summary)
    return None


def _form_link(f: dict) -> FormLink:
    return FormLink(form_id=f["form_id"], title=f["title"], checked=f["checked"], notice=f["notice"])


def _owned_education(label: str, codes: set[str]) -> bool:
    """서류 이름이 이수한 정해진 교육의 확인서 · 이수증인지 (의무교육확인서 · 자립교육 이수증 · 재무상담 확인서)"""
    from app.services import credentials

    if re.search(r"재무\s*상담|금융\s*교육|사이버\s*강의|온라인\s*자립\s*교육|자립교육\s*이수증", label):
        return "finance" in codes  # 자립수당 자립교육 (이수증 · 재무상담 확인서)
    return "settlement" in codes and bool(credentials._SETTLEMENT.search(label))  # 자립정착금 의무교육 확인서


def _cert_core(name: str) -> str:
    """자격증 이름의 핵심 ("컴퓨터활용능력 2급" → 컴퓨터활용능력, "정보처리기능사 필기" → 정보처리기능사)"""
    t = re.sub(r"\s+", "", name)
    t = re.sub(r"(?:[1-3]급|[일이삼]급|필기|실기|1종보통|2종보통|1종|2종|보통|대형|특수|자격증|자격|면허증|면허|사본)", "", t)
    return re.sub(r"[()\[\]·.,]", "", t)


def _owned_certificate(label: str, certs: list[str]) -> bool:
    """서류 이름에 등록한 자격증 이름이 들어 있을 때만 ("컴퓨터활용능력 자격증 사본" ← 컴퓨터활용능력 2급).
    '자격증 사본'처럼 어떤 자격증인지 없는 항목은 체크하지 않는다"""
    flat = re.sub(r"\s+", "", label)
    for name in certs:
        core = _cert_core(name)
        if len(core) >= 2 and core in flat:
            return True
    return False


def _reused_documents(db: Session, user: User, items: list[ChecklistItem], linked: dict,
                      doc_forms: dict[str, list[FormLink]]) -> dict[int, WrittenDocument]:
    """이 체크리스트에서 쓰지 않았어도, 같은 양식으로 다른 곳(다른 정책 · 서류 작성)에서 쓴 내 서류 (다 쓴 것 먼저, 최근 것)"""
    want = {i.id: {f.form_id for f in doc_forms.get(i.label, [])} for i in items
            if i.item_type == "document" and i.id not in linked and doc_forms.get(i.label)}
    if not want:
        return {}
    docs = list(db.scalars(
        select(WrittenDocument).where(WrittenDocument.user_id == user.id, WrittenDocument.source_type == "policy_form")
    ))
    out = {}
    for item_id, form_ids in want.items():
        same = [d for d in docs if d.source_id.split("@", 1)[0] in form_ids]
        if same:
            out[item_id] = max(same, key=lambda d: (d.status == "exported", d.updated_at))
    return out


def sync_owned(db: Session, user: User, items: list[ChecklistItem], linked: dict, reused: dict) -> bool:
    """내가 이미 가진 것(이수한 교육 · 자격증 · 다 쓴 서류)이 있는 서류 항목은 체크해 둔다.
    체크를 풀어도 가진 게 그대로면 다음에 열 때 다시 체크된다. 해당 없음으로 둔 항목은 건드리지 않는다"""
    from db.models import UserCredential

    creds = list(db.scalars(select(UserCredential).where(UserCredential.user_id == user.id)))
    codes = {c.code for c in creds if c.kind == "education" and c.code}
    certs = [c.name for c in creds if c.kind == "certificate"]
    changed = False
    for i in items:
        if i.item_type != "document" or i.is_checked or i.is_not_applicable:
            continue
        doc = linked.get(i.id) or reused.get(i.id)
        if ((doc is not None and doc.status == "exported") or _owned_education(i.label, codes)
                or _owned_certificate(i.label, certs)):
            i.is_checked, i.checked_at = True, func.now()
            changed = True
    return changed


def to_response(db: Session, checklist: Checklist, user: User, today: date) -> ChecklistResponse:
    policy = db.get(Policy, checklist.policy_id)
    visible = policy.is_active and policy.easy_text_verified
    items = _items(db, checklist)
    short = ai_content.doc_short_labels(policy.policy_key) if visible else {}
    linked = linked_documents(db, user.id, [i.id for i in items if i.item_type == "document"])
    forms = ai_content.policy_forms(policy.policy_key) if visible else []
    doc_forms: dict[str, list[FormLink]] = {}
    for f in forms:
        if f["doc_name"]:
            doc_forms.setdefault(f["doc_name"], []).append(_form_link(f))
    reused = _reused_documents(db, user, items, linked, doc_forms)
    if sync_owned(db, user, items, linked, reused):
        db.commit()
        items = _items(db, checklist)
    linked = {**reused, **linked}  # 같은 양식으로 쓴 다른 서류도 이 항목의 서류로 보여 준다 (이어 쓰기 · 열기)
    documents = [
        Document(
            item_id=i.id,
            label=i.label,
            short_label=short.get(i.label),
            condition=i.condition,
            is_checked=i.is_checked,
            is_not_applicable=i.is_not_applicable,
            checked_at=i.checked_at,
            document_id=linked[i.id].id if i.id in linked else None,
            document_status=linked[i.id].status if i.id in linked else None,
            forms=doc_forms.get(i.label, []),
        )
        for i in items
        if i.item_type == "document"
    ]
    steps = [
        Step(
            item_id=i.id,
            step_key=i.step_key,
            label=i.label,
            is_checked=i.is_checked,
            checked_at=i.checked_at,
            detail=_detail(i.step_key, policy, visible, user, today),
            documents=documents if i.step_key == "doc_prepare" else [],
        )
        for i in items
        if i.item_type == "step"
    ]
    step_progress, document_progress = progress(items)
    return ChecklistResponse(
        checklist_id=checklist.id,
        policy=policy_object(policy),
        due_date=checklist.due_date,
        progress=step_progress,
        document_progress=document_progress,
        steps=steps,
        extra_forms=[_form_link(f) for f in forms if not f["doc_name"]],
    )


def _apply(item: ChecklistItem, body: ItemToggle) -> bool:
    """바뀌었는지. 체크와 해당 없음은 동시에 true 불가 (api.md 3.11)"""
    if body.is_not_applicable is not None:
        if item.is_not_applicable == body.is_not_applicable:
            return False
        item.is_not_applicable = body.is_not_applicable
        if body.is_not_applicable:
            item.is_checked = False
            item.checked_at = None
        return True
    if item.is_checked == body.is_checked:
        return False
    item.is_checked = body.is_checked
    item.checked_at = func.now() if body.is_checked else None
    if body.is_checked:
        item.is_not_applicable = False
    return True


def toggle(db: Session, checklist: Checklist, item: ChecklistItem, body: ItemToggle) -> ToggleResponse:
    """같은 값이면 변경 없음 (updated_at 유지). 서류를 다 체크해도 단계는 자동 체크 안 함.
    문서 AI 로 써서 내보낸 서류는 체크가 문서를 따른다 → 바꾸려 하면 409 DOCUMENT_WRITTEN"""
    if item.item_type == "document":
        doc = linked_documents(db, checklist.user_id, [item.id]).get(item.id)
        if doc is not None and doc.status == "exported" and (
            body.is_checked is False or body.is_not_applicable is True
        ):
            raise document_written()
    if _apply(item, body):
        checklist.updated_at = func.now()  # 홈 "지금 할 일" 정렬 기준
        db.commit()
        db.refresh(item)
    step_progress, document_progress = progress(_items(db, checklist))
    return ToggleResponse(
        item=ToggledItem(
            item_id=item.id,
            item_type=item.item_type,
            step_key=item.step_key,
            label=item.label,
            condition=item.condition,
            is_checked=item.is_checked,
            is_not_applicable=item.is_not_applicable,
            checked_at=item.checked_at,
        ),
        progress=step_progress,
        document_progress=document_progress,
    )


def set_due_date(db: Session, checklist: Checklist, due_date: date | None, today: date) -> None:
    """오늘(KST) 이전 날짜는 422. 같은 값이면 updated_at 유지"""
    if due_date is not None and due_date < today:
        raise AppError(422, "VALIDATION_ERROR", "요청 값이 올바르지 않습니다. (due_date)")
    checklist.due_date = due_date
    db.commit()
