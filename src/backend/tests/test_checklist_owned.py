"""체크리스트: 내가 이미 가진 것 반영 (11/29)

- 이수한 교육(자립정착금 의무교육 · 자립수당 자립교육)이 있으면 그 확인서 · 이수증 항목을 체크한다
- 자격증은 서류 이름에 그 자격증 이름이 있을 때만 체크한다 ('자격증 사본'처럼 어떤 자격증인지 없으면 안 한다)
- 같은 양식으로 다른 곳에서 쓴 서류가 있으면 이 항목의 서류로 이어 주고, 다 썼으면 체크한다
- 체크를 풀어도 가진 게 그대로면 다시 열 때 체크된다. 해당 없음 항목은 건드리지 않는다
"""
from datetime import date

from db.models import UserCredential
from tests.factories import doc, make_policy, make_user
from tests.test_checklists_api import _create, _get, _toggle


def _docs(data):
    return {d["label"]: d for s in data["steps"] for d in s["documents"]}


def test_education_and_certificate_check_items(api, db_session):
    user = make_user(db_session)
    policy = make_policy(db_session, required_docs=[
        doc("1차 의무교육확인서(자립전담기관 발급)"), doc("사이버 강의 이수증 1부"), doc("컴퓨터활용능력 자격증 사본"), doc("전기기사 자격증 사본"),
        doc("자격증 사본"), doc("보호종료확인서"),
    ])
    cid = _create(api, user.id, policy.id).json()["checklist_id"]
    before = _docs(_get(api, cid, user.id).json())
    assert not any(d["is_checked"] for d in before.values())

    db_session.add_all([
        UserCredential(user_id=user.id, kind="education", code="settlement", name="자립정착금 의무교육", done_on=date(2026, 3, 1)),
        UserCredential(user_id=user.id, kind="certificate", name="컴퓨터활용능력 2급"),
    ])
    db_session.commit()
    after = _docs(_get(api, cid, user.id).json())
    assert after["1차 의무교육확인서(자립전담기관 발급)"]["is_checked"]
    assert after["컴퓨터활용능력 자격증 사본"]["is_checked"]
    assert not after["전기기사 자격증 사본"]["is_checked"] and not after["자격증 사본"]["is_checked"]
    assert not after["사이버 강의 이수증 1부"]["is_checked"]  # 자립수당 자립교육은 안 들었다
    assert not after["보호종료확인서"]["is_checked"]

    # 풀어도 다시 열면 체크
    item = after["컴퓨터활용능력 자격증 사본"]["item_id"]
    assert _toggle(api, cid, item, user.id, is_checked=False).status_code == 200
    assert _docs(_get(api, cid, user.id).json())["컴퓨터활용능력 자격증 사본"]["is_checked"]


def test_not_applicable_item_is_left_alone(api, db_session):
    user = make_user(db_session)
    policy = make_policy(db_session, required_docs=[doc("의무교육확인서", "정착금 신청 시")])
    cid = _create(api, user.id, policy.id).json()["checklist_id"]
    item = _docs(_get(api, cid, user.id).json())["의무교육확인서"]["item_id"]
    r = api.patch(f"/api/checklists/{cid}/items/{item}", params={"user_id": str(user.id)}, json={"is_not_applicable": True})
    assert r.status_code == 200, r.text
    db_session.add(UserCredential(user_id=user.id, kind="education", code="settlement", name="자립정착금 의무교육"))
    db_session.commit()
    d = _docs(_get(api, cid, user.id).json())["의무교육확인서"]
    assert d["is_not_applicable"] and not d["is_checked"]


def test_same_form_written_elsewhere_is_linked(api, db_session, monkeypatch):
    """다른 곳에서 같은 양식으로 다 쓴 서류가 있으면 이 항목의 서류로 이어 주고 체크한다"""
    from app import ai_content
    from db.models import Document

    user = make_user(db_session)
    policy = make_policy(db_session, required_docs=[doc("사회보장급여 신청(변경)서")])
    monkeypatch.setattr(ai_content, "policy_forms", lambda key: [
        {"form_id": "welfare-apply", "title": "사회보장급여 신청(변경)서", "doc_name": "사회보장급여 신청(변경)서",
         "checked": True, "notice": None}])
    written = Document(user_id=user.id, source_type="policy_form", source_id="welfare-apply", title="사회보장급여 신청(변경)서",
                       status="exported", spec=[])
    db_session.add(written)
    db_session.commit()
    cid = _create(api, user.id, policy.id).json()["checklist_id"]
    d = _docs(_get(api, cid, user.id).json())["사회보장급여 신청(변경)서"]
    assert d["document_id"] == written.id and d["document_status"] == "exported" and d["is_checked"]
