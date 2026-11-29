"""문서 AI 대화형 작성 (docs/document-ai.md 3.32): AI 가 빈 칸을 하나씩 묻고, 다 채우면 내보낸다."""

import json
from pathlib import Path
from datetime import date

from tests.factories import doc, make_policy, make_user
from tests.test_search_api import rag  # noqa: F401  (fixture)
from tests.test_writer_api import _err, _write_form, doc_llm, forms_dir  # noqa: F401  (fixture)


def _start(api, user, **body):
    payload = {"user_id": str(user.id), "source_type": "template", "source_id": "scholarship", **body}
    return api.post("/api/documents", json=payload).json()["document_id"]


def _say(api, user, doc_id, message=None):
    body = {"user_id": str(user.id)}
    if message is not None:
        body["message"] = message
    res = api.post(f"/api/documents/{doc_id}/interview", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def _reopen(api, user, doc_id, field_id):
    """내 정보로 채워 완료된 칸을 다시 연다 (그 칸 답 처리를 보려고)"""
    res = api.patch(f"/api/documents/{doc_id}/fields/{field_id}?user_id={user.id}", json={"is_completed": False})
    assert res.status_code == 200, res.text


def test_full_interview_fills_and_exports(api, db_session, doc_llm, clock):
    user = make_user(db_session, name="김민지", birth_date=date(2005, 3, 15), phone="01012345678")
    policy = make_policy(db_session, required_docs=[doc("장학금 신청서")])
    checklist = api.post("/api/checklists", json={"user_id": str(user.id), "policy_id": policy.id}).json()
    item_id = checklist["steps"][2]["documents"][0]["item_id"]
    doc_id = _start(api, user, checklist_item_id=item_id)

    first = _say(api, user, doc_id)
    # 내 정보(이름 · 생년월일 · 전화)는 이미 채워 완료 → 묻지 않고 주소부터
    assert first["progress"] == {"completed": 3, "total": 7}
    address_q = first["question"]
    assert (address_q["field_id"], address_q["awaiting_confirm"]) == ("address", False)
    assert address_q["text"].startswith("'사는 곳 주소' 칸에는")

    r = _say(api, user, doc_id, "서울시 OO구 OO로 12, 101동 202호")
    assert (r["message"], r["field"]["value"], r["field"]["is_completed"]) == ("적었어요.", "서울시 OO구 OO로 12, 101동 202호", True)
    assert r["field"]["segments"][0]["source"] == "user"
    reason_q = _say(api, user, doc_id, "OO대학교 2학년")["question"]
    assert reason_q["field_id"] == "reason" and "문장으로 정리" in reason_q["text"]

    # 서술형: AI 가 문장으로 쓰고 확인을 기다린다
    drafted = _say(api, user, doc_id, "혼자 살면서 등록금이 부담돼요")
    assert drafted["field"]["segments"][0]["source"] == "ai"
    assert drafted["field"]["is_completed"] is False
    assert drafted["question"]["field_id"] == "reason" and drafted["question"]["awaiting_confirm"] is True
    assert "이렇게 써 봤어요" in drafted["question"]["text"]
    revised = _say(api, user, doc_id, "조금 더 짧게")  # 확인 대신 고칠 점 → 다시 고친 초안
    assert revised["question"]["field_id"] == "reason"
    confirmed = _say(api, user, doc_id, "좋아")
    assert confirmed["field"]["is_completed"] is True
    assert confirmed["question"]["field_id"] == "plan"

    _say(api, user, doc_id, "이번 학기 전공 평점 3.5 이상")
    done = _say(api, user, doc_id, "좋아요")
    assert done["done"] is True and done["question"] is None
    assert done["progress"] == {"completed": 7, "total": 7}
    assert done["export"]["document"]["status"] == "exported"
    assert done["export"]["checklist"]["is_checked"] is True  # 다 채우면 체크리스트 서류도 체크
    assert done["message"].endswith("PDF로 받아 볼 수 있어요.")
    pdf = api.get(f"/api/documents/{doc_id}/file?user_id={user.id}&format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_profile_values_never_sent_to_llm(api, db_session, doc_llm):
    user = make_user(db_session, name="김민지", phone="01012345678")
    doc_id = _start(api, user)
    for message in (None, "네", "네", "네", "서울시 OO구 OO로 12", "OO대학교", "등록금이 부담돼요"):
        _say(api, user, doc_id, message)
    sent = json.dumps([args for _, args in doc_llm.calls], ensure_ascii=False)
    assert "김민지" not in sent and "01012345678" not in sent and "010-1234-5678" not in sent
    assert "서울시 OO구" not in sent  # 짧은 칸 답은 규칙으로만 정리
    assert [name for name, _ in doc_llm.calls] == ["assist_field"]  # 서술형 칸에서만 AI


def test_skip_required_field_comes_back_last(api, db_session, doc_llm):
    user = make_user(db_session, phone="01012345678")
    doc_id = _start(api, user)
    for _ in range(3):
        _say(api, user, doc_id, "네")
    later = _say(api, user, doc_id, "나중에 할게")
    assert later["message"] == "나중에 다시 물어볼게요."
    assert later["question"]["field_id"] == "school"
    _say(api, user, doc_id, "OO대학교")
    _say(api, user, doc_id, "사유")
    _say(api, user, doc_id, "좋아")
    _say(api, user, doc_id, "계획")
    back = _say(api, user, doc_id, "좋아")
    assert back["question"]["field_id"] == "address"  # 건너뛴 필수 칸은 맨 끝에 다시
    assert back["done"] is False and back["export"] is None


def test_form_checkbox_date_phone_and_not_applicable(api, db_session, doc_llm, forms_dir, clock):
    user = make_user(db_session, name="김민지")
    policy = make_policy(db_session, policy_key="P001", name="자립수당")
    spec = {
        "form_id": "P001-apply", "policy_key": "P001", "title": "자립수당 지급 신청서", "source": "t.pdf",
        "fields": [
            {"id": "notice", "label": "통지방법", "input_type": "checkbox", "guide": "고르기",
             "box": {"page": 0, "rect": [0, 0, 10, 10], "how": "checkbox", "options": ["서면", "문자 메시지", "기타"]}},
            {"id": "end", "label": "보호종료일", "input_type": "date", "guide": "날짜"},
            {"id": "g_phone", "label": "대리인 전화 :", "input_type": "phone", "guide": "전화"},
            {"id": "g_name", "label": "대리인 성명", "guide": "대리 신청할 때만"},
        ],
    }
    (forms_dir / "P001-apply.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    doc_id = api.post("/api/documents", json={
        "user_id": str(user.id), "source_type": "policy_form", "policy_id": policy.id,
    }).json()["document_id"]

    q = _say(api, user, doc_id)["question"]
    assert q["options"] == ["서면", "문자 메시지", "기타"] and "골라 주세요" in q["text"]
    assert _say(api, user, doc_id, "전화로 해 주세요")["message"].startswith("선택지 중에서 골라 주세요")
    assert _say(api, user, doc_id, "문자메시지로요")["field"]["value"] == "문자 메시지"
    gate = _say(api, user, doc_id, "2026년 2월 28일")
    assert gate["field"]["value"] == "2026.02.28"
    assert gate["question"]["label"] == "대리 신청" and gate["question"]["options"] == ["아니요", "예"]
    assert _say(api, user, doc_id, "글쎄")["message"].startswith("대신 신청해 주는 사람이")
    assert _say(api, user, doc_id, "예")["question"]["field_id"] == "g_phone"
    assert _say(api, user, doc_id, "공일공 1234")["message"].startswith("전화번호를 다시")
    assert _say(api, user, doc_id, "01098765432")["field"]["value"] == "010-9876-5432"
    skipped = _say(api, user, doc_id, "해당 없음")  # 필수가 아닌 대리인 칸은 비워 두고 완료
    assert skipped["message"].startswith("비워 둘게요.")
    assert (skipped["field"]["value"], skipped["field"]["is_completed"]) == ("", True)
    assert skipped["done"] is True and skipped["export"]["pdf_layout"] in ("original", "table")


def test_question_goes_to_router(api, db_session, doc_llm, rag):
    user = make_user(db_session)
    make_policy(db_session, policy_key="P001", name="자립수당")
    rag.answer_with(("P001", "소득 기준 근거"))
    doc_id = _start(api, user)
    before = _say(api, user, doc_id)["question"]

    # 서류를 쓰다 물은 말은 정책 검색 · 상담으로 보내지 않고 이 서류 기준으로 답한다 (11/29)
    r = _say(api, user, doc_id, "소득 기준이 뭐야?")
    assert r["route"] == "field" and r["message"] and r["question"] == before
    # 다른 정책을 찾는 말만 정책 검색으로
    r = _say(api, user, doc_id, "다른 정책 추천해줘")
    assert r["route"] == "policy" and r["search"]["results"][0]["name"] == "자립수당"
    assert r["question"] == before  # 칸은 그대로, 같은 질문 다시

    tip = _say(api, user, doc_id, "여기엔 뭘 써야 돼?")
    assert tip["route"] == "field" and tip["message"] and tip["question"] == before

    crisis = _say(api, user, doc_id, "죽고 싶어")
    assert crisis["route"] == "crisis" and crisis["contacts"][0]["phone"] == "109"


def test_confirm_with_blank_asks_for_blank(api, db_session, doc_llm):
    """[빈칸]이 남은 초안은 '좋아'로 완료하지 않고 빈칸 내용을 묻는다 (빈칸째 내보내지 않게)"""
    user = make_user(db_session, phone="01012345678")
    doc_id = _start(api, user)
    for message in ("네", "네", "네", "서울시 OO구 OO로 12", "OO대학교", "[학교 이름]에서 공부해요", "좋아"):
        r = _say(api, user, doc_id, message)
    assert r["done"] is False and "[학교 이름]" in r["message"]
    assert all(f["field_id"] != r["question"]["field_id"] or not f["is_completed"] for f in [r["field"]] if f) if r.get("field") else True


def test_interview_errors(api, db_session, doc_llm):
    user = make_user(db_session)
    other = make_user(db_session)
    doc_id = _start(api, user)
    _err(api.post(f"/api/documents/{doc_id}/interview", json={"user_id": str(other.id)}), 404, "DOCUMENT_NOT_FOUND")
    _err(api.post(f"/api/documents/{doc_id}/interview", json={"user_id": str(user.id), "message": "  "}),
         422, "VALIDATION_ERROR")


def test_notice_confirm_and_handwrite_note(api, db_session, doc_llm, forms_dir, clock):
    user = make_user(db_session, name="김민지")
    policy = make_policy(db_session, policy_key="P001", name="자립수당")
    items = ["1. 자립수당 지원을 위해 필요한 정보를 열람할 수 있습니다. 또한 5년간 보유합니다.", "2. 서류는 돌려주지 않습니다."]
    spec = {
        "form_id": "P001-apply", "policy_key": "P001", "title": "자립수당 지급 신청서", "source": "t.pdf",
        "fields": [
            {"id": "rrn", "label": "주민등록번호", "input_type": "id_number", "value_source": "handwrite", "sensitive": True,
             "guide": "직접"},
            {"id": "acc", "label": "계좌번호", "input_type": "account", "sensitive": True, "guide": "통장 번호", "required": True},
            {"id": "sign", "label": "신청인(대리신청인) 성명:", "value_source": "profile", "profile_key": "name",
             "guide": "이름", "required": True},
            {"id": "notice_confirm", "label": "유의사항 확인", "input_type": "checkbox", "required": True, "guide": "확인",
             "box": {"page": 1, "rect": [0, 0, 10, 10], "how": "confirm", "spots": [[1, 1], [1, 5]], "items": items,
                     "options": ["확인"]}},
        ],
    }
    (forms_dir / "P001-apply.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    doc_id = api.post("/api/documents", json={
        "user_id": str(user.id), "source_type": "policy_form", "policy_id": policy.id,
    }).json()["document_id"]

    assert _say(api, user, doc_id)["question"]["field_id"] == "acc"  # 계좌번호도 묻는다
    assert _say(api, user, doc_id, "123 45")["message"].startswith("계좌번호를 다시")
    filled = _say(api, user, doc_id, "국민 123-456-789012 이요")
    assert filled["field"]["value"] == "123-456-789012"
    q = filled["question"]  # 서명 성명은 내 이름으로 완료돼 묻지 않는다
    assert q["field_id"] == "notice_confirm"
    assert q["text"] == "유의사항 2가지를 끝까지 읽고 하나씩 체크해 주세요. 다 체크하면 '모두 확인했어요'를 눌러 주세요."
    assert q["items"] == items  # 줄이지 않은 전문 (앱이 항목마다 체크박스)
    assert _say(api, user, doc_id, "음")["message"].startswith("유의사항을 읽고 '확인'")
    done = _say(api, user, doc_id, "모두 확인했어요")
    assert done["field"]["value"] == "확인" and done["done"] is True
    assert "출력한 뒤 주민등록번호 칸은 직접 써 주세요." in done["message"] and "계좌번호" not in done["message"]
    assert all(name != "assist_field" or "123-456" not in str(args) for name, args in doc_llm.calls)
    assert "(서명 또는 인) 자리에 서명하거나 도장을" in done["message"]


def test_bare_yes_is_not_a_value(api, db_session, doc_llm):
    user = make_user(db_session, phone="01012345678")
    doc_id = _start(api, user)
    for _ in range(3):
        _say(api, user, doc_id, "네")
    r = _say(api, user, doc_id, "네")  # 주소 칸은 시/도만 있음 → "네"를 주소로 넣지 않는다
    assert r["message"] == "'사는 곳 주소'에 쓸 내용을 알려 주세요." and r["question"]["field_id"] == "address"


def test_small_talk_is_not_written(api, db_session, doc_llm):
    user = make_user(db_session, phone="01012345678")
    doc_id = _start(api, user)
    for _ in range(3):
        _say(api, user, doc_id, "네")

    # 질문은 상담으로 돌려보내지 않고 서류 화면에서 답한다 (적지 않고 칸은 그대로)
    talk = _say(api, user, doc_id, "오늘 날씨 어때")
    assert talk["route"] == "field" and talk["field"] is None and talk["question"]["field_id"] == "address"

    # 주소 칸: 주소가 없는 말은 적지 않고 다시 묻는다, 주소가 있으면 주소만 뽑는다
    nope = _say(api, user, doc_id, "선생님한테 물어봐야 할 것 같아요")
    assert nope["field"] is None and nope["message"].startswith("주소를 다시 알려 주세요")
    got = _say(api, user, doc_id, "저는 서울시 OO구 OO로 12에 살고 있어요")
    assert (got["field"]["field_id"], got["field"]["value"]) == ("address", "서울시 OO구 OO로 12")

    # 일반 칸(학교): 짧은 답은 말끝만 떼고 적는다
    school = _say(api, user, doc_id, "OO대학교요")
    assert (school["field"]["field_id"], school["field"]["value"]) == ("school", "OO대학교")


def test_text_field_sentence_is_extracted_and_confirmed(api, db_session, doc_llm):
    user = make_user(db_session, phone="01012345678")
    doc_id = _start(api, user)
    for message in ("네", "네", "네", "서울시 OO구 OO로 12"):
        _say(api, user, doc_id, message)

    # 대화 문장 → AI 가 답만 뽑고 확인, "네"면 적는다
    doc_llm.extract = {"answer": "OO대학교"}
    asked = _say(api, user, doc_id, "저 요즘 OO대학교 다니고 있어요")
    assert asked["field"] is None and asked["question"]["awaiting_confirm"] is True
    assert "'OO대학교'(이)라고 적을까요?" in asked["question"]["text"]
    assert doc_llm.calls[-1][0] == "extract_answer"
    yes = _say(api, user, doc_id, "네")
    assert (yes["field"]["field_id"], yes["field"]["value"]) == ("school", "OO대학교")


def test_text_field_without_answer_asks_again(api, db_session, doc_llm):
    user = make_user(db_session, phone="01012345678")
    doc_id = _start(api, user)
    for message in ("네", "네", "네", "서울시 OO구 OO로 12"):
        _say(api, user, doc_id, message)
    doc_llm.extract = {"answer": None}
    r = _say(api, user, doc_id, "선생님한테 물어봐야 할 것 같아요")
    assert r["field"] is None and r["message"].endswith("쓸 내용만 짧게 알려 주세요.")
    assert r["question"]["field_id"] == "school"


def test_name_field_takes_only_the_name(api, db_session, doc_llm):
    user = make_user(db_session, name="김민지", phone="01012345678")
    doc_id = _start(api, user)
    _reopen(api, user, doc_id, "name")
    _say(api, user, doc_id)
    assert _say(api, user, doc_id, "오늘 날씨 좋다")["message"] == "이름만 알려 주세요. (예: 홍길동)"
    r = _say(api, user, doc_id, "제 이름은 정서현입니다")
    assert (r["field"]["field_id"], r["field"]["value"]) == ("name", "정서현")
    sent = str(doc_llm.calls)
    assert "정서현" not in sent  # 이름 칸 답은 LLM 에 보내지 않는다


def test_renamed_name_field_and_card(api, db_session, doc_llm):
    user = make_user(db_session, name="김민지", phone="01012345678")
    doc_id = _start(api, user)
    _reopen(api, user, doc_id, "name")
    assert "'김민지'" in _say(api, user, doc_id)["question"]["text"]

    r = _say(api, user, doc_id, "나 개명했는데 정서현으로 해줘")
    assert (r["field"]["field_id"], r["field"]["value"]) == ("name", "정서현")  # 문장 대신 새 이름만
    assert r["message"] == "'정서현'으로 적었어요."
    assert [(c["field"], c["current"], c["proposed"]) for c in r["profile_changes"]] == [("name", "김민지", "정서현")]


def test_noise_is_never_written(api, db_session, doc_llm):
    user = make_user(db_session, name="김민지", phone="01012345678")
    doc_id = _start(api, user)
    _reopen(api, user, doc_id, "name")
    _say(api, user, doc_id)
    no = _say(api, user, doc_id, "아니")  # 미리 채운 이름에 "아니" → 바른 값을 묻는다
    assert no["field"] is None and no["message"] == "그럼 '이름'에 쓸 내용을 바르게 알려 주세요."
    for junk in ("ㅋㅋ", "음", "막 아니", "글쎄", "아무거나"):
        r = _say(api, user, doc_id, junk)
        assert r["field"] is None and r["question"]["field_id"] == "name", junk
    assert _say(api, user, doc_id, "정서현")["field"]["value"] == "정서현"


def test_small_talk_is_never_written(api, db_session, doc_llm):
    user = make_user(db_session, phone="01012345678")
    doc_id = _start(api, user)
    for message in ("네", "네", "네", "서울시 OO구 OO로 12"):
        _say(api, user, doc_id, message)
    calls = len(doc_llm.calls)
    for talk in ("나 배고파", "배고파", "졸려요", "심심해 ㅋㅋ"):
        r = _say(api, user, doc_id, talk)
        assert r["field"] is None and r["question"]["field_id"] == "school", talk
        assert r["message"].startswith("쓰던 내용은 저장돼 있어요."), talk
    assert len(doc_llm.calls) == calls  # 잡담은 LLM 도 부르지 않는다


def test_one_word_sentence_goes_to_extract(api, db_session, doc_llm):
    user = make_user(db_session, phone="01012345678")
    doc_id = _start(api, user)
    for message in ("네", "네", "네", "서울시 OO구 OO로 12"):
        _say(api, user, doc_id, message)
    doc_llm.extract = {"answer": None}
    r = _say(api, user, doc_id, "다녔었어요")
    assert r["field"] is None and doc_llm.calls[-1][0] == "extract_answer"


def test_name_with_particle_is_cleaned(api, db_session, doc_llm):
    user = make_user(db_session, name="김민지", phone="01012345678")
    doc_id = _start(api, user)
    _reopen(api, user, doc_id, "name")
    _say(api, user, doc_id)
    r = _say(api, user, doc_id, "정서현으로 해줘")
    assert (r["field"]["field_id"], r["field"]["value"]) == ("name", "정서현")


def test_no_proxy_skips_all_proxy_fields(api, db_session, doc_llm, forms_dir, clock):
    user = make_user(db_session, name="김민지")
    policy = make_policy(db_session, policy_key="P001", name="자립수당")
    spec = {
        "form_id": "P001-apply", "policy_key": "P001", "title": "자립수당 지급 신청서", "source": "t.pdf",
        "fields": [
            {"id": "proxy_name", "label": "대리인 성명", "guide": "대리 신청할 때만"},
            {"id": "proxy_relationship", "label": "대리인 대상아동과의 관계", "guide": "관계"},
            {"id": "end", "label": "보호종료일", "input_type": "date", "required": True, "guide": "날짜"},
        ],
    }
    (forms_dir / "P001-apply.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    doc_id = api.post("/api/documents", json={
        "user_id": str(user.id), "source_type": "policy_form", "policy_id": policy.id,
    }).json()["document_id"]

    assert _say(api, user, doc_id)["question"]["label"] == "대리 신청"
    tip = _say(api, user, doc_id, "대리 신청이 뭐야?")
    assert tip["message"].startswith("대리 신청은") and tip["question"]["label"] == "대리 신청"
    r = _say(api, user, doc_id, "아니요 제가 직접 해요")
    assert r["message"] == "대리인 칸은 비워 둘게요." and r["question"]["field_id"] == "end"


def test_application_date_is_today(api, db_session, doc_llm, forms_dir, clock):
    user = make_user(db_session, name="김민지")
    policy = make_policy(db_session, policy_key="P001", name="자립수당")
    spec = {
        "form_id": "P001-apply", "policy_key": "P001", "title": "자립수당 지급 신청서", "source": "t.pdf",
        "fields": [{"id": "application_date", "label": "년 월 일", "input_type": "date", "required": True,
                    "guide": "신청 날짜를 적어주세요."}],
    }
    (forms_dir / "P001-apply.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    doc_id = api.post("/api/documents", json={
        "user_id": str(user.id), "source_type": "policy_form", "policy_id": policy.id,
    }).json()["document_id"]

    today = clock.today.strftime("%Y.%m.%d")
    q = _say(api, user, doc_id)["question"]
    assert q["awaiting_confirm"] is True and q["current_value"] == today
    from app.services.interview import _ro
    assert q["text"].startswith(f"'신청 날짜'는 '{today}'{_ro(today)} 할까요?")
    r = _say(api, user, doc_id, "네")
    assert (r["field"]["value"], r["field"]["is_completed"]) == (today, True)


def test_question_wording_and_yes_no():
    from app.services import interview as iv

    assert iv.display_name({"label": "성 명"}) == "성명"
    assert iv.display_name({"label": "E-mail"}) == "이메일"
    assert iv.display_name({"label": "전화 :"}) == "전화"
    assert iv._josa("이메일", "을", "를") == "을" and iv._josa("E-mail", "을", "를") == "을"
    assert (iv._ro("정서현"), iv._ro("김민지"), iv._ro("서울")) == ("으로", "로", "로")
    assert iv.yes_no_option(["네", "아니오"], "네") == "네"
    assert iv.yes_no_option(["예", "아니오"], "응") == "예"
    assert iv.yes_no_option(["있음", "없음"], "없어요") == "없음"
    assert iv.yes_no_option(["서면", "전자우편"], "네") is None


def test_question_wording_for_all_forms():
    """모든 서버 양식의 대화로 채우기 첫 질문: 을(를) · 빈 괄호 · * · 앞 번호 없이, 선택지 목록 뒤에는 마침표"""
    import glob
    import re

    from app import doc_spec
    from app.services import interview as iv
    from formguide.schema import FormSpec

    class Row:
        def __init__(self, fid):
            self.field_id, self.segments, self.is_completed = fid, [], False

    forms = Path(__file__).resolve().parents[3] / "data" / "forms"
    bad = []
    for p in sorted(glob.glob(str(forms / "*.json"))):
        if ".extracted" in p or ".source" in p:
            continue
        d = json.loads(Path(p).read_text(encoding="utf-8"))
        if "fields" not in d or "form_id" not in d:
            continue
        for f in doc_spec.from_form_spec(FormSpec.model_validate(d)):
            if f["value_source"] not in doc_spec.WRITABLE:
                continue
            t = iv._question(Row(f["field_id"]), f, False).text
            if re.search(r"을\(를\)|를\(을\)|\(으\)로|'[^']*\*[^']*'|\(\s*\)|'[①-⑳]|[^.?!)]\s해당 없으면", t):
                bad.append((d["form_id"], f["field_id"], t))
    assert bad == []
