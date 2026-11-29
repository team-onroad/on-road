"""문서 AI 스키마 (api.md 3.25~3.31)."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, field_validator, model_validator

from app.schemas.chat import Contact, ProfileChange
from app.schemas.policies import SearchResponse

PROMPT_MAX = 500
CONTEXT_MAX = 500
VALUE_MAX = 3000
SEGMENTS_MAX = 50
INT_MAX = 2**63 - 1

SourceType = Literal["template", "policy_form", "upload"]  # upload: 사진·PDF 로 올린 양식 (POST /documents/upload)
CreateSourceType = Literal["template", "policy_form"]
SegmentSource = Literal["user", "ai", "profile", "reused"]
ValueSource = Literal["profile", "user", "handwrite", "office"]
Action = Literal["tip", "outline", "draft", "revise"]
Route = Literal["field", "policy", "counsel", "crisis"]


# ---------------- 요청 ----------------


class DocumentCreate(BaseModel):
    """source_type=template 이면 source_id(양식 ID) 필수, policy_form 이면 policy_id 필수"""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    source_type: CreateSourceType
    source_id: Annotated[StrictStr, Field(min_length=1, max_length=100)] | None = None
    policy_id: Annotated[StrictInt, Field(ge=1, le=INT_MAX)] | None = None
    # policy_form 에서 그 정책의 여러 양식 중 하나 (체크리스트 documents[].forms[].form_id). 없으면 정책 신청서.
    # policy_id 없이 form_id 만 보내면 공통 양식 (GET /forms/common: 퇴소 신청서 등)
    form_id: Annotated[StrictStr, Field(min_length=1, max_length=100)] | None = None
    checklist_item_id: Annotated[StrictInt, Field(ge=1, le=INT_MAX)] | None = None
    context: str | None = None
    # 체크리스트 서류 준비에서 켜 둔 신청 방식 (proxy: 대리 신청, mail: 우편·팩스, seizure: 압류방지통장).
    # 보내면 서류 쓰기에 반영한다 (대리인 칸을 묻거나 비움, 압류방지통장 여부 칸). null 이면 그대로
    situations: list[Literal["proxy", "mail", "seizure"]] | None = None

    @field_validator("context")
    @classmethod
    def _context(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if len(v) > CONTEXT_MAX:
            raise ValueError(f"context 는 {CONTEXT_MAX}자 이하여야 합니다.")
        return v or None

    @model_validator(mode="after")
    def _source(self) -> "DocumentCreate":
        if self.source_type == "template" and self.source_id is None:
            raise ValueError("template 은 source_id 가 필요합니다.")
        if self.source_type == "policy_form" and self.policy_id is None and self.form_id is None:
            raise ValueError("policy_form 은 policy_id 가 필요합니다 (공통 양식은 form_id 만).")
        if self.source_type == "template" and self.form_id is not None:
            raise ValueError("form_id 는 policy_form 에서만 보낼 수 있습니다.")
        return self


UPLOAD_B64_MAX = 14 * 1024 * 1024  # 10MB 파일의 base64


class DocumentUpload(BaseModel):
    """기관에서 받은 양식 사진(JPG·PNG) 또는 PDF. 파일은 base64 로 보낸다 (서버에 저장하지 않음)"""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    file_base64: Annotated[StrictStr, Field(min_length=1, max_length=UPLOAD_B64_MAX)]
    file_name: Annotated[StrictStr, Field(max_length=200)] | None = None
    checklist_item_id: Annotated[StrictInt, Field(ge=1, le=INT_MAX)] | None = None
    policy_id: Annotated[StrictInt, Field(ge=1, le=INT_MAX)] | None = None


class Segment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: StrictStr
    source: SegmentSource


class FieldUpdate(BaseModel):
    """value(전부 사용자 글) 또는 segments(앱이 AI 글 구간을 유지) 중 하나, 그리고/또는 is_completed"""

    model_config = ConfigDict(extra="forbid")

    value: Annotated[StrictStr, Field(max_length=VALUE_MAX)] = None
    segments: Annotated[list[Segment], Field(max_length=SEGMENTS_MAX)] = None
    is_completed: StrictBool = None

    @model_validator(mode="after")
    def _one(self) -> "FieldUpdate":
        sent = self.model_fields_set
        if not sent:
            raise ValueError("value, segments, is_completed 중 하나 이상 보내야 합니다.")
        if {"value", "segments"} <= sent:
            raise ValueError("value 와 segments 는 함께 보낼 수 없습니다.")
        if "segments" in sent and sum(len(s.text) for s in self.segments) > VALUE_MAX:
            raise ValueError(f"내용은 {VALUE_MAX}자 이하여야 합니다.")
        return self


class AssistRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    field_id: Annotated[StrictStr, Field(min_length=1, max_length=100)]
    prompt: str
    mode: Literal["append", "replace"] = "append"

    @field_validator("prompt")
    @classmethod
    def _prompt(cls, v: str) -> str:
        v = v.strip()
        if not 1 <= len(v) <= PROMPT_MAX:
            raise ValueError(f"prompt 는 공백을 제외하고 1~{PROMPT_MAX}자여야 합니다.")
        return v


class InterviewRequest(BaseModel):
    """message 가 없으면 지금 물어볼 칸을 돌려준다 (시작·이어 하기)"""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    message: str | None = None

    @field_validator("message")
    @classmethod
    def _message(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not 1 <= len(v) <= PROMPT_MAX:
            raise ValueError(f"message 는 공백을 제외하고 1~{PROMPT_MAX}자여야 합니다.")
        return v


class UserOnly(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str


# ---------------- 응답 ----------------


class NoticeEasy(BaseModel):
    """유의사항 한 항목의 쉬운 정리 (낱말 위주 한두 줄, **굵게** 표시)"""

    title: str
    lines: list[str]


class DocField(BaseModel):
    field_id: str
    label: str
    easy_label: str | None
    section: str | None
    guide: str
    caution: str | None
    example: str | None
    outline: list[str] | None
    multiline: bool
    essay: bool
    required: bool | None
    input_type: str
    options: list[str] | None  # 체크박스 칸 선택지. 앱은 고르게 하고 고른 것을 value 로 보낸다 (여러 개는 ", ")
    multiple: bool = False  # 여러 개를 고를 수 있는 칸 (false 면 하나만)
    items: list[str] | None = None  # 유의사항 확인 칸: 읽고 하나씩 체크할 항목 전문 (다 체크하면 value "확인")
    # items 와 같은 순서의 쉬운 정리: {"title": "내 정보 조회", "lines": ["...", "**5년 보관** 후 파기"]}. **굵게**
    # 앱은 이걸 먼저 보여 주고 '원문 보기'를 누르면 items 의 같은 번호 원문을 편다. 없으면 null (원문만)
    items_easy: list[NoticeEasy] | None = None
    value_source: ValueSource
    writable: bool  # false: handwrite·office (앱에서 입력·AI 도우미 없음, 진행률에서 제외)
    value: str
    segments: list[Segment]
    tip: str | None
    reused_from: str | None
    is_completed: bool
    completed_at: datetime | None
    can_undo: bool
    warnings: list[str]  # 남은 [대괄호 빈칸], 형식 오류 등. 완료·내보내기 전 표시
    auto_filled: bool = False  # 내 정보 · 다른 서류 · 설정 가족에서 채운 값 그대로 (앱 '자동 입력')
    group: str | None = None  # 반복 묶음 이름 ("가족사항")
    group_row: int | None = None  # 묶음 안 줄 번호 (1부터)
    hidden: bool = False  # 묶음 인원보다 뒤 줄: 화면 · 대화에서 빼고 PDF 에는 빈칸
    other_of: str | None = None  # '○○ 기타' 칸이면 '○○' 칸 아이디: 그 칸에서 '기타'를 골랐을 때만 보이고 PDF 에 들어간다


class DocGroup(BaseModel):
    """반복 묶음: 양식 줄 수(max) 안에서 인원(count)만큼만 칸을 쓴다"""

    name: str
    max: int
    min: int
    count: int
    family: bool  # 설정의 가족(자녀 · 동생)으로 채우는 묶음
    asked: bool  # 대화에서 인원을 물어봤는지


class GroupCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=60)
    count: int = Field(ge=0, le=20)


class DocProgress(BaseModel):
    completed: int
    total: int


class DocumentResponse(BaseModel):
    document_id: int
    title: str
    source_type: SourceType
    source_id: str
    policy_id: int | None
    checklist_item_id: int | None
    status: Literal["writing", "exported"]
    context: str | None
    progress: DocProgress
    next_field_id: str | None  # 아직 완료하지 않은 첫 쓰기 칸
    fields: list[DocField]
    groups: list[DocGroup] = []
    notices: list[str]
    exported_at: datetime | None
    created_at: datetime
    updated_at: datetime


class DocumentSummary(BaseModel):
    document_id: int
    title: str
    source_type: SourceType
    source_id: str
    policy_id: int | None
    checklist_item_id: int | None  # 연결된 체크리스트 서류 항목
    status: Literal["writing", "exported"]
    progress: DocProgress
    updated_at: datetime


class DocumentList(BaseModel):
    documents: list[DocumentSummary]


class FieldResponse(BaseModel):
    field: DocField
    progress: DocProgress
    next_field_id: str | None
    status: Literal["writing", "exported"]


class AssistResponse(BaseModel):
    route: Route
    action: Action | None  # route=field 일 때만
    field: DocField | None  # route=field 일 때 바뀐 칸
    progress: DocProgress | None
    message: str | None  # counsel·crisis 안내
    search: SearchResponse | None  # route=policy 일 때 상담 AI 정책 검색 결과
    contacts: list[Contact]
    profile_changes: list[ProfileChange] = []  # 요청에서 찾은 프로필 변경 후보 (상담과 같음)


class Question(BaseModel):
    field_id: str
    label: str
    text: str  # 앱이 말풍선으로 보여 줄 질문
    input_type: str
    options: list[str] | None  # 체크박스면 선택지 버튼
    multiple: bool = False  # 여러 개를 고를 수 있는 칸
    items: list[str] | None = None  # 유의사항 확인: 항목 전문. 앱은 항목마다 체크박스, 다 체크하면 "확인"을 보낸다
    items_easy: list[NoticeEasy] | None = None  # DocField.items_easy 와 같다
    current_value: str | None  # 미리 채운 값·AI 초안 (확인 질문일 때)
    awaiting_confirm: bool  # "네"면 이 값으로 완료
    can_skip: bool  # 필수가 아니면 "해당 없음"으로 넘길 수 있다


class Problem(BaseModel):
    field_id: str
    label: str
    reason: Literal["not_completed", "required_empty", "placeholder_left", "invalid_format"]
    message: str
    section: str | None = None  # 칸이 있는 묶음 (신청인 · 대리인 …). 같은 이름 칸이 여럿일 때 어디인지
    how: str | None = None  # 바르게 쓰는 방법 (칸 안내 문장)
    example: str | None = None  # 바른 예시


class CheckResponse(BaseModel):
    ready: bool
    problems: list[Problem]  # 있으면 내보낼 수 없음
    warnings: list[str]  # 내보낼 수는 있음 (다른 서류와 다른 값 등)


class ChecklistUpdate(BaseModel):
    checklist_id: int
    item_id: int
    label: str
    is_checked: bool


class ExportResponse(BaseModel):
    document: DocumentResponse
    checklist: ChecklistUpdate | None  # 연결된 체크리스트 서류 항목을 체크했으면
    warnings: list[str]
    files: dict[str, str]  # {"pdf": 다운로드 경로, "docx": 다운로드 경로}
    pdf_layout: Literal["original", "table"]  # original: 원본 양식 위에 채움 (넘치는 칸은 별지), table: 표 문서


class InterviewResponse(BaseModel):
    route: Literal["field", "policy", "counsel", "crisis"]
    message: str | None  # 방금 답에 대한 짧은 말 (예: "적었어요."), 정책·고민·위기 안내
    field: DocField | None  # 방금 채우거나 완료한 칸
    question: Question | None  # 다음에 물어볼 칸. null 이면 다 채움
    progress: DocProgress
    done: bool
    export: ExportResponse | None  # 다 채우고 검사를 통과하면 바로 내보낸 결과 (PDF 경로·체크리스트)
    check: CheckResponse | None  # 다 채웠는데 검사에 걸리면 문제 목록
    search: SearchResponse | None
    contacts: list[Contact]
    profile_changes: list[ProfileChange] = []  # 답에서 찾은 프로필 변경 후보 (상담과 같음)


ID_NUMBER_RE = r"^\d{6}-?\d{7}$"


class FileRequest(BaseModel):
    """내보낸 파일 받기 + 휴대폰에만 저장한 주민등록번호를 이번 한 번만 찍기.
    private_values: {칸 field_id: 주민등록번호} (주민등록번호 칸만). 서버는 PDF 를 만들 때만 쓰고 저장 · 기록하지 않는다"""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    format: Literal["pdf", "docx"] = "pdf"
    private_values: dict[Annotated[StrictStr, Field(max_length=100)], Annotated[StrictStr, Field(pattern=ID_NUMBER_RE)]] = Field(
        default_factory=dict, max_length=20)
