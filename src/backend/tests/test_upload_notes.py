"""올린 양식 아래 '※ 제출 서류: …' 안내 (11/30): '제출 서류' 칸을 물으면 서류마다 무엇인지 · 어디서 떼는지 설명"""
import base64
from types import SimpleNamespace

import pymupdf

from app import doc_export as de
from app.services import doc_qa

NOTE = "※ 제출 서류: 재학증명서, 직전 학기 성적증명서, 가족관계증명서, 소득분위 확인서, 통장 사본(본인 명의), 활동·수상 증빙 서류(해당자)"


def _doc():
    d = pymupdf.open()
    p = d.new_page()
    p.insert_font(fontname="k", fontbuffer=de._font().buffer)
    p.insert_text((50, 100), "제출 서류", fontname="k", fontsize=9)
    p.insert_textbox(pymupdf.Rect(50, 120, 560, 160), NOTE, fontname="k", fontsize=7)
    p.insert_text((50, 200), "※ 기관 기재", fontname="k", fontsize=7)
    return SimpleNamespace(source_type="upload", form_pdf=base64.b64encode(d.tobytes()).decode(), policy_id=None)


SPEC = {"field_id": "f1", "label": "제출 서류 (서류명 기재)", "easy_label": None, "section": "7. 수령 계좌 및 제출 서류"}


def test_notes_read_from_uploaded_pdf():
    notes = doc_qa.upload_notes(_doc())
    assert len(notes) == 1 and notes[0].startswith("제출 서류:")  # '기관 기재' 같은 짧은 표시는 뺀다
    assert doc_qa.notes_for(notes, SPEC) == notes
    assert doc_qa.notes_for(notes, {**SPEC, "label": "은행명"}) == []


def test_paper_lines_explain_each():
    lines = doc_qa.paper_lines(doc_qa.upload_notes(_doc())[0])
    assert len(lines) == 6
    assert lines[0].startswith("- **재학증명서**: ") and "학교 포털" in lines[0]
    assert "**통장 사본(본인 명의)**" in lines[4]  # 괄호 안 쉼표 없이 한 서류
    assert "정부24" in lines[2] and "한국장학재단" in lines[3]


def test_compose_field_answer_has_papers():
    note = doc_qa.upload_notes(_doc())[0]
    ctx = {"title": "장학금 신청서", "notes": [note], "fields": [], "groups": [], "is_current": True, "policy": None,
           "progress": {"required_total": 0, "required_done": 0, "required_left": []}, "handwrite": [], "group": None,
           "target": {"id": "f1", "name": "제출 서류", "section": None, "guide": "", "example": None, "options": None,
                      "required": False, "handwrite": False, "essay": False, "outline": None, "notes": [note],
                      "names": ["제출서류"]}}
    out = doc_qa.compose("제출 서류 뭐 내야 돼?", ctx)["answer"]  # '제출' 이 있어도 칸 이야기
    assert "**가족관계증명서**" in out and "양식 아래 안내" in out


def test_guide_shows_note_under_field():
    """칸 설명에 그 칸의 '※' 안내를 붙인다 (다른 칸에는 안 붙는다)"""
    from app.services import writer

    notes = doc_qa.upload_notes(_doc())
    g = writer._guide_with_notes({**SPEC, "guide": "낼 서류를 적어요"}, notes)
    assert g.startswith("낼 서류를 적어요\n※ 재학증명서, 직전 학기 성적증명서")
    assert writer._guide_with_notes({**SPEC, "label": "은행명", "guide": "은행 이름"}, notes) == "은행 이름"
