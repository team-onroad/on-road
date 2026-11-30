"""같은 사람의 같은 칸은 한 번만 (11/30): 올린 양식에서 '세대주' 묶음 주민등록번호와 다른 곳의 '세대주 주민등록번호'는 하나.
정책 양식은 같은 묶음에 같은 이름이 둘이면 다음 칸 이름으로 구분해 부른다"""
from formguide.schema import FormSpec

from app import doc_spec
from app.form_upload import to_fields
from tests.test_form_audit import FORMS


def test_upload_owner_field_once():
    raw = [
        {"label": "주민등록번호", "section": "신청인", "type": "id_number"},
        {"label": "주민등록번호", "section": "세대주", "type": "id_number"},
        {"label": "세대주 주민등록번호", "section": "가구 현황", "type": "id_number"},
        {"label": "성명", "section": "세대주"},
        {"label": "세대주 성명"},
        {"label": "주민등록번호", "section": "가족 1", "type": "id_number"},
        {"label": "주민등록번호", "section": "가족 2", "type": "id_number"},
    ]
    got = [(f.get("section"), f["label"]) for f in to_fields(raw, None)]
    assert got == [("신청인", "주민등록번호"), ("세대주", "주민등록번호"), ("세대주", "성명"),
                   ("가족 1", "주민등록번호"), ("가족 2", "주민등록번호")]


def test_policy_form_twins_named_apart():
    fs = doc_spec.from_form_spec(FormSpec.model_validate_json((FORMS / "mohw-didim-withdraw.json").read_text()))
    names = {f["field_id"]: f.get("easy_label") or f["label"] for f in fs}
    assert names["child_postcode"] == "주소 우편번호" and names["child_residence_postcode"] == "거주지 우편번호"


def test_hidden_group_rows_hide_handwrite_too(api, db_session):
    """전세주택지원 신청서: 가족사항을 1명으로 두면 2 · 3번째 줄 주민등록번호(손으로 쓰는 칸)도 숨긴다
    ('주민등록번호' 밑에 '주민등록번호'가 또 나오던 문제)"""
    from tests.factories import make_user
    from tests.test_form_audit import _open

    user = make_user(db_session)
    doc = _open(api, db_session, user, "lease-orphan-apply").json()
    d = api.get(f"/api/documents/{doc['document_id']}?user_id={user.id}").json()
    shown = [f["field_id"] for f in d["fields"] if (f["writable"] or f["value_source"] == "handwrite") and not f["hidden"]]
    assert "family1_id_number" in shown and "family2_id_number" not in shown and "family3_id_number" not in shown
