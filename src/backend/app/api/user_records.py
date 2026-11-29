"""조건 확인 답 · 신청 결과 · 진로 계획 (휴대폰에만 있던 기록을 서버에 둔다)"""
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.api.deps import JsonBody, openapi_body
from app.schemas.user_records import (
    ApplyResultList,
    ApplyResultPut,
    CareerPlanBody,
    ConditionAnswerList,
    ConditionAnswerPut,
)
from app.services import user_records as service
from app.services.users import get_user
from db.models import User
from db.session import get_db

router = APIRouter(prefix="/users", tags=["사용자 기록"])

DB = Annotated[Session, Depends(get_db)]
NOT_FOUND = {404: {"description": "USER_NOT_FOUND"}}


def _user(user_id: str, db: DB) -> User:
    return get_user(db, user_id)


ExistingUser = Annotated[User, Depends(_user)]


def _parse[M: BaseModel](model: type[M], payload: object) -> M:
    try:
        return model.model_validate(payload)
    except ValidationError as e:
        raise RequestValidationError(e.errors(include_input=False)) from None


@router.get("/{user_id}/condition-answers", response_model=ConditionAnswerList, summary="조건 확인 답 목록", responses=NOT_FOUND)
def list_answers(user: ExistingUser, db: DB) -> ConditionAnswerList:
    return service.answers(db, user)


@router.put(
    "/{user_id}/condition-answers", response_model=ConditionAnswerList, summary="조건 확인 답 저장 (answer null 이면 지움)",
    responses=NOT_FOUND, openapi_extra=openapi_body(ConditionAnswerPut),
)
def put_answer(user: ExistingUser, payload: JsonBody, db: DB) -> ConditionAnswerList:
    return service.put_answer(db, user, _parse(ConditionAnswerPut, payload))


@router.delete("/{user_id}/condition-answers", status_code=status.HTTP_204_NO_CONTENT, summary="조건 확인 답 모두 지우기", responses=NOT_FOUND)
def clear_answers(user: ExistingUser, db: DB) -> Response:
    service.clear_answers(db, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{user_id}/apply-results", response_model=ApplyResultList, summary="신청 결과 목록 (선정 · 미선정)", responses=NOT_FOUND)
def list_results(user: ExistingUser, db: DB) -> ApplyResultList:
    return service.results(db, user)


@router.put(
    "/{user_id}/apply-results/{policy_id}", response_model=ApplyResultList,
    summary="신청 결과 저장 (result null 이면 기다리는 중으로)",
    responses={404: {"description": "USER_NOT_FOUND / POLICY_NOT_FOUND"}}, openapi_extra=openapi_body(ApplyResultPut),
)
def put_result(user: ExistingUser, policy_id: str, payload: JsonBody, db: DB) -> ApplyResultList:
    return service.put_result(db, user, policy_id, _parse(ApplyResultPut, payload).result)


@router.get("/{user_id}/career-plan", response_model=CareerPlanBody, summary="일정에 넣은 진로 방향 · 시험", responses=NOT_FOUND)
def get_plan(user: ExistingUser, db: DB) -> CareerPlanBody:
    return service.career_plan(db, user)


@router.put(
    "/{user_id}/career-plan", response_model=CareerPlanBody, summary="진로 방향 · 시험 저장 (통째로 바꿈)",
    responses=NOT_FOUND, openapi_extra=openapi_body(CareerPlanBody),
)
def put_plan(user: ExistingUser, payload: JsonBody, db: DB) -> CareerPlanBody:
    return service.put_career_plan(db, user, _parse(CareerPlanBody, payload))
