"""서술형 칸 늘리기 (11/30): 7.5pt 까지만 줄이고, 안 들어가면 칸 아래 양식을 밀어 칸을 늘린다.
넘치면 아래 부분을 다음 쪽으로. 서술형이 아닌 칸은 그대로. 주민등록번호는 칸 이름에 '주민'이 있는 칸에만"""
import pymupdf

from app import doc_export as de
from app.services.writer import with_private_values

TEXT = "저는 보호종료 후 혼자 생활하며 학업을 이어 가고 있습니다. 생활비를 아르바이트로 마련하고 있습니다. " * 6


def _form(rows=(("신청 사유", 60), ("학업 계획", 40), ("은행명", 20), ("예금주", 20))) -> bytes:
    d = pymupdf.open()
    p = d.new_page()
    p.insert_font(fontname="lab", fontbuffer=de._font().buffer)
    y = 100
    for label, h in rows:
        p.draw_rect(pymupdf.Rect(50, y, 300, y + h), color=None, fill=(0.9, 0.95, 0.9))
        for x in (50, 300, 545):
            p.draw_rect(pymupdf.Rect(x - 0.3, y, x + 0.3, y + h), color=None, fill=(0, 0, 0))
        p.draw_rect(pymupdf.Rect(50, y + h - 0.3, 545, y + h + 0.3), color=None, fill=(0, 0, 0))
        p.insert_text((120, y + h / 2), label, fontname="lab", fontsize=9)
        y += h
    return d.tobytes()


def _row(rect, text, essay=True):
    return ({"value_source": "user", "essay": essay, "multiline": essay, "box": {"page": 0, "rect": rect}}, text)


def test_long_essay_grows_and_pushes_rows_down():
    pdf = _form()
    out = pymupdf.open(stream=de.render_overlay(pdf, "t", [_row([300, 100, 545, 160], TEXT), _row([300, 200, 545, 220], "국민", False)]))
    page = out[0]
    hits = page.search_for("국민")
    assert hits and hits[0].y0 > 230  # 은행명 줄이 아래로 밀렸다
    assert page.search_for("은행명")[0].y0 > 210
    assert out.page_count == 1  # 별지 없음


def test_short_essay_is_unchanged():
    pdf = _form()
    out = pymupdf.open(stream=de.render_overlay(pdf, "t", [_row([300, 100, 545, 160], "짧은 사유입니다.")]))
    assert abs(out[0].search_for("은행명")[0].y0 - pymupdf.open(stream=pdf)[0].search_for("은행명")[0].y0) < 0.5


def test_non_essay_does_not_grow():
    pdf = _form()
    out = pymupdf.open(stream=de.render_overlay(pdf, "t", [_row([300, 100, 545, 160], TEXT, essay=False)]))
    assert abs(out[0].search_for("은행명")[0].y0 - pymupdf.open(stream=pdf)[0].search_for("은행명")[0].y0) < 0.5


def test_overflow_moves_rest_to_next_page():
    pdf = _form(rows=(("신청 사유", 60), *((f"칸{i}", 40) for i in range(14))))
    out = pymupdf.open(stream=de.render_overlay(pdf, "t", [_row([300, 100, 545, 160], TEXT * 3)]))
    assert out.page_count == 2 and out[1].search_for("칸13")


def test_private_id_only_on_resident_number_field():
    rows = [({"field_id": "f1", "label": "학번", "input_type": "id_number", "value_source": "handwrite"}, ""),
            ({"field_id": "f2", "label": "주민등록번호", "input_type": "id_number", "value_source": "handwrite"}, "")]
    out = dict((spec["field_id"], v) for spec, v in with_private_values(rows, {"f1": "0408054123456", "f2": "0408054123456"}))
    assert out == {"f1": "", "f2": "040805-4123456"}


def test_table_slot_essay_grows():
    """표 구조로 찾은 칸(how=table_slot, 올린 장학금 신청서)도 서술형이면 늘린다. 체크 칸은 그대로"""
    pdf = _form()
    spec, text = _row([300, 100, 545, 160], TEXT)
    spec["box"].update(how="table_slot", template_text=None)
    page = pymupdf.open(stream=de.render_overlay(pdf, "t", [(spec, text), _row([300, 200, 545, 220], "국민", False)]))[0]
    assert page.search_for("국민")[0].y0 > 230
    assert not de._is_long(spec, {**spec["box"], "how": "checkbox"})
