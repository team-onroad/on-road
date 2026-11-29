"""11/29 서류 양식 전수 검수: 칸 나누기 · 여러 개 고르기 · 고르는 글 칸 · 같은 값 칸 · 우편번호 · 칸칸이 번호 · 재열람"""

import json

import pymupdf
import pytest

from app import answer_extract, doc_export, doc_spec
from app.services import interview, writer
from db.models import Document
from formguide.schema import FormSpec
from tests.factories import make_user
from tests.test_form_audit import FORMS, _form_ids, _open, _value
from tests.test_writer_api import doc_llm  # noqa: F401  (fixture)


def _fields(form_id: str) -> list[dict]:
    spec = FormSpec.model_validate_json((FORMS / f"{form_id}.json").read_text(encoding="utf-8"))
    return doc_spec.from_form_spec(spec)


def _f(form_id: str, field_id: str) -> dict:
    return next(f for f in _fields(form_id) if f["field_id"] == field_id)


def _render(form_id: str, values: dict[str, str]) -> pymupdf.Document:
    spec = FormSpec.model_validate_json((FORMS / f"{form_id}.json").read_text(encoding="utf-8"))
    rows = [({**f, "value_source": "user"} if f["field_id"] in values else f, values.get(f["field_id"], ""))
            for f in doc_spec.from_form_spec(spec)]
    return pymupdf.open(stream=doc_export.render_overlay(FORMS / f"{form_id}.pdf", spec.title, rows), filetype="pdf")


def _new_words(form_id: str, out: pymupdf.Document, page: int = 0) -> list[tuple]:
    base = {tuple(round(v, 1) for v in w[:4]) + (w[4],) for w in pymupdf.open(FORMS / f"{form_id}.pdf")[page].get_text("words")}
    return [w for w in out[page].get_text("words") if tuple(round(v, 1) for v in w[:4]) + (w[4],) not in base]


# ---------------- 칸 나누기 · 칸칸이 번호


def test_merged_name_and_id_split_into_two_fields():
    ids = [f["field_id"] for f in _fields("youth-privacy-consent")]
    assert "name_and_id" not in ids and {"name", "id_number"} <= set(ids)
    assert _f("youth-privacy-consent", "name")["profile_key"] == "name"
    assert _f("youth-privacy-consent", "id_number")["input_type"] == "id_number"


@pytest.mark.parametrize(("form_id", "field_id", "count"), [
    ("jindo-duplicate-confirm", "applicant_id_number", 13),
    ("jindo-finance-consent", "applicant_id_number", 13),
    ("jindo-finance-consent", "consenter1_phone", 11),
    ("welfare-finance-consent", "date", 8),
    ("jindo-finance-consent", "date", 8),
])
def test_digit_cells_found(form_id, field_id, count):
    assert len(_f(form_id, field_id)["box"]["cells"]) == count


def test_id_number_written_one_digit_per_cell():
    f = _f("jindo-duplicate-confirm", "applicant_id_number")
    out = _render("jindo-duplicate-confirm", {"applicant_id_number": "000101-3123456"})
    words = _new_words("jindo-duplicate-confirm", out)
    digits = sorted((w for w in words if len(w[4]) == 1 and w[4].isdigit()), key=lambda w: w[0])
    assert "".join(w[4] for w in digits) == "0001013123456"
    for w, cell in zip(digits, f["box"]["cells"], strict=True):  # 글자가 자기 네모 안에
        assert cell[0] - 0.5 <= w[0] and w[2] <= cell[2] + 0.5


def test_date_written_in_year_month_day_cells():
    out = _render("welfare-finance-consent", {"date": "2026.3.5"})
    digits = "".join(w[4] for w in sorted(_new_words("welfare-finance-consent", out), key=lambda w: w[0]))
    assert digits == "20260305"


def test_id_number_with_printed_dash_fills_both_sides():
    out = _render("child-crime-consent", {"target_id_number": "000101-3123456"})
    text = "".join(w[4] for w in sorted(_new_words("child-crime-consent", out), key=lambda w: w[0]))
    assert text.replace("-", "") == "0001013123456" and text.count("-") == 0  # 찍힌 "-" 를 또 쓰지 않는다


def test_postcode_fields_inside_parens():
    for form_id, ids in (("mohw-didim-apply", ("child_postcode", "guardian_postcode", "carer_postcode", "institution_postcode")),
                         ("mohw-didim-withdraw", ("child_postcode", "child_residence_postcode", "guardian_postcode", "carer_postcode"))):
        for fid in ids:
            f = _f(form_id, fid)
            assert f["label"] == "우편번호" and f["required"] is False
            out = _render(form_id, {fid: "06236"})
            w = [x for x in _new_words(form_id, out) if x[4] == "06236"]
            r = f["box"]["rect"]
            assert w and r[0] - 1 <= w[0][0] and w[0][2] <= r[2] + 1


def test_postcode_checks():
    spec = {"label": "우편번호", "input_type": "text"}
    assert answer_extract.problem(spec, "06236") is None
    assert answer_extract.problem(spec, "0623") is not None
    assert answer_extract.extract(spec, "우편번호는 06236이에요") == ("06236", "postcode")


# ---------------- 여러 개 고르기 · 하나만 고르기 · 고르는 글 칸


@pytest.mark.parametrize(("form_id", "field_id"), [
    ("welfare-apply", "benefit_basic"), ("welfare-apply", "discount_select"), ("child-re-care", "re_care_reason"),
    ("mohw-independence-plan", "tuition_funding"), ("child-foster-apply", "foster_child_relation"),
    ("jeonse-rent-apply", "housing_asset_status"), ("mohw-didim-withdraw", "usage_type"),
])
def test_multi_select_fields(form_id, field_id):
    f = _f(form_id, field_id)
    assert f["multiple"] is True
    two = f"{f['options'][0]}, {f['options'][1]}"
    assert writer._field_warnings(f, two) == []


def test_single_select_rejects_two_choices():
    f = _f("welfare-apply", "notification_method")
    assert f["multiple"] is False
    assert any("하나만" in w for w in writer._field_warnings(f, "서면, 기타"))
    value, retry = interview._normalize_raw(f, "서면이랑 기타로 해 주세요", __import__("datetime").date(2026, 11, 29))
    assert value is None and "하나만" in retry


def test_multi_select_from_chat():
    f = _f("welfare-apply", "benefit_basic")
    value, _ = interview._normalize_raw(f, "생계급여랑 의료급여 신청할게요", __import__("datetime").date(2026, 11, 29))
    assert value == "생계급여, 의료급여"


def test_gender_and_usage_are_choices():
    g = _f("lease-orphan-apply", "family1_gender")
    assert g["options"] == ["남", "여"] and g["input_type"] == "text"
    assert writer._field_warnings(g, "여") == [] and writer._field_warnings(g, "여자")
    u = _f("mohw-didim-plan", "usage_priority_1")
    assert len(u["options"]) == 6
    out = _render("mohw-didim-plan", {"usage_priority_1": "② 기술자격 및 취업훈련 비용"})
    assert [w[4] for w in _new_words("mohw-didim-plan", out)] == ["②"]  # 양식에는 번호만


# ---------------- 같은 값 칸 · 내 정보로 채우는 칸


def test_same_as_field_is_not_asked_and_copies_value(api, db_session, doc_llm):
    user = make_user(db_session)
    data = _open(api, db_session, user, "mohw-foster-consent").json()
    copy = next(f for f in data["fields"] if f["field_id"] == "child_name_in_text")
    assert copy["writable"] is False
    doc = db_session.get(Document, int(data["document_id"]))
    from db.models import DocumentField

    row = db_session.query(DocumentField).filter_by(document_id=doc.id, field_id="child_name").one()
    row.segments = [{"text": "김하늘", "source": "user"}]
    row.is_completed = True
    doc.status = "exported"
    db_session.commit()
    rows = dict((s["field_id"], v) for s, v in writer.file_rows(db_session, doc))
    assert rows["child_name_in_text"] == "김하늘"


def test_profile_age_and_self_birth_date(api, db_session, doc_llm):
    from datetime import date

    user = make_user(db_session, birth_date=date(2006, 12, 31))
    age = _open(api, db_session, user, "youth-apply").json()
    f = next(x for x in age["fields"] if x["field_id"] == "age")
    today = date.today()
    expect = today.year - 2006 - ((today.month, today.day) < (12, 31))
    assert f["value"] == str(expect) and f["value_source"] == "profile"
    fam = _open(api, db_session, user, "mohw-foster-family-consent").json()
    assert next(x for x in fam["fields"] if x["field_id"] == "row1_birth_date")["value"] == "2006.12.31"


def test_relation_examples_are_single_values():
    for label in ("세대주와의 관계", "신청인과의 관계", "수급권자와의 관계", "청약자와의 관계", "직업"):
        ex = doc_spec.HELP_EXAMPLE[label]
        assert "," not in ex


def test_notification_other_field_added_to_p001():
    f = _f("P001-apply", "notification_method_other")
    assert f["value_source"] == "user" and f["required"] is False
    out = _render("P001-apply", {"notification_method_other": "카카오톡"})
    w = [x for x in _new_words("P001-apply", out) if x[4] == "카카오톡"]
    assert w and 449 <= w[0][0] and w[0][2] <= 494


# ---------------- 서류를 다시 열면: 없어진 칸은 빠지고 새 칸은 들어온다


def test_reopen_drops_merged_field_and_adds_split_fields(api, db_session, doc_llm):
    from db.models import DocumentField

    user = make_user(db_session)
    data = _open(api, db_session, user, "youth-privacy-consent").json()
    doc = db_session.get(Document, int(data["document_id"]))
    # 예전 서류처럼: 합쳐진 칸만 있고 나눈 칸은 없다
    old = {**doc.spec[0], "field_id": "name_and_id", "label": "성명(주민등록번호)", "value_source": "handwrite"}
    doc.spec = [old] + [f for f in doc.spec if f["field_id"] not in ("name", "id_number")]
    db_session.query(DocumentField).filter(DocumentField.document_id == doc.id,
                                           DocumentField.field_id.in_(["name", "id_number"])).delete()
    db_session.add(DocumentField(document_id=doc.id, field_id="name_and_id", sort_order=0, segments=[]))
    db_session.commit()
    again = _open(api, db_session, user, "youth-privacy-consent").json()
    ids = [f["field_id"] for f in again["fields"]]
    assert "name_and_id" not in ids and {"name", "id_number"} <= set(ids)


# ---------------- 다른 서류로: 한 번 쓴 내 정보는 다른 서류에도


def test_address_reused_in_other_form(api, db_session, doc_llm):
    user = make_user(db_session)
    a = _open(api, db_session, user, "child-leave-care").json()
    res = api.patch(f"/api/documents/{a['document_id']}/fields/applicant_address?user_id={user.id}",
                    json={"value": "서울시 강남구 테헤란로 12", "is_completed": True})
    assert res.status_code == 200
    b = _open(api, db_session, user, "child-re-care").json()
    addr = next(f for f in b["fields"] if f["field_id"] == "applicant_address")
    assert addr["value"] == "서울시 강남구 테헤란로 12" and addr["reused_from"]
    # 다른 사람 칸(대리인 주소)에는 넣지 않는다
    assert next(f for f in b["fields"] if f["field_id"] == "proxy_address")["value"] == ""


# ---------------- 5단계: 모든 서류 내보내기 → 다시 열기 → 다시 받기 (위치 · 서식 그대로)


@pytest.mark.parametrize("form_id", _form_ids())
def test_every_form_reopen_keeps_values_and_layout(api, db_session, doc_llm, form_id):
    user = make_user(db_session, name="김민지", phone="01012345678")
    from tests.test_form_audit import all_rows

    data = all_rows(api, user, _open(api, db_session, user, form_id).json())
    doc_id = data["document_id"]
    for _ in range(2):  # '기타'를 고르면 '○○ 기타' 칸이 다시 열려서 한 번 더
        for f in data["fields"]:
            if not f["writable"] or f["is_completed"]:
                continue
            body = {"is_completed": True}
            if not f["value"]:
                body["value"] = (f"{f['options'][0]}, {f['options'][-1]}" if f.get("multiple") and len(f["options"]) > 1
                                 else "06236" if f["label"].replace(" ", "").endswith("우편번호") else _value(f))
            r = api.patch(f"/api/documents/{doc_id}/fields/{f['field_id']}?user_id={user.id}", json=body)
            assert r.status_code == 200, (f["field_id"], r.text)
        data = api.get(f"/api/documents/{doc_id}?user_id={user.id}").json()
    assert api.post(f"/api/documents/{doc_id}/export", json={"user_id": str(user.id)}).status_code == 200
    # 내 주민등록번호 칸에는 휴대폰에 둔 번호를 이번 파일에만
    mine = {f["field_id"]: "0001013123456" for f in data["fields"] if f["input_type"] == "id_number"}
    first = api.post(f"/api/documents/{doc_id}/file", json={"user_id": str(user.id), "private_values": mine})
    assert first.status_code == 200
    # 다시 열기 (앱을 껐다 켜서 서류 목록에서 다시 연 것과 같다) → 값 · 완료 그대로
    again = _open(api, db_session, user, form_id).json()
    before = {f["field_id"]: (f["value"], f["is_completed"]) for f in data["fields"] if f["writable"]}
    after = {f["field_id"]: (f["value"], f["is_completed"]) for f in again["fields"] if f["writable"]}
    assert all(after[k][1] for k in before) and set(before) <= set(after)
    second = api.post(f"/api/documents/{doc_id}/file", json={"user_id": str(user.id), "private_values": mine})
    a, b = (pymupdf.open(stream=x.content, filetype="pdf") for x in (first, second))
    assert a.page_count == b.page_count
    for i in range(a.page_count):  # 같은 자리 · 같은 글자 (다시 받아도 그대로)
        wa = sorted((round(w[0], 1), round(w[1], 1), w[4]) for w in a[i].get_text("words"))
        wb = sorted((round(w[0], 1), round(w[1], 1), w[4]) for w in b[i].get_text("words"))
        assert wa == wb
    # 원본 쪽 크기 그대로
    base = pymupdf.open(FORMS / f"{form_id}.pdf")
    assert all(a[i].rect == base[i].rect for i in range(base.page_count))
    if mine:  # 번호를 보내면 그 칸에 숫자가 더 찍힌다 (안 보내면 빈칸)
        plain = api.get(f"/api/documents/{doc_id}/file?format=pdf&user_id={user.id}")
        p = pymupdf.open(stream=plain.content, filetype="pdf")
        digits = lambda d: sum(ch.isdigit() for pg in d for ch in pg.get_text())  # noqa: E731
        assert digits(a) >= digits(p) + 13


# ---------------- 4단계: 말로 한 답을 칸에 맞게 (대화로 채우기)

T = __import__("datetime").date(2026, 11, 29)


@pytest.mark.parametrize(("form_id", "field_id", "said", "want"), [
    ("child-leave-care", "facility_phone", "공이에 일이삼에 사오육칠이요", "02-123-4567"),  # 끝 '이요'는 숫자가 아니다
    ("child-leave-care", "facility_phone", "공일공 일이삼사 오육칠이", "010-1234-5672"),  # 끝 '이'가 숫자면 그대로
    ("child-leave-care", "end_or_leave_date", "내년 2월 28일이요", "2027.02.28"),
    ("child-leave-care", "end_or_leave_date", "작년 3월 1일", "2025.03.01"),
    ("mohw-didim-apply", "savings_amount", "오만원", "50000"),
    ("mohw-didim-apply", "savings_amount", "15만 원이요", "150000"),
    ("mohw-didim-apply", "savings_amount", "1만5천원", "15000"),
    ("mohw-didim-apply", "savings_amount", "백오십만원", "1500000"),
    ("mohw-independence-plan", "mentor_age", "스물다섯", "25"),
    ("welfare-apply", "notification_method", "문자로 받을게요", "문자메시지서비스(SMS)"),
    ("welfare-apply", "notification_method", "이메일로 주세요", "전자우편(E-mail)"),
    ("welfare-apply", "benefit_basic", "생계랑 주거급여요", "생계급여, 주거급여"),
    ("welfare-apply", "relationship_with_head", "제가 세대주예요", "본인"),
    ("welfare-apply", "relationship_with_head", "어머니", "어머니"),
    ("mohw-didim-plan", "usage_priority_1", "학자금이요", "① 학자금"),
    ("mohw-didim-plan", "usage_priority_1", "2번", "② 기술자격 및 취업훈련 비용"),
    ("youth-apply", "participation_type", "자립준비청년이에요", "자립준비(보호종료)청년"),
    ("youth-counsel-survey", "university_preparation", "아니요", "아니오"),
    ("lease-orphan-apply", "family1_gender", "여자예요", "여"),
    ("mohw-didim-apply", "child_postcode", "06236이요", "06236"),
])
def test_spoken_answers(form_id, field_id, said, want):
    value, retry = interview._normalize(_f(form_id, field_id), said, T)
    assert value == want, retry


@pytest.mark.parametrize(("form_id", "field_id", "said"), [
    ("mohw-didim-apply", "savings_amount", "많이요"),
    ("welfare-apply", "notification_method", "서면이랑 문자"),  # 하나만 고르는 칸
    ("mohw-didim-apply", "child_postcode", "강남구"),
])
def test_spoken_answers_asked_again(form_id, field_id, said):
    value, retry = interview._normalize(_f(form_id, field_id), said, T)
    assert value is None and retry


def test_landline_does_not_take_mobile_number(api, db_session, doc_llm):
    """휴대전화 칸이 따로 있는 '전화' 칸(집 · 직장)에는 다른 서류의 휴대전화 번호를 넣지 않는다"""
    user = make_user(db_session, phone="01012345678")
    a = _open(api, db_session, user, "child-re-care").json()
    api.patch(f"/api/documents/{a['document_id']}/fields/applicant_phone?user_id={user.id}",
              json={"value": "010-1234-5678", "is_completed": True})
    b = _open(api, db_session, user, "welfare-apply").json()
    assert next(f for f in b["fields"] if f["field_id"] == "phone")["value"] == ""
    assert next(f for f in b["fields"] if f["field_id"] == "mobile_phone")["value"] == "010-1234-5678"
