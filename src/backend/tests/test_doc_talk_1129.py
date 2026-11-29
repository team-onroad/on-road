"""11/29 대화로 채우기 · 반복 묶음 (docs/doc-talk-1129.md)

- 이미 등록한 정보(내 정보 · 다른 서류 · 설정 가족)는 다시 묻지 않는다
- 서류에 대한 질문: 다른 칸 · 필수 칸 · 제출/주의사항을 이 서류 기준으로 답하고, 양식에 없는 말을 지어내면 버린다
- 지금 칸이 아닌 칸에 바로 적기 ("주소는 … 로 적어 줘")
- 반복 묶음(가족사항 · 부양의무자 · 급여계좌 …): 인원만큼만 칸, 줄이면 PDF 도 빈칸, 늘리면 값 복원
36개 서류 모두 대화로 끝까지 채워 내보낸다.
"""
import json
from datetime import date

import pymupdf
import pytest

from app.services import doc_qa
from app.services.interview import _count_answer
from db.models import FamilyMember
from tests.factories import make_user
from tests.test_form_audit import FORMS, _open, _value
from tests.test_writer_api import doc_llm  # noqa: F401  (fixture)


def _form_ids():
    return sorted(p.stem for p in FORMS.glob("*.json") if not p.stem.endswith((".extracted",)) and p.with_suffix(".pdf").exists())


def _user(db_session, **kw):
    user = make_user(db_session, name="정다온", phone="01055556666", birth_date=date(2001, 4, 2), **kw)
    return user


def _say(api, user, doc_id, message=None):
    body = {"user_id": str(user.id)}
    if message is not None:
        body["message"] = message
    r = api.post(f"/api/documents/{doc_id}/interview", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _answer(q: dict, f: dict | None, retry: str | None = None) -> str:
    import re

    if retry:  # 다시 물으면 안내에 있는 예시로
        m = re.search(r"\(예: ?([^)]+)\)", retry)
        if m:
            return m.group(1).split(",")[0].strip()
    if q["label"] == "대리 신청":
        return "아니요"
    if f is None:  # 반복 묶음 인원
        return "1"
    if q.get("awaiting_confirm"):
        return "네"
    if f.get("items"):
        return "모두 확인했어요"
    if f.get("options"):
        return f["options"][0]
    if f.get("essay"):
        return "보호가 끝나고 혼자 살면서 생활비가 부족해서 신청합니다"
    return _value(f)


@pytest.mark.parametrize("form_id", _form_ids())
def test_every_form_talks_to_the_end_without_asking_known_info(api, db_session, doc_llm, form_id):
    user = _user(db_session)
    data = _open(api, db_session, user, form_id).json()
    doc_id = data["document_id"]
    auto = {f["field_id"] for f in data["fields"] if f["auto_filled"] and f["is_completed"]}
    groups = {g["name"] for g in data["groups"]}
    by = {f["field_id"]: f for f in data["fields"]}
    r = _say(api, user, doc_id)
    seen: dict[str, int] = {}
    for _ in range(600):
        q = r["question"]
        if q is None:
            break
        assert q["field_id"] not in auto, ("이미 채운 칸을 다시 물음", q)
        key = f"{q['field_id']}|{q['label']}|{q['awaiting_confirm']}"
        seen[key] = seen.get(key, 0) + 1
        assert seen[key] <= 3, ("같은 질문 반복", q, r["message"])
        f = None if q["label"] in groups and q["input_type"] == "number" and "몇" in q["text"] else by.get(q["field_id"])
        r = _say(api, user, doc_id, _answer(q, f, r["message"] if seen[key] > 1 else None))
    assert r["done"] is True, r
    assert r["export"] is not None or r["check"] is not None
    if r["export"] is None:  # 필수 칸이 '해당 없음'으로 빈 경우만 검사에 걸린다
        assert r["check"]["problems"], r


@pytest.mark.parametrize("form_id", _form_ids())
def test_every_form_answers_questions_about_itself(api, db_session, doc_llm, form_id):
    user = _user(db_session)
    data = _open(api, db_session, user, form_id).json()
    doc_id = data["document_id"]
    first = _say(api, user, doc_id)
    if first["question"] is None:
        return
    doc_llm.route = {"route": "field", "doc_hint": None}
    # 서류 전체: 필수 칸
    r = _say(api, user, doc_id, "꼭 다 채워야 돼?")
    assert "필수 칸" in r["message"] and r["question"]["field_id"] == first["question"]["field_id"]
    # 지금 칸이 아닌 칸을 이름으로 물으면 그 칸 기준으로
    from app.services.interview import display_name

    names = {}
    for f in data["fields"]:
        if f["writable"] and not f["group"] and not f["hidden"]:
            names.setdefault(display_name(f), []).append(f["field_id"])
    other = next((n for n, ids in names.items() if len(ids) == 1 and len(doc_qa.flat(n)) >= 3
                  and ids[0] != first["question"]["field_id"] and "?" not in n and "귀하" not in n), None)
    if other:
        r = _say(api, user, doc_id, f"{other} 칸은 뭐 써?")
        assert f"'{other}'" in r["message"], (other, r["message"])
    # AI 가 양식에 없는 칸을 지어내면 버리고 양식 정보로 답한다
    doc_llm.answer = {"answer": "'가상의 특별 칸'에 소득 금액을 적어요.", "value": None}
    r = _say(api, user, doc_id, "여기 뭐 써?")
    assert "가상의 특별 칸" not in r["message"]
    doc_llm.answer = None
    sent = json.dumps([a for n, a in doc_llm.calls if n == "answer_field"], ensure_ascii=False)
    assert "01055556666" not in sent and "010-5555-6666" not in sent and "정다온" not in sent  # 개인정보 값은 보내지 않는다


def test_known_info_is_completed_and_marked(api, db_session, doc_llm):
    user = _user(db_session)
    data = _open(api, db_session, user, "P001-apply").json()
    auto = [f for f in data["fields"] if f["auto_filled"]]
    assert auto and all(f["is_completed"] for f in auto if f["field_id"] != "region")
    # 사용자가 다시 열면 다시 자동 완료하지 않는다
    fid = auto[0]["field_id"]
    api.patch(f"/api/documents/{data['document_id']}/fields/{fid}?user_id={user.id}", json={"is_completed": False})
    again = api.get(f"/api/documents/{data['document_id']}?user_id={user.id}").json()
    assert next(f for f in again["fields"] if f["field_id"] == fid)["is_completed"] is False


def test_directed_fill_writes_other_field(api, db_session, doc_llm):
    user = _user(db_session)
    doc_id = api.post("/api/documents", json={"user_id": str(user.id), "source_type": "template",
                                              "source_id": "scholarship"}).json()["document_id"]
    q = _say(api, user, doc_id)["question"]
    assert q["field_id"] == "address"
    r = _say(api, user, doc_id, "소속은 온로드대학교 2학년으로 적어 줘")
    assert r["field"]["field_id"] == "school" and r["field"]["value"] == "온로드대학교 2학년"
    assert r["question"]["field_id"] == "address"  # 묻던 칸으로 돌아온다


def test_group_count_hides_rows_and_restores(api, db_session, doc_llm):
    user = _user(db_session)
    data = _open(api, db_session, user, "welfare-apply").json()
    doc_id = data["document_id"]
    fam = next(g for g in data["groups"] if g["name"] == "가족사항")
    assert (fam["max"], fam["count"]) == (4, 1)
    url = f"/api/documents/{doc_id}/groups?user_id={user.id}"
    d = api.patch(url, json={"name": "가족사항", "count": 3}).json()
    f3 = f"/api/documents/{doc_id}/fields/family3_name?user_id={user.id}"
    assert api.patch(f3, json={"value": "박지영"}).status_code == 200
    d = api.patch(url, json={"name": "가족사항", "count": 2}).json()
    row3 = next(f for f in d["fields"] if f["field_id"] == "family3_name")
    assert (row3["hidden"], row3["value"], row3["group"], row3["group_row"]) == (True, "", "가족사항", 3)
    d = api.patch(url, json={"name": "가족사항", "count": 3}).json()
    row3 = next(f for f in d["fields"] if f["field_id"] == "family3_name")
    assert (row3["hidden"], row3["value"], row3["is_completed"]) == (False, "박지영", False)
    over = api.patch(url, json={"name": "가족사항", "count": 9}).json()
    assert next(g for g in over["groups"] if g["name"] == "가족사항")["count"] == 4
    assert api.patch(url, json={"name": "없는 묶음", "count": 1}).status_code == 404


def test_group_rows_beyond_count_are_blank_in_pdf(api, db_session, doc_llm):
    from tests.test_form_audit import all_rows  # noqa: F401

    user = _user(db_session)
    data = _open(api, db_session, user, "lease-orphan-apply").json()
    doc_id = data["document_id"]
    for f in data["fields"]:
        if f["writable"] and not f["is_completed"]:
            body = {"is_completed": True, "value": f["value"] or _value(f)}
            assert api.patch(f"/api/documents/{doc_id}/fields/{f['field_id']}?user_id={user.id}", json=body).status_code == 200
    assert api.post(f"/api/documents/{doc_id}/export", json={"user_id": str(user.id)}).status_code == 200
    pdf = pymupdf.open(stream=api.get(f"/api/documents/{doc_id}/file?format=pdf&user_id={user.id}").content, filetype="pdf")
    spec = {f["field_id"]: f for f in data["fields"]}
    rect = pymupdf.Rect(json.loads((FORMS / "lease-orphan-apply.json").read_text(encoding="utf-8"))["fields"][
        [x["id"] for x in json.loads((FORMS / "lease-orphan-apply.json").read_text(encoding="utf-8"))["fields"]].index("family2_name")]["box"]["rect"])
    assert spec["family2_name"]["hidden"] is True
    page = json.loads((FORMS / "lease-orphan-apply.json").read_text(encoding="utf-8"))
    p = next(x for x in page["fields"] if x["id"] == "family2_name")["box"]["page"]
    words = [w for w in pdf[p].get_text("words", clip=rect)]
    assert not any("홍길동" in w[4] for w in words)


def test_family_from_settings_fills_rows(api, db_session, doc_llm):
    user = _user(db_session)
    db_session.add(FamilyMember(user_id=user.id, relation="child", gender="female", birth_date=date(2020, 5, 1), name="이하늘"))
    db_session.commit()
    data = _open(api, db_session, user, "child-foster-apply").json()
    by = {f["field_id"]: f for f in data["fields"]}
    assert next(g for g in data["groups"] if g["name"] == "가족관계")["count"] == 1
    assert (by["family1_relation"]["value"], by["family1_name"]["value"], by["family1_birth_date"]["value"]) == (
        "자녀", "이하늘", "2020.05.01")
    assert all(by[f]["auto_filled"] and by[f]["is_completed"] for f in ("family1_relation", "family1_name", "family1_birth_date"))
    assert by["family1_occupation"]["is_completed"] is False  # 모르는 칸만 묻는다


def test_group_question_in_talk(api, db_session, doc_llm):
    user = _user(db_session)
    db_session.add(FamilyMember(user_id=user.id, relation="child", gender="male", birth_date=date(2021, 1, 1)))
    db_session.commit()
    data = _open(api, db_session, user, "lease-orphan-apply").json()
    doc_id = data["document_id"]
    r = _say(api, user, doc_id)
    for _ in range(40):
        q = r["question"]
        if q["label"] == "가족사항":
            break
        f = next(x for x in data["fields"] if x["field_id"] == q["field_id"]) if q["label"] != "대리 신청" else None
        r = _say(api, user, doc_id, _answer(q, f) if f else "아니요")
    assert q["label"] == "가족사항" and "몇 명" in q["text"] and "설정에 가족 1명" in q["text"]
    r = _say(api, user, doc_id, "딸이랑 엄마 두 명")
    assert r["message"].startswith("2명으로 둘게요.")
    got = api.get(f"/api/documents/{doc_id}?user_id={user.id}").json()
    by = {f["field_id"]: f for f in got["fields"]}
    assert by["family1_gender"]["value"] == "남" and by["family3_name"]["hidden"] is True
    assert r["question"]["field_id"] in {"family1_name", "family1_relation", "family2_name"}


@pytest.mark.parametrize("text, n", [
    ("두 명", 2), ("2", 2), ("3명이요", 3), ("딸이랑 엄마 두 명", 2), ("없어요", 0), ("혼자 살아요", 0), ("한 명", 1),
    ("넷", 4), ("네", None), ("세대주랑", None), ("잘 모르겠어요", None),
])
def test_count_answer(text, n):
    assert _count_answer(text) == n


def test_grounded_rejects_unknown_quotes():
    ctx = {"title": "신청서", "notes": [], "fields": [{"name": "성명", "section": None}], "groups": [],
           "target": {"name": "성명", "guide": "이름", "options": None, "outline": None}, "progress": {"required_left": []},
           "handwrite": []}
    assert doc_qa.grounded("'성명'에 이름을 적어요.", ctx, "q")
    assert not doc_qa.grounded("'소득 금액' 칸에 적어요.", ctx, "q")
    assert doc_qa.grounded("'해당 없음'이라고 하세요.", ctx, "q")


# ---------------- 사용자 정보 연동 (퇴소한 날 · 설정 가족 → 서류)


def test_left_on_is_stored_and_fills_care_end(api, db_session, doc_llm):
    user = _user(db_session, status="left_care")
    r = api.patch(f"/api/users/{user.id}", json={"left_on": "2025-02-28"})
    assert r.status_code == 200 and r.json()["left_on"] == "2025-02-28"
    assert api.patch(f"/api/users/{user.id}", json={"left_on": "2099-01-01"}).status_code == 422
    data = _open(api, db_session, user, "mohw-aftercare-consent").json()
    f = next(x for x in data["fields"] if x["field_id"] == "care_end_date")
    assert (f["value"], f["auto_filled"]) == ("2025.02.28", True)
    # 날짜는 확인을 받는다 (자동 완료 안 함). 내 정보에서 고치면 서류 칸도 바뀐다
    assert f["is_completed"] is False
    api.patch(f"/api/users/{user.id}", json={"left_on": "2025-03-01"})
    got = api.get(f"/api/documents/{data['document_id']}?user_id={user.id}").json()
    assert next(x for x in got["fields"] if x["field_id"] == "care_end_date")["value"] == "2025.03.01"


def test_care_end_before_leaving_is_planned_date(api, db_session, doc_llm):
    user = _user(db_session, status="leaving_soon", d_date=date(2027, 2, 28))
    data = _open(api, db_session, user, "mohw-aftercare-consent").json()
    assert next(x for x in data["fields"] if x["field_id"] == "care_end_date")["value"] == "2027.02.28"


def test_family_change_in_settings_fills_open_documents(api, db_session, doc_llm):
    user = _user(db_session)
    data = _open(api, db_session, user, "child-foster-apply").json()
    by = {f["field_id"]: f for f in data["fields"]}
    assert by["family1_name"]["value"] == ""
    r = api.patch(f"/api/users/{user.id}", json={"family": [
        {"relation": "child", "gender": "female", "birth_date": "2020-05-01", "name": "이하늘"}]})
    assert r.status_code == 200 and r.json()["family"][0]["name"] == "이하늘"
    got = api.get(f"/api/documents/{data['document_id']}?user_id={user.id}").json()
    by = {f["field_id"]: f for f in got["fields"]}
    assert (by["family1_relation"]["value"], by["family1_name"]["value"], by["family1_birth_date"]["value"]) == (
        "자녀", "이하늘", "2020.05.01")


def test_doc_related_messages_are_answered_here(api, db_session, doc_llm):
    """이 서류 · 이 서류의 정책에 관한 말은 정책 검색 · 상담으로 보내지 않고 서류 기준으로 답한다"""
    user = _user(db_session)
    doc_id = _open(api, db_session, user, "welfare-apply").json()["document_id"]
    first = _say(api, user, doc_id)
    doc_llm.route = {"route": "policy", "doc_hint": None}  # 라우터가 정책으로 보내도
    for text in ("신청서 작성 방법 설명해줘", "이거 어디에 내?", "필수 칸 뭐야?", "부양의무자가 뭐야?", "예시 보여줘"):
        r = _say(api, user, doc_id, text)
        assert r["route"] == "field", (text, r)
        assert r["message"] and "**" in r["message"], (text, r["message"])  # 중요한 말 굵게
        assert r["question"]["field_id"] == first["question"]["field_id"]  # 적지 않고 지금 칸 유지
    r = _say(api, user, doc_id, "신청서 작성 방법 설명해줘")
    assert "\n" in r["message"] and "적는 순서" in r["message"]


def test_other_policy_request_goes_to_search(api, db_session, doc_llm):
    user = _user(db_session)
    doc_id = _open(api, db_session, user, "welfare-apply").json()["document_id"]
    first = _say(api, user, doc_id)
    r = _say(api, user, doc_id, "다른 정책 추천해줘")
    assert r["route"] == "policy"
    got = api.get(f"/api/documents/{doc_id}?user_id={user.id}").json()
    cur = next(f for f in got["fields"] if f["field_id"] == first["question"]["field_id"])
    assert not cur["value"]  # 칸에 적지 않는다


@pytest.mark.parametrize("text", ["내 이름으로 적어줘", "내이름으로 적어줘", "제 이름으로 써주세요", "그냥 내 이름 적어",
                                  "내 이름이랑 똑같이 적어줘", "본인 이름으로"])
def test_my_name_request_is_not_a_new_name(text):
    """"내 이름으로 적어 줘"는 내 정보로 채워 달라는 말: '으로' · '적어'를 새 이름으로 보고 내 정보 변경을 묻지 않는다"""
    from app import answer_extract, profile_signal

    assert answer_extract.self_reference(text) == "name"
    assert profile_signal.said_name(text) is None and profile_signal.name_in(text) is None


def test_said_name_still_works():
    from app import profile_signal

    assert profile_signal.said_name("제 이름은 정서현이에요") == "정서현"
    assert profile_signal.said_name("내 이름 김하늘로 바꿔줘") == "김하늘"


def test_my_name_in_talk_has_no_profile_change(api, db_session, doc_llm):
    user = _user(db_session)
    data = _open(api, db_session, user, "child-foster-apply").json()
    doc_id = data["document_id"]
    r = _say(api, user, doc_id)
    for _ in range(40):
        f = next((x for x in data["fields"] if x["field_id"] == r["question"]["field_id"]), None)
        if "성명" in r["question"]["label"] and not (f or {}).get("options"):
            break
        r = _say(api, user, doc_id, _answer(r["question"], f) if f else "아니요")
    q = r["question"]
    r = _say(api, user, doc_id, "내 이름으로 적어줘")
    assert r["message"].startswith("'정다온'") and not r["profile_changes"], (q, r["message"])


def test_my_address_request_explains(api, db_session, doc_llm):
    from app import answer_extract

    assert answer_extract.self_reference("우리집 주소로 해줘") == "address"
    assert answer_extract.self_value("address", {"label": "주소"}, "정다온", None, None) == (None, answer_extract.ADDRESS_ASK)


def _walk_to(api, db_session, form, label):
    user = _user(db_session)
    data = _open(api, db_session, user, form).json()
    doc_id = data["document_id"]
    r = _say(api, user, doc_id)
    for _ in range(60):
        q = r["question"]
        if q["label"] == label:
            return user, doc_id, r
        f = next((x for x in data["fields"] if x["field_id"] == q["field_id"]), None)
        r = _say(api, user, doc_id, _answer(q, f) if f else "아니요")
    raise AssertionError(label)


@pytest.mark.parametrize("text", ["이전 칸 다시 고칠래", "아 잠깐 방금 거 틀렸어", "앞에 거 잘못 적었어"])
def test_go_back_to_last_field(api, db_session, doc_llm, text):
    """"이전 칸 다시 고칠래" · "방금 거 틀렸어": 마지막으로 적은 칸을 다시 열고 지금 값을 알려 준다"""
    user, doc_id, r = _walk_to(api, db_session, "lease-leaver-apply", "명칭")
    r = _say(api, user, doc_id, text)
    assert r["question"]["label"] == "집 전화" and r["message"].startswith("'집 전화' 칸을 다시 적을게요.")
    r = _say(api, user, doc_id, "02 765 4321")
    got = api.get(f"/api/documents/{doc_id}?user_id={user.id}").json()
    assert next(f for f in got["fields"] if f["label"] == "집 전화")["value"] == "02-765-4321"


def test_fix_named_field(api, db_session, doc_llm):
    user, doc_id, r = _walk_to(api, db_session, "child-foster-apply", "직업")
    r = _say(api, user, doc_id, "전화번호 다시 고칠래")
    assert r["question"]["label"] == "전화번호(휴대전화번호)" and "다시 적을게요" in r["message"]


def test_natural_answers(api, db_session, doc_llm):
    user, doc_id, r = _walk_to(api, db_session, "lease-leaver-apply", "명칭")
    r = _say(api, user, doc_id, "해당 없어요")
    assert r["question"]["label"] != "명칭"  # 같은 칸을 다시 묻지 않는다
    from app import answer_extract

    assert answer_extract.extract({"label": "주소"}, "주소는 서울시 강남구 테헤란로 1이야")[0] == "서울시 강남구 테헤란로 1"
    from app.services.interview import _normalize

    assert _normalize({"label": "입주희망일", "input_type": "date"}, "어제", date(2026, 11, 29))[0] == "2026.11.28"


def test_doc_questions_never_sent_to_counsel(api, db_session, doc_llm):
    """열어 둔 서류를 쓰다 물은 말은 라우터가 상담이라 해도 '상담에서 해 주세요'로 돌려보내지 않는다"""
    from app.services.writer import COUNSEL_MESSAGE

    user = _user(db_session)
    doc_id = _open(api, db_session, user, "welfare-apply").json()["document_id"]
    _say(api, user, doc_id)
    doc_llm.route = {"route": "counsel", "doc_hint": None}
    for text in ("이거 엄마 이름 써도 돼?", "나 시설에서 나왔는데 뭘 적어야 해?", "이건 왜 적는 거야?", "돈은 언제 들어와?"):
        r = _say(api, user, doc_id, text)
        assert r["route"] == "field" and r["message"] != COUNSEL_MESSAGE, (text, r)


def _set_current(db_session, doc_id, fid):
    from db.models import Document

    doc = db_session.get(Document, doc_id)
    db_session.refresh(doc)
    st = dict(doc.interview or {})
    st["current"] = fid
    doc.interview = st
    db_session.commit()


def test_other_field_follows_choice(api, db_session, doc_llm):
    """'통지방법 기타': '기타'를 안 고르면 묻지 않고 빈칸, '기타'를 고르면 바로 이어서 묻는다. 말 앞 '음 그럼 난'은 적지 않는다"""
    user = _user(db_session)
    data = _open(api, db_session, user, "welfare-apply").json()
    doc_id = data["document_id"]
    assert {f["field_id"]: f["other_of"] for f in data["fields"]}["notification_other"] == "notification_method"
    _set_current(db_session, doc_id, "notification_method")
    r = _say(api, user, doc_id, "음 그럼 난 서면으로 할게")
    assert r["field"]["value"] == "서면" and r["question"]["field_id"] != "notification_other"
    got = {f["field_id"]: f for f in api.get(f"/api/documents/{doc_id}?user_id={user.id}").json()["fields"]}
    assert got["notification_other"]["value"] == "" and got["notification_other"]["is_completed"]

    api.patch(f"/api/documents/{doc_id}/fields/notification_method?user_id={user.id}", json={"is_completed": False})
    _set_current(db_session, doc_id, "notification_method")
    r = _say(api, user, doc_id, "기타")
    assert r["question"]["field_id"] == "notification_other"
    r = _say(api, user, doc_id, "아 카카오톡으로 받을게요")
    assert (r["field"]["field_id"], r["field"]["value"]) == ("notification_other", "카카오톡")


def test_other_field_answer_picks_parent(api, db_session, doc_llm):
    user = _user(db_session)
    doc_id = _open(api, db_session, user, "welfare-apply").json()["document_id"]
    _set_current(db_session, doc_id, "notification_method")
    _say(api, user, doc_id, "기타")
    r = _say(api, user, doc_id, "서면")  # 기타 칸에 위 선택지를 말하면 위 칸에서 고른 것
    assert r["field"]["field_id"] == "notification_method" and r["field"]["value"] == "서면"
    got = {f["field_id"]: f for f in api.get(f"/api/documents/{doc_id}?user_id={user.id}").json()["fields"]}
    assert got["notification_other"]["value"] == ""
