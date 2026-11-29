"""조건 확인 답 · 신청 결과 · 진로 계획 (11/29: 휴대폰에만 있던 기록을 서버에)"""
from tests.factories import make_policy, make_user


def test_condition_answers_put_list_delete(api, db_session):
    user = make_user(db_session)
    url = f"/api/users/{user.id}/condition-answers"
    assert api.get(url).json() == {"answers": []}
    r = api.put(url, json={"condition": "보호종료 전 2년 이상 연속 보호", "answer": True})
    assert r.status_code == 200 and r.json()["answers"] == [{"condition": "보호종료 전 2년 이상 연속 보호", "answer": True}]
    # 띄어쓰기만 다른 같은 조건은 덮어쓴다 (앱 열쇠와 같게)
    r = api.put(url, json={"condition": "보호종료 전 2년이상 연속보호", "answer": False})
    assert len(r.json()["answers"]) == 1 and r.json()["answers"][0]["answer"] is False
    assert api.put(url, json={"condition": "보호종료 전 2년이상 연속보호", "answer": None}).json() == {"answers": []}
    api.put(url, json={"condition": "다른 조건", "answer": True})
    assert api.delete(url).status_code == 204 and api.get(url).json() == {"answers": []}
    assert api.put(url, json={"condition": "", "answer": True}).status_code == 422
    assert api.get("/api/users/00000000-0000-0000-0000-000000000000/condition-answers").status_code == 404


def test_apply_results(api, db_session):
    user, policy = make_user(db_session), make_policy(db_session)
    url = f"/api/users/{user.id}/apply-results"
    r = api.put(f"{url}/{policy.id}", json={"result": "selected"})
    assert r.status_code == 200 and r.json() == {"results": [{"policy_id": policy.id, "result": "selected"}]}
    assert api.put(f"{url}/{policy.policy_key}", json={"result": "rejected"}).json()["results"][0]["result"] == "rejected"
    assert api.put(f"{url}/{policy.id}", json={"result": None}).json() == {"results": []}
    assert api.put(f"{url}/{policy.id}", json={"result": "maybe"}).status_code == 422
    assert api.put(f"{url}/999999", json={"result": "selected"}).status_code == 404


def test_career_plan_roundtrip_and_user_delete(api, db_session):
    user = make_user(db_session)
    url = f"/api/users/{user.id}/career-plan"
    assert api.get(url).json() == {"plan": None, "exams": []}
    body = {"plan": {"path": "it", "title": "개발자", "start": "2026-11-29", "steps": [{"step_id": "a"}]},
            "exams": [{"id": "r1", "title": "정보처리기능사", "detail": "", "date": "2027-03-01"}]}
    assert api.put(url, json=body).json() == body
    assert api.put(url, json={"plan": None, "exams": []}).json() == {"plan": None, "exams": []}
    api.put(url, json=body)
    assert api.put(f"/api/users/{user.id}/condition-answers", json={"condition": "x 조건", "answer": True}).status_code == 200
    assert api.delete(f"/api/users/{user.id}").status_code == 204  # 사용자를 지우면 기록도 같이 (CASCADE)
    from db.models import CareerPlanRecord, ConditionAnswer
    db_session.expire_all()
    assert db_session.query(CareerPlanRecord).count() == 0 and db_session.query(ConditionAnswer).count() == 0
