"""작성한 서류 → PDF·DOCX (docs/document-ai.md 3.31).

- 원본 양식이 있는 정책 신청서(data/forms/{form_id}.pdf + 칸별 값 자리 box): 원본 양식 위에 작성 내용을 채운다.
  글자가 칸에 다 들어가지 않거나 값 자리를 못 찾은 칸은 "별지 참조"로 두고 마지막에 별지 쪽을 붙인다.
- 원본 양식이 없는 앱 양식: 칸 이름·작성 내용을 표로 정리한 문서로 만든다.
- 민감 칸(주민등록번호·서명)과 공무원 기재란은 비워 둔다 (표 문서에서 서명·주민번호 칸은 빈칸, 공무원 기재란은 "담당자 기재"로 표시).
- DOCX 는 원본 배치를 옮길 수 없어 항상 표 문서로 만든다.
"""

import io
import re
from functools import lru_cache
from pathlib import Path

import pymupdf
from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

WRITABLE = ("profile", "user")
EMPTY_TEXT = {"handwrite": "", "office": "(담당자 기재란)"}  # 서명·주민번호 칸은 빈칸 그대로
FOOTER = "온로드 문서 도우미로 작성한 사본입니다. 제출 전 공식 양식과 내용을 확인해 주세요."
ATTACHMENT_FOOTER = "온로드 문서 도우미로 작성한 별지입니다. 신청서와 함께 제출해 주세요."
SEE_ATTACHMENT = "별지 참조"

PAGE_W, PAGE_H = pymupdf.paper_size("a4")
MARGIN = 50
LABEL_W = 130
GAP = 10
FONT_SIZE = 10.5
LINE_H = FONT_SIZE * 1.55
PAD = 6
GRAY = (0.45, 0.45, 0.45)
LINE = (0.75, 0.75, 0.75)
INK = (0.05, 0.1, 0.35)  # 원본 양식 위에 쓰는 글자 (볼펜 느낌의 진한 남색)
FONT_NAME = "onroadkr"  # 양식 PDF 에 원래 있는 글꼴 이름과 겹치지 않게 (겹치면 그 글꼴의 일부 글자만 쓰게 됨)
OVERLAY_SIZES = (10, 9, 8, 7, 6)  # 6: 좁은 표 칸(전화번호 · 주소)에서만 마지막으로
NARROW_BOX = 40  # 이보다 좁은 칸은
NARROW_INSET = 0.8  # 안쪽 여백을 이만큼만
BOX_INSET = 2.5
SIGN_SIZE = 9
_DATE_RE = re.compile(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})")


@lru_cache
def _font() -> pymupdf.Font:
    return pymupdf.Font("cjk")  # PyMuPDF 내장 한글 지원 글꼴 (Droid Sans Fallback)


def _use_font(page: pymupdf.Page) -> None:
    page.insert_font(fontname=FONT_NAME, fontbuffer=_font().buffer)


def _wrap(text: str, width: float, size: float) -> list[str]:
    """띄어쓰기 단위로 줄을 나눈다 ("104동 1502호" 가 "104동 1 / 502호" 로 잘리지 않게).
    한 낱말이 한 줄보다 길 때만 글자 단위로 자른다"""
    font = _font()
    lines: list[str] = []
    for para in text.split("\n") or [""]:
        line = ""
        for word in para.split(" "):
            joined = f"{line} {word}" if line else word
            if font.text_length(joined, fontsize=size) <= width:
                line = joined
                continue
            if line:
                lines.append(line)
            line = ""
            for ch in word:  # 낱말 하나가 줄보다 길다
                if font.text_length(line + ch, fontsize=size) > width and line:
                    lines.append(line)
                    line = ch
                else:
                    line += ch
        lines.append(line)
    return lines


def _display(spec: dict, value: str) -> tuple[str, bool]:
    """(보여 줄 글, 회색 여부)"""
    if spec["value_source"] in EMPTY_TEXT:
        return EMPTY_TEXT[spec["value_source"]], True
    return value.strip() or "-", not value.strip()


# ---------------- 표 문서 (앱 양식, 별지) ----------------


def _draw_table(doc: pymupdf.Document, title: str, rows: list[tuple[dict, str]], footer: str) -> None:
    """doc 끝에 새 쪽을 붙여 제목 + 칸 이름/내용 표를 그린다"""
    state = {"page": None, "y": 0.0}
    first = doc.page_count

    def new_page() -> None:
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        _use_font(page)
        state["page"], state["y"] = page, MARGIN

    def text_at(x: float, y: float, s: str, size: float = FONT_SIZE, color=(0, 0, 0)) -> None:
        state["page"].insert_text((x, y + size), s, fontname=FONT_NAME, fontsize=size, color=color)

    new_page()
    title_size = 17
    tw = _font().text_length(title, fontsize=title_size)
    text_at((PAGE_W - tw) / 2, state["y"], title, title_size)
    state["y"] += title_size + 22

    value_x = MARGIN + LABEL_W + GAP
    value_w = PAGE_W - MARGIN - value_x
    bottom = PAGE_H - MARGIN - 20
    section = object()
    for spec, value in rows:
        if spec.get("section") != section:
            section = spec.get("section")
            if section:
                if state["y"] + 30 > bottom:
                    new_page()
                state["y"] += 6
                text_at(MARGIN, state["y"], section, 12)
                state["y"] += 12 + 8
            elif state["y"] > MARGIN + 60:
                state["y"] += SECTION_END_GAP  # 묶음이 끝나고 묶음 없는 칸: 앞 묶음에 붙어 보이지 않게 띄운다
        shown, gray = _display(spec, value)
        label_lines = _wrap(spec["label"], LABEL_W - PAD, FONT_SIZE)
        value_lines = _wrap(shown, value_w - PAD * 2, FONT_SIZE)
        n = max(len(label_lines), len(value_lines))
        if state["y"] + min(n, 3) * LINE_H + PAD * 2 > bottom:
            new_page()
        # 긴 칸은 페이지를 넘겨 이어서 그린다
        while label_lines or value_lines:
            fit = max(1, int((bottom - state["y"] - PAD * 2) // LINE_H))
            part_l, label_lines = label_lines[:fit], label_lines[fit:]
            part_v, value_lines = value_lines[:fit], value_lines[fit:]
            height = max(len(part_l), len(part_v)) * LINE_H + PAD * 2
            page, y = state["page"], state["y"]
            page.draw_rect(pymupdf.Rect(MARGIN, y, PAGE_W - MARGIN, y + height), color=LINE, width=0.6)
            page.draw_line((value_x - GAP / 2, y), (value_x - GAP / 2, y + height), color=LINE, width=0.6)
            for i, s in enumerate(part_l):
                text_at(MARGIN + PAD, y + PAD + i * LINE_H, s, color=(0.15, 0.15, 0.15))
            for i, s in enumerate(part_v):
                text_at(value_x + PAD - GAP / 2, y + PAD + i * LINE_H, s, color=GRAY if gray else (0, 0, 0))
            state["y"] += height
            if label_lines or value_lines:
                new_page()

    total = doc.page_count - first
    for i in range(first, doc.page_count):
        doc[i].insert_text(
            (MARGIN, PAGE_H - MARGIN / 2), f"{footer}  ({i - first + 1}/{total})",
            fontname=FONT_NAME, fontsize=8, color=GRAY,
        )


def _to_bytes(doc: pymupdf.Document) -> bytes:
    doc.subset_fonts()
    data = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data


SECTION_END_GAP = 14  # 묶음 표가 끝난 뒤 묶음 없는 칸 앞 여백 (pt)


def render_pdf(title: str, rows: list[tuple[dict, str]]) -> bytes:
    doc = pymupdf.open()
    _draw_table(doc, title, rows, FOOTER)
    return _to_bytes(doc)


# ---------------- 원본 양식 위에 채우기 ----------------


def has_layout(pdf: Path | bytes | None, rows: list[tuple[dict, str]]) -> bool:
    """원본 양식 위에 채울 수 있는지. pdf 는 정책 신청서 파일 경로 또는 올린 양식의 바탕 PDF 바이트"""
    if not pdf or (isinstance(pdf, Path) and not pdf.is_file()):
        return False
    return any(spec.get("box") for spec, _ in rows)


def _fill_date(page: pymupdf.Page, rect: pymupdf.Rect, value: str, size: float) -> bool:
    """"    년   월   일" 칸: 숫자를 년·월·일 글자 앞에 맞춰 쓴다.
    양식에 연도가 찍혀 있으면 ("2026년") 연도는 건너뛰고, "20  년" 처럼 앞 두 자리만 있으면 뒤 두 자리만 쓴다"""
    m = _DATE_RE.search(value)
    if not m:
        return False
    slots = []
    for unit in ("년", "월", "일"):
        hits = page.search_for(unit, clip=rect)
        if not hits:
            return False
        slots.append(hits[0])
    numbers = [m.group(1), str(int(m.group(2))), str(int(m.group(3)))]
    left = rect.x0
    words = sorted(page.get_text("words", clip=rect), key=lambda w: w[0])
    year_word = next((w for w in words if "년" in w[4] and w[0] <= slots[0].x0 + 1), None)
    before = [w for w in words if w[2] <= slots[0].x0 + 0.5]
    if year_word and re.match(r"^\d{4}\s*년", year_word[4]):
        numbers[0] = ""  # "2026년" 이 찍혀 있음
    elif year_word and re.match(r"^\d{2}년", year_word[4]):
        # "20년" 이 붙어 찍혀 있음: 그 글자를 가리고 "2026년" 으로 다시 쓴다
        full = f"{m.group(1)}년"
        if _font().text_length(full, fontsize=size) <= slots[1].x0 - 4 - year_word[0]:
            _cover_words(page, pymupdf.Rect(year_word[:4]))
            page.insert_text((year_word[0], slots[0].y1 - slots[0].height * 0.2), full, fontname=FONT_NAME, fontsize=size, color=INK)
            numbers[0] = ""
            slots[0] = pymupdf.Rect(year_word[0], slots[0].y0, year_word[0] + _font().text_length(full, fontsize=size), slots[0].y1)
    elif before and re.fullmatch(r"\d{2}", before[-1][4]):
        numbers[0] = m.group(1)[len(before[-1][4]):] if m.group(1).startswith(before[-1][4]) else m.group(1)[2:]
        left = before[-1][2]
    font = _font()
    placed = []
    for k, (number, slot) in enumerate(zip(numbers, slots, strict=True)):
        if not number:
            left = slot.x1
            continue
        w = font.text_length(number, fontsize=size)
        if k == 0 and before and slot.x0 - 3 - w < left + 1 and re.fullmatch(r"\d{2}", before[-1][4]):
            # "20 년" 사이가 좁다: 찍힌 "20" 을 가리고 네 자리로
            _cover_words(page, pymupdf.Rect(before[-1][:4]))
            number, left = m.group(1), before[-1][0] - 1
            w = font.text_length(number, fontsize=size)
        if slot.x0 - 3 - w < left + 1:  # 숫자가 앞 칸(항목 칸)이나 앞 단위 글자를 침범한다
            return False
        placed.append((slot.x0 - 3 - w, slot.y1 - slot.height * 0.2, number))
        left = slot.x1
    for x, y, number in placed:
        page.insert_text((x, y), number, fontname=FONT_NAME, fontsize=size, color=INK)
    return True


def _fill_dots(page: pymupdf.Page, rect: pymupdf.Rect, value: str, size: float) -> bool:
    """"20  .   .   ." · ".   .   ." 날짜 칸: 숫자를 점 앞에 쓴다 (앞에 "20" 이 찍혀 있으면 연도 뒤 두 자리만)"""
    m = _DATE_RE.search(value)
    dots = sorted(page.search_for(".", clip=rect), key=lambda r: r.x0)
    if not m or len(dots) < 2:
        return False
    words = sorted(page.get_text("words", clip=rect), key=lambda w: w[0])
    year = m.group(1)
    left = rect.x0
    printed = next((w for w in words if re.fullmatch(r"\d{4}\.", w[4])), None)
    if printed:  # "2026.  .  ." 처럼 연도가 찍혀 있으면 월 · 일만
        dots = [d for d in dots if d.x0 > printed[2] - 0.5]
        left = printed[2]
        numbers = [str(int(m.group(2))), str(int(m.group(3)))][: len(dots)]
    else:
        pre = [w for w in words if w[2] <= dots[0].x0 + 0.5 and re.fullmatch(r"\d{2}", w[4])]
        if pre:
            year = year[2:]
            left = pre[-1][2]
        numbers = [year, str(int(m.group(2))), str(int(m.group(3)))][: len(dots)]
    if not numbers:
        return False
    font = _font()
    placed = []
    for number, dot in zip(numbers, dots, strict=False):
        w = font.text_length(number, fontsize=size)
        gap = min(2.0, max(0.5, dot.x0 - w - left - 0.5))
        if dot.x0 - gap - w < left + 0.3:
            return False
        placed.append((dot.x0 - gap - w, dot.y1 - dot.height * 0.15, number))
        left = dot.x1
    for x, y, number in placed:
        page.insert_text((x, y), number, fontname=FONT_NAME, fontsize=size, color=INK)
    return True


_PHONE_TEMPLATE = re.compile(r"^\(?0?\)-?$")  # "( ) -" · "(0 ) -" (여는 괄호가 칸 이름 글자에 붙어 빠진 것도)
_DASH_TEMPLATE = re.compile(r"^-{1,3}$")  # "□□□-□□□□-□□□□" 처럼 칸칸이 나뉜 번호 칸
_DASHES = ("-", "－", "–", "‐", "−")


def _fill_dashes(page: pymupdf.Page, rect: pymupdf.Rect, value: str, size: float) -> bool:
    """찍힌 "-" 로 나뉜 번호 칸: 덩이마다 "-" 사이 자리에 고르게 펴서 쓴다 (한 칸에 한 글자씩 들어가게)"""
    parts = _phone_parts(value, r"[-\s]+")
    dashes = sorted((w for w in page.get_text("words", clip=rect) if w[4].strip() in _DASHES), key=lambda w: w[0])
    if len(parts) != len(dashes) + 1 or not dashes:
        return False
    edges = [rect.x0] + [v for d in dashes for v in (d[0], d[2])] + [rect.x1]
    slots = [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2)]
    font = _font()
    for part, (x0, x1) in zip(parts, slots, strict=True):
        if font.text_length(part, fontsize=size) > x1 - x0 - 1:
            return False
    baseline = dashes[0][3] - (dashes[0][3] - dashes[0][1]) * 0.2
    for part, (x0, x1) in zip(parts, slots, strict=True):
        step = (x1 - x0) / len(part)
        for i, ch in enumerate(part):
            w = font.text_length(ch, fontsize=size)
            page.insert_text((x0 + step * (i + 0.5) - w / 2, baseline), ch, fontname=FONT_NAME, fontsize=size, color=INK)
    return True


def _cell_chars(spec: dict, value: str) -> list[str] | None:
    """칸칸이 나뉜 번호 칸(cells)에 한 칸씩 넣을 글자. 날짜는 "2026.03.05" → 20260305, 번호는 숫자만"""
    kind = spec.get("input_type")
    if kind == "date":
        m = _DATE_RE.search(value)
        if not m:
            return None
        return list(f"{int(m.group(1)):04d}{int(m.group(2)):02d}{int(m.group(3)):02d}")
    chars = re.sub(r"[^0-9A-Za-z]", "", value)
    return list(chars) or None


def _fill_cells(page: pymupdf.Page, cells: list[list[float]], chars: list[str], size: float = 9) -> bool:
    """칸칸이 나뉜 자리(□□□□□□-□□□□□□□)에 글자를 하나씩 가운데 맞춰 쓴다. 칸 수와 글자 수가 같을 때만"""
    if not cells or len(cells) != len(chars):
        return False
    font = _font()
    for (x0, y0, x1, y1), ch in zip(cells, chars, strict=True):
        s = min(size, (y1 - y0) * 0.8, (x1 - x0) * 1.2)
        w = font.text_length(ch, fontsize=s)
        page.insert_text(((x0 + x1 - w) / 2, (y0 + y1) / 2 + s * 0.35), ch, fontname=FONT_NAME, fontsize=s, color=INK)
    return True


def _phone_parts(value: str, sep: str) -> list[str]:
    """번호를 덩이로: "010-1234-5678" · "01012345678" → ["010", "1234", "5678"]"""
    parts = [p for p in re.split(sep, value.strip()) if p]
    if len(parts) == 1 and re.fullmatch(r"0\d{8,10}", parts[0]):
        d = parts[0]
        head = 2 if d.startswith("02") else 3
        parts = [d[:head], d[head:-4], d[-4:]]
    return parts


def _fill_phone_parens(page: pymupdf.Page, rect: pymupdf.Rect, value: str, size: float) -> bool:
    """"휴대전화(   )    -" 칸: 앞자리는 괄호 안, 가운데는 ")" 와 "-" 사이, 끝자리는 "-" 뒤"""
    parts = _phone_parts(value, r"[-\s)(]+")
    if len(parts) != 3:
        return False
    mid = (rect.y0 + rect.y1) / 2
    words = sorted((w for w in page.get_text("words", clip=rect + (-1, -2, 1, 2)) if w[1] <= mid <= w[3]), key=lambda w: w[0])
    # "휴대전화(0" 는 칸 자리로 잘라 읽으면 "0" 만 남는다
    opens = [w for w in words if w[4].endswith("(") or w[4].endswith("(0") or (w is words[0] and w[4] == "0")]
    closes = [w for w in words if w[4].startswith(")")]
    if not opens or not closes:
        return False
    o = opens[0]
    c = next((w for w in closes if w[0] > o[0]), None)
    d = next((w for w in words if c and w[0] > c[2] and w[4].strip() in ("-", "－", "–", "‐", "−")), None)
    if c is None or d is None:
        return False
    font = _font()
    zero = o[4].endswith("0")
    first = parts[0][1:] if zero and parts[0].startswith("0") else parts[0]
    first = first or parts[0]
    start = o[2]
    slots = [(first, start + 1, c[0] - 1), (parts[1], c[2] + 1, d[0] - 1), (parts[2], d[2] + 1, rect.x1)]
    if any(font.text_length(t, fontsize=size) > x1 - x0 for t, x0, x1 in slots):
        return False
    baseline = o[3] - (o[3] - o[1]) * 0.2
    for k, (t, x0, x1) in enumerate(slots):
        w = font.text_length(t, fontsize=size)
        # 찍힌 "0" 바로 뒤에 이어 써서 "010" 으로 읽히게
        x = start + 0.3 if k == 0 and zero and first != parts[0] else (x0 + x1 - w) / 2
        page.insert_text((x, baseline), t, fontname=FONT_NAME, fontsize=size, color=INK)
    return True


def _cover_words(page: pymupdf.Page, rect: pymupdf.Rect, only: str | None = None) -> None:
    """칸 안 안내 글자를 칸 바탕색으로 가린다 (only 가 있으면 그 글자만)"""
    paper = _paper(page, rect)
    words = [w for w in page.get_text("words", clip=rect) if only is None or w[4] == only]
    if not words:
        return
    # 표 선: 가림 상자가 선을 지우지 않게 선 앞에서 멈춘다
    hs, vs = [], []
    for d in page.get_drawings():
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if abs(a.y - b.y) < 0.5:
                    hs.append((a.y, min(a.x, b.x), max(a.x, b.x)))
                elif abs(a.x - b.x) < 0.5:
                    vs.append((a.x, min(a.y, b.y), max(a.y, b.y)))
            elif it[0] == "re" and (it[1].height < 1.5 or it[1].width < 1.5):
                r = it[1]
                if r.height < 1.5:
                    hs.append(((r.y0 + r.y1) / 2, r.x0, r.x1))
                else:
                    vs.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
    for w in words:
        # 기울임 글자((예시)본인)는 글자 상자 밖으로 조금 삐져나와서 넉넉히 가린다
        x0, y0, x1, y1 = w[0] - 1.0, w[1] - 1.5, w[2] + 1.0, w[3] + 1.5
        my, mx = (w[1] + w[3]) / 2, (w[0] + w[2]) / 2
        for y, a, b in hs:  # 글자 아래쪽 반 ~ 가림 끝 사이의 선 (글자가 선 위에 앉아 있어도)
            if a < w[2] and b > w[0]:
                if my < y < y1:
                    y1 = y - 0.5
                if y0 < y < my:
                    y0 = y + 0.5
        for x, a, b in vs:
            if a < w[3] and b > w[1]:
                if mx < x < x1:
                    x1 = x - 0.5
                if x0 < x < mx:
                    x0 = x + 0.5
        page.draw_rect(pymupdf.Rect(x0, y0, max(x1, x0), max(y1, y0)), color=None, fill=paper, width=0)


def _paste_original(page: pymupdf.Page, src: pymupdf.Document | None, word: tuple, x: float, size: float, baseline: float) -> None:
    """옮긴 원본 글자((), 귀하 등)를 원본 글꼴 · 굵기 그대로 x 에 붙인다 (원본이 없으면 같은 크기로 다시 쓴다)"""
    r = pymupdf.Rect(word[:4])
    if src is not None:
        page.show_pdf_page(r + (x - r.x0, 0, x - r.x0, 0), src, page.number, clip=r)
    else:
        page.insert_text((x, baseline), word[4], fontname=FONT_NAME, fontsize=size, color=(0, 0, 0))


def _fill_parens(page: pymupdf.Page, rect: pymupdf.Rect, text: str, src: pymupdf.Document | None = None) -> bool:
    """"(          )" 칸에 값이 길면: 닫는 괄호를 가리고 칸 끝까지 쓴 뒤 값 바로 뒤에 ")" 를 다시 쓴다"""
    words = sorted(page.get_text("words", clip=rect), key=lambda w: w[0])
    opens = [w for w in words if w[4].startswith("(")]
    closes = [w for w in words if w[4] == ")"]
    if len(opens) != 1 or len(closes) != 1 or "\n" in text or words[0] is not opens[0] or words[-1] is not closes[0]:
        return False
    labelled = len(words) > 2  # "(전화 :    )": 괄호 안에 칸 이름이 찍혀 있다
    if labelled and (opens[0][4] == "(" or any(re.search(r"\d", w[4]) for w in words[1:-1])):
        return False
    font = _font()
    x0 = words[-2][2] + 2
    inside = closes[0][0] - x0 - 2
    if font.text_length(text, fontsize=OVERLAY_SIZES[0]) <= inside:
        if not labelled:
            return False  # 괄호 안에 제 크기로 들어간다
        baseline = closes[0][3] - (closes[0][3] - closes[0][1]) * 0.2
        page.insert_text((x0 + 1, baseline), text, fontname=FONT_NAME, fontsize=OVERLAY_SIZES[0], color=INK)
        return True
    close_w = font.text_length(")", fontsize=OVERLAY_SIZES[0])
    for size in OVERLAY_SIZES:
        w = font.text_length(text, fontsize=size)
        if x0 + w + 2 + close_w <= rect.x1 and size <= rect.height * 0.85:
            _cover_words(page, rect, only=")")
            baseline = rect.y0 + (rect.height + size * 0.7) / 2
            page.insert_text((x0, baseline), text, fontname=FONT_NAME, fontsize=size, color=INK)
            _paste_original(page, src, closes[0], x0 + w + 2, size, baseline)
            return True
    return False


def _check_mark(page: pymupdf.Page, x: float, y: float, size: float = 7.5) -> None:
    """글꼴과 상관없이 선으로 그린 체크 표시. (x, y) 는 가운데"""
    h = size / 2
    page.draw_polyline(
        [(x - h, y), (x - h * 0.25, y + h * 0.8), (x + h, y - h * 0.9)], color=INK, width=1.3,
    )


def _fill_checkbox(
    page: pymupdf.Page, rect: pymupdf.Rect, value: str, options: list[str], marks: dict | None = None,
    circles: dict | None = None,
) -> bool:
    """고른 선택지 앞 "[ ]"·□ 안에 체크 표시. 양식 준비 때 찾아 둔 자리(marks)가 있으면 그 자리,
    없으면 선택지 글자 앞 "["를 찾는다 (선택지 앞에 "["가 없는 글자 — 칸 이름 등 — 는 건너뛴다)"""
    chosen = [p.strip() for p in value.split(",") if p.strip() in options]
    if not chosen:
        return False
    if circles and all(opt in circles for opt in chosen):  # "(있음, 없음)" 처럼 낱말에 ○
        for opt in chosen:
            page.draw_oval(pymupdf.Rect(circles[opt]), color=INK, width=1.1)
        return True
    if marks and all(opt in marks for opt in chosen):
        for opt in chosen:
            _check_mark(page, *marks[opt])
        return True
    for opt in chosen:
        mark = None
        for hit in page.search_for(opt, clip=rect + (-2, -2, 2, 2)):
            area = pymupdf.Rect(hit.x0 - 28, hit.y0 - 3, hit.x0 + 1, hit.y1 + 3)
            opens = [b for b in page.search_for("[", clip=area) if b.x1 <= hit.x0 + 1]
            if not opens:
                continue
            left = max(opens, key=lambda b: b.x0)
            closes = [b for b in page.search_for("]", clip=area) if b.x0 >= left.x1 - 0.5]
            right_x = min((b.x0 for b in closes), default=hit.x0)
            # 괄호 사이가 좁으면 ("[ ]" 가 붙어 그려진 양식) 표시를 괄호 폭에 맞춰 작게
            size = min(7.5, max(4.5, (right_x - left.x1) + 3))
            mark = ((left.x1 + right_x) / 2, (hit.y0 + hit.y1) / 2, size)
            break
        if mark is None:
            return False
        _check_mark(page, mark[0], mark[1], mark[2])
    return True


_UNITS = ("년", "월", "일", "세")
_NUM_RE = re.compile(r"\d+")


def _fill_units(page: pymupdf.Page, rect: pymupdf.Rect, value: str, size: float) -> bool:
    """양식에 단위 글자가 미리 있는 칸 ("    년   월   일", "   년  월 ~   년  월", "만    세"):
    값의 숫자를 단위 글자 앞에 하나씩 맞춰 쓴다. 숫자 개수와 단위 개수가 다르면 False"""
    nums = _NUM_RE.findall(value)
    slots = sorted(
        ((hit, unit) for unit in _UNITS for hit in page.search_for(unit, clip=rect)),
        key=lambda x: (round(x[0].y0 / 4), x[0].x0),
    )
    if not nums or len(nums) != len(slots):
        return False
    font = _font()
    placed = []
    left = rect.x0
    words = page.get_text("words", clip=rect)
    for num, (slot, unit) in zip(nums, slots, strict=True):
        text = str(int(num)) if unit in ("월", "일") else num
        # 앞 단위 글자뿐 아니라 사이의 "~" 같은 글자도 피한다
        before = [w[2] for w in words if w[2] <= slot.x0 + 0.5 and abs(w[1] - slot.y0) < slot.height]
        left = max([left, *before])
        room = slot.x0 - 2 - max(left, rect.x0)
        s = size
        while font.text_length(text, fontsize=s) > room and s > 7:
            s -= 0.5
        width = font.text_length(text, fontsize=s)
        if width > room:
            return False
        placed.append((slot.x0 - 2 - width, slot.y1 - slot.height * 0.2, text, s))
        left = slot.x1
    for x, y, text, s in placed:
        page.insert_text((x, y), text, fontname=FONT_NAME, fontsize=s, color=INK)
    return True


_SUFFIX_RE = re.compile(r"^\s*(/\s*\d+(?:\.\d+)?|만\s*원|원|학점|점|명|개월|시간|회|호|층|평|㎡|kg|cm)\s*$")


def _fill_suffix(page: pymupdf.Page, rect: pymupdf.Rect, text: str, template: str) -> bool:
    """뒤에 붙는 단위만 있는 칸 ("      학점", "     / 4.5", "만원"): 값을 단위 바로 앞에 쓴다.
    단위 앞자리가 좁으면 단위 글자를 가리고 "3200만원" 처럼 값과 단위를 이어 쓴다"""
    m = _SUFFIX_RE.match(template)
    if not m or "\n" in text:
        return False
    unit = m.group(1)
    flat_unit = "".join(unit.split())
    words = sorted(page.get_text("words", clip=rect), key=lambda w: w[0])
    if not words:
        return False
    value = text.strip()
    if "".join(value.split()).endswith(flat_unit):
        value = "".join(value.split())[: -len(flat_unit)].strip() or value
    font = _font()
    start = words[0][0]
    room = start - 2 - rect.x0
    for size in OVERLAY_SIZES[:2]:
        w = font.text_length(value, fontsize=size)
        if w <= room and size <= rect.height * 0.85:
            baseline = words[0][3] - (words[0][3] - words[0][1]) * 0.2
            page.insert_text((start - 3 - w, baseline), value, fontname=FONT_NAME, fontsize=size, color=INK)
            return True
    _cover_words(page, rect)
    joined = f"{value} {unit}" if unit.startswith("/") else f"{value}{flat_unit}"
    return _fill_box(page, rect, joined)


def _paper(page: pymupdf.Page, rect: pymupdf.Rect) -> tuple[float, float, float]:
    """칸 바탕색 (칸 모서리 안쪽 한 점). 회색 칸의 안내 글자를 가릴 때 같은 색으로"""
    spot = pymupdf.Rect(rect.x0 + 0.5, rect.y0 + 0.5, rect.x0 + 2.5, rect.y0 + 2.5)
    try:
        pix = page.get_pixmap(clip=spot, alpha=False)
        r, g, b = pix.pixel(0, 0)[:3]
        return r / 255, g / 255, b / 255
    except Exception:  # 바탕색을 못 읽으면 흰색
        return 1.0, 1.0, 1.0


def _free_part(page: pymupdf.Page, rect: pymupdf.Rect) -> pymupdf.Rect:
    """칸 안에 이미 글자("(          )", "만    세")가 있으면 그 글자를 피한 가장 넓은 빈 곳"""
    words = sorted(page.get_text("words", clip=rect), key=lambda w: w[0])
    if not words:
        return rect
    # "(          )": 괄호 안
    opens = [w for w in words if w[4].endswith("(")]
    closes = [w for w in words if w[4].startswith(")")]
    if opens and closes and closes[-1][0] - opens[0][2] >= 16:
        return pymupdf.Rect(opens[0][2] + 2, rect.y0, closes[-1][0] - 2, rect.y1)
    edges = [rect.x0] + [v for w in words for v in (w[0], w[2])] + [rect.x1]
    gaps = [(edges[i + 1] - edges[i], edges[i], edges[i + 1]) for i in range(0, len(edges) - 1, 2)]
    width, x0, x1 = max(gaps)
    side = pymupdf.Rect(x0 + 2, rect.y0, x1 - 2, rect.y1) if width >= 16 else None
    # 안내 글자가 칸 아래(위)쪽 한 줄에만 있으면 ("(첨부하는 증명자료 참조)") 그 위(아래) 빈 줄이 더 넓을 수 있다
    top, bottom = min(w[1] for w in words), max(w[3] for w in words)
    bands = [pymupdf.Rect(rect.x0, rect.y0, rect.x1, top - 1), pymupdf.Rect(rect.x0, bottom + 1, rect.x1, rect.y1)]
    band = max(bands, key=lambda r: r.width * r.height if r.height >= 9 else 0)
    if band.height >= 9 and (side is None or band.width * band.height > side.width * side.height * 1.2):
        return band
    return side or rect


def _fill_box(page: pymupdf.Page, rect: pymupdf.Rect, text: str, align: str = "left", tiny: bool = True) -> bool:
    """칸에 들어가면 True. 한 줄이면 세로 가운데, 여러 줄이면 위에서부터. 글자 크기를 줄여 가며 맞춘다.
    align="right": 칸 오른쪽 끝에 붙여 쓴다 (예: "____은행" 의 은행 이름)"""
    font = _font()
    if rect.is_empty or rect.width < 4:
        return False
    # 띄어쓰기 없는 값(이름 · 전화번호 · 계좌번호)은 글자 중간에서 줄이 바뀌지 않게 한 줄로 작게 먼저
    one_line = " " not in text.strip() and "\n" not in text
    sizes = OVERLAY_SIZES
    if one_line and "-" in text.strip("-") and font.text_length(text, fontsize=7) > rect.width:
        # 좁고 높은 칸의 번호("010-1234-5678"): 아주 작게 한 줄보다 "-" 에서 두 줄로 (읽을 수 있는 크기로)
        cut = min((i for i, ch in enumerate(text) if ch == "-"), key=lambda i: abs(i - len(text) / 2))
        two = f"{text[:cut + 1]}\n{text[cut + 1:]}"
        lines = two.split("\n")
        for size in (9, 8, 7):
            if rect.height >= size * 2.3 and max(font.text_length(x, fontsize=size) for x in lines) <= rect.width:
                top = rect.y0 + (rect.height - size * 2.3) / 2
                for i, line in enumerate(lines):
                    x = rect.x1 - font.text_length(line, fontsize=size) if align == "right" else rect.x0
                    page.insert_text((x, top + size * (1.0 + 1.2 * i)), line, fontname=FONT_NAME, fontsize=size, color=INK)
                return True
    if one_line and font.text_length(text, fontsize=OVERLAY_SIZES[-1]) > rect.width:
        # 6pt 로도 한 줄에 안 들어가는 번호("010-1234-5678")는 더 작게 한 줄로 (5 · 4.5). 그래도 안 되면 줄바꿈
        small = [s for s in (5, 4.5) if font.text_length(text, fontsize=s) <= rect.width] if tiny else []
        if small:
            sizes = (*OVERLAY_SIZES, small[0])
    for size in sizes:
        if size > rect.height * 0.85 and size > OVERLAY_SIZES[-1]:
            continue  # 칸 높이보다 큰 글자는 위아래 칸으로 넘친다
        width = font.text_length(text, fontsize=size)
        if one_line and width > rect.width and any(font.text_length(text, fontsize=s) <= rect.width for s in sizes if s < size):
            continue
        if "\n" not in text and width <= rect.width:
            baseline = rect.y0 + (rect.height + size * 0.7) / 2
            x = rect.x1 - width if align == "right" else rect.x0
            page.insert_text((x, baseline), text, fontname=FONT_NAME, fontsize=size, color=INK)
            return True
        if page.insert_textbox(rect, text, fontname=FONT_NAME, fontsize=size, color=INK, lineheight=1.25) >= 0:
            return True
    return False


_BREAK_AFTER = "@./-_,"


def _wrap_tight(font: pymupdf.Font, text: str, size: float, width: float, by_char: bool = True) -> list[str] | None:
    """띄어쓰기에서 줄을 바꾸고, 한 낱말이 칸보다 길면 @ . / - 뒤에서, 그래도 길면 글자에서 바꾼다"""
    def fits(x: str) -> bool:
        return font.text_length(x, fontsize=size) <= width

    lines: list[str] = []
    for word in text.split():
        if lines and fits(f"{lines[-1]} {word}"):
            lines[-1] = f"{lines[-1]} {word}"
            continue
        if fits(word):
            lines.append(word)
            continue
        # 긴 낱말: "institution@" "example." "com" 조각으로 나눠 이어 붙인다
        parts = [x for x in re.split(r"(?<=@)", word) if x]  # 이메일은 @ 뒤에서 먼저
        if len(parts) < 2 or not all(fits(x) for x in parts):
            parts = [x for x in re.split(f"(?<=[{re.escape(_BREAK_AFTER)}])", word) if x]
        cur = ""
        for part in parts:
            if fits(cur + part):
                cur += part
                continue
            if cur:
                lines.append(cur)
                cur = ""
            if not by_char and not fits(part):
                return None
            for ch in part:  # 조각도 길면 글자에서
                if cur and not fits(cur + ch):
                    lines.append(cur)
                    cur = ""
                cur += ch
        if cur:
            lines.append(cur)
    return lines if lines and all(fits(x) for x in lines) else None


def _fill_tight(page: pymupdf.Page, rect: pymupdf.Rect, text: str, align: str = "left") -> bool:
    """낮거나 좁은 칸에 안 들어가는 값: 줄 사이를 좁혀 두세 줄로 (6~7pt). 칸 높이 안에 들어갈 때만"""
    font = _font()
    # 낱말 중간에서 끊지 않는 크기를 먼저, 그래도 안 되면 글자에서 끊는다
    for size, by_char in [(z, False) for z in (7, 6.5, 6)] + [(z, True) for z in (7, 6.5, 6)]:
        lh = size * 1.08
        lines = _wrap_tight(font, text.replace("\n", " "), size, rect.width, by_char)
        if not lines or len(lines) * lh > rect.height + 0.2:
            continue
        top = rect.y0 + (rect.height - len(lines) * lh) / 2
        for i, line in enumerate(lines):
            x = rect.x1 - font.text_length(line, fontsize=size) if align == "right" else rect.x0
            page.insert_text((x, top + lh * i + size * 0.88), line, fontname=FONT_NAME, fontsize=size, color=INK)
        return True
    return False


def _fill_past_paren(page: pymupdf.Page, rect: pymupdf.Rect, text: str, src: pymupdf.Document | None = None) -> bool:
    """"기타(      )" 처럼 괄호 안이 좁은 칸: 닫는 괄호를 가리고 그 오른쪽 빈자리까지 이어 쓴 뒤 괄호를 다시 쓴다.
    오른쪽 빈자리 = 같은 줄의 다음 글자 · 세로선 · 쪽 여백 앞까지"""
    mid = (rect.y0 + rect.y1) / 2
    words = [w for w in page.get_text("words") if w[1] < mid < w[3]]
    close = next((w for w in sorted(words, key=lambda w: w[0]) if w[4].startswith(")") and rect.x1 - 3 <= w[0] <= rect.x1 + 6), None)
    if close is None:
        return False
    limit = page.rect.x1 - 36
    for w in words:
        if w[0] > close[2] + 0.5:
            limit = min(limit, w[0] - 3)
    for d in page.get_drawings():
        for it in d["items"]:
            if it[0] == "l" and abs(it[1].x - it[2].x) < 0.5 and min(it[1].y, it[2].y) < mid < max(it[1].y, it[2].y) and it[1].x > close[2]:
                limit = min(limit, it[1].x - 2)
            elif it[0] == "re" and it[1].width < 2 and it[1].y0 < mid < it[1].y1 and it[1].x0 > close[2]:
                limit = min(limit, it[1].x0 - 2)
    font = _font()
    tail = close[4]
    for size in OVERLAY_SIZES[1:]:
        w = font.text_length(text, fontsize=size)
        tw = font.text_length(tail, fontsize=size)
        if size <= rect.height * 0.95 and rect.x0 + w + 2 + tw <= limit:
            page.draw_rect(pymupdf.Rect(close[:4]) + (-0.5, -0.5, 0.5, 0.5), color=None, fill=(1, 1, 1), width=0)
            baseline = rect.y0 + (rect.height + size * 0.7) / 2
            page.insert_text((rect.x0, baseline), text, fontname=FONT_NAME, fontsize=size, color=INK)
            _paste_original(page, src, close, rect.x0 + w + 2, size, baseline)
            return True
    return False



def _fill_line(page: pymupdf.Page, rect: pymupdf.Rect, line: str, text: str, align: str, src: pymupdf.Document) -> bool:
    """"○○ 지자체 귀하" 줄: ○○ 만 지우고 값을 쓴다. 뒤 글자는 원본 글자(글꼴 · 굵기 그대로)를 옮겨 붙인다"""
    if not line.startswith("{}"):
        return False
    fixed = line.replace("{}", " ").split()
    words = page.get_text("words", clip=rect)
    ph = [w for w in words if w[4] not in fixed]
    fx = [w for w in words if w[4] in fixed]
    if not ph or not fx or max(w[2] for w in ph) > min(w[0] for w in fx):
        return False
    ph_r = pymupdf.Rect(min(w[0] for w in ph), min(w[1] for w in ph), max(w[2] for w in ph), max(w[3] for w in ph))
    fx_r = pymupdf.Rect(min(w[0] for w in fx), min(w[1] for w in fx), max(w[2] for w in fx), max(w[3] for w in fx))
    spans = [s for b in page.get_text("dict", clip=fx_r)["blocks"] for l in b.get("lines", []) for s in l["spans"] if s["text"].strip()]
    if not spans:
        return False
    baseline, orig = spans[0]["origin"][1], spans[0]["size"]
    gap = max(fx_r.x0 - ph_r.x1, orig * 0.3)
    for size in [s for s in OVERLAY_SIZES if s <= orig + 0.5 and s >= 7]:
        w = _font().text_length(text, fontsize=size)
        if align == "right" and fx_r.x0 - gap - w >= rect.x0:
            _cover_words(page, ph_r + (-0.5, -0.5, 0.5, 0.5))
            page.insert_text((fx_r.x0 - gap - w, baseline), text, fontname=FONT_NAME, fontsize=size, color=INK)
            return True
        dx = ph_r.x0 + w + gap - fx_r.x0
        if fx_r.x1 + dx <= rect.x1:
            _cover_words(page, ph_r + (-0.5, -0.5, 0.5, 0.5))
            if dx > 0:
                _cover_words(page, fx_r + (-0.5, -0.5, 0.5, 0.5))
            page.insert_text((ph_r.x0, baseline), text, fontname=FONT_NAME, fontsize=size, color=INK)
            if dx > 0:
                page.show_pdf_page(fx_r + (dx, 0, dx, 0), src, page.number, clip=fx_r)
            return True
    return False


# ---------------- 긴 글 칸 늘리기 ----------------
# 신청 사유 · 계획 같은 서술형 칸은 글자를 7.5pt 까지만 줄이고, 그래도 안 들어가면 칸 아래 양식을 밀어 칸을 늘린다.
# 밀린 양식이 쪽 끝을 넘으면 늘린 칸 아래 부분을 다음 쪽으로 옮긴다. 늘린 칸이 한 쪽보다 길면 예전처럼 별지로
LONG_SIZES = (10, 9, 8, 7.5)
PAGE_BOTTOM = 24  # 쪽 아래 여백 (pt)
PAGE_TOP = 36  # 다음 쪽으로 옮긴 부분의 위 여백 (pt)
_PLAIN_KEYS = ("cells", "line", "template_text", "write_as", "suffix", "sign_mark", "cover")


def _is_long(spec: dict, box: dict) -> bool:
    """늘릴 수 있는 칸: 서술형 칸(신청 사유 · 계획 등)이고, 안내 글자 · 체크 · 칸칸이 같은 특별한 모양이 없다"""
    if not spec.get("essay") or any(box.get(k) for k in _PLAIN_KEYS):
        return False
    if box.get("how") not in (None, "table_slot", "table_below", "table_right"):  # 표 칸만 (줄 옆 · 체크 칸 제외)
        return False
    return pymupdf.Rect(box["rect"]).height >= 20


def _text_height(text: str, width: float, size: float) -> float:
    """insert_textbox 로 쓸 때 필요한 높이 (실제로 써 보고 남은 높이를 뺀다)"""
    scratch = pymupdf.open()
    page = scratch.new_page(width=width + 20, height=5000)
    _use_font(page)
    left = page.insert_textbox(pymupdf.Rect(0, 0, width, 5000), text, fontname=FONT_NAME, fontsize=size, lineheight=1.25)
    scratch.close()
    return 5000 - left if left >= 0 else 5000


def _long_grow(rect: pymupdf.Rect, text: str) -> float:
    """LONG_SIZES 중 가장 큰 크기로 들어가면 0, 가장 작은 크기로도 안 들어가면 늘려야 할 높이"""
    inner = rect + (BOX_INSET, BOX_INSET, -BOX_INSET, -BOX_INSET)
    for size in LONG_SIZES:
        if _text_height(text, inner.width, size) <= inner.height:
            return 0.0
    return _text_height(text, inner.width, LONG_SIZES[-1]) - inner.height + 6  # 마지막 줄 글자 아래가 테두리에 닿지 않게


def _content_bottom(page: pymupdf.Page) -> float:
    ys = [d["rect"].y1 for d in page.get_drawings()] + [b[3] for b in page.get_text("blocks")]
    return max(ys, default=0)


def _extend_cut(page: pymupdf.Page, src_page: pymupdf.Page, cut: float, y_new: float, delta: float,
                close: bool = False) -> None:
    """칸을 늘린 자리에 원본에서 그 줄을 가로지르던 세로 테두리 · 칸 배경을 이어 그린다.
    close: 아래 양식이 다음 쪽으로 넘어가면 늘린 칸 아래 테두리를 그어 닫는다"""
    xs: list[float] = []
    end = y_new + delta + (2 if close else 0)  # 닫을 때는 잘라 낸 2pt(원래 아래 테두리 자리)까지
    for d in src_page.get_drawings():
        r = d["rect"]
        if not (r.y0 < cut - 0.3 and r.y1 > cut + 0.3):
            continue
        if d.get("fill") is not None:
            page.draw_rect(pymupdf.Rect(r.x0, y_new, r.x1, end), color=None, fill=d["fill"], width=0)
        if d.get("color") is not None and r.width <= 2:
            x = (r.x0 + r.x1) / 2
            page.draw_line((x, y_new), (x, end), color=d["color"], width=d.get("width") or 0.6)
        if r.width <= 2:  # 세로 테두리 (선이든 얇은 채운 사각형이든)
            xs.append((r.x0 + r.x1) / 2)
    if close and xs:
        page.draw_line((min(xs) - 0.3, end), (max(xs) + 0.3, end), color=(0, 0, 0), width=0.6)


def _relayout(src: pymupdf.Document, grows: dict[int, list[tuple[float, float]]]):
    """grows[쪽] = [(자를 y, 늘릴 높이)] → 새 문서와 자리 옮기기 함수 move(쪽, y) → (새 쪽, 더할 y)"""
    out = pymupdf.open()
    plan: dict[int, list[tuple[float, float, int, float]]] = {}  # 쪽 → [(y0, y1, 새 쪽, 더할 y)]
    for pno in range(src.page_count):
        sp = src[pno]
        W, H = sp.rect.width, sp.rect.height
        cuts = sorted(grows.get(pno, []))
        if not cuts:
            out.insert_pdf(src, from_page=pno, to_page=pno)
            plan[pno] = [(0, H, out.page_count - 1, 0.0)]
            continue
        bottom = max(_content_bottom(sp), cuts[-1][0])
        edges = [0.0] + [c for c, _ in cuts] + [bottom]
        out.new_page(width=W, height=H)
        page_no, offset, segs = out.page_count - 1, 0.0, []
        for i in range(len(edges) - 1):
            y0, y1 = edges[i], edges[i + 1]
            overflow = False
            if i > 0:
                cut, delta = cuts[i - 1]
                overflow = y1 + offset + delta > H - PAGE_BOTTOM
                _extend_cut(out[page_no], sp, cut, cut + offset, delta, close=overflow)
                offset += delta
            if overflow:
                # 늘린 칸 아래 부분이 쪽 끝을 넘는다: 그 부분부터 다음 쪽 위에서 시작 (칸 아래 테두리는 앞 쪽에 그었다)
                y0 += 3
                out.new_page(width=W, height=H)
                page_no, offset = out.page_count - 1, PAGE_TOP - y0
            out[page_no].show_pdf_page(pymupdf.Rect(0, y0 + offset, W, y1 + offset), src, pno, clip=pymupdf.Rect(0, y0, W, y1))
            segs.append((y0, y1, page_no, offset))
        segs[-1] = (segs[-1][0], H, segs[-1][2], segs[-1][3])
        plan[pno] = segs

    def move(pno: int, y: float) -> tuple[int, float]:
        for y0, y1, new_no, off in plan[pno]:
            if y0 <= y < y1:
                return new_no, off
        return plan[pno][-1][2], plan[pno][-1][3]

    return out, move


def _moved_box(box: dict, dy: float, new_page: int) -> dict:
    """칸 자리(rect · spots · cells · marks · circles)를 dy 만큼 내린 사본"""
    def sh(v):
        if isinstance(v, (list, tuple)) and v and all(isinstance(x, (int, float)) for x in v):
            return [x + dy if i % 2 else x for i, x in enumerate(v)] if len(v) in (2, 4) else [v[0], v[1] + dy, *v[2:]]
        return v
    out = dict(box, page=new_page)
    if "rect" in box:
        out["rect"] = sh(box["rect"])
    for k in ("spots", "cells"):
        if box.get(k):
            out[k] = [sh(v) for v in box[k]]
    for k in ("marks", "circles"):
        if box.get(k):
            out[k] = {o: sh(v) for o, v in box[k].items()}
    return out


def _fill_long(page: pymupdf.Page, rect: pymupdf.Rect, text: str) -> bool:
    for size in LONG_SIZES:
        if page.insert_textbox(rect, text, fontname=FONT_NAME, fontsize=size, color=INK, lineheight=1.25) >= 0:
            return True
    return False


def render_overlay(pdf: Path | bytes, title: str, rows: list[tuple[dict, str]]) -> bytes:
    doc = pymupdf.open(stream=pdf, filetype="pdf") if isinstance(pdf, bytes) else pymupdf.open(pdf)
    # 1) 긴 글 칸: 글자를 8pt 까지 줄여도 안 들어가면 칸을 늘릴 높이를 정한다 (한 쪽을 넘게 늘려야 하면 별지)
    grows: dict[int, list[tuple[float, float]]] = {}
    grown: dict[int, float] = {}  # rows 번호 → 늘린 높이
    for i, (spec, value) in enumerate(rows):
        box, text = spec.get("box"), value.strip()
        if spec["value_source"] not in WRITABLE or not text or not box or not _is_long(spec, box):
            continue
        if not 0 <= box.get("page", -1) < doc.page_count:
            continue
        rect = pymupdf.Rect(box["rect"])
        delta = _long_grow(rect, text)
        before = sum(d for _, d in grows.get(box["page"], []))  # 같은 쪽 위에서 먼저 늘린 높이
        if 0 < delta and rect.y1 + before + delta <= doc[box["page"]].rect.height - PAGE_BOTTOM:
            grows.setdefault(box["page"], []).append((rect.y1 - 2, delta))  # 아래 테두리 바로 위에서 자른다
            grown[i] = delta
    moves = None
    if grows:
        doc, moves = _relayout(doc, grows)
        pdf = doc.tobytes()
    fonted: set[int] = set()
    leftovers: list[tuple[dict, str]] = []
    src = pymupdf.open(stream=pdf, filetype="pdf") if isinstance(pdf, bytes) else pymupdf.open(pdf)  # 옮겨 붙일 원본 글자
    for i, (spec, value) in enumerate(rows):
        text = value.strip()
        if spec["value_source"] not in WRITABLE or not text:
            continue
        box = spec.get("box")
        if not box or not 0 <= box.get("page", -1) < (src.page_count if not moves else 10**6):
            leftovers.append((spec, text))
            continue
        if moves is not None:
            r0 = pymupdf.Rect(box["rect"])
            new_no, dy = moves(box["page"], (r0.y0 + r0.y1) / 2)
            box = _moved_box(box, dy, new_no)
            if i in grown:
                box["rect"] = [box["rect"][0], box["rect"][1], box["rect"][2], box["rect"][3] + grown[i]]
        page = doc[box["page"]]
        if _is_long(spec, box):
            if page.number not in fonted:
                _use_font(page)
                fonted.add(page.number)
            inner = pymupdf.Rect(box["rect"]) + (BOX_INSET, BOX_INSET, -BOX_INSET, -BOX_INSET)
            if _fill_long(page, inner, text):
                continue
        if page.number not in fonted:
            _use_font(page)
            fonted.add(page.number)
        # 좁은 칸(괄호 안 · 짧은 표 칸)은 안쪽 여백을 줄여 값이 별지로 넘어가지 않게
        inset = BOX_INSET if pymupdf.Rect(box["rect"]).width >= NARROW_BOX else NARROW_INSET
        # 낮은 줄(높이 16pt 아래)은 위아래 여백을 줄여 글자가 너무 작아지지 않게
        inset_y = min(inset, 1.0) if pymupdf.Rect(box["rect"]).height < 16 else inset
        rect = pymupdf.Rect(box["rect"]) + (inset, inset_y, -inset, -inset_y)
        template = box.get("template_text") or ""
        if box.get("how") == "confirm":  # 유의사항 확인 열: 항목마다 모두 체크
            for x, y in box.get("spots") or []:
                _check_mark(page, x, y)
            continue
        if box.get("suffix") and text.replace(" ", "").endswith(box["suffix"]):
            text = text.replace(" ", "")[: -len(box["suffix"])] or text  # "국민은행" → 양식의 "은행" 앞에 "국민"
        if box.get("sign_mark"):  # 양식에 "(서명 또는 인)" 글자가 없으면 이름 오른쪽에 그려 둔다
            mark_w = _font().text_length(box["sign_mark"], fontsize=SIGN_SIZE)
            baseline = rect.y0 + (rect.height + SIGN_SIZE * 0.7) / 2
            page.insert_text((rect.x1 - mark_w, baseline), box["sign_mark"], fontname=FONT_NAME,
                             fontsize=SIGN_SIZE, color=(0.2, 0.2, 0.2))
            rect = pymupdf.Rect(rect.x0, rect.y0, rect.x1 - mark_w - 6, rect.y1)
        if box.get("how") == "checkbox":
            options = spec.get("options") or box.get("options") or []
            if not _fill_checkbox(page, pymupdf.Rect(box["rect"]), text, options, box.get("marks"), box.get("circles")):
                leftovers.append((spec, text))
            continue
        if box.get("write_as") and text in box["write_as"]:  # 고른 선택지를 양식에 쓰는 모양 ("① 학자금" → "①")
            text = box["write_as"][text]
        if box.get("cells") and _fill_cells(page, box["cells"], _cell_chars(spec, text) or []):
            continue
        if box.get("line"):  # "○○ 지자체(운영기관장) 귀하" → "서울특별시 강남구 지자체(…) 귀하" (뒤 글자는 원본 그대로)
            if _fill_line(page, pymupdf.Rect(box["rect"]), box["line"], text, box.get("align", "left"), src):
                continue
            text = box["line"].replace("{}", text)
            _cover_words(page, rect)
            template = ""
        elif box.get("cover"):  # 칸 안 예시 글자(000000-0000000, ○○)를 지우고 쓴다
            _cover_words(page, rect)
            template = ""
        flat = re.sub(r"\s", "", template)
        if spec.get("input_type") == "date" and flat and re.fullmatch(r"(\d{2}|\d{4})?[.\s]*", flat) and flat.count(".") >= 2:
            if any(_fill_dots(page, rect, text, size) for size in OVERLAY_SIZES):
                continue
        if spec.get("input_type") == "phone" and _PHONE_TEMPLATE.match(flat) and _fill_phone_parens(page, rect, text, OVERLAY_SIZES[1]):
            continue
        if spec.get("input_type") in ("phone", "account", "id_number") and _DASH_TEMPLATE.match(flat):
            if any(_fill_dashes(page, rect, text, size) for size in OVERLAY_SIZES[1:]):
                continue
        is_date = box.get("how") == "date_line" or (template and all(u in template for u in ("년", "월", "일")))
        if is_date and _fill_date(page, rect, text, OVERLAY_SIZES[0]):
            continue
        whole = _DATE_RE.search(text)
        if is_date and whole and all(u in template for u in ("년", "월", "일")):
            # 단위 글자 앞이 좁아 숫자가 항목 칸으로 넘친다: 안내 글자를 가리고 "2004년 2월 1일" 로 쓴다
            _cover_words(page, rect)
            if _fill_box(page, rect, f"{whole.group(1)}년 {int(whole.group(2))}월 {int(whole.group(3))}일"):
                continue
        if "(" in template and ")" in template and _fill_parens(page, rect, text, src):
            continue
        if template and _fill_suffix(page, rect, text, template):
            continue
        if (is_date or any(u in template for u in _UNITS)) and _fill_units(page, rect, text, OVERLAY_SIZES[0]):
            continue
        if any(u in template for u in _UNITS) and not _NUM_RE.sub("", template).strip(" 년월일세만~-.()/"):
            # 단위 글자 자리에 숫자가 안 들어가면 ("2020.03 ~ 2023.02" 인데 칸이 좁다): 안내 글자를 가리고 값만 쓴다
            _cover_words(page, rect)
            template = ""
        if template:  # 안내 글자를 덮지 않게 빈 곳에
            rect = _free_part(page, rect)
        align = box.get("align", "left")
        whole_box = pymupdf.Rect(box["rect"]) + (0.6, 0, -0.6, 0)  # 줄여 쓸 때는 칸 끝까지
        if not (_fill_box(page, rect, text, align, tiny=False) or _fill_past_paren(page, rect, text, src)
                or _fill_tight(page, whole_box if not template else rect, text, align) or _fill_box(page, rect, text, align)):
            _fill_box(page, rect, SEE_ATTACHMENT)
            leftovers.append((spec, text))
    if leftovers:
        _draw_table(doc, f"{title} (별지)", leftovers, ATTACHMENT_FOOTER)
    return _to_bytes(doc)


# ---------------- DOCX ----------------


def _korean_font(run, name: str = "맑은 고딕") -> None:
    run.font.name = name
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), name)


def render_docx(title: str, rows: list[tuple[dict, str]]) -> bytes:
    d = DocxDocument()
    head = d.add_paragraph()
    head.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = head.add_run(title)
    run.bold = True
    run.font.size = Pt(17)
    _korean_font(run)

    section = object()
    table = None
    for spec, value in rows:
        if spec.get("section") != section:
            section = spec.get("section")
            if section:
                p = d.add_paragraph()
                r = p.add_run(section)
                r.bold = True
                r.font.size = Pt(12)
                _korean_font(r)
            else:
                d.add_paragraph()  # 묶음이 끝나고 묶음 없는 칸: 앞 표와 떼어 놓는다
            table = None
        if table is None:
            table = d.add_table(rows=0, cols=2)
            table.style = "Table Grid"
        shown, gray = _display(spec, value)
        cells = table.add_row().cells
        for cell, text, is_gray, bold in ((cells[0], spec["label"], False, True), (cells[1], shown, gray, False)):
            cell.paragraphs[0].text = ""
            for i, line in enumerate(text.split("\n")):
                para = cell.paragraphs[0] if i == 0 else cell.add_paragraph()
                r = para.add_run(line)
                r.bold = bold
                r.font.size = Pt(10.5)
                _korean_font(r)
                if is_gray:
                    r.font.color.rgb = RGBColor(0x73, 0x73, 0x73)

    foot = d.add_paragraph()
    r = foot.add_run(FOOTER)
    r.font.size = Pt(8)
    r.font.color.rgb = RGBColor(0x73, 0x73, 0x73)
    _korean_font(r)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
