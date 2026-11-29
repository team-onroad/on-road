"""대화로 채우기에서 서류에 대한 질문 · 다른 칸 이야기.

- mentioned: 말 속에 나온 이 서류의 칸 (지금 칸이 아니어도). 반복 묶음은 "부양의무자 성명" 처럼 묶음 이름으로
- context: AI 에 넘길 이 서류 정보 (칸 이름 · 묶음 · 필수 여부 · 안내 · 예시 · 선택지 · 적었는지 · 양식 유의사항).
  적은 값은 고르는 칸 값만 넣는다 (이름 · 주소 · 번호 같은 개인정보는 보내지 않는다)
- compose: AI 를 못 쓸 때(목 · 오류 · 근거 없는 답) 양식 정보만으로 만드는 답
- grounded: AI 답의 '따옴표 속 말'이 양식 정보에 있는지 (없는 칸 · 기준을 지어내면 버린다)
"""
from __future__ import annotations

import re

from app import ai_content
from app.services import doc_groups
from app.services import writer as w

_STRIP = re.compile(r"[\s:*·.,()（）\[\]{}'\"!?~\-_/]")
_GENERIC = {"성명", "이름", "주소", "전화번호", "연락처", "관계", "생년월일", "직업", "비고", "휴대전화", "휴대전화번호"}
ALWAYS_OK = {"해당 없음", "해당없음", "나중에", "네", "예", "아니요", "아니오", "확인", "좋아", "모두 확인했어요"}
FIELDS_MAX = 80


def flat(text: str) -> str:
    return _STRIP.sub("", text or "")


def _name(spec: dict) -> str:
    from app.services.interview import display_name

    return display_name(spec)


def _names(spec: dict) -> list[str]:
    """칸을 부르는 이름들: 쉬운 이름, 양식 이름, 괄호 뺀 양식 이름 ("소속(학교·학년)" → "소속")"""
    out = [_name(spec), spec["label"].replace("*", "").strip().rstrip(":"), re.sub(r"\(.*?\)", "", spec["label"]).strip().rstrip(":")]
    return [n for i, n in enumerate(out) if n and len(flat(n)) >= 2 and n not in out[:i]]


def _base_flat(base: str) -> str:
    return flat(re.sub(r"\(.*?\)", "", base))


def mentioned(message: str, specs: dict, rows: list, current: str | None,
              hidden: set[str] = frozenset()) -> tuple[str | None, str | None]:
    """(칸 아이디, 묶음 이름). 칸을 못 찾고 묶음만 말했으면 (그 묶음 첫 칸, 묶음 이름)"""
    msg = flat(message)
    gs = doc_groups.groups(specs)
    hidden_ids = set(hidden)
    by_row = {r.field_id: r for r in rows}

    def visible(fid: str) -> bool:
        return fid not in hidden_ids

    # 묶음 이름이 나오면 그 묶음 안에서
    for base, g in sorted(gs.items(), key=lambda kv: -len(_base_flat(kv[0]))):
        bf = _base_flat(base)
        if len(bf) < 2 or bf not in msg:
            continue
        n = re.search(re.escape(bf) + r"(\d+)", msg)
        k = g.first + int(n.group(1)) - 1 if n and (g.first + int(n.group(1)) - 1) in g.rows else None
        order = [k] if k else sorted(g.rows)
        names = sorted({flat(_name(specs[f])) for f in g.rows[g.first]}, key=len, reverse=True)
        hit_name = next((nm for nm in names if len(nm) >= 2 and nm in msg.replace(bf, "", 1)), None)
        if hit_name:
            for kk in order:
                for fid in g.rows[kk]:
                    if flat(_name(specs[fid])) == hit_name and visible(fid):
                        return fid, None
        return g.rows[k or g.first][0], base  # 묶음 전체를 물었다
    # 묶음이 아닌 칸: 칸 이름이 말에 들어 있으면 (긴 이름 먼저). 흔한 이름이 여러 칸이면 지금 칸 · 첫 칸
    cands = []
    for fid, spec in specs.items():
        if doc_groups.row_number(spec, gs) is not None:
            continue
        for nm in {flat(n) for n in _names(spec)}:
            if nm in msg:
                cands.append((len(nm), fid, nm))
    if not cands:
        return None, None
    cands.sort(key=lambda c: -c[0])
    best = cands[0][2]
    same = [c[1] for c in cands if c[2] == best]
    if current in same:
        return current, None
    if best in _GENERIC and len(same) > 1:
        return same[0], None
    return same[0], None


def _state_word(row, spec, hidden: set[str]) -> str:
    if row.field_id in hidden:
        return "안 씀"
    value = w._value(row.segments).strip()
    if not w._writable(spec):
        return "출력 후 직접"
    if row.is_completed and not value:
        return "비워 둠"
    if value and w.is_auto(row, spec):
        return "자동 입력"
    return "적음" if row.is_completed else ("채우는 중" if value else "빈칸")


def context(doc, rows: list, specs: dict, target: str, current: str | None, group: str | None = None) -> dict:
    gs = doc_groups.groups(specs)
    hidden = doc_groups.hidden(doc)
    counts = doc_groups.counts(doc)
    fields, seen_rows = [], set()
    req_total = req_done = 0
    left = []
    for r in rows:
        spec = specs.get(r.field_id)
        if spec is None or spec.get("value_source") == "office":
            continue
        where = doc_groups.row_number(spec, gs)
        if w._writable(spec) and spec.get("required") is True and r.field_id not in hidden:
            req_total += 1
            if r.is_completed:
                req_done += 1
            else:
                left.append(_label(spec, where))
        if where is not None and where[1] != 1:
            continue  # 반복 묶음은 첫 줄만 (몇 줄까지 있는지는 groups 에)
        if where is not None:
            seen_rows.add(where[0])
        item = {"id": r.field_id, "name": _name(spec), "section": where[0] if where else (spec.get("section") or None),
                "required": spec.get("required") is True, "state": _state_word(r, spec, hidden)}
        if spec.get("options"):
            item["options"] = spec["options"][:12]
            if r.is_completed and w._value(r.segments).strip():
                item["value"] = w._value(r.segments).strip()[:40]  # 고르는 칸 값만
        fields.append(item)
    tspec = specs[target]
    twhere = doc_groups.row_number(tspec, gs)
    notes = []
    if doc.source_type == "policy_form":
        form = ai_content.load_form(w.form_id_of(doc))
        notes = list(form.notes) if form is not None else []
    else:
        notes = upload_notes(doc)
    return {
        "title": doc.title,
        "notes": notes[:8],
        "fields": fields[:FIELDS_MAX],
        "groups": [{"name": g.base, "max": g.max - g.first + 1, "count": counts.get(g.base, g.max - g.first + 1)}
                   for g in gs.values()],
        "target": {
            "id": target, "name": _name(tspec), "section": twhere[0] if twhere else tspec.get("section"),
            "row": twhere[1] if twhere else None, "guide": " ".join((tspec.get("guide") or "").replace("**", "").split()),
            "example": tspec.get("example"), "options": tspec.get("options"), "required": tspec.get("required") is True,
            "handwrite": not w._writable(tspec), "essay": bool(tspec.get("essay")), "outline": tspec.get("outline"),
            "input_type": tspec.get("input_type"), "notes": notes_for(notes, tspec),
            "names": [flat(n) for n in _names(tspec)],
        },
        "is_current": target == current,
        "group": None if group is None or group not in gs else {
            "name": group, "max": gs[group].max - gs[group].first + 1,
            "fields": [_name(specs[f]) + ("(출력 후 직접)" if not w._writable(specs[f]) else "")
                       for f in gs[group].rows[gs[group].first]],
            "required": any(specs[f].get("required") is True for f in gs[group].rows[gs[group].first]),
        },
        "progress": {"required_total": req_total, "required_done": req_done, "required_left": left[:8]},
        "handwrite": sorted({_name(s) for s in specs.values() if s.get("value_source") == "handwrite"})[:6],
        "policy": _policy_facts(doc),
    }


def upload_notes(doc) -> list[str]:
    """올린 양식의 '※ …' 안내 글 (바탕 PDF 글자에서). '※ 기관 기재' 같은 칸 안 짧은 표시는 뺀다"""
    pdf = w.original_pdf(doc) if getattr(doc, "source_type", None) == "upload" else None
    if not pdf:
        return []
    import pymupdf

    out: list[str] = []
    try:
        with pymupdf.open(stream=pdf, filetype="pdf") as d:
            for page in d:
                for b in page.get_text("blocks"):
                    t = " ".join(str(b[4]).split())
                    if t.startswith("※") and len(flat(t)) >= 12 and t[1:].strip() not in out:
                        out.append(t[1:].strip())
    except Exception:  # noqa: BLE001 - 안내 글은 없어도 답은 한다
        return []
    return out


def notes_for(notes: list[str], spec: dict) -> list[str]:
    """이 칸 이야기인 안내: '제출 서류: …' 처럼 칸 이름으로 시작하는 안내"""
    names = {flat(n) for n in _names(spec)}
    return [n for n in notes if any(x and flat(n.split(":", 1)[0]) == x for x in names)]


# 양식 안내에 자주 나오는 서류: 무엇인지 · 어디서 떼는지 (기관마다 다른 기준은 넣지 않는다)
PAPERS = (
    ("재학증명서", "지금 학교에 다니고 있다는 증명서예요. 학교 포털이나 학교 증명서 발급기에서 떼요."),
    ("성적증명서", "학기별 성적이 적힌 증명서예요. 학교 포털이나 학교 증명서 발급기에서 떼요."),
    ("가족관계증명서", "가족 관계가 적힌 증명서예요. 정부24나 대법원 전자가족관계등록시스템에서 떼요."),
    ("주민등록등본", "같이 사는 세대원이 적힌 서류예요. 정부24에서 떼요."),
    ("소득분위", "한국장학재단이 정한 학자금 지원구간(소득분위) 확인서예요. 한국장학재단 홈페이지에서 떼요."),
    ("통장사본", "통장 앞면(은행, 계좌번호, 예금주) 사본이에요. 은행 앱에서 받거나 통장을 복사해요."),
    ("증빙", "적은 활동이나 수상을 확인할 수 있는 확인서나 상장 사본이에요."),
)


def paper_lines(note: str) -> list[str]:
    """'제출 서류: A, B(본인 명의), C' → 서류마다 한 줄 (아는 서류는 설명을 붙인다)"""
    body = note.split(":", 1)[1] if ":" in note else note
    items = [x.strip() for x in re.split(r",(?![^()]*\))", body) if x.strip()]
    lines = []
    for it in items[:10]:
        desc = next((d for k, d in PAPERS if k in flat(it)), None)
        lines.append(f"- {_b(it)}" + (f": {desc}" if desc else ""))
    return lines


def _label(spec: dict, where) -> str:
    return f"{where[0]} {where[1]} {_name(spec)}" if where else _name(spec)


_DOC_WORDS = ("다채워", "다써", "다적", "필수", "꼭써", "꼭적", "꼭채", "몇개", "얼마나남", "남은칸", "뭐가남", "빠진", "안쓴", "안적")
_SUBMIT_WORDS = ("제출", "어디로", "어디에내", "어디서내", "주의", "유의", "조심", "언제까지", "마감", "같이내", "첨부", "서명", "도장",
                 "출력", "인쇄", "직접써")
# 이 서류가 쓰이는 정책 이야기 (얼마 · 누가 · 언제 · 어디 · 같이 낼 서류)
_POLICY_WORDS = ("얼마", "금액", "지원금", "받을수", "받나", "받아", "지원내용", "누가", "대상", "자격", "기간", "언제부터", "언제받",
                 "문의", "전화", "어디서신청", "어디에신청", "온라인", "방문", "준비할서류", "필요한서류", "같이낼", "서류뭐", "뭘내")
# 이 서류 이야기인지 (칸 이름이 없어도)
DOC_TALK = ("서류", "양식", "신청서", "동의서", "계획서", "확인서", "칸", "항목", "적어", "적는", "적을", "써야", "쓰는", "쓸", "작성",
            "예시", "설명", "뜻", "무슨말", "뭐라고", "뭐써", "뭘써", "모르겠")


_OVERVIEW_WORDS = ("작성방법", "쓰는방법", "어떻게써", "어떻게작성", "어떻게채", "전체", "순서", "무슨서류", "어떤서류", "이서류뭐", "뭐하는서류",
                   "처음부터", "어디부터")


def kind(question: str) -> str:
    q = flat(question)
    if any(x in q for x in _OVERVIEW_WORDS):
        return "overview"
    if any(x in q for x in _DOC_WORDS):
        return "progress"
    if any(x in q for x in _SUBMIT_WORDS):
        return "submit"
    if any(x in q for x in _POLICY_WORDS):
        return "policy"
    return "field"


def related(message: str, doc, specs: dict, rows: list, current: str | None, hidden: set[str]) -> bool:
    """지금 열어 둔 서류(또는 그 서류의 정책)에 관한 말인지: 칸 · 묶음 이름, 서류 낱말, 서류 · 정책 이름이 들어 있으면"""
    q = flat(message)
    if any(x in q for x in DOC_TALK) or kind(message) != "field":
        return True
    if mentioned(message, specs, rows, current, hidden)[0] is not None:
        return True
    title = flat(re.sub(r"\(.*?\)", "", doc.title or ""))
    if title and (title in q or any(len(w) >= 3 and w in q for w in re.split(r"[\s·]+", doc.title or ""))):
        return True
    pol = policy_of(doc)
    return bool(pol and flat(pol.name)[:6] and flat(pol.name)[:6] in q)


def _b(text: str) -> str:
    """중요한 낱말 굵게 (앱 말풍선이 **…** 를 굵게 보여 준다)"""
    return f"**{text}**"


def policy_of(doc):
    """이 서류의 정책 (정책 양식으로 만든 서류만)"""
    if not getattr(doc, "policy_id", None):
        return None
    from sqlalchemy.orm import object_session

    from db.models import Policy

    db = object_session(doc)
    return db.get(Policy, doc.policy_id) if db is not None else None


def _policy_facts(doc) -> dict | None:
    pol = policy_of(doc)
    if pol is None:
        return None
    docs = [d.get("name") for d in (pol.required_docs or []) if isinstance(d, dict) and d.get("name")]
    return {
        "name": pol.name, "agency": pol.agency, "contact": pol.contact,
        "target": " ".join((pol.target_description or "").split())[:400],
        "support": " ".join((pol.support_content or "").split())[:400],
        "amount": pol.support_amount, "period": pol.support_period,
        "apply_method": " ".join((pol.apply_method or "").split())[:400],
        "required_docs": docs[:12], "apply_url": pol.apply_url,
    }


def compose(question: str, ctx: dict) -> dict:
    """양식 · 정책 정보만으로 답한다 (AI 없이). 줄마다 하나씩, 중요한 낱말은 굵게, 예시는 '예:' 줄로"""
    k = kind(question)
    if k == "submit" and any(len(n) >= 2 and n in flat(question) for n in ctx["target"].get("names") or []):
        k = "field"  # '제출 서류' 칸을 물었으면 그 칸 이야기 (양식 아래 안내까지)
    if k == "policy" and (not ctx["is_current"] or flat(ctx["target"]["name"]) in flat(question)):
        k = "field"  # 칸 이름을 말했으면 그 칸 이야기 ('전화번호' 칸 ≠ 정책 문의 전화)
    p = ctx["progress"]
    if k == "progress":
        lines = [f"필수 칸 {_b(str(p['required_total']) + '개')} 중 {_b(str(p['required_done']) + '개')}를 적었어요."]
        if p["required_left"]:
            left = p["required_left"]
            lines.append("남은 필수 칸: " + ", ".join(f"'{x}'" for x in left[:5]) + (f" 외 {len(left) - 5}개" if len(left) > 5 else ""))
        lines.append(f"{_b('필수가 아닌 칸')}은 해당 없으면 '해당 없음'이라고 하면 비워 둬요.")
        if ctx["handwrite"]:
            lines.append(f"{_b('주민등록번호 · 서명')} 칸은 출력한 뒤 직접 써요." if len(ctx["handwrite"]) > 3
                         else ", ".join(ctx["handwrite"]) + f" 칸은 {_b('출력한 뒤 직접')} 써요.")
        return {"answer": "\n".join(lines), "value": None}
    pol = ctx.get("policy")
    if k == "overview":
        sections = []
        for f in ctx["fields"]:
            sec = f.get("section")
            if sec and sec not in sections:
                sections.append(sec)
        from app.services.interview import _josa

        lines = [f"{_b(ctx['title'])}" + (f"{_josa(ctx['title'], '은', '는')} {_b(pol['name'])} 신청에 쓰는 서류예요." if pol
                                          else f"{_josa(ctx['title'], '이에요', '예요')}.")]
        if sections:
            lines.append(f"{_b('적는 순서')}: " + " → ".join(sections[:6]) + (" …" if len(sections) > 6 else ""))
        lines.append(f"{_b('필수 칸')} {p['required_total']}개 중 {p['required_done']}개를 적었어요.")
        lines.append("제가 묻는 칸부터 하나씩 답하면 돼요. 모르는 칸은 '이 칸 뭐 써?'라고 물어보세요.")
        if ctx["handwrite"]:
            lines.append(f"주민등록번호 · 서명 같은 칸은 {_b('출력한 뒤 직접')} 써요.")
        return {"answer": "\n".join(lines), "value": None}
    if k == "submit":
        lines = []
        if ctx["notes"]:
            lines.append("이 양식에 적힌 안내예요.")
            lines += [f"- {n}" for n in ctx["notes"][:5]]
        if pol and pol.get("apply_method"):
            lines.append(f"{_b('신청 방법')}: {pol['apply_method']}")
        if ctx["handwrite"]:
            lines.append(f"{_b('출력한 뒤 직접')} 쓰는 칸: " + ", ".join(ctx["handwrite"][:5]))
        if not lines:
            lines = ["제출처나 주의사항은 이 양식에 적혀 있지 않아요.", "체크리스트의 신청 방법을 확인해 주세요."]
        return {"answer": "\n".join(lines), "value": None}
    if k == "policy" and pol:
        lines = [f"{_b(pol['name'])} 기준이에요."]
        if pol.get("amount"):
            lines.append(f"{_b('지원 금액')}: {pol['amount']}")
        elif pol.get("support"):
            lines.append(f"{_b('지원 내용')}: {pol['support']}")
        if pol.get("period"):
            lines.append(f"{_b('지원 기간')}: {pol['period']}")
        if pol.get("target"):
            lines.append(f"{_b('대상')}: {pol['target']}")
        if pol.get("apply_method"):
            lines.append(f"{_b('신청')}: {pol['apply_method']}")
        if pol.get("required_docs"):
            lines.append(f"{_b('같이 낼 서류')}: " + ", ".join(pol["required_docs"][:6]))
        if pol.get("contact"):
            lines.append(f"{_b('문의')}: {pol['contact']}")
        return {"answer": "\n".join(lines), "value": None}
    t = ctx["target"]
    if ctx.get("group"):
        g = ctx["group"]
        from app.services.interview import _josa

        last = g["fields"][-1].replace("(출력 후 직접)", "")
        lines = [f"'{g['name']}'{_josa(g['name'], '은', '는')} 한 줄에 {', '.join(g['fields'])}{_josa(last, '을', '를')} 적는 묶음이에요.",
                 f"이 서류에는 {_b(str(g['max']) + '줄')}까지 있어요. 몇 줄을 쓸지는 칸별로 보기에서 바꿀 수 있어요."]
        if not g["required"]:
            lines.append(f"{_b('필수가 아니라서')} 해당 없으면 '없어요'라고 하면 비워 둬요.")
        return {"answer": "\n".join(lines), "value": None}
    where = f"'{t['section']}'의 " if t.get("section") and t["section"] != t["name"] else ""
    lines = [f"{where}'{t['name']}' 칸이에요."]
    if t["guide"]:
        lines.append(t["guide"] if t["guide"].endswith((".", "요")) else t["guide"] + ".")
    if t["handwrite"]:
        lines.append(f"이 칸은 앱에 적지 않고 {_b('출력한 뒤 직접')} 써요.")
    if t.get("options"):
        lines.append(f"{_b('고를 수 있는 것')}: " + ", ".join(t["options"][:8]))
    if t.get("example") and "(예" not in (t["guide"] or ""):
        lines.append(f"예: {t['example']}")
    if t.get("outline") and t.get("essay"):
        lines.append(f"{_b('순서')}: " + " → ".join(t["outline"]))
    for n in (t.get("notes") or [])[:2]:
        lines.append("양식 아래 안내에 적힌 서류예요." if ":" in n else f"양식 안내: {n}")
        lines += paper_lines(n) if ":" in n else []
    group = next((g for g in ctx["groups"] if g["name"] == t.get("section")), None)
    if group:
        lines.append(f"이 서류에는 {group['max']}줄까지 있고, 지금 {group['count']}줄을 써요.")
    if not t["handwrite"]:
        lines.append(f"{_b('필수')} 칸이에요." if t["required"]
                     else f"{_b('선택')} 칸이라 해당 없으면 '해당 없음'이라고 하면 비워 둬요.")
    return {"answer": "\n".join(lines), "value": None}


def grounded(answer: str, ctx: dict, question: str) -> bool:
    """답 속 '따옴표 말'이 모두 양식 정보 · 질문 · 정해진 말 안에 있는지"""
    blob = flat(" ".join([
        ctx["title"], question, " ".join(ctx["notes"]),
        " ".join(f"{f['name']} {f.get('section') or ''} {' '.join(f.get('options') or [])} {f.get('value') or ''}"
                 for f in ctx["fields"]),
        " ".join(g["name"] for g in ctx["groups"]),
        " ".join(str(v) for v in ctx["target"].values() if isinstance(v, str)),
        " ".join(ctx["target"].get("options") or []), " ".join(ctx["target"].get("outline") or []),
        " ".join(ctx["target"].get("notes") or []),
        " ".join(ctx["progress"]["required_left"]), " ".join(ctx["handwrite"]),
        " ".join(str(v) for v in (ctx.get("policy") or {}).values() if isinstance(v, str)),
        " ".join((ctx.get("policy") or {}).get("required_docs") or []),
    ]))
    for q in re.findall(r"'([^'\n]{1,40})'", answer or ""):
        if q in ALWAYS_OK or flat(q) in {flat(x) for x in ALWAYS_OK}:
            continue
        if flat(q) and flat(q) not in blob:
            return False
    return True


# ---------------- 다른 칸에 바로 적기: "주소는 서울시 … 로 적어 줘"

_TAIL = re.compile(r"\s*(?:(?:으로|로|이라고|라고)\s*)?(?:적어|써|넣어|채워|입력해|해)\s*(?:줘|주세요|줄래|주라|요)?\s*[.!~]*$")


def directed(message: str, specs: dict, rows: list, current: str | None, hidden: set[str]) -> tuple[str, str] | None:
    """말이 '칸 이름 + 은/는/에 + 값' 꼴이면 (칸 아이디, 값). 지금 칸 · 긴 글 · 직접 쓰는 칸 · 안 쓰는 줄은 빼고"""
    text = message.strip()
    if "?" in text or len(text) > 120:
        return None
    gs = doc_groups.groups(specs)
    best = None
    for r in rows:
        spec = specs.get(r.field_id)
        if spec is None or r.field_id == current or r.field_id in hidden or not w._writable(spec) or spec.get("essay"):
            continue
        where = doc_groups.row_number(spec, gs)
        names = _names(spec)
        if where:  # 묶음 칸은 "가족사항 2 성명" · "부양의무자 성명"(첫 줄)처럼 묶음 이름과 함께만
            base = re.sub(r"\(.*?\)", "", where[0]).strip()
            names = [f"{base} {where[1]} {_name(spec)}", f"{base}{where[1]} {_name(spec)}"]
            if where[1] == 1:
                names.append(f"{base} {_name(spec)}")
        elif _name(spec).replace(" ", "") in _GENERIC and sum(
                1 for s in specs.values() if _name(s).replace(" ", "") == _name(spec).replace(" ", "")) > 1:
            continue  # 흔한 이름이 여러 칸에 있으면 어느 칸인지 모른다
        for nm in names:
            m = re.match(rf"^\s*{re.escape(nm)}\s*(?:칸)?\s*(?:은|는|에는|에|이|가|:)\s+(.+)$", text)
            if m and (best is None or len(nm) > best[2]):
                best = (r.field_id, m.group(1), len(nm))
    if best is None:
        return None
    value = _TAIL.sub("", best[1]).strip().strip("'\"")
    return (best[0], value) if value else None
