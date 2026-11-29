"""SQLAlchemy 모델 (docs/db-schema.md 3장).

실제 테이블·제약·인덱스는 Alembic 마이그레이션(부록 DDL)이 만든다.
이 모델은 애플리케이션 조회·저장용이며, 컬럼 정의는 DDL과 같게 유지한다.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from app import sealing


class Base(DeclarativeBase):
    pass


class SealedJson(TypeDecorator):
    """DB 에는 암호화해 넣고 꺼낼 때 푸는 JSONB (app/sealing.py). 키가 없으면 평문 그대로"""

    impl = JSONB
    cache_ok = True

    def __init__(self, is_list: bool = False):
        super().__init__()
        self.is_list = is_list  # 풀지 못했을 때 [] (아니면 None) 을 돌려준다

    def process_bind_param(self, value, dialect):
        return sealing.seal_json(value)

    def process_result_value(self, value, dialect):
        return sealing.open_json(value, [] if self.is_list else None)


class SealedText(TypeDecorator):
    """DB 에는 암호화해 넣고 꺼낼 때 푸는 TEXT"""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return sealing.seal_text(value)

    def process_result_value(self, value, dialect):
        return sealing.open_text(value)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _updated_at() -> Mapped[datetime]:
    # updated_at 은 애플리케이션(ORM)에서 갱신 (db-schema.md 부록)
    return mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(11))
    birth_date: Mapped[date] = mapped_column(Date, nullable=False)
    region: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    stage: Mapped[str] = mapped_column(String(10), nullable=False)
    d_date: Mapped[date | None] = mapped_column(Date)
    left_on: Mapped[date | None] = mapped_column(Date)  # 퇴소한 날 (퇴소 후 사용자가 넣은 날)
    work: Mapped[str | None] = mapped_column(String(20))  # student | working | job_seeking | resting
    district: Mapped[str | None] = mapped_column(String(20))  # 시 · 군 · 구 ("서초구"). 시 · 군 · 구 정책 판정에 씀
    # 보호받던 곳: child_facility(아동복지시설) · foster(가정위탁) · youth_facility(청소년복지시설). null 이면 모름
    care_type: Mapped[str | None] = mapped_column(String(20))
    interest_code: Mapped[str | None] = mapped_column(String(3))  # 흥미 탐색 상위 유형 ("RA")
    interest_tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'")
    )  # 고른 관심 분야 (최대 3개)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    # 자녀 · 동생 (아동 대상 정책을 가족 나이로 판정). 사용자를 지우면 같이 지운다
    family: Mapped[list["FamilyMember"]] = relationship(
        lazy="selectin", order_by="FamilyMember.id", cascade="all, delete-orphan", passive_deletes=True,
    )


class FamilyMember(Base):
    __tablename__ = "family_members"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    relation: Mapped[str] = mapped_column(String(10), nullable=False)  # child | sibling
    gender: Mapped[str | None] = mapped_column(String(10))  # male | female
    birth_date: Mapped[date] = mapped_column(Date, nullable=False)
    name: Mapped[str | None] = mapped_column(String(20))  # 서류 가족 칸에 쓰는 이름 (선택)
    created_at: Mapped[datetime] = _created_at()


class Policy(Base):
    __tablename__ = "policies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    policy_key: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    agency: Mapped[str] = mapped_column(String(100), nullable=False)
    contact: Mapped[str | None] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    region: Mapped[str] = mapped_column(String(10), nullable=False, server_default="전국")
    age_min: Mapped[int | None] = mapped_column(SmallInteger)
    age_max: Mapped[int | None] = mapped_column(SmallInteger)
    target_description: Mapped[str] = mapped_column(Text, nullable=False)
    support_content: Mapped[str] = mapped_column(Text, nullable=False)
    support_amount: Mapped[str | None] = mapped_column(Text)
    support_period: Mapped[str | None] = mapped_column(Text)
    apply_method: Mapped[str] = mapped_column(Text, nullable=False)
    required_docs: Mapped[list[dict]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'")
    )  # [{"name": 서류명, "condition": 조건 또는 null}]
    apply_url: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    easy_text: Mapped[str | None] = mapped_column(Text)
    easy_text_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    source_type: Mapped[str] = mapped_column(String(10), nullable=False)
    checked_at: Mapped[date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class Checklist(Base):
    __tablename__ = "checklists"
    __table_args__ = (UniqueConstraint("user_id", "policy_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    policy_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("policies.id", ondelete="RESTRICT"), nullable=False
    )
    due_date: Mapped[date | None] = mapped_column(Date)  # 사용자가 정한 신청 예정일
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class ChecklistItem(Base):
    __tablename__ = "checklist_items"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    checklist_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("checklists.id", ondelete="CASCADE"), nullable=False
    )
    item_type: Mapped[str] = mapped_column(String(10), nullable=False)
    step_key: Mapped[str] = mapped_column(String(20), nullable=False)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    is_checked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    condition: Mapped[str | None] = mapped_column(String(200))
    is_not_applicable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class Simulation(Base):
    __tablename__ = "simulations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    total_income: Mapped[int] = mapped_column(Integer, nullable=False)
    housing: Mapped[int] = mapped_column(Integer, nullable=False)
    food: Mapped[int] = mapped_column(Integer, nullable=False)
    transport: Mapped[int] = mapped_column(Integer, nullable=False)
    telecom: Mapped[int] = mapped_column(Integer, nullable=False)
    other: Mapped[int] = mapped_column(Integer, nullable=False)
    result: Mapped[dict] = mapped_column(JSONB, nullable=False)
    criteria_version: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class Document(Base):
    """문서 AI 작성 세션. spec 은 만들 때의 항목 정의 스냅샷 (양식 파일이 바뀌어도 작성 중 문서는 유지)"""

    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("user_id", "source_type", "source_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)  # template | policy_form | upload
    source_id: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    policy_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("policies.id", ondelete="SET NULL"))
    checklist_item_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("checklist_items.id", ondelete="SET NULL")
    )
    context: Mapped[str | None] = mapped_column(SealedText)  # 상담 AI 에서 넘어온 요청 요약 (암호화 저장)
    spec: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)
    # 올린 양식의 원본 규격 바탕 PDF (base64, 암호화 저장). 원본 위에 채워 내보낼 때 쓴다 (app/form_layouts.py)
    # 크기가 커서 목록을 읽을 때는 불러오지 않는다 (deferred)
    form_pdf: Mapped[str | None] = mapped_column(SealedText, deferred=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="writing")
    # 대화형 작성 진행 상태 {"current", "skipped", "pending"} (services/interview.py)
    interview: Mapped[dict | None] = mapped_column(JSONB)
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 오래돼서 개인정보 칸을 비운 때 (services/writer.py clear_stale). 서류 자체는 남긴다
    personal_cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class DocumentField(Base):
    __tablename__ = "document_fields"
    __table_args__ = (UniqueConstraint("document_id", "field_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    field_id: Mapped[str] = mapped_column(String(100), nullable=False)
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # [{"text": ..., "source": "user" | "ai" | "profile" | "reused"}]
    # 계좌번호 · 전화 · 주소 · 문장이 들어 있어 DB 에는 암호화해 둔다 (DOC_SECRET_KEY 가 있을 때)
    segments: Mapped[list[dict]] = mapped_column(SealedJson(is_list=True), nullable=False, server_default=text("'[]'"))
    previous_segments: Mapped[list[dict] | None] = mapped_column(SealedJson())  # 되돌리기 1단계
    tip: Mapped[str | None] = mapped_column(Text)  # "어떤 내용을 넣으면 좋을까?" 안내
    reused_from: Mapped[str | None] = mapped_column(String(200))  # 가져온 다른 서류 제목
    is_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = _updated_at()


class ReadinessSnapshot(Base):
    __tablename__ = "readiness_snapshots"
    __table_args__ = (UniqueConstraint("user_id", "snapshot_date"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    areas: Mapped[dict] = mapped_column(JSONB, nullable=False)  # {"housing": 50, "money": 75, ...}
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)


class SavedPolicy(Base):
    __tablename__ = "saved_policies"
    __table_args__ = (UniqueConstraint("user_id", "policy_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    policy_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("policies.id", ondelete="RESTRICT"), nullable=False
    )
    # saved(관심 있어 저장) · receiving(지금 받고 있음). 로드맵은 받고 있는 정책을 '받고 있어요'로 보여 준다
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'saved'"))
    started_on: Mapped[date | None] = mapped_column(Date)  # 받기 시작한 날 (receiving 일 때만, 모르면 null)
    created_at: Mapped[datetime] = _created_at()


class UserCredential(Base):
    """이수한 교육 · 취득한 자격증"""

    __tablename__ = "user_credentials"
    __table_args__ = (UniqueConstraint("user_id", "kind", "name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # education · certificate
    # 정책 조건과 이어지는 교육 (settlement: 자립정착금 의무교육 · finance: 자립수당 자립교육). 그 밖은 null
    code: Mapped[str | None] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    done_on: Mapped[date | None] = mapped_column(Date)  # 이수한 날 · 취득한 날 (모르면 null)
    created_at: Mapped[datetime] = _created_at()


class RoleplayResult(Base):
    __tablename__ = "roleplay_results"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    scenario_id: Mapped[str] = mapped_column(String(50), nullable=False)
    good: Mapped[list] = mapped_column(JSONB, nullable=False)
    missed: Mapped[list] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = _created_at()


class ActivityLog(Base):
    """앱에서 한 활동 (실전 연습 한 번 · 한 달 살아보기 한 번). 대화 내용은 저장하지 않는다"""

    __tablename__ = "activity_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # practice | month_life
    ref: Mapped[str | None] = mapped_column(String(50))  # practice: scenario_id
    data: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _created_at()


class ConditionAnswer(Base):
    """정책 상세 '지원 대상'에서 사용자가 맞다 · 아니다로 답한 대상 조건 (모든 정책에 같이 씀)"""

    __tablename__ = "user_condition_answers"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    condition_key: Mapped[str] = mapped_column(String(300), primary_key=True)  # 띄어쓰기를 뺀 조건 문장
    condition_text: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = _updated_at()


class ApplyResult(Base):
    """신청한 정책의 결과 (선정 · 미선정). 없으면 결과를 기다리는 중"""

    __tablename__ = "user_apply_results"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    policy_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("policies.id", ondelete="CASCADE"), primary_key=True
    )
    result: Mapped[str] = mapped_column(String(10), nullable=False)  # selected | rejected
    updated_at: Mapped[datetime] = _updated_at()


class CareerPlanRecord(Base):
    """진로 로드맵에서 일정에 넣은 방향 · 시험 (앱이 만든 모양 그대로 둔다)"""

    __tablename__ = "user_career_plans"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    plan: Mapped[dict | None] = mapped_column(JSONB)
    exams: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    updated_at: Mapped[datetime] = _updated_at()
