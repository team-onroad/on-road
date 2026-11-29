"""조건 확인 답 · 신청 결과 · 진로 계획 저장 (docs/data-consistency-1129.md)"""
import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.schemas.user_records import (
    ApplyResultItem,
    ApplyResultList,
    CareerPlanBody,
    ConditionAnswerItem,
    ConditionAnswerList,
    ConditionAnswerPut,
)
from app.services.policies import get_visible_policy
from db.models import ApplyResult, CareerPlanRecord, ConditionAnswer, User

_SPACE = re.compile(r"\s+")


def condition_key(text: str) -> str:
    """앱과 같은 열쇠: 띄어쓰기를 모두 뺀 문장 (300자까지)"""
    return _SPACE.sub("", text)[:300]


def answers(db: Session, user: User) -> ConditionAnswerList:
    rows = db.scalars(select(ConditionAnswer).where(ConditionAnswer.user_id == user.id)
                      .order_by(ConditionAnswer.updated_at))
    return ConditionAnswerList(answers=[ConditionAnswerItem(condition=r.condition_text, answer=r.answer) for r in rows])


def put_answer(db: Session, user: User, body: ConditionAnswerPut) -> ConditionAnswerList:
    key = condition_key(body.condition)
    row = db.get(ConditionAnswer, (user.id, key))
    if body.answer is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(ConditionAnswer(user_id=user.id, condition_key=key, condition_text=body.condition.strip(), answer=body.answer))
    else:
        row.answer, row.condition_text = body.answer, body.condition.strip()
    db.commit()
    return answers(db, user)


def clear_answers(db: Session, user: User) -> None:
    db.execute(delete(ConditionAnswer).where(ConditionAnswer.user_id == user.id))
    db.commit()


def results(db: Session, user: User) -> ApplyResultList:
    rows = db.scalars(select(ApplyResult).where(ApplyResult.user_id == user.id))
    return ApplyResultList(results=[ApplyResultItem(policy_id=r.policy_id, result=r.result) for r in rows])


def put_result(db: Session, user: User, policy_id: str, result: str | None) -> ApplyResultList:
    policy = get_visible_policy(db, policy_id)  # 없는 정책이면 404
    row = db.get(ApplyResult, (user.id, policy.id))
    if result is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(ApplyResult(user_id=user.id, policy_id=policy.id, result=result))
    else:
        row.result = result
    db.commit()
    return results(db, user)


def career_plan(db: Session, user: User) -> CareerPlanBody:
    row = db.get(CareerPlanRecord, user.id)
    return CareerPlanBody(plan=row.plan, exams=row.exams or []) if row else CareerPlanBody()


def put_career_plan(db: Session, user: User, body: CareerPlanBody) -> CareerPlanBody:
    row = db.get(CareerPlanRecord, user.id)
    if row is None:
        db.add(CareerPlanRecord(user_id=user.id, plan=body.plan, exams=body.exams))
    else:
        row.plan, row.exams = body.plan, body.exams
    db.commit()
    return career_plan(db, user)
