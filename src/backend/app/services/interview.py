"""문서 AI 대화형 작성 (docs/document-ai.md 3.32).

AI 가 빈 칸을 하나씩 물어보고, 답을 칸에 채운다. 다 채우면 검사하고 통과하면 바로 내보낸다(PDF·체크리스트).

- 이름·연락처·날짜·주소·체크박스 같은 짧은 칸은 규칙으로 정리해 바로 완료한다 (LLM 에 보내지 않음, api.md 1.6)
- 서술형 칸(신청 사유 등)은 답을 바탕으로 AI 가 문장을 쓰고, "좋아"라고 하면 완료, 아니면 그 말대로 고친다
- 미리 채운 값(프로필·다른 서류)은 "이대로 할까요?"로 확인한다
- 필수가 아닌 칸은 "해당 없음"으로 비워 두고 넘어가고, 필수 칸을 건너뛰면 맨 끝에 다시 묻는다
- 답 대신 질문("소득 기준이 뭐야?")이 오면 라우터로 상담 AI 정책 검색·고민 안내로 보낸다 (칸은 그대로)
"""

import re
from datetime import date

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import answer_extract, profile_signal
from app.crisis import CRISIS_CONTACTS, CRISIS_MESSAGE, is_crisis
from app.doc_llm import DocLlm
from app.errors import AppError
from app.llm_client import call_llm
from app.rag_client import SearchPolicies
from app.schemas.chat import Contact
from app.schemas.writer import InterviewRequest, InterviewResponse, Question
from app.services import doc_groups, doc_qa
from app.services import writer as w
from app.services.policies import search
from db.models import Document, DocumentField, User

CONFIRM_WORDS = ("네", "예", "응", "ㅇㅇ", "맞아", "맞아요", "맞습니다", "좋아", "좋아요", "그대로", "확인", "오케이", "ok", "괜찮아")
NOT_APPLICABLE_WORDS = ("해당없음", "해당없어", "해당없어요", "해당없습니다", "해당사항없음", "해당사항없어요", "해당안됨", "해당안돼요",
                        "없음", "없어", "없어요", "없습니다", "없는데", "없어용", "안씀", "안써", "비워", "빈칸")
# 이 서류가 아닌 다른 정책을 찾는 말 (이때만 정책 검색으로 보낸다)
OTHER_POLICY_WORDS = ("다른정책", "다른지원", "정책추천", "지원추천", "비슷한정책", "비슷한지원", "다른거찾", "다른혜택")
# 앞에서 적은 칸을 고치고 싶다는 말 ("이전 칸 다시 고칠래", "방금 거 틀렸어", "전화번호 다시 적을래")
FIX_WORDS = ("고칠래", "고칠게", "고치고싶", "고쳐야", "수정할", "수정하고", "수정해야", "틀렸", "잘못적", "잘못썼", "잘못넣",
             "다시적", "다시쓸", "다시쓰고", "다시입력", "바꿀래", "바꿀게", "바꾸고싶")
BACK_WORDS = ("이전칸", "이전거", "이전항목", "앞칸", "앞에거", "앞에꺼", "앞에칸", "방금", "아까", "전칸", "지난칸", "바로전", "직전")
LATER_WORDS = ("건너뛰", "넘어가", "나중에", "패스", "몰라", "모르겠")
QUESTION_WORDS = (
    "뭐야", "뭐예요", "뭔가요", "뭔데", "뭐지", "어떻게", "어떡", "어때", "언제까지", "무슨", "왜", "되나요", "돼?",
    "할까", "될까", "일까", "인가요", "알려줘", "알려주", "가르쳐", "궁금",
    # 설명 · 예시 부탁도 질문으로 (11/29: 이 서류에 관한 말이면 모두 답한다)
    "설명해", "설명좀", "예시", "모르겠", "뜻이", "뜻은", "뭘써", "뭐써", "뭐라고", "얼마", "어디에", "어디서", "어디로", "누가",
    "추천", "찾아줘", "알아봐",
)
# 짧은 칸 답이 이 말로 끝나고 띄어쓰기가 있으면 대화 문장일 수 있다 → 바로 적지 않고 "이렇게 적을까요?"로 확인

DONE_MESSAGE = "모든 칸을 채웠어요."
EXPORTED_MESSAGE = "모든 칸을 채우고 서류를 만들었어요. PDF로 받아 볼 수 있어요."
NOT_READY_MESSAGE = "다 채웠는데 고칠 칸이 있어요. 아래 내용을 확인해 주세요."

_DIGITS_RE = re.compile(r"\d+")


def _flat(text: str) -> str:
    return "".join(text.split()).lower().rstrip(".!~")


# 영어 · 숫자로 끝날 때 읽는 소리의 받침 (mail → 메일: ㄹ 받침, 0 → 영: 받침)
_LATIN_FINAL = set("bcdgklmnpqt")
_DIGIT_FINAL = set("013678")


def _final(word: str) -> int | None:
    """끝 글자 받침 번호 (0 = 받침 없음). 알 수 없으면 None. 끝의 괄호 설명("대지(㎡)")은 빼고 본다"""
    base = re.sub(r"\s*\([^()]*\)\s*$", "", word.strip()) or word.strip()
    last = base.rstrip(" *:)")[-1:] if base else ""
    if "가" <= last <= "힣":
        return (ord(last) - 0xAC00) % 28
    if last.isdigit():
        return 1 if last in _DIGIT_FINAL else 0
    if last.isalpha() and last.isascii():
        low = last.lower()
        return 8 if low == "l" else (1 if low in _LATIN_FINAL else 0)
    return None


def _josa(word: str, with_final: str, without_final: str) -> str:
    """받침 있으면 with_final (을·은·이), 없으면 without_final (를·는·가)"""
    f = _final(word)
    if f is None:
        return f"{with_final}({without_final})"
    return with_final if f else without_final


def _ro(word: str) -> str:
    """'으로' · '로': 받침이 없거나 ㄹ 받침이면 '로'"""
    f = _final(word)
    if f is None:
        return "(으)로"
    return "로" if f in (0, 8) else "으로"


# 양식 칸 이름을 말로 읽기 좋게 ("성 명" → 성명, "전화 :" → 전화, "E-mail" → 이메일)
_SPACED_RE = re.compile(r"^(?:[가-힣] ){1,3}[가-힣]$")


def _guide_text(spec: dict) -> str:
    """대화용 안내: 화면용 굵게 표시(**)와 줄바꿈을 뺀 한 줄"""
    return " ".join((spec.get("guide") or "").replace("**", "").split())


def display_name(spec: dict) -> str:
    name = (spec.get("easy_label") or spec["label"]).replace("\u3000", " ").replace("*", "")
    name = re.sub(r"\(\s*\)", "", name)  # 빈 괄호 "( )"
    name = re.sub(r"^\s*(?:[①-⑳]|\d{1,2}[).]|[가-하][.)])\s*", "", name)  # 앞 번호 "③ 주소", "2) 주택유형"
    name = re.sub(r"\s+", " ", re.sub(r"\(\s+", "(", name)).strip().rstrip(":").strip()
    if _SPACED_RE.match(name):
        name = name.replace(" ", "")
    return re.sub(r"(?i)e-?mail", "이메일", name)


YES_WORDS = ("네", "예", "응", "ㅇㅇ", "맞아", "맞아요", "맞습니다", "그래", "그래요", "있어", "있어요", "있음", "해당", "동의", "동의해요", "동의합니다")
NO_WORDS = ("아니", "아니요", "아니오", "아뇨", "아니에요", "아니야", "ㄴㄴ", "없어", "없어요", "없음", "해당없음", "동의안해", "동의안함", "동의하지않음")
_YES_OPTIONS = ("네", "예", "있음", "유", "해당", "동의함", "동의")
_NO_OPTIONS = ("아니오", "아니요", "없음", "무", "해당없음", "동의하지않음", "동의안함")


def yes_no_option(options: list[str] | None, flat: str) -> str | None:
    """네 · 아니오처럼 두 갈래 선택지에 '네' · '응' · '없어요' 로 답하면 맞는 선택지"""
    if not options:
        return None
    flat = flat.rstrip(".!~?")
    if len(options) == 1:  # 선택지가 하나뿐: '네' 나 선택지 이름("확인")이면 그것
        return options[0] if flat in YES_WORDS or flat == _flat(options[0]) else None
    for words, picks in ((YES_WORDS, _YES_OPTIONS), (NO_WORDS, _NO_OPTIONS)):
        if flat in words:
            hit = next((o for o in options if _flat(o) in picks), None)
            if hit:
                return hit
    return None


def _state(doc: Document) -> dict:
    s = dict(doc.interview or {})
    s.setdefault("current", None)
    s.setdefault("skipped", [])
    s.setdefault("pending", None)
    s.setdefault("confirm_text", None)  # {"field": 칸, "text": 적을까 물어본 답} (대화 문장 같은 짧은 칸 답)
    s.setdefault("proxy", None)  # 대리 신청인지 (None 이면 아직 안 물어봄)
    return s


# 대리인 칸: 대리 신청인지 한 번 묻고, 아니면 대리인 칸을 모두 비운 채 넘어간다
PROXY_QUESTION = "다른 사람(보호자·후견인 등)이 대신 신청하나요? 직접 신청하면 '아니요'라고 해 주세요."
PROXY_RETRY = "대신 신청해 주는 사람이 있으면 '예', 직접 신청하면 '아니요'라고 해 주세요."
PROXY_TIP = "대리 신청은 본인 대신 보호자나 후견인 같은 다른 사람이 신청하는 거예요. 직접 신청하면 '아니요'라고 해 주세요."
_PROXY_NO = ("아니", "아뇨", "없", "직접", "혼자", "본인", "제가", "내가", "ㄴㄴ", "노")
_PROXY_YES = ("있", "대신", "대리", "보호자", "후견인", "부모", "선생님")


# 신청(작성) 날짜 칸: 오늘 날짜를 미리 넣고 "이 날짜로 할까요?"로 확인만 받는다
_APPLY_DATE_LABELS = ("년월일", "신청일", "신청일자", "신청날짜", "작성일", "작성일자", "작성날짜", "제출일", "제출일자")


def _is_apply_date(field_id: str, spec: dict) -> bool:
    if spec.get("input_type") != "date":
        return False
    label = _flat(spec["label"]).rstrip(":*")
    return label in _APPLY_DATE_LABELS or field_id in ("application_date", "apply_date", "write_date", "submit_date")


def fill_today(db: Session, rows: list[DocumentField], specs: dict, today: date) -> None:
    """아직 확인 안 한 신청 날짜 칸을 오늘 날짜로 (며칠 지나 다시 열어도 그날 날짜로 바뀐다)"""
    value = today.strftime("%Y.%m.%d")
    changed = False
    for r in rows:
        if r.is_completed or not _is_apply_date(r.field_id, specs[r.field_id]):
            continue
        if w._value(r.segments).strip() != value:
            r.segments = [{"text": value, "source": "profile"}]
            r.updated_at = func.now()
            changed = True
    if changed:
        db.commit()


def _is_proxy(field_id: str, spec: dict) -> bool:
    """대리인 칸: 정책 양식은 proxy_ 아이디, 올린 양식은 칸 이름이나 묶음(section)에 '대리인'"""
    return (field_id.startswith("proxy_") or _flat(spec["label"]).startswith("대리인")
            or "대리인" in (spec.get("section") or ""))


_REPEAT_RE = re.compile(r"^(.*?)\s*(\d+)$")  # "가족 2" → ("가족", 2)


def _skip_repeats(rows: list[DocumentField], specs: dict, current: str, state: dict) -> str | None:
    """반복 줄(가족 1 · 가족 2 …)의 첫 칸에서 '없어요' → 그 줄과 뒤 줄을 모두 비운다. 비운 묶음 이름, 아니면 None.
    이미 그 줄에 하나라도 적었으면 이 칸만 비운다 (직업만 없는 경우 등)"""
    m = _REPEAT_RE.match(specs[current].get("section") or "")
    if not m:
        return None
    base, n = m.group(1), int(m.group(2))

    def nth(fid: str) -> int | None:
        mm = _REPEAT_RE.match(specs[fid].get("section") or "")
        return int(mm.group(2)) if mm and mm.group(1) == base else None

    if any(nth(r.field_id) == n and r.is_completed and w._value(r.segments).strip() for r in rows):
        return None
    for r in rows:
        k = nth(r.field_id)
        if k is not None and k >= n and not r.is_completed and specs[r.field_id].get("required") is not True:
            _complete(r, [])
            if r.field_id in state["skipped"]:
                state["skipped"].remove(r.field_id)
    return base


def _proxy_gate(state: dict, field_id: str, spec: dict) -> bool:
    """지금 칸이 대리인 칸인데 대리 신청인지 아직 안 물어봤는지"""
    return state.get("proxy") is None and _is_proxy(field_id, spec)


def _proxy_answer(message: str) -> bool | None:
    flat = _flat(message)
    if any(w in flat for w in _PROXY_NO) or flat in NOT_APPLICABLE_WORDS:
        return False
    if flat in CONFIRM_WORDS or any(w in flat for w in _PROXY_YES):
        return True
    return None


def _fix_target(msg: str, rows: list[DocumentField], specs: dict, current: str, doc: Document) -> str | None:
    """고치려는 칸: 칸 이름을 말했으면 그 칸, '이전 칸 · 방금 거'면 마지막으로 적은 칸. 고치자는 말이 아니면 None.
    새 값을 같이 말한 경우("전화번호 010-… 로 고쳐 줘")는 바로 적기(directed)가 맡는다"""
    flat = _flat(msg)
    if not any(x in flat for x in FIX_WORDS) or re.search(r"\d", msg) or len(flat) > 30:
        return None
    target, _group = doc_qa.mentioned(msg, specs, rows, current, doc_groups.hidden(doc))
    if target is not None and target != current and w._writable(specs[target]):
        return target
    if any(x in flat for x in BACK_WORDS):
        done = [r for r in rows if r.is_completed and r.field_id != current and r.completed_at is not None
                and w._writable(specs[r.field_id]) and w._value(r.segments).strip()]
        # 내가 말해서 적은 칸 먼저 (내 정보 · 다른 서류에서 자동으로 채운 칸보다)
        mine = [r for r in done if any(seg.get("source") == "user" for seg in r.segments)]
        if mine or done:
            return max(mine or done, key=lambda r: (r.completed_at, r.sort_order)).field_id
    return None


def _settle_others(rows: list[DocumentField], specs: dict, state: dict) -> bool:
    """'○○ 기타' 칸: 위에서 '기타'를 고르지 않았으면 묻지 않고 빈칸으로 끝내 둔다.
    나중에 '기타'를 고르면 (그렇게 끝내 둔 칸만) 다시 열어서 묻는다. 바뀌었으면 True"""
    off = w.other_off(specs, rows)
    auto = set(state.get("other_auto") or [])
    changed = False
    for r in rows:
        if r.field_id in off and not r.is_completed:
            _complete(r, [])
            auto.add(r.field_id)
            changed = True
        elif (r.field_id in auto and r.field_id not in off and r.is_completed
              and not w._value(r.segments).strip()):
            r.is_completed, r.completed_at = False, None
            auto.discard(r.field_id)
            state["current"], state["pending"] = r.field_id, None  # '기타'를 고르면 바로 이어서 묻는다
            changed = True
    if changed or sorted(auto) != sorted(state.get("other_auto") or []):
        state["other_auto"] = sorted(auto)
    return changed


def _other_pick(msg: str, rows: list[DocumentField], specs: dict, current: str) -> tuple[DocumentField, str] | None:
    """'통지방법 기타' 칸에 "서면"처럼 위 칸의 선택지를 말했으면 (위 칸 줄, 고른 선택지)"""
    parent = w.other_parents(specs).get(current)
    if parent is None:
        return None
    options = [o for o in specs[parent].get("options") or [] if o != w.OTHER_WORD]
    chosen = _pick_options(options, answer_extract.drop_fillers(msg))
    if len(chosen) != 1 or len(_flat(msg)) > 20:
        return None
    return next(r for r in rows if r.field_id == parent), chosen[0]


def _todo(rows: list[DocumentField], specs: dict, skipped: list[str]) -> list[str]:
    """아직 완료하지 않은 쓰기 칸. 건너뛴 필수 칸은 맨 뒤로"""
    open_ids = [r.field_id for r in rows if w._writable(specs[r.field_id]) and not r.is_completed]
    return [f for f in open_ids if f not in skipped] + [f for f in open_ids if f in skipped]


def _question(row: DocumentField, spec: dict, pending: bool, confirm_text: str | None = None) -> Question:
    name = "신청 날짜" if _is_apply_date(row.field_id, spec) else display_name(spec)
    value = w._value(row.segments).strip()
    can_skip = spec.get("required") is not True
    options = spec.get("options")
    example = None
    if confirm_text is not None:
        text = (f"'{name}'에 '{confirm_text}'(이)라고 적을까요? 맞으면 '네', 아니면 칸에 쓸 내용을 다시 알려 주세요. "
                "궁금한 게 있으면 물어봐도 돼요.")
        return Question(
            field_id=row.field_id, label=spec["label"], text=text, input_type=spec.get("input_type", "text"),
            options=None, current_value=confirm_text, awaiting_confirm=True, can_skip=can_skip,
        )
    if pending and value:
        # 초안만 따로 한 줄로 (빈 줄 없이)
        text = f"이렇게 써 봤어요.\n{value}\n괜찮으면 '좋아', 고칠 점이 있으면 말해 주세요."
        confirm = True
    elif value and spec.get("profile_key") != "region":
        text = f"'{name}'{_josa(name, '은', '는')} '{value}'{_ro(value)} 할까요? 맞으면 '네', 아니면 바르게 알려 주세요."
        confirm = True
    else:
        confirm = False
        box = spec.get("box") or {}
        if box.get("how") == "confirm":
            # 항목 전문은 items 로 (앱이 항목마다 체크박스로 보여 준다)
            text = (f"유의사항 {len(box.get('items') or [])}가지를 끝까지 읽고 하나씩 체크해 주세요. "
                    "다 체크하면 '모두 확인했어요'를 눌러 주세요.")
        elif options and _flat(name) in (_flat("/".join(options)), _flat(", ".join(options))):
            # 칸 이름이 선택지를 이어 붙인 것 ("자립수당 지급/의료비 지원"): 이름을 다시 말하지 않는다
            text = f"다음 중에서 골라 주세요: {', '.join(options)}."
        elif options and name.rstrip().endswith("?") and yes_no_option(options, "네") and yes_no_option(options, "아니"):
            # 문답표 질문 ("…있습니까?"): 질문을 그대로 묻고 예 · 아니오로
            text = f"{name} '{yes_no_option(options, '네')}' 또는 '{yes_no_option(options, '아니')}'로 답해 주세요."
        elif options and len(options) == 1:
            # 선택지가 하나뿐인 칸 (신청할 급여 하나 · 동의): 해당하면 '네'
            text = f"'{options[0]}'에 해당하면 '네', 아니면 '해당 없음'이라고 해 주세요."
        elif options and name.endswith("여부") and yes_no_option(options, "네"):
            text = f"{name[:-2].strip()}인가요? '{yes_no_option(options, '네')}' 또는 '{yes_no_option(options, '아니')}'로 답해 주세요."
        elif options:
            text = f"'{name}'에서 골라 주세요: {', '.join(options)}."
        elif spec.get("essay"):
            outline = spec.get("outline")
            hint = f" ({' → '.join(outline)} 순서로 말해 주면 좋아요.)" if outline else ""
            text = f"'{name}'에 쓸 내용을 편하게 말해 주세요. 제가 문장으로 정리해 드릴게요.{hint}"
        elif spec.get("input_type") == "date":
            text = f"'{name}'{_josa(name, '을', '를')} 알려 주세요."
            example = "(예: 2026.10.27)"
        else:
            guide = _guide_text(spec)
            at = guide.find(name) if len(name) >= 2 else -1
            if at >= 0:
                # 안내 문장에 칸 이름이 들어 있으면 한 문장으로 ("본인 '주소'를 적어 주세요.", "본인 '전화번호'를 …")
                end = at + len(name)
                while end < len(guide) and not guide[end].isspace() and guide[end] not in ".,(":
                    end += 1
                word = guide[at:end]
                stem = re.sub(r"(을|를|은|는|이|가|의|로|으로|에)$", "", word) if len(word) > len(name) else word
                text = f"{guide[:at]}'{stem}'{guide[at + len(stem):]}"
            elif re.search(r"요[.)]?$|요 \(예[^)]*\)\.?$", guide):
                # 안내가 한 문장이면 "'성명' 칸에는 신청인의 이름을 적어요." (알려 주세요 + 안내 두 문장 대신)
                text = f"'{name}' 칸에는 {guide}"
            else:
                text = f"'{name}'{_josa(name, '을', '를')} 알려 주세요."
                if guide:
                    text += f" {guide}"
        if value:  # 시/도만 미리 채운 주소
            text += f" (지금은 '{value}'만 있어요.)"
    if can_skip and not confirm and "'해당 없음'" not in text:
        text += " 해당 없으면 '해당 없음'이라고 해 주세요."
    if example:  # 예시는 맨 끝에 (안내 문장 사이에 끼면 읽기 어렵다)
        text += f" {example}"
    return Question(
        field_id=row.field_id, label=spec["label"], text=text, input_type=spec.get("input_type", "text"),
        options=options, multiple=bool(spec.get("multiple")), items=w.confirm_items(spec), items_easy=w.confirm_items_easy(spec), current_value=value or None, awaiting_confirm=confirm,
        can_skip=can_skip,
    )


# 음성으로 말한 숫자 ("이천육년 삼월 오일", "공일공 일이삼사 …")
_KO_DIGIT = {"공": 0, "영": 0, "빵": 0, "일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "륙": 6, "칠": 7, "팔": 8, "구": 9}
_KO_UNIT = {"십": 10, "백": 100, "천": 1000}


def _ko_number(word: str) -> int | None:
    """'이천육' → 2006, '십이' → 12, '삼' → 3. 숫자면 그대로"""
    if word.isdigit():
        return int(word)
    total, cur = 0, 0
    for ch in word:
        if ch in _KO_DIGIT:
            cur = _KO_DIGIT[ch]
        elif ch in _KO_UNIT:
            total += (cur or 1) * _KO_UNIT[ch]
            cur = 0
        else:
            return None
    return total + cur if word else None


_TAIL_IYO_RE = re.compile(r"(이요|이에요|이예요|입니다|이고)[.!~]*$")


_NATIVE_TENS = {"열": 10, "스물": 20, "스무": 20, "서른": 30, "마흔": 40, "쉰": 50, "예순": 60, "일흔": 70, "여든": 80, "아흔": 90}
_NATIVE_ONES = {"하나": 1, "한": 1, "둘": 2, "두": 2, "셋": 3, "세": 3, "넷": 4, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7,
                "여덟": 8, "아홉": 9}
_AMOUNT_TAIL_RE = re.compile(r"(원|명|세|살|개월|년|평|㎡)?(이요|이에요|예요|에요|입니다|이고|요|정도|쯤|가량)?[.!~]*$")


def _ko_amount(text: str) -> int | None:
    """말로 한 수: '오만원' → 50000, '15만 원' → 150000, '1만5천원' → 15000, '백오십만' → 1500000, '스물다섯 살' → 25.
    모르면 None"""
    t = re.sub(r"[\s,]", "", text)
    t = _AMOUNT_TAIL_RE.sub("", t) if t else t
    t = re.sub(r"(원|명|세|살|개월|평)$", "", t)
    if not t:
        return None
    if t.isdigit():
        return int(t)
    # 고유어 (나이 · 사람 수): 스물다섯
    for word, tens in sorted(_NATIVE_TENS.items(), key=lambda x: -len(x[0])):
        if t.startswith(word):
            rest = t[len(word):]
            if not rest:
                return tens
            if rest in _NATIVE_ONES:
                return tens + _NATIVE_ONES[rest]
            return None
    if t in _NATIVE_ONES:
        return _NATIVE_ONES[t]
    # 한자어 · 숫자 섞인 금액: 억 · 만 단위로 나눠서
    total = 0
    for unit, mul in (("억", 100_000_000), ("만", 10_000)):
        if unit in t:
            head, t = t.split(unit, 1)
            n = _mixed_number(head) if head else 1
            if n is None:
                return None
            total += n * mul
    if t:
        n = _mixed_number(t)
        if n is None:
            return None
        total += n
    return total


def _mixed_number(word: str) -> int | None:
    """만 아래 수: '5천', '오천삼백', '1500', '천' (숫자와 한글 숫자가 섞여도)"""
    if word.isdigit():
        return int(word)
    total, cur = 0, 0
    i = 0
    while i < len(word):
        ch = word[i]
        if ch.isdigit():
            j = i
            while j < len(word) and word[j].isdigit():
                j += 1
            cur = int(word[i:j])
            i = j
            continue
        if ch in _KO_DIGIT:
            cur = _KO_DIGIT[ch]
        elif ch in _KO_UNIT:
            total += (cur or 1) * _KO_UNIT[ch]
            cur = 0
        else:
            return None
        i += 1
    return total + cur


def _spoken_digits(text: str) -> str:
    """'공일공 일이삼사 오육칠팔' → 01012345678 (한 글자씩 읽은 번호만).
    끝 덩이가 다섯 글자인데 '이요'로 끝나면 '이'는 말끝이다 ('사오육칠이요' → 4567)"""
    groups = [g for g in re.split(r"[\s\-.,에]+", text.strip()) if g]
    if groups:
        last = re.sub(r"[요.!~]+$", "", groups[-1])
        if _TAIL_IYO_RE.search(groups[-1]) and len(last) == 5 and all(c in _KO_DIGIT for c in last):
            text = text.rstrip(" .!~")
            text = text[: text.rfind(groups[-1])] + last[:-1]
    chars = [c for c in text if not c.isspace() and c not in "-."]
    run = "".join(str(_KO_DIGIT[c]) for c in chars if c in _KO_DIGIT)
    return run if len(run) >= 9 and len(run) >= len(chars) - 3 else ""


_DATE_PART_RE = re.compile(r"([0-9]+|[공영일이삼사오육륙칠팔구십백천]+)\s*(년|월|일)")


def _relative_year(text: str, today: date) -> int | None:
    """'내년 2월 28일' 처럼 해를 말로 한 날짜"""
    flat = text.replace(" ", "")
    if "내년" in flat or "다음해" in flat:
        return today.year + 1
    if "작년" in flat or "지난해" in flat:
        return today.year - 1
    if "올해" in flat or "금년" in flat:
        return today.year
    return None


def _spoken_date(text: str, today: date) -> str | None:
    """'2006년 3월 5일', '06년 3월 5일', '3월 5일 2006년', '이천육년 삼월 오일', '06.3.5', '내년 2월 28일' → 날짜"""
    parts: dict[str, int] = {}
    for num, unit in _DATE_PART_RE.findall(text):
        n = _ko_number(num)
        if n is not None and unit not in parts:
            parts[unit] = n
    rel = _relative_year(text, today)
    if rel is not None and "년" not in parts:
        parts["년"] = rel
    if len(parts) < 3:
        nums = _DIGITS_RE.findall(text)
        if len(nums) == 3 and len(nums[0]) == 2:  # 06.3.5
            parts = {"년": int(nums[0]), "월": int(nums[1]), "일": int(nums[2])}
        else:
            return None
    y = parts["년"]
    if y < 100:  # 두 자리 연도: 올해 뒤면 1900년대
        y += 2000 if y <= today.year % 100 else 1900
    try:
        return date(y, parts["월"], parts["일"]).strftime("%Y.%m.%d")
    except (ValueError, KeyError):
        return None


_BLANK_RE = re.compile(r"\[([^\[\]]{1,40})\]")
# 쓸 내용이 없는 말: 모르겠다 · 알아서 해 달라 (서술형에서 AI 가 사실을 지어내지 않게)
_NO_CONTENT = ("모르겠", "몰라", "모름", "글쎄", "생각이안", "생각안", "뭐라고써", "뭘써", "뭐써", "알아서", "아무거나", "대충써")


def _no_content(message: str) -> bool:
    flat = _flat(message)
    return len(flat) <= 16 and any(w in flat for w in _NO_CONTENT)


def _essay_guide(spec: dict, value: str) -> str:
    """서술형 칸을 채울 수 있게 작은 질문 하나로 바꿔 묻는다 (개요 첫 항목 또는 남은 [빈칸])"""
    blanks = _BLANK_RE.findall(value)
    if blanks:
        return f"괜찮아요. 먼저 [{blanks[0]}]부터 같이 채워 봐요. 떠오르는 대로 한두 마디만 말해 주세요."
    outline = spec.get("outline") or []
    if outline:
        return f"괜찮아요. 하나씩 해 봐요. 먼저 '{outline[0]}'부터 떠오르는 대로 한두 마디만 말해 주세요. 제가 문장으로 정리할게요."
    return "괜찮아요. 떠오르는 사실 한두 가지만 말해 주세요. (예: 언제, 무엇을, 왜) 제가 문장으로 정리할게요."


def _partial_date(text: str, base: str | None, today: date) -> str | None:
    """연·월·일 중 일부만 말한 날짜를 지금 칸 값으로 채운다.
    "2008.01.01 맞아요?" → "2월 1일임" → 2008.02.01 / "2009년이요" → 2009.01.01 / "15일" → 2008.01.15.
    칸이 비어 있으면 올해를 쓴다 (신청일 등)"""
    parts: dict[str, int] = {}
    for num, unit in _DATE_PART_RE.findall(text):
        n = _ko_number(num)
        if n is not None and unit not in parts:
            parts[unit] = n
    rel = _relative_year(text, today)
    if rel is not None and "년" not in parts:
        parts["년"] = rel
    if not parts:
        nums = _DIGITS_RE.findall(text)
        if len(nums) == 2 and all(len(x) <= 2 for x in nums):  # "2.1", "2/1"
            parts = {"월": int(nums[0]), "일": int(nums[1])}
        else:
            return None
    m = re.match(r"^(\d{4})\.(\d{2})\.(\d{2})$", (base or "").strip())
    known = {"년": int(m.group(1)), "월": int(m.group(2)), "일": int(m.group(3))} if m else {"년": today.year}
    if "년" in parts and parts["년"] < 100:
        parts["년"] += 2000 if parts["년"] <= today.year % 100 else 1900
    merged = {**known, **parts}
    if "월" not in merged or "일" not in merged:
        return None
    try:
        return date(merged["년"], merged["월"], merged["일"]).strftime("%Y.%m.%d")
    except ValueError:
        return None


_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
# 선택지와 다르게 말하는 같은 뜻 (말 → 선택지 안의 말)
_OPTION_SYNONYMS = (("이메일", "e-mail"), ("메일", "e-mail"), ("문자메세지", "sms"), ("카톡", "기타"), ("아니요", "아니오"),
                    ("아뇨", "아니오"), ("우편으로", "서면"))
_ORDINAL = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6}
_PARTICLE_TAIL_RE = re.compile(r"(으로|로|이랑|랑|하고|과|와|이요|요|이에요|예요|에요|을|를|은|는|이|가|도|만|할게|할래|받을게|신청)+$")


def _option_key(option: str) -> str:
    """선택지를 맞춰 볼 말: 앞 번호(①) · 괄호 설명을 뺀다 ("① 학자금" → 학자금, "자립준비(보호종료)청년" → 자립준비청년)"""
    return _flat(re.sub(r"\([^)]*\)", "", option.lstrip(_CIRCLED + " ")))


def _pick_options(options: list[str], answer: str) -> list[str]:
    """말에서 고른 선택지 (양식 순서). 선택지 전체 · 괄호 뺀 이름 · 앞 두 글자 이상 줄인 말 · 번호("2번", "②")로 찾는다"""
    flat = _flat(answer).lower()
    for said, same in _OPTION_SYNONYMS:  # "이메일" → 전자우편(E-mail), "아니요" → 아니오
        if said in flat:
            flat = flat.replace(said, same)
    if "네" in options and "예" not in options and re.fullmatch(r"예[요.!]*", flat):
        flat = "네"
    if "예" in options and "네" not in options and re.fullmatch(r"네[요.!]*", flat):
        flat = "예"

    def hit(o: str) -> bool:
        inner = [_flat(x).lower() for x in re.findall(r"\(([^)]*)\)", o)]
        return (_flat(o).lower() in flat or (len(_option_key(o)) >= 2 and _option_key(o).lower() in flat)
                or any(len(x) >= 2 and x in flat for x in inner))

    chosen = [o for o in options if hit(o)]
    # "생계랑 주거급여요" → 생계급여 · 주거급여, "문자로 받을게요" → 문자메시지서비스(SMS):
    # 말의 낱말이 한 선택지의 앞부분일 때만 (두 선택지에 걸리면 고르지 않는다)
    words = [_PARTICLE_TAIL_RE.sub("", x) for x in re.split(r"[\s,]+", answer.strip()) if x]
    for word in (w for w in words if len(w) >= 2):
        hits = [o for o in options if _option_key(o).startswith(_flat(word))]
        if len(hits) == 1 and hits[0] not in chosen:
            chosen.append(hits[0])
    if not chosen and all(o[:1] in _CIRCLED for o in options):  # 번호로 고르는 칸: "2번", "두 번째", "②"
        nums = [_CIRCLED.index(c) + 1 for c in answer if c in _CIRCLED]
        nums += [int(n) for n in re.findall(r"(\d+)\s*번", answer)]
        nums += [v for k, v in _ORDINAL.items() if re.search(rf"{k}\s*번\s*째", answer)]
        chosen = [options[n - 1] for n in dict.fromkeys(nums) if 1 <= n <= len(options)]
    # 긴 선택지가 짧은 선택지를 품으면 긴 것만 (예: "기타" vs "기타사유")
    chosen = [o for o in chosen if not any(o != c and _flat(o) in _flat(c) for c in chosen)]
    return [o for o in options if o in chosen]


def _normalize(spec: dict, answer: str, today: date, current: str | None = None) -> tuple[str | None, str | None]:
    """(칸에 넣을 값, 다시 물을 때 안내). 값이 None 이면 다시 묻는다. current 는 칸에 지금 적힌 값 (날짜 일부만 고칠 때).
    검사(writer.check)에서 막힐 값(생년월일이 오늘보다 뒤 · 나이 150)은 대화에서 바로 다시 묻는다"""
    value, retry = _normalize_raw(spec, answer, today, current)
    if value is not None and spec.get("input_type") == "date":
        problems = w._date_problems(spec, value, today)
    elif value is not None and spec.get("input_type") == "number" and w._NUMBER_RE.match(value.strip()):
        problems = w._number_problems(spec, value)
    else:
        problems = []
    if problems:
        return None, problems[0]
    return value, retry


def _normalize_raw(spec: dict, answer: str, today: date, current: str | None = None) -> tuple[str | None, str | None]:
    flat = _flat(answer)
    options = spec.get("options")
    if (spec.get("box") or {}).get("how") == "confirm":
        if flat in CONFIRM_WORDS or "확인" in flat or "읽었" in flat:
            return options[0] if options else "확인", None
        return None, "유의사항을 읽고 '확인'이라고 해 주세요. 궁금한 항목이 있으면 물어봐도 돼요."
    if options:
        chosen = _pick_options(options, answer)
        if not chosen:
            return None, f"선택지 중에서 골라 주세요: {', '.join(options)}"
        if len(chosen) > 1 and not spec.get("multiple"):
            return None, f"하나만 골라 주세요: {', '.join(chosen)}"
        return ", ".join(chosen), None
    kind = spec.get("input_type")
    if kind == "date":
        if "오늘" in flat:
            return today.strftime("%Y.%m.%d"), None
        for word, days in (("그저께", -2), ("그제", -2), ("어제", -1), ("내일", 1), ("모레", 2)):
            if word in flat and not _DIGITS_RE.search(answer):
                from datetime import timedelta

                return (today + timedelta(days=days)).strftime("%Y.%m.%d"), None
        spoken = _spoken_date(answer, today)
        if spoken:
            return spoken, None
        nums = _DIGITS_RE.findall(answer)
        if len(nums) == 1 and len(nums[0]) == 8:
            nums = [nums[0][:4], nums[0][4:6], nums[0][6:]]
        if len(nums) >= 3 and len(nums[0]) == 4:
            y, m, d = int(nums[0]), int(nums[1]), int(nums[2])
            try:
                return date(y, m, d).strftime("%Y.%m.%d"), None
            except ValueError:
                pass
        partial = _partial_date(answer, current, today)
        if partial:
            return partial, None
        return None, "날짜를 다시 알려 주세요. (예: 2026.10.27)"
    if kind == "account":
        digits = "".join(_DIGITS_RE.findall(answer))
        if 10 <= len(digits) <= 16:
            kept = re.sub(r"[^\d-]", "", answer).strip("-")
            return (kept if "".join(_DIGITS_RE.findall(kept)) == digits else digits), None
        return None, "계좌번호를 다시 알려 주세요. 숫자 10~16자리예요. (예: 123-456-789012)"
    if kind == "number":
        n = _ko_amount(answer)
        if n is not None:
            return str(n), None
        if not w._NUMBER_RE.match(answer.strip()):
            example = spec.get("example") or "500000"
            return None, f"숫자로 알려 주세요. (예: {example})"
    if kind == "phone":
        digits = "".join(_DIGITS_RE.findall(answer)) or _spoken_digits(answer)
        if 9 <= len(digits) <= 11 and digits.startswith("0"):
            from app.doc_spec import format_phone

            return format_phone(digits) if len(digits) >= 10 else f"{digits[:2]}-{digits[2:5]}-{digits[5:]}", None
        return None, "전화번호를 다시 알려 주세요. (예: 010-1234-5678)"
    # 관계 칸에 "제가 세대주예요", "저예요", "나" → 본인
    if "관계" in _flat(spec.get("label") or "") and re.fullmatch(
            r"(제가|내가|저|나|본인)(가|이)?(세대주|신청인|신청자|수급권자|청약자)?(이에요|예요|에요|입니다|이요|요|야|임)?[.!~]*", flat):
        return "본인", None
    # 이름·주소·이메일·등록번호는 형식을 보고 답만 뽑는다. 못 찾으면 다시 묻는다 (아무 말이나 적지 않음)
    value, kind = answer_extract.extract(spec, answer)
    if value is None:
        return None, answer_extract.RETRY.get(kind, "칸에 쓸 내용만 알려 주세요.")
    # "asdf", "가가가가" 같은 글자는 적지 않는다 (금액 · 수 칸의 5000000 은 된다)
    if spec.get("input_type") != "number" and answer_extract.looks_mash(value):
        return None, "칸에 맞는 내용을 알려 주세요."
    return value, None


def _handwrite_note(specs: dict) -> str:
    """내보낸 뒤 손으로 써야 할 것 (주민등록번호 등 앱에 받지 않는 칸, 서명)"""
    labels = []
    for spec in specs.values():
        if spec.get("value_source") == "handwrite":
            name = " ".join(spec["label"].replace(":", "").split())
            if name not in labels:
                labels.append(name)
    # 서명란 이름 칸 ("신청인 성명: ____ (서명 또는 인)", formguide/layout.py _signature)
    signs = any(spec.get("profile_key") == "name" and "신청인" in spec["label"] and "성명" in _flat(spec["label"])
                for spec in specs.values())
    parts = []
    if labels:
        parts.append(f"출력한 뒤 {', '.join(labels)} 칸은 직접 써 주세요.")
    if signs:
        parts.append("이름 옆 (서명 또는 인) 자리에 서명하거나 도장을 찍어 주세요.")
    return " ".join(parts)


def _check_answer_field(v: object) -> bool:
    return isinstance(v, dict) and isinstance(v.get("answer"), str) and (v.get("value") is None or isinstance(v.get("value"), str))


ANSWERED_MAX = 6


def _answered_choices(rows: list[DocumentField], specs: dict, current: str) -> str:
    """앞에서 적은 값 중 고르는 칸(관계 · 신청 구분 · 여부 등)만, 개인정보 칸(이름 · 주소 · 번호)은 넣지 않는다"""
    out = []
    for r in rows:
        spec = specs.get(r.field_id)
        if spec is None or r.field_id == current or not r.is_completed:
            continue
        value = w._value(r.segments).strip()
        if not value or not (spec.get("options") or any(k in spec["label"] for k in ("관계", "구분", "여부", "유형"))):
            continue
        out.append(f"{display_name(spec)}: {value[:30]}")
        if len(out) >= ANSWERED_MAX:
            break
    return ", ".join(out)


def _is_question(text: str) -> bool:
    flat = _flat(text)
    return "?" in text or "？" in text or any(q in flat for q in QUESTION_WORDS)


def _check_extract(v: object) -> bool:
    return isinstance(v, dict) and "answer" in v and (v["answer"] is None or isinstance(v["answer"], str))


def _talk_like(text: str) -> bool:
    """짧은 칸 답인데 말하는 문장처럼 보이는지 ("나 배고파", "이모가 내 줄 거예요"). 이름·주소·기관명은 보통 아니다"""
    return answer_extract.looks_sentence(text)


def _merge_groups(state: dict, doc: Document) -> None:
    """반복 묶음 정보(doc_groups 가 doc.interview 에 쓴 것)를 대화 상태에 옮긴다 (저장할 때 덮어쓰지 않게)"""
    for k in ("groups", "group_hidden", "groups_asked", "auto_done"):
        if k in (doc.interview or {}):
            state[k] = (doc.interview or {})[k]


def _group_to_ask(doc: Document, specs: dict, current: str) -> str | None:
    """지금 칸이 아직 인원을 묻지 않은 반복 묶음의 칸이면 그 묶음 이름"""
    gs = doc_groups.groups(specs)
    where = doc_groups.row_number(specs[current], gs)
    if where is None:
        return None
    asked = (doc.interview or {}).get("groups_asked") or []
    return None if where[0] in asked else where[0]


_PEOPLE_WORDS = ("가족", "가구원", "부양", "동의", "사람", "세대원")


def _unit(base: str) -> str:
    return "명" if any(x in base for x in _PEOPLE_WORDS) else "개"


_COUNT_WORDS = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "석": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6,
                "일곱": 7, "여덟": 8}


def _count_answer(message: str) -> int | None:
    """"두 명" · "2" · "엄마랑 동생 둘" · "없어요" · "혼자요" → 수"""
    text = message.strip()
    flat = _flat(text)
    if any(x in flat for x in ("없어", "없음", "없습니다", "혼자", "해당없")) or flat in NO_WORDS:
        return 0
    m = re.search(r"(\d{1,2})", text)
    if m:
        return int(m.group(1))
    for word, n in sorted(_COUNT_WORDS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"(?:^|\s){word}\s*(?:명|개|줄|분|사람|이요|요)?(?:\s|$|[.!])", text) and not (word == "네" and flat in ("네", "네요")):
            return n
    return None


def _save(db: Session, doc: Document, state: dict) -> None:
    _merge_groups(state, doc)
    doc.interview = dict(state)
    w._touch(doc)
    db.commit()


def _complete(row: DocumentField, segments: list[dict] | None = None) -> None:
    if segments is not None:
        new = w._clean(segments)
        if new != row.segments:
            row.previous_segments = row.segments
            row.segments = new
            row.reused_from = None
    row.is_completed = True
    row.completed_at = func.now()
    row.updated_at = func.now()


def _essay_draft(
    db: Session, user: User, doc: Document, row: DocumentField, spec: dict, answer: str, revise: bool,
    today: date, doc_llm: DocLlm,
) -> str | None:
    """서술형 칸: 사용자가 말한 내용만으로 AI 가 문장을 쓴다 (revise 면 지금 초안을 그 말대로 고친다).
    쓸 내용이 아니면 초안 없이 안내 문구를 돌려준다"""
    stage, status = w._ctx(user, today)
    current = w._value(row.segments)
    prompt = answer if revise else f"이 칸에 들어갈 문장을 써 줘. 내가 넣고 싶은 내용: {answer}"
    req = {
        "document_title": doc.title,
        "field": {k: spec[k] for k in ("label", "guide", "caution", "outline", "example", "essay", "multiline")},
        "current_text": current if revise else "",
        "prompt": prompt,
        "stage": stage,
        "status": status,
        "context": doc.context,
        "other_fields": w._other_fields(db, doc, row.field_id),
        "max_chars": w.ASSIST_MAX_CHARS,
        "force_action": "revise" if revise else "draft",
    }
    out = call_llm("assist_field", doc_llm.assist_field, w._check_assist, req)
    text = out["text"].strip()[: w.ASSIST_MAX_CHARS]
    if out["action"] == "tip":  # 쓸 내용이 아닌 말이라 안내만 온 경우 (잡담 등). 초안은 그대로
        return text
    row.previous_segments = row.segments
    row.segments = [{"text": text, "source": "ai"}]
    row.reused_from = None
    row.updated_at = func.now()
    return None


def _response(
    db: Session, user: User, doc: Document, state: dict, *, route: str = "field", message: str | None = None,
    field_row: DocumentField | None = None, search_result=None, contacts=None,
) -> InterviewResponse:
    db.refresh(doc)
    rows = w._rows(db, doc)
    specs = w._specs(doc)
    if _settle_others(rows, specs, state):  # 방금 고른 선택지에 따라 '○○ 기타' 칸을 묻거나 건너뛴다
        _save(db, doc, state)
        rows = w._rows(db, doc)
    progress, _ = w._progress(rows, specs)
    todo = _todo(rows, specs, state["skipped"])
    field = None
    if field_row is not None:
        db.refresh(field_row)
        field = w.field_of(doc, field_row, specs[field_row.field_id])

    question, export, check = None, None, None
    if todo:
        current = state["current"] if state["current"] in todo else todo[0]
        if state["current"] != current:
            state["current"], state["pending"] = current, None
            _save(db, doc, state)
        row = next(r for r in rows if r.field_id == current)
        confirm = state["confirm_text"] if (state["confirm_text"] or {}).get("field") == current else None
        group = _group_to_ask(doc, specs, current)
        if group is not None and not _proxy_gate(state, current, specs[current]):
            if state.get("group_ask") != group:
                state["group_ask"] = group
                _save(db, doc, state)
            g = doc_groups.groups(specs)[group]
            size = g.max - g.first + 1
            unit = _unit(group)
            text = f"'{group}'에 적을 {'사람' if unit == '명' else '것'}이 몇 {unit}인가요? 양식에 {size}{unit}까지 있어요."
            fam = len(getattr(user, "family", None) or []) if doc_groups.is_family(group) else 0
            if fam:
                text += f" 설정에 가족 {fam}명이 있어서 그 정보는 미리 넣어 둘게요."
            if g.min == 0:
                text += " 없으면 '없어요'라고 해 주세요."
            question = Question(
                field_id=current, label=group, text=text, input_type="number", options=None,
                current_value=None, awaiting_confirm=False, can_skip=g.min == 0,
            )
        elif _proxy_gate(state, current, specs[current]):
            question = Question(
                field_id=current, label="대리 신청", text=PROXY_QUESTION, input_type="text", options=["아니요", "예"],
                current_value=None, awaiting_confirm=False, can_skip=False,
            )
        else:
            question = _question(row, specs[current], state["pending"] == current, confirm and confirm["text"])
    elif route == "field":
        result = w.check(db, user, doc)
        if result.ready:
            export = w.export(db, user, doc)
            done = f"{EXPORTED_MESSAGE} {_handwrite_note(specs)}".strip()
            message = f"{message} {done}".strip() if message else done
        else:
            check = result
            message = f"{message} {NOT_READY_MESSAGE}".strip() if message else NOT_READY_MESSAGE
    return InterviewResponse(
        route=route, message=message, field=field, question=question, progress=progress, done=not todo,
        export=export, check=check, search=search_result, contacts=contacts or [],
    )


def interview(
    db: Session, user: User, doc: Document, body: InterviewRequest, today: date, doc_llm: DocLlm, rag: SearchPolicies,
) -> InterviewResponse:
    res = _interview(db, user, doc, body, today, doc_llm, rag)
    # 답 속 프로필 변경 후보 ("부산으로 이사했어요" 등). 확인 카드는 앱이, 반영은 사용자가 승인할 때만.
    # 승인하면 PATCH /users 가 내 정보와 그 정보를 쓰는 모든 서류 칸을 함께 바꾼다 (writer.sync_profile)
    if body.message and res.route != "crisis":
        changes = profile_signal.detect(body.message, user, today)
        answered = _answered_profile_change(db, user, doc, res)
        if answered and all(c.field != answered.field for c in changes):
            changes.append(answered)
        res.profile_changes = changes
    return res


def _answered_profile_change(db: Session, user: User, doc: Document, res: InterviewResponse):
    """방금 채운 칸이 내 이름 · 전화 칸인데 내 정보와 다르게 적었으면 내 정보도 바꿀지 묻는다
    (대리인 등 다른 사람 칸은 profile_key 가 없어 묻지 않는다)"""
    from app.schemas.chat import ProfileChange

    if res.field is None:
        return None
    spec = w._specs(doc).get(res.field.field_id) or {}
    key = spec.get("profile_key")
    if key is None and answer_extract.kind_of(spec) == "address" and not w.doc_spec.is_other_person(spec):
        key = "region"  # 내 주소 칸 → 사는 지역
    if key not in ("name", "phone", "birth_date", "region"):
        return None
    row = next((r for r in w._rows(db, doc) if r.field_id == res.field.field_id), None)
    value = w._value(row.segments).strip() if row is not None else ""
    if not value or any(seg.get("source") == "profile" for seg in row.segments):
        return None
    if key == "region":
        code = profile_signal.region_in_address(value)
        if not code or code == user.region:
            return None
        return ProfileChange(field="region", label="사는 지역", current=user.region, proposed=code, proposed_label=code)
    if key == "birth_date":
        m = re.fullmatch(r"(\d{4})\.(\d{2})\.(\d{2})", value)
        if not m:
            return None
        try:
            born = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
        if born == user.birth_date:
            return None
        return ProfileChange(field="birth_date", label="생년월일", current=user.birth_date.strftime("%Y.%m.%d"),
                             proposed=born.isoformat(), proposed_label=value)
    if key == "name":
        name = "".join(value.split())
        if not re.fullmatch(r"[가-힣]{2,5}", name) or name == user.name:
            return None
        return ProfileChange(field="name", label="이름", current=user.name, proposed=name, proposed_label=name)
    digits = re.sub(r"\D", "", value)
    if not re.fullmatch(r"01\d{8,9}", digits) or digits == user.phone:
        return None
    label = lambda p: f"{p[:3]}-{p[3:-4]}-{p[-4:]}" if p else None  # noqa: E731
    return ProfileChange(field="phone", label="휴대폰 번호", current=label(user.phone), proposed=digits,
                         proposed_label=label(digits))


def _interview(
    db: Session, user: User, doc: Document, body: InterviewRequest, today: date, doc_llm: DocLlm, rag: SearchPolicies,
) -> InterviewResponse:
    fill_today(db, w._rows(db, doc), w._specs(doc), today)
    if w.prepare(db, user, doc):  # 반복 묶음 인원 · 미리 채운 칸 완료 (예전에 만든 서류도)
        db.commit()
    state = _state(doc)
    if _settle_others(w._rows(db, doc), w._specs(doc), state):
        _save(db, doc, state)
    if body.message is None:
        return _response(db, user, doc, state)

    msg = body.message
    if is_crisis(msg):
        return _response(db, user, doc, state, route="crisis", message=CRISIS_MESSAGE,
                         contacts=[Contact(**c) for c in CRISIS_CONTACTS])

    rows = w._rows(db, doc)
    specs = w._specs(doc)
    todo = _todo(rows, specs, state["skipped"])
    if not todo:
        return _response(db, user, doc, state)
    current = state["current"] if state["current"] in todo else todo[0]
    row = next(r for r in rows if r.field_id == current)
    spec = specs[current]
    state["current"] = current

    # 반복 묶음 인원 질문에 대한 답 ("두 명", "엄마랑 동생", "없어요")
    asking = _group_to_ask(doc, specs, current)
    if asking is not None and state.get("group_ask") == asking and not _is_question(msg) and _fix_target(msg, rows, specs, current, doc) is None:
        n = _count_answer(msg)
        if n is None:
            return _response(db, user, doc, state, message=f"몇 {_unit(asking)}인지 숫자로 알려 주세요. 없으면 '없어요'라고 해 주세요.")
        before = {r.field_id for r in rows if r.is_completed}
        n = doc_groups.set_count(db, user, doc, asking, n)
        _merge_groups(state, doc)
        state["group_ask"], state["current"], state["pending"] = None, None, None
        _save(db, doc, state)
        rows_after = w._rows(db, doc)
        filled = [r for r in rows_after if r.field_id not in before and r.is_completed and w._value(r.segments).strip()]
        text = f"{n}{_unit(asking)}으로 둘게요." if n else f"'{asking}' 칸은 비워 둘게요."
        if filled:
            text += " 설정에 등록한 가족 정보는 미리 넣어 뒀어요."
        return _response(db, user, doc, state, message=text)

    # 지금 칸이 아닌 칸에 바로 적기: "주소는 서울시 … 로 적어 줘"
    hit = None if _is_question(msg) else doc_qa.directed(msg, specs, rows, current, doc_groups.hidden(doc))
    if hit is not None:
        fid, said = hit
        trow, tspec = next(r for r in rows if r.field_id == fid), specs[fid]
        normalized, retry = _normalize(tspec, said, today, w._value(trow.segments).strip())
        name = display_name(tspec)
        if normalized is None:
            _save(db, doc, state)
            return _response(db, user, doc, state, message=f"'{name}': {retry}")
        if fid in state["skipped"]:
            state["skipped"].remove(fid)
        _complete(trow, [{"text": normalized, "source": "user"}])
        _save(db, doc, state)
        return _response(db, user, doc, state, message=f"'{name}' 칸에 '{normalized}'{_ro(normalized)} 적었어요.",
                         field_row=trow)

    # 앞에서 적은 칸 고치기: "이전 칸 다시 고칠래" · "방금 거 틀렸어" · "전화번호 다시 적을래"
    fix = None if _is_question(msg) else _fix_target(msg, rows, specs, current, doc)
    if fix is not None:
        frow, fspec = next(r for r in rows if r.field_id == fix), specs[fix]
        old = w._value(frow.segments).strip()
        frow.is_completed = False
        frow.updated_at = func.now()
        if fix in state["skipped"]:
            state["skipped"].remove(fix)
        state["current"], state["pending"], state["confirm_text"] = fix, None, None
        _save(db, doc, state)
        name = display_name(fspec)
        text = f"'{name}' 칸을 다시 적을게요." + (f" 지금은 '{old}'{_ro(old)} 적혀 있어요." if old else "")
        return _response(db, user, doc, state, message=text)

    if _proxy_gate(state, current, spec):
        answer = None if _is_question(msg) else _proxy_answer(msg)
        if answer is None:
            _save(db, doc, state)
            return _response(db, user, doc, state, message=PROXY_TIP if _is_question(msg) else PROXY_RETRY)
        state["proxy"] = answer
        if answer:
            _save(db, doc, state)
            return _response(db, user, doc, state)
        for r in rows:  # 직접 신청: 대리인 칸은 모두 비워 둔다
            if not r.is_completed and _is_proxy(r.field_id, specs[r.field_id]):
                _complete(r, [])
                if r.field_id in state["skipped"]:
                    state["skipped"].remove(r.field_id)
        state["current"], state["pending"] = None, None
        _save(db, doc, state)
        return _response(db, user, doc, state, message="대리인 칸은 비워 둘게요.")

    if _is_question(msg) and spec.get("input_type") != "account":  # 계좌번호 답은 LLM 에 보내지 않는다
        # 이 서류(또는 이 서류의 정책)에 관한 말이면 다른 곳으로 보내지 않고 여기서 답한다
        # 다른 정책을 찾는 말은 정책 검색으로
        if any(x in _flat(msg) for x in OTHER_POLICY_WORDS):
            return _response(db, user, doc, state, route="policy", search_result=search(db, user, msg, today, rag))
        # 그 밖의 질문도 상담으로 돌려보내지 않는다: 열어 둔 서류 기준으로 답하고, 양식에 근거가 없으면 그렇다고 말한다
        # 서류에 대한 질문: 지금 칸 · 말에 나온 다른 칸 · 서류 전체 (필수 칸, 제출, 주의사항).
        # AI 에는 이 서류의 칸 목록 · 안내 · 예시 · 선택지 · 유의사항을 함께 넘기고, 양식에 없는 말을 지어내면 버린다.
        # 답이 될 값이 분명하면 "이렇게 적을까요?"로 확인 (바로 적지 않는다)
        hidden = doc_groups.hidden(doc)
        target, group = doc_qa.mentioned(msg, specs, rows, current, hidden)
        target = target or current
        tspec = specs[target]
        ctx = doc_qa.context(doc, rows, specs, target, current, group)
        field = {
            "document_title": doc.title, "label": tspec["label"], "section": tspec.get("section"),
            "guide": _guide_text(tspec), "example": tspec.get("example"), "options": tspec.get("options"),
            "answered": _answered_choices(rows, specs, current), "document": ctx,
        }
        try:
            out = call_llm("answer_field", doc_llm.answer_field, _check_answer_field, msg, field)
            tip = out["answer"]
            value = (out.get("value") or "").strip()
            papers = [x for n in ctx["target"].get("notes") or [] for x in doc_qa.paper_lines(n)]
            if not tip or not doc_qa.grounded(tip, ctx, msg) or (papers and doc_qa.flat(papers[0][2:].split("**")[1])
                                                                  not in doc_qa.flat(tip)):
                tip, value = doc_qa.compose(msg, ctx)["answer"], ""
        except AppError:  # AI 가 안 되면 양식 정보로
            tip, value = doc_qa.compose(msg, ctx)["answer"], ""
        tip = tip or "이 칸에 들어갈 내용을 알려 주세요."
        if tspec.get("outline") and "→" not in tip:
            tip += f" ({' → '.join(tspec['outline'])})"
        if value and (tspec.get("essay") or not w._writable(tspec) or target in hidden):
            value = ""
        if value:
            options = tspec.get("options") or []
            if options and value not in options:
                value = ""
        if value:
            if target != current:  # 다른 칸 값이면 그 칸으로 옮겨서 확인
                state["current"], state["pending"] = target, None
            state["confirm_text"] = {"field": target, "text": answer_extract.strip_tail(value)}
        _save(db, doc, state)
        return _response(db, user, doc, state, message=tip)

    flat = _flat(msg)
    value = w._value(row.segments).strip()
    pending = state["pending"] == current

    # "이렇게 적을까요?" 확인 중: "네"면 그 답을 적고, 아니면 이번 말을 새 답으로 본다
    asked = state["confirm_text"] if (state["confirm_text"] or {}).get("field") == current else None
    state["confirm_text"] = None
    if asked is not None and flat in CONFIRM_WORDS:
        if current in state["skipped"]:
            state["skipped"].remove(current)
        _complete(row, [{"text": asked["text"], "source": "user"}])
        state["pending"] = None
        _save(db, doc, state)
        return _response(db, user, doc, state, message="적었어요.", field_row=row)

    # 네 · 아니오 칸에 "네" · "응" · "없어요": 확인 대답이 아니라 그 선택지를 고른 것
    picked = yes_no_option(spec.get("options"), flat)
    if picked is not None and not (spec.get("box") or {}).get("how") == "confirm":
        if current in state["skipped"]:
            state["skipped"].remove(current)
        _complete(row, [{"text": picked, "source": "user"}])
        state["pending"] = None
        _save(db, doc, state)
        return _response(db, user, doc, state, message=f"'{picked}'{_ro(picked)} 적었어요.", field_row=row)

    # 확인하려는데 [빈칸]이 남은 초안: 완료하지 않고 빈칸 내용을 묻는다 (빈칸째 제출되지 않게)
    blanks = _BLANK_RE.findall(value)
    if value and flat in CONFIRM_WORDS and blanks:
        state["pending"] = current
        _save(db, doc, state)
        return _response(db, user, doc, state, message=f"아직 [{blanks[0]}] 부분이 비어 있어요. 이 부분에 들어갈 내용을 말해 주세요.")

    # 확인: AI 초안·미리 채운 값을 그대로
    if value and flat in CONFIRM_WORDS and (pending or spec.get("profile_key") != "region"):
        _complete(row)
        state["pending"] = None
        _save(db, doc, state)
        return _response(db, user, doc, state, message="확인했어요.", field_row=row)

    # 물어본 칸에 값이 없는데 "네"만 온 경우 → 값으로 넣지 않고 다시 묻는다
    if (not value or spec.get("profile_key") == "region") and not pending and flat in CONFIRM_WORDS and not (spec.get("box") or {}).get("how") == "confirm":
        name = display_name(spec)
        return _response(db, user, doc, state, message=f"'{name}'에 쓸 내용을 알려 주세요.")

    # 답이 아닌 말 ("아니", "음", "ㅋㅋ", "막 아니"): 칸에 적지 않고 다시 묻는다
    # (선택지 칸은 선택지를 다시 보여 주는 안내가 따로 있다)
    if (not spec.get("options") and flat not in NOT_APPLICABLE_WORDS
            and not any(flat.startswith(x) for x in LATER_WORDS) and answer_extract.is_noise(msg)):
        name = display_name(spec)
        if answer_extract.is_no(msg) and pending:
            text = "어떻게 고칠지 말해 주세요. (예: 더 짧게, 등록금 이야기 넣어 줘)"
        elif answer_extract.is_no(msg) and value:
            text = f"그럼 '{name}'에 쓸 내용을 바르게 알려 주세요."
        else:
            text = f"'{name}'에 쓸 내용을 알려 주세요. 넘어가려면 '나중에'라고 해 주세요."
        _save(db, doc, state)
        return _response(db, user, doc, state, message=text)

    # 칸과 상관없는 잡담 ("나 배고파", "졸려"): 적지 않고, LLM 도 부르지 않고 같은 칸을 다시 묻는다
    if not spec.get("options") and answer_extract.is_small_talk(msg):
        name = display_name(spec)
        _save(db, doc, state)
        return _response(db, user, doc, state,
                         message=f"쓰던 내용은 저장돼 있어요. 이어서 '{name}'에 쓸 내용을 알려 주세요.")

    # 해당 없음 (필수가 아닌 칸) / 나중에 (필수 칸)
    if flat in NOT_APPLICABLE_WORDS or any(flat.startswith(x) for x in LATER_WORDS):
        if spec.get("required") is not True and flat in NOT_APPLICABLE_WORDS:
            base = _skip_repeats(rows, specs, current, state)
            if base:
                state["current"], state["pending"] = None, None
                _save(db, doc, state)
                return _response(db, user, doc, state, message=f"{base} 칸은 더 비워 둘게요.")
            _complete(row, [])
            state["pending"] = None
            _save(db, doc, state)
            return _response(db, user, doc, state, message="비워 둘게요.", field_row=row)
        if current not in state["skipped"]:
            state["skipped"].append(current)
        state["current"], state["pending"] = None, None
        _save(db, doc, state)
        return _response(db, user, doc, state, message="나중에 다시 물어볼게요.")

    # "내 이름으로 적어줘" · "제 번호로 해 주세요": 그 말을 적지 않고 앱에 있는 내 정보를 넣는다
    ref = answer_extract.self_reference(msg)
    if ref is not None and not spec.get("options"):
        mine, why = answer_extract.self_value(ref, spec, user.name, user.birth_date, user.phone)
        if why:
            _save(db, doc, state)
            return _response(db, user, doc, state, message=why)
        if mine:
            if current in state["skipped"]:
                state["skipped"].remove(current)
            _complete(row, [{"text": mine, "source": "profile"}])
            state["pending"] = None
            _save(db, doc, state)
            return _response(db, user, doc, state, message=f"'{mine}'{_ro(mine)} 적었어요.", field_row=row)

    # 서술형인데 쓸 내용 없이 "모르겠어요" · "알아서 써 줘": 지어내지 않게 초안 대신 첫 질문으로 이끈다
    if spec.get("essay") and _no_content(msg):
        _save(db, doc, state)
        return _response(db, user, doc, state, message=_essay_guide(spec, value))

    # 서술형: AI 가 문장으로 쓰고 확인을 기다린다
    if spec.get("essay"):
        tip = _essay_draft(db, user, doc, row, spec, msg, pending, today, doc_llm)
        if tip:
            _save(db, doc, state)
            return _response(db, user, doc, state, message=tip)
        state["pending"] = current
        _save(db, doc, state)
        return _response(db, user, doc, state, field_row=row)

    # '통지방법 기타' 칸에 "서면" → 위 '통지방법' 칸에서 서면을 고른 것 (기타 칸은 비운다)
    picked_up = _other_pick(msg, rows, specs, current)
    if picked_up is not None:
        prow, option = picked_up
        _complete(prow, [{"text": option, "source": "user"}])
        _complete(row, [])
        state["pending"] = None
        _settle_others(w._rows(db, doc), specs, state)
        _save(db, doc, state)
        pname = display_name(specs[prow.field_id])
        return _response(db, user, doc, state, message=f"'{pname}'에서 '{option}'{_ro(option)} 골랐어요.", field_row=prow)

    # 짧은 칸: 규칙으로 정리해 바로 완료
    normalized, retry = _normalize(spec, msg, today, value)
    if normalized is None:
        _save(db, doc, state)
        return _response(db, user, doc, state, message=retry)
    kind = answer_extract.kind_of(spec)
    free_text = not spec.get("options") and spec.get("input_type") not in ("date", "phone", "account")
    if free_text and kind == "name" and profile_signal.name_in(msg):
        # 이름 칸에 "개명했는데 정서현으로 해 줘" → 새 이름만 적는다 (프로필 변경 카드는 따로 뜬다)
        if current in state["skipped"]:
            state["skipped"].remove(current)
        _complete(row, [{"text": normalized, "source": "user"}])
        state["pending"] = None
        _save(db, doc, state)
        return _response(db, user, doc, state, message=f"'{normalized}'{_ro(normalized)} 적었어요.", field_row=row)
    if free_text and kind == "text" and _talk_like(normalized):  # 말끝·부탁("~로 해 줘")을 떼고도 문장이면
        # 일반 칸(기관명·관계 등)에 대화 문장: AI 가 답만 뽑고 "이렇게 적을까요?"로 확인. 못 뽑으면 다시 묻는다
        field = {"label": spec["label"], "guide": _guide_text(spec)}
        out = call_llm("extract_answer", doc_llm.extract_answer, _check_extract, msg, field)
        if not out["answer"]:
            name = display_name(spec)
            _save(db, doc, state)
            return _response(db, user, doc, state, message=f"'{name}'에 쓸 내용만 짧게 알려 주세요.")
        state["confirm_text"] = {"field": current, "text": answer_extract.strip_tail(out["answer"])}
        _save(db, doc, state)
        return _response(db, user, doc, state)
    if current in state["skipped"]:
        state["skipped"].remove(current)
    _complete(row, [{"text": normalized, "source": "user"}])
    state["pending"] = None
    _save(db, doc, state)
    return _response(db, user, doc, state, message="적었어요.", field_row=row)
