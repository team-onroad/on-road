"""생성된 답변의 환각 검사와 출처 표시 (계획서 7.3).

LLM 초안은 문장마다 근거 번호를 단다: {"sentences": [{"text": ..., "evidence": [1, 2]}], "missing": bool}.
문장 단위로 아래에 걸리면 그 문장을 버린다.
- 근거 번호가 없거나 범위 밖이다
- 그 문장이 단 근거에 없는 숫자(금액·기간·나이·날짜)가 들어 있다
  (단위만 다른 같은 금액은 통과, 근거에 금액이 하나뿐인데 다른 금액을 썼으면 그 금액으로 고쳐 남긴다)
- 사용자가 신청 가능하다·대상이다라고 단정한다
  ("온라인으로 신청할 수 있습니다" 같은 신청 방법 안내는 막지 않는다)
남은 문장이 없으면 근거 정책 이름만 알려주는 고정 문장으로 바꾼다.
남은 문장에는 "(출처: 복지로)" 처럼 근거 출처를 붙인다.
상담에서는 근거 끝에 [내 조건](앱에 등록된 정보와 앱 판정)이 붙는다. 그 근거로 쓴 문장은 "(출처: 내 등록 정보)"로 구분된다.
"ask"(등록 정보로 판단할 수 없을 때 사용자에게 묻는 질문 하나)는 검사를 통과하면 답 끝에 붙인다.
"""

import re
from dataclasses import dataclass

CHECK_NOTICE = "자세한 조건은 공식 원문에서 꼭 확인하시기 바랍니다."
PROFILE_LABEL = "내 등록 정보"
ASK_MAX = 80  # 추가 질문 글자 수 상한
MISSING_NOTICE = "질문하신 내용 중 일부는 제공된 자료에서 확인되지 않습니다. 담당 기관에 문의하시기 바랍니다."

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
_ASSERTION_RES = [
    re.compile(p)
    for p in (
        # 사용자를 가리키며 단정: "질문하신 분은 신청 가능합니다", "회원님은 지원 대상이에요"
        r"(분|님|당신|사용자)(은|는|도|이|께서)\s*.{0,15}?"
        r"(신청\s*가능|신청하실 수 있|받으실 수 있|대상(자)?(입니다|이에요|예요)|해당(합니다|돼요|됩니다))",
        # 자격을 단정: "자격이 됩니다", "자격이 있어요"
        r"자격(이|은)\s*(있습니다|있어요|됩니다|돼요|충분)",
    )
]
# LLM 이 문장 안에 직접 쓴 근거 표시 ("[1]", "(근거 2)", "(1, 3)") 는 지우고 출처 이름으로 다시 단다.
# evidence 칸을 빼먹고 이렇게만 쓴 경우도 있어, 표시 안의 번호도 근거 번호로 읽는다
_INLINE_CITE_RE = re.compile(r"\s*(\[\s*\d+(\s*,\s*\d+)*\s*\]|\(\s*(근거\s*)?\d+(\s*,\s*\d+)*\s*\))")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER_RE.findall(text)}


# 금액: "50만 원" · "500,000원" · "300천원" · "1.5억 원" 은 단위만 다르고 같은 돈이다.
# AI 가 근거의 금액을 다른 단위로 옮겨 쓴 문장을 '근거에 없는 숫자'로 버리지 않게 원 단위로 맞춰 본다
_AMOUNT_RE = re.compile(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(억|천만|백만|만|천)?\s*원")
_AMOUNT_UNIT = {None: 1, "천": 1_000, "만": 10_000, "백만": 1_000_000, "천만": 10_000_000, "억": 100_000_000}


def _amounts(text: str) -> list[tuple[set[str], int]]:
    """[(그 금액 표기에 들어 있는 숫자들, 원 단위 값)]"""
    out = []
    for m in _AMOUNT_RE.finditer(text):
        try:
            won = round(float(m.group(1).replace(",", "")) * _AMOUNT_UNIT[m.group(2)])
        except ValueError:
            continue
        out.append((_numbers(m.group(1)), won))
    return out


def unsupported_numbers(answer: str, evidence_text: str) -> set[str]:
    missing = _numbers(answer) - _numbers(evidence_text)
    if not missing:
        return missing
    have = {won for _, won in _amounts(evidence_text)}
    for nums, won in _amounts(answer):
        if won in have:
            missing -= nums
    return missing


def has_assertion(answer: str) -> bool:
    return any(r.search(answer) for r in _ASSERTION_RES)


def source_label(hit: dict) -> str:
    """"B: 2026년 자립정보북 | 대표" → "2026년 자립정보북". 출처 머리말이 없으면 정책명."""
    source = hit.get("source") or ""
    if not source:
        return hit["policy_name"]
    if ":" not in source:  # "정책 요약"처럼 머리말 없는 출처는 그대로
        return source.split("|")[0].strip() or hit["policy_name"]
    name = source.split(":", 1)[-1].split("|")[0].split(",")[0].strip()
    return name or hit["policy_name"]


def fallback_answer(policy_names: list[str]) -> str:
    names = ", ".join(dict.fromkeys(policy_names))
    return f"질문과 관련된 정책으로 {names}이(가) 있습니다. 아래 근거 원문을 함께 확인하시기 바랍니다. {CHECK_NOTICE}"


@dataclass(frozen=True)
class Checked:
    answer: str
    used: list[int]  # 답변이 실제로 쓴 근거(hits) 위치. 0부터
    fallback: bool


def _valid_refs(evidence: object, n: int) -> list[int]:
    if not isinstance(evidence, list):
        return []
    refs = [e for e in evidence if isinstance(e, int) and not isinstance(e, bool) and 1 <= e <= n]
    return list(dict.fromkeys(refs))


def won_text(won: int) -> str:
    """500000 → "50만 원", 10000000 → "1,000만 원", 12500 → "12,500원" (1억 원 이상은 "150,000,000원")"""
    if won < 100_000_000 and won >= 10_000 and won % 10_000 == 0:
        return f"{won // 10_000:,}만 원"
    return f"{won:,}원"


def fix_amounts(text: str, evidence_text: str) -> str | None:
    """문장의 금액이 근거와 다를 때 근거 금액으로 바꾼 문장. 못 고치면 None.
    근거(그 문장이 단 근거)에 서로 다른 금액이 딱 하나일 때만 고친다: 어느 금액인지 모르는데 바꾸면 더 틀릴 수 있다.
    금액이 아닌 숫자(나이 · 기간 · 날짜)가 근거와 다르면 고치지 않는다"""
    wons = {won for _, won in _amounts(evidence_text)}
    if len(wons) != 1:
        return None
    target = next(iter(wons))

    def repl(m: re.Match) -> str:
        try:
            won = round(float(m.group(1).replace(",", "")) * _AMOUNT_UNIT[m.group(2)])
        except ValueError:
            return m.group(0)
        return m.group(0) if won == target else won_text(target)

    fixed = _AMOUNT_RE.sub(repl, text)
    if fixed == text or unsupported_numbers(fixed, evidence_text):
        return None
    return fixed


def _check_sentence(sentence: object, hits: list[dict]) -> tuple[str, list[int]] | None:
    if not isinstance(sentence, dict) or not isinstance(sentence.get("text"), str):
        return None
    raw = sentence["text"]
    text = _INLINE_CITE_RE.sub("", raw).strip()
    inline = [int(n) for m in _INLINE_CITE_RE.finditer(raw) for n in re.findall(r"\d+", m.group())]
    evidence = sentence.get("evidence")
    refs = _valid_refs((evidence if isinstance(evidence, list) else []) + inline, len(hits))
    if not text or not refs:
        return None
    if has_assertion(text):
        return None
    if unsupported_numbers(text, _evidence_text(hits, refs)):
        fixed = _repair_refs(text, refs, hits)
        if fixed is not None:
            refs = fixed
        else:
            # 근거와 다른 금액: 그 문장이 단 근거에 금액이 하나뿐이면 그 금액으로 고쳐 남긴다 (여럿이면 버림)
            corrected = fix_amounts(text, _evidence_text(hits, refs))
            if corrected is None:
                return None
            text = corrected
    return text, [r - 1 for r in refs]


def _evidence_text(hits: list[dict], refs: list[int]) -> str:
    cited = [hits[r - 1] for r in refs]
    return "\n".join([h["policy_name"] for h in cited] + [h["content"] for h in cited])


_NUM_UNIT_RE = re.compile(r"(\d+(?:[.,]\d+)*)\s*([가-힣%]{0,2})")


def _squash(text: str) -> str:
    return re.sub(r"[\s,]", "", text)


def _repair_refs(text: str, refs: list[int], hits: list[dict]) -> list[int] | None:
    """AI 가 근거 번호를 같은 정책의 다른 조각으로 잘못 단 경우 맞는 조각을 더해 고친다 (평가로 찾음).

    고치는 조건 (하나라도 아니면 None → 그 문장은 버림)
    - 같은 정책의 조각만 더한다 (다른 정책 근거와 섞지 않음)
    - 빠진 숫자마다 '숫자+단위'(30만원 · 1인당 · 35천원)가 더한 조각에 그대로 있어야 한다
      (사용자가 질문에 쓴 나이 "20세" 같은 숫자가 우연히 다른 조각의 숫자와 맞아 살아나지 않게)
    """
    missing = unsupported_numbers(text, _evidence_text(hits, refs))
    need = {_squash(n) + u for n, u in _NUM_UNIT_RE.findall(text) if _squash(n) in missing}
    if not need:
        return None
    policies = {hits[r - 1].get("policy_key") for r in refs}
    if None in policies:
        return None  # 어느 정책 근거인지 모르면 고치지 않는다
    added = [i for i, h in enumerate(hits, 1)
             if i not in refs and h.get("policy_key") in policies and any(t in _squash(h["content"]) for t in need)]
    fixed = refs + added
    if not added or unsupported_numbers(text, _evidence_text(hits, fixed)):
        return None
    if not all(any(t in _squash(hits[i - 1]["content"]) for i in added) for t in need):
        return None
    return fixed


def check_ask(ask: object, hits: list[dict]) -> str | None:
    """추가 질문 하나. 근거에 없는 숫자 · 자격 단정 · 너무 긴 글이면 버린다"""
    if not isinstance(ask, str):
        return None
    text = _INLINE_CITE_RE.sub("", ask).strip()
    if not text or len(text) > ASK_MAX or has_assertion(text):
        return None
    if unsupported_numbers(text, _evidence_text(hits, list(range(1, len(hits) + 1)))):
        return None
    return text if text.endswith("?") else text.rstrip(".") + "?"


def finalize(draft: dict | None, hits: list[dict]) -> Checked:
    """문장별로 검사해 통과한 문장만 출처를 붙여 잇고, 끝에 확인 안내를 붙인다."""
    names = [h["policy_name"] for h in hits]
    sentences = draft.get("sentences") if isinstance(draft, dict) else None
    kept = [c for s in (sentences if isinstance(sentences, list) else []) if (c := _check_sentence(s, hits))]
    if not kept:
        return Checked(fallback_answer(names), list(range(len(hits))), fallback=True)

    parts = []
    used: list[int] = []
    for text, refs in kept:
        labels = ", ".join(dict.fromkeys(source_label(hits[r]) for r in refs))
        if text[-1] not in ".!?":
            text += "."
        parts.append(f"{text} (출처: {labels})")
        used.extend(refs)
    if draft.get("missing") is True:
        parts.append(MISSING_NOTICE)
    ask = check_ask(draft.get("ask"), hits)
    if ask:
        parts.append(ask)
    parts.append(CHECK_NOTICE)
    return Checked(" ".join(parts), sorted(set(used)), fallback=False)
