"""반복 묶음 (가족사항 1 · 2 · 3, 부양의무자, 급여계좌, 동의자 …): 실제 인원 · 개수만큼만 칸을 쓴다.

- 묶음: 칸의 section 이 "가족사항 1" 처럼 숫자로 끝나고, 같은 이름에 번호가 둘 이상 있는 것
- 인원(count)은 서류마다 doc.interview["groups"] 에 둔다. 정하지 않았으면 서류를 열 때 기본값으로 정한다
  (이미 적은 줄 수, 반드시 쓰는 줄 수, 설정의 가족 수 중 큰 것. 양식 줄 수를 넘지 않는다)
- 인원보다 뒤 줄은 빈칸으로 완료해 두고(PDF 에서도 빈칸) 화면 · 대화에서 묻지 않는다.
  줄인 줄에 적었던 값은 되돌리기(previous_segments)에 남기고, 다시 늘리면 돌려놓는다
- 가족 묶음은 설정의 가족(자녀 · 동생)으로 관계 · 생년월일 · 성별 · 이름을 빈 칸에만 채운다
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from app.services import writer as w
from db.models import Document, DocumentField, User

_REPEAT_RE = re.compile(r"^(.*?)\s*(\d+)$")
FAMILY_WORDS = ("가족", "가구원")
_REL_WORDS = {"child": "자녀", "sibling": "동생"}
_GENDER_WORDS = {"male": "남", "female": "여"}


@dataclass
class Group:
    base: str
    max: int
    min: int
    first: int
    rows: dict[int, list[str]] = field(default_factory=dict)  # 번호 → 칸 아이디들


def where(spec: dict) -> tuple[str, int] | None:
    m = _REPEAT_RE.match((spec.get("section") or "").strip())
    if not m or not m.group(1).strip():
        return None
    return m.group(1).strip(), int(m.group(2))


def groups(specs: dict[str, dict]) -> dict[str, Group]:
    found: dict[str, Group] = {}
    for fid, spec in specs.items():
        hit = where(spec)
        if hit is None:
            continue
        base, k = hit
        g = found.setdefault(base, Group(base, 0, 0, k))
        g.rows.setdefault(k, []).append(fid)
    out = {}
    for base, g in found.items():
        if len(g.rows) < 2:
            continue
        g.max = max(g.rows)
        g.first = min(g.rows)
        # 반드시 쓰는 줄: 필수 칸 · 내 정보 칸이 있는 줄 (동의자 1 = 본인)
        must = [k for k, ids in g.rows.items()
                if any(specs[i].get("required") is True or specs[i].get("value_source") == "profile" for i in ids)]
        g.min = max(must, default=g.first - 1) - g.first + 1
        out[base] = g
    return out


def is_family(base: str) -> bool:
    return any(x in base for x in FAMILY_WORDS)


def _state(doc: Document) -> dict:
    s = dict(doc.interview or {})
    s.setdefault("groups", {})
    s.setdefault("group_hidden", [])
    s.setdefault("groups_asked", [])
    return s


def counts(doc: Document) -> dict[str, int]:
    return dict((doc.interview or {}).get("groups") or {})


def info(doc: Document) -> list[dict]:
    """앱에 보낼 묶음 정보: [{name, max, min, count, family, asked}] (양식 순서)"""
    specs = w._specs(doc)
    gs = groups(specs)
    st = _state(doc)
    order = [where(s)[0] for s in doc.spec if where(s) and where(s)[0] in gs]
    seen, out = set(), []
    for base in order:
        if base in seen:
            continue
        seen.add(base)
        g = gs[base]
        out.append({"name": base, "max": g.max - g.first + 1, "min": g.min,
                    "count": int(st["groups"].get(base, g.max - g.first + 1)), "family": is_family(base),
                    "asked": base in st["groups_asked"]})
    return out


def row_number(spec: dict, gs: dict[str, Group]) -> tuple[str, int] | None:
    """묶음 칸이면 (묶음 이름, 1부터 센 줄 번호)"""
    hit = where(spec)
    if hit is None or hit[0] not in gs:
        return None
    return hit[0], hit[1] - gs[hit[0]].first + 1


def _filled_rows(g: Group, rows: dict[str, DocumentField]) -> int:
    n = 0
    for k, ids in g.rows.items():
        if any(w._value(rows[i].segments).strip() and not all(s.get("source") == "profile" for s in rows[i].segments)
               for i in ids if i in rows):
            n = max(n, k - g.first + 1)
    return n


def ensure(db: Session, user: User | None, doc: Document) -> bool:
    """정하지 않은 묶음의 인원을 기본값으로 정한다 (서류를 열 때). 바뀌었으면 True (커밋은 부르는 쪽)"""
    if doc.status == "exported":
        return False
    specs = w._specs(doc)
    gs = groups(specs)
    if not gs:
        return False
    st = _state(doc)
    rows = {r.field_id: r for r in w._rows(db, doc)}
    changed = False
    family = list(getattr(user, "family", None) or []) if user is not None else []
    for base, g in gs.items():
        if base in st["groups"]:
            continue
        size = g.max - g.first + 1
        want = max(g.min, _filled_rows(g, rows), len(family) if is_family(base) else 0, 1)
        if _filled_rows(g, rows) > 0 and base not in st["groups_asked"]:
            st["groups_asked"].append(base)  # 이미 적어 둔 서류는 인원을 다시 묻지 않는다
        _apply(db, doc, st, g, rows, specs, min(want, size), user)
        changed = True
    if changed:
        doc.interview = st
    return changed


def set_count(db: Session, user: User | None, doc: Document, base: str, count: int, *, asked: bool = True) -> int:
    """묶음 인원을 바꾼다. 양식 줄 수 · 반드시 쓰는 줄 수 안으로 맞춘 값을 돌려준다"""
    specs = w._specs(doc)
    gs = groups(specs)
    g = gs.get(base)
    if g is None:
        raise KeyError(base)
    st = _state(doc)
    rows = {r.field_id: r for r in w._rows(db, doc)}
    n = max(g.min, min(count, g.max - g.first + 1))
    _apply(db, doc, st, g, rows, specs, n, user)
    if asked and base not in st["groups_asked"]:
        st["groups_asked"].append(base)
    doc.interview = st
    return n


def _apply(db, doc, st, g: Group, rows, specs, n: int, user) -> None:
    st["groups"][g.base] = n
    hidden = set(st["group_hidden"])
    for k, ids in g.rows.items():
        keep = k - g.first + 1 <= n
        for fid in ids:
            r = rows.get(fid)
            if r is None or not w._writable(specs[fid]):
                continue
            if not keep:
                if fid in hidden:
                    continue
                if w._value(r.segments).strip():
                    r.previous_segments = r.segments
                r.segments = []
                r.is_completed = True
                r.completed_at = func.now()
                r.updated_at = func.now()
                hidden.add(fid)
            elif fid in hidden:
                hidden.discard(fid)
                if r.previous_segments and not w._value(r.segments).strip():
                    r.segments = r.previous_segments
                    r.previous_segments = None
                r.is_completed = False
                r.completed_at = None
                r.updated_at = func.now()
    st["group_hidden"] = sorted(hidden)
    if is_family(g.base) and user is not None:
        _fill_family(g, rows, specs, n, list(getattr(user, "family", None) or []))


def _fill_family(g: Group, rows, specs, n: int, family: list) -> None:
    """설정의 가족을 앞 줄부터 빈 칸에만 채운다 (본인 줄 = 내 정보 칸이 있는 줄은 건너뛴다)"""
    targets = [k for k in sorted(g.rows) if k - g.first + 1 <= n
               and not any(specs[i].get("value_source") == "profile" for i in g.rows[k])]
    for k, m in zip(targets, family):
        for fid in g.rows[k]:
            r, spec = rows.get(fid), specs[fid]
            if r is None or not w._writable(spec) or w._value(r.segments).strip():
                continue
            value = family_value(spec, m)
            if value:
                r.segments = [{"text": value, "source": "profile"}]
                r.is_completed = True
                r.completed_at = func.now()
                r.updated_at = func.now()


def family_value(spec: dict, member) -> str | None:
    label = re.sub(r"[\s:*]", "", spec["label"])
    options = spec.get("options") or spec.get("choices")
    if label in ("관계", "신청인과의관계", "신청자와의관계"):
        word = _REL_WORDS.get(member.relation)
        if options:
            return next((o for o in options if word and word in o), None)
        return word
    if label == "성별":
        word = _GENDER_WORDS.get(member.gender or "")
        if word and options and word not in options:
            return None
        return word
    if label in ("생년월일", "출생년월일") and spec.get("input_type") == "date" and member.birth_date:
        return member.birth_date.strftime("%Y.%m.%d")
    if label in ("성명", "이름") and getattr(member, "name", None):
        return member.name
    return None


def hidden(doc: Document) -> set[str]:
    """줄인 줄의 칸. 저장해 둔 것(쓰는 칸) + 그 줄의 손으로 쓰는 칸(주민등록번호 · 서명)도 같이 숨긴다
    (가족사항을 1명으로 줄였는데 2 · 3번째 줄 주민등록번호만 남아 '주민등록번호'가 이어 나오지 않게)"""
    st = doc.interview or {}
    out = set(st.get("group_hidden") or [])
    count = st.get("groups") or {}
    if not count:
        return out
    for base, g in groups(w._specs(doc)).items():
        if base not in count:
            continue
        n = int(count[base])
        for k, ids in g.rows.items():
            if k - g.first + 1 > n:
                out.update(ids)
    return out
