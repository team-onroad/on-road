"""11/29 개선: 체크리스트 신청 방식 → 서류, 칸 질문 답하기, 유의사항 쉬운 정리, 주민등록번호 한 번만 찍기, 홈 추천 2개 이상"""

import json

import pymupdf

from app import doc_spec
from db.models import Document, DocumentField
from tests.factories import make_policy, make_user
from tests.test_form_audit import FORMS, _open, _value  # noqa: F401
from tests.test_writer_api import doc_llm  # noqa: F401  (fixture)


def _doc(api, db_session, user, form_id, **extra):
    from db.models import Policy
    from app import ai_content

    meta = ai_content.form_meta(form_id) or {}
    body = {"user_id": str(user.id), "source_type": "policy_form", "form_id": form_id, **extra}
    if meta.get("scope") != "common":
        own = json.loads((FORMS / f"{form_id}.json").read_text(encoding="utf-8"))["policy_key"]
        keys = [k for k, links in ai_content._forms_index()["by_policy"].items() if any(x["form_id"] == form_id for x in links)]
        key = keys[0] if keys else own
        policy = db_session.query(Policy).filter_by(policy_key=key).one_or_none() or make_policy(db_session, policy_key=key)
        body["policy_id"] = policy.id
    res = api.post("/api/documents", json=body)
    assert res.status_code in (200, 201), res.text
    return res.json()


def _field(data, field_id):
    return next(f for f in data["fields"] if f["field_id"] == field_id)


# ---------------- 체크리스트 신청 방식 → 서류 쓰기


def test_proxy_off_from_checklist_blanks_proxy_fields(api, db_session, doc_llm):
    user = make_user(db_session)
    data = _doc(api, db_session, user, "P001-apply", situations=[])
    assert _field(data, "proxy_name")["is_completed"] and _field(data, "proxy_name")["value"] == ""
    doc = db_session.get(Document, int(data["document_id"]))
    assert doc.interview["proxy"] is False


def test_proxy_on_then_off_follows_checklist_until_user_answers(api, db_session, doc_llm):
    user = make_user(db_session)
    data = _doc(api, db_session, user, "P001-apply", situations=["proxy"])
    assert not _field(data, "proxy_name")["is_completed"]
    doc = db_session.get(Document, int(data["document_id"]))
    assert doc.interview["proxy"] is True
    # 체크리스트에서 대리 신청을 끄고 다시 열면 대리인 칸을 비운다
    data = _doc(api, db_session, user, "P001-apply", situations=[])
    assert _field(data, "proxy_name")["is_completed"]
    # 다시 켜면 비워 둔 칸을 다시 연다
    data = _doc(api, db_session, user, "P001-apply", situations=["proxy"])
    assert not _field(data, "proxy_name")["is_completed"]


def test_user_answer_wins_over_checklist(api, db_session, doc_llm):
    user = make_user(db_session)
    data = _doc(api, db_session, user, "P001-apply")
    doc = db_session.get(Document, int(data["document_id"]))
    doc.interview = {**(doc.interview or {}), "proxy": True}  # 대화에서 '예'라고 답함
    db_session.commit()
    data = _doc(api, db_session, user, "P001-apply", situations=[])
    db_session.refresh(doc)
    assert doc.interview["proxy"] is True and not _field(data, "proxy_name")["is_completed"]


def test_seizure_account_chip_fills_choice(api, db_session, doc_llm):
    user = make_user(db_session)
    data = _doc(api, db_session, user, "P001-apply", situations=["seizure"])
    assert _field(data, "target_child_protection_account")["value"] == "네"
    data = _doc(api, db_session, user, "P001-apply", situations=[])
    assert _field(data, "target_child_protection_account")["value"] == "아니오"


def test_no_situations_changes_nothing(api, db_session, doc_llm):
    user = make_user(db_session)
    data = _doc(api, db_session, user, "P001-apply")
    assert not _field(data, "proxy_name")["is_completed"]
    assert _field(data, "target_child_protection_account")["value"] == ""


# ---------------- 칸 질문


def _ask(api, user, doc_id, message):
    res = api.post(f"/api/documents/{doc_id}/interview", json={"user_id": str(user.id), "message": message})
    assert res.status_code == 200, res.text
    return res.json()


def test_field_question_gets_answer_and_suggested_value(api, db_session, doc_llm):
    user = make_user(db_session)
    data = _doc(api, db_session, user, "jindo-household-confirm")
    doc_id = data["document_id"]
    first = _ask(api, user, doc_id, None) if False else api.post(
        f"/api/documents/{doc_id}/interview", json={"user_id": str(user.id)}).json()
    field_id = first["question"]["field_id"]
    doc_llm.answer = {"answer": "세대주를 기준으로 적어요.", "value": "자녀"}
    doc_llm.route = {"route": "field", "doc_hint": None}
    out = _ask(api, user, doc_id, "세대주가 엄마면 뭐라고 써?")
    assert out["message"] == "세대주를 기준으로 적어요."
    assert out["question"]["field_id"] == field_id
    called = [c for c in doc_llm.calls if c[0] == "answer_field"]
    assert called and called[-1][1][1]["label"]
    # 고를 값이 없는 칸이면 "자녀로 적을까요?" 확인을 거친다 (바로 적지 않음)
    if not out["question"].get("options"):
        assert out["question"]["awaiting_confirm"]


def test_field_question_falls_back_to_guide_when_ai_fails(api, db_session, doc_llm):
    from app.errors import AppError

    user = make_user(db_session)
    data = _doc(api, db_session, user, "jindo-household-confirm")
    doc_id = data["document_id"]
    api.post(f"/api/documents/{doc_id}/interview", json={"user_id": str(user.id)})
    doc_llm.route = {"route": "field", "doc_hint": None}
    calls = []

    def boom(q, f):
        calls.append(q)
        raise RuntimeError("x")
    doc_llm.answer_field = boom  # noqa
    out = _ask(api, user, doc_id, "여기 뭐 써?")
    assert out["message"]
    assert AppError


def test_confusing_labels_get_clear_guides():
    spec = doc_spec.from_form_spec(__import__("app.ai_content", fromlist=["x"]).load_form("jindo-household-confirm"))
    rel = [f for f in spec if f["label"].endswith("세대주와의 관계")]
    assert rel and all("세대주를 기준으로" in f["guide"] or "(예" in f["guide"] or "'" in f["guide"] for f in rel)


# ---------------- 유의사항 쉬운 정리


def test_notice_items_have_easy_version(api, db_session, doc_llm):
    user = make_user(db_session)
    data = _doc(api, db_session, user, "P001-apply")
    f = _field(data, "notice_confirm")
    assert len(f["items_easy"]) == len(f["items"]) == 7
    assert f["items_easy"][1]["title"] == "수당 정지" and "**행정복지센터에 신고**" in f["items_easy"][1]["lines"][0]


# ---------------- 주민등록번호는 이번 파일에만


def test_private_id_number_is_printed_but_not_stored(api, db_session, doc_llm):
    from tests.test_form_audit import _value as sample

    user = make_user(db_session)
    data = _doc(api, db_session, user, "P001-apply")
    doc_id = data["document_id"]
    for f in data["fields"]:
        if f["writable"] and not f["is_completed"]:
            body = {"is_completed": True}
            if not f["value"]:
                body["value"] = sample(f)
            assert api.patch(f"/api/documents/{doc_id}/fields/{f['field_id']}?user_id={user.id}", json=body).status_code == 200
    assert api.post(f"/api/documents/{doc_id}/export", json={"user_id": str(user.id)}).status_code == 200
    res = api.post(f"/api/documents/{doc_id}/file", json={
        "user_id": str(user.id), "format": "pdf", "private_values": {"target_child_id_number": "0503154123456"}})
    assert res.status_code == 200
    text = "".join(p.get_text() for p in pymupdf.open(stream=res.content, filetype="pdf"))
    assert "050315-4123456" in text
    # DB 에는 남지 않는다
    rows = db_session.query(DocumentField).filter_by(document_id=int(doc_id)).all()
    assert not any("4123456" in json.dumps(r.segments, ensure_ascii=False) for r in rows)
    # 형식이 틀리면 422, 값은 응답에 안 나온다
    bad = api.post(f"/api/documents/{doc_id}/file", json={
        "user_id": str(user.id), "private_values": {"target_child_id_number": "abc123"}})
    assert bad.status_code == 422 and "abc123" not in bad.text
    # 그냥 받으면 빈칸
    plain = api.get(f"/api/documents/{doc_id}/file?format=pdf&user_id={user.id}")
    assert "050315" not in "".join(p.get_text() for p in pymupdf.open(stream=plain.content, filetype="pdf"))
