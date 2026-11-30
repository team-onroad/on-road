"""문서 AI 실제 함수. 백엔드 app/doc_llm.py 가 LLM_MODE=real 일 때 쓴다.

함수 형식은 목 함수(backend/app/llm_mock.py 의 route_message·assist_field)와 같다.
- 이름·전화번호·생년월일·주소·민감 칸(주민등록번호·계좌·서명) 값은 받지 않는다 (api.md 1.6).
- 대화·작성 내용은 로그·예외 메시지에 넣지 않는다.
- 테스트는 generate 인자로 가짜 LLM 을 넣는다.
"""

import json
import re
from collections.abc import Callable

from docwriter.prompts import (
    ANSWER_DOC_SYSTEM,
    ANSWER_FIELD_SYSTEM,
    ASSIST_SYSTEM,
    EXTRACT_ANSWER_SYSTEM,
    READ_FORM_SYSTEM,
    READ_RISK_SYSTEM,
    ROUTE_CHAT_SYSTEM,
    ROUTE_DOCUMENT_SYSTEM,
)

Generate = Callable[[list[dict]], dict]

ACTIONS = ("tip", "outline", "draft", "revise")
CHAT_ROUTES = ("document", "other")
DOCUMENT_ROUTES = ("field", "policy", "counsel")
HISTORY_TURNS = 4
DEFAULT_MAX_CHARS = 1000
OTHER_FIELDS_MAX = 3  # 앞뒤 맥락용으로 넘기는 다른 칸 수
OTHER_FIELD_CHARS = 300
JSON_RETRIES = 1

_STATUS_TEXT = {"in_care": "보호 중", "leaving_soon": "퇴소 예정", "left_care": "퇴소함"}
_STAGE_TEXT = {"child": "아동", "teen": "청소년", "youth": "자립준비청년"}


class DocwriterFormatError(RuntimeError):
    pass


def _openai_generate(messages: list[dict], max_tokens: int = 900, quick: bool = False) -> dict:
    """quick: 답이 짧은 판단 (라우터 · 칸 답 뽑기). 짧게 기다리고 바로 다시 요청"""
    from rag.openai_client import _client, quick_client
    from rag.settings import get_rag_settings

    client = quick_client() if quick else _client()
    for _ in range(1 + JSON_RETRIES):
        resp = client.chat.completions.create(
            model=get_rag_settings().coach_model, temperature=0.4, max_tokens=max_tokens,
            response_format={"type": "json_object"}, messages=messages,
        )
        try:
            out = json.loads(resp.choices[0].message.content or "")
        except json.JSONDecodeError:
            continue
        if isinstance(out, dict):
            return out
    raise DocwriterFormatError("LLM 출력이 JSON 이 아닙니다.")  # 원문(작성 내용 포함 가능)은 넣지 않는다


def _text(v: object) -> str:
    return v.strip() if isinstance(v, str) else ""


def _history(history: list[dict]) -> list[dict]:
    turns = [h for h in history if h.get("role") in ("user", "assistant") and _text(h.get("content"))]
    return [{"role": h["role"], "content": str(h["content"])} for h in turns[-HISTORY_TURNS:]]


# ---------------- 라우터 ----------------


def route_message(message: str, history: list[dict], context: dict, generate: Generate | None = None) -> dict:
    """context["screen"] == "chat": {"route": document|other, "doc_hint"}
    context["screen"] == "document": {"route": field|policy|counsel, "doc_hint": None}
    형식이 틀리면 안전한 기본값(other / field)."""
    gen = generate or (lambda m: _openai_generate(m, max_tokens=200, quick=True))
    if context.get("screen") == "document":
        system = ROUTE_DOCUMENT_SYSTEM.format(
            document_title=context.get("document_title") or "서류",
            field_label=context.get("field_label") or "선택한 칸",
        )
        out = gen([{"role": "system", "content": system}, {"role": "user", "content": message}])
        route = out.get("route") if isinstance(out, dict) else None
        return {"route": route if route in DOCUMENT_ROUTES else "field", "doc_hint": None}

    out = gen([
        {"role": "system", "content": ROUTE_CHAT_SYSTEM},
        *_history(history),
        {"role": "user", "content": message},
    ])
    route = out.get("route") if isinstance(out, dict) else None
    if route not in CHAT_ROUTES:
        route = "other"
    hint = _text(out.get("doc_hint")) if isinstance(out, dict) and route == "document" else ""
    return {"route": route, "doc_hint": hint[:50] or None}


# ---------------- 칸 작성 도우미 ----------------


def _extra(field: dict) -> str:
    lines = []
    if _text(field.get("caution")):
        lines.append(f"- 주의: {field['caution']}")
    outline = [o for o in field.get("outline") or [] if _text(o)]
    if outline:
        lines.append("- 권장 순서: " + " → ".join(outline))
    if _text(field.get("example")):
        lines.append(f"- 양식 예시(형식 참고만): {field['example']}")
    if field.get("essay") or field.get("multiline"):
        lines.append("- 여러 문장으로 쓰는 서술형 칸이다.")
    else:
        lines.append("- 한 줄로 짧게 쓰는 칸이다.")
    return "\n".join(lines) + "\n"


def _context(req: dict) -> str:
    lines = []
    if req.get("stage") in _STAGE_TEXT:
        lines.append(f"쓰는 사람: {_STAGE_TEXT[req['stage']]}")
    if req.get("status") in _STATUS_TEXT:
        lines.append(f"상태: {_STATUS_TEXT[req['status']]}")
    if _text(req.get("context")):
        lines.append(f"상담에서 넘어온 요청: {req['context'][:200]}")
    others = [
        o for o in req.get("other_fields") or [] if _text(o.get("label")) and _text(o.get("text"))
    ][:OTHER_FIELDS_MAX]
    for o in others:
        lines.append(f"같은 서류의 다른 칸 「{o['label']}」: {o['text'][:OTHER_FIELD_CHARS]}")
    out = ""
    if lines:
        out += "\n[참고 맥락] (사실을 지어내는 데 쓰지 말고, 앞뒤가 맞게 쓰는 데만 참고)\n" + "\n".join(lines) + "\n"
    facts = [f for f in req.get("my_facts") or [] if _text(f)][:MY_FACTS_MAX]
    if facts:
        out += ("\n[내 정보] (사용자가 앱과 이 서류에 직접 넣은 사실. 이 칸과 관련 있는 것만 글에 자연스럽게 녹여 쓴다)\n"
                + "\n".join(f"- {f}" for f in facts) + "\n")
    return out


def _user_message(req: dict) -> str:
    current = _text(req.get("current_text"))
    return json.dumps({"지금_쓴_내용": current or "(비어 있음)", "요청": req.get("prompt", "")}, ensure_ascii=False)


MY_FACTS_MAX = 24

_BRACKET_RE = re.compile(r"\[[^\[\]\n]{1,30}\]")


def assist_field(req: dict, generate: Generate | None = None) -> dict:
    """req: document_title, field{label, guide, caution, outline, example, essay, multiline},
    current_text, prompt, stage, status, context, other_fields[{label, text}], my_facts[str], max_chars
    → {"action": tip|outline|draft|revise, "text"}"""
    field = req.get("field") or {}
    max_chars = int(req.get("max_chars") or DEFAULT_MAX_CHARS)
    system = ASSIST_SYSTEM.format(
        document_title=req.get("document_title") or "서류",
        label=field.get("label") or "",
        guide=field.get("guide") or "",
        extra=_extra(field),
        max_chars=max_chars,
        context=_context(req),
    )
    if req.get("intent") in ("draft", "revise"):
        system += (f'\n이번 요청 종류는 "{req["intent"]}"다. tip 으로 답하지 말고 칸에 들어갈 글을 쓴다.'
                   ' 요청에 담긴 말투·길이·더할 내용·뺄 내용을 그대로 따른다.')
    force = req.get("force_action")
    if force in ("draft", "revise"):
        # 대화형 작성: 사용자가 말한 내용으로 바로 칸을 채우거나 고친다 (넣을 내용 안내·문장 구조가 아님)
        system += (f'\n이번 요청 종류는 "{force}"로 정해져 있다. 사용자가 말한 사실과 [내 정보]만 써서 칸에 들어갈 글을 쓴다.')
        system += ('\n단, 사용자 말이 이 칸과 상관없는 잡담이면(예: "나 배고파", "졸려") 글을 쓰지 말고 '
                   'action 을 "tip"으로 하고, text 에 이 칸에 어떤 내용을 말해 주면 되는지 한 문장으로 묻는다 (해요체).')
    out = (generate or _openai_generate)([
        {"role": "system", "content": system},
        {"role": "user", "content": _user_message(req)},
    ])
    action = out.get("action") if isinstance(out, dict) else None
    if force in ("draft", "revise") and action in ("outline", "draft", "revise"):
        action = force
    text = _text(out.get("text") if isinstance(out, dict) else None)
    if action not in ACTIONS or not text:
        raise DocwriterFormatError("작성 도우미 출력 형식이 다릅니다.")
    current = _text(req.get("current_text"))
    if action == "revise" and not current:
        action = "draft"
    if action == "revise":
        # 사용자가 남긴 대괄호 빈칸이 고치면서 사라지면(지어낸 값으로 채운 것) 원래 글을 지킨다
        lost = sorted(set(_BRACKET_RE.findall(current)) - set(_BRACKET_RE.findall(text)))
        if lost:
            return {"action": "tip", "text": f"{', '.join(lost)} 빈칸을 먼저 채워 주시면 그 내용을 살려서 고쳐 드릴게요."}
    return {"action": action, "text": text[:max_chars]}


# ---------------- 대화로 채우기: 답 뽑기 ----------------


def extract_answer(message: str, field: dict, generate: Generate | None = None) -> dict:
    """일반 칸(기관명·관계·은행 등)만. 이름·주소·전화·계좌 같은 개인정보 칸은 백엔드가 규칙으로 뽑고 여기 보내지 않는다.
    → {"answer": str | None}"""
    system = EXTRACT_ANSWER_SYSTEM.format(label=field.get("label") or "", guide=field.get("guide") or "")
    out = (generate or (lambda m: _openai_generate(m, max_tokens=200, quick=True)))([
        {"role": "system", "content": system},
        {"role": "user", "content": message},
    ])
    answer = _text(out.get("answer")) if isinstance(out, dict) else ""
    return {"answer": answer[:200] or None}


def answer_field(question: str, field: dict, generate: Generate | None = None) -> dict:
    """칸에 대한 질문("여기 뭐 써?", "세대주가 엄마면?")에 답한다. field: document_title · label · section · guide ·
    example · options · answered(앞에서 적은 선택형 값). → {"answer": str, "value": str | None}"""
    if field.get("document"):  # 서류 전체 정보로 (다른 칸 · 필수 칸 · 유의사항 질문)
        system = ANSWER_DOC_SYSTEM.format(
            document_title=field.get("document_title") or "서류",
            document=json.dumps(field["document"], ensure_ascii=False),
        )
        out = (generate or (lambda m: _openai_generate(m, max_tokens=700, quick=True)))([
            {"role": "system", "content": system},
            {"role": "user", "content": question},
        ])
        answer = _text(out.get("answer")) if isinstance(out, dict) else ""
        value = _text(out.get("value")) if isinstance(out, dict) else ""
        return {"answer": answer[:900], "value": value[:100] or None}
    system = ANSWER_FIELD_SYSTEM.format(
        document_title=field.get("document_title") or "서류", label=field.get("label") or "",
        section=field.get("section") or "없음", guide=field.get("guide") or "없음", example=field.get("example") or "없음",
        options=", ".join(field.get("options") or []) or "없음", answered=field.get("answered") or "없음",
    )
    out = (generate or (lambda m: _openai_generate(m, max_tokens=300, quick=True)))([
        {"role": "system", "content": system},
        {"role": "user", "content": question},
    ])
    answer = _text(out.get("answer")) if isinstance(out, dict) else ""
    value = _text(out.get("value")) if isinstance(out, dict) else ""
    return {"answer": answer[:300], "value": value[:100] or None}


# ---------------- 올린 양식 읽기 ----------------

READ_FORM_TEXT_CHARS = 14000  # 글자 + [표 구조]
READ_FORM_FIELDS = 60

# 출력 한도는 양식 크기를 보고 정한다: 칸이 적은 양식은 빨리 끝나고, 많은 양식은 잘리지 않게
READ_FORM_TOKENS_BASE = 400       # 제목 · JSON 뼈대
READ_FORM_TOKENS_PER_FIELD = 60   # 칸 하나 (이름 · 묶음 · 종류 · 안내 15자) ≈ 45토큰 + 여유
READ_FORM_TOKENS_MIN = 1500
READ_FORM_TOKENS_MAX = 8000       # 아무리 커도 여기까지 (칸 60개 상한 기준으로 넉넉)
READ_FORM_FIELDS_PER_IMAGE = 25   # 사진 · 스캔은 글자를 모르니 쪽마다 이만큼 칸이 있다고 본다
_CELL_SPLIT = re.compile(r"\s*\|\s*")
_LABEL_BLANK = re.compile(r"[가-힣A-Za-z][^\s_:]*\s*:?\s*_{3,}")  # "성명: ____", "신청인 ______"


def estimate_fields(form_text: str | None, image_count: int = 0) -> int:
    """양식에 칸이 대략 몇 개인지. 표 구조가 있으면 표의 칸 수, 없으면 짧은 줄(칸 이름처럼 보이는 줄) 수"""
    if not form_text:
        return READ_FORM_FIELDS_PER_IMAGE * max(image_count, 1)
    text, _, table = form_text.partition("[표 구조]")
    if table.strip():
        cells = [c for line in table.splitlines() if not line.startswith("[") for c in _CELL_SPLIT.split(line) if c.strip()]
        n = len(cells)
    else:
        # 표 없는 양식: 밑줄 칸 이름("성명: ____")과 짧은 줄(칸 이름만 있는 줄)을 센다
        n = 0
        for line in text.splitlines():
            blanks = len(_LABEL_BLANK.findall(line))
            n += blanks or (1 if 0 < len(line.strip()) <= 25 else 0)
    n += text.count("□") // 3  # 선택지 묶음은 칸 하나지만 options 글자가 길다
    return max(1, min(n, READ_FORM_FIELDS))


def read_form_tokens(form_text: str | None, image_count: int = 0) -> int:
    want = READ_FORM_TOKENS_BASE + READ_FORM_TOKENS_PER_FIELD * estimate_fields(form_text, image_count)
    return max(READ_FORM_TOKENS_MIN, min(want, READ_FORM_TOKENS_MAX))


def _form_generate(messages: list[dict], max_tokens: int = READ_FORM_TOKENS_MIN) -> dict:
    """답이 한도에 걸려 잘리면 (finish_reason == "length") 한도를 두 배로 늘려 다시 부른다 (최대 READ_FORM_TOKENS_MAX)"""
    from rag.openai_client import _client
    from rag.settings import get_rag_settings

    model = get_rag_settings().form_read_model  # .env 의 FORM_READ_MODEL (기본 gpt-4.1-mini)
    tries = 0
    while tries <= JSON_RETRIES:
        resp = _client().with_options(timeout=90.0).chat.completions.create(
            model=model, temperature=0, max_tokens=max_tokens,
            response_format={"type": "json_object"}, messages=messages,
        )
        choice = resp.choices[0]
        if choice.finish_reason == "length" and max_tokens < READ_FORM_TOKENS_MAX:
            max_tokens = min(max_tokens * 2, READ_FORM_TOKENS_MAX)  # 잘림: 한도만 늘려 다시 (재시도 횟수에 안 셈)
            continue
        tries += 1
        try:
            out = json.loads(choice.message.content or "")
        except json.JSONDecodeError:
            continue
        if isinstance(out, dict):
            return out
    raise DocwriterFormatError("양식 읽기 출력이 JSON 이 아닙니다.")


def read_form(form_text: str | None, images: list[str], generate: Generate | None = None) -> dict:
    """기관에서 받은 양식 → 칸 목록. form_text(PDF 글자) 또는 images(data URL, 사진·스캔 쪽)를 받는다.
    → {"title": str, "fields": [dict]}. 양식 전체 글자를 옮겨 적게 하지 않는다 (출력 토큰·시간 절약)"""
    if form_text:
        content: object = form_text[:READ_FORM_TEXT_CHARS]
    else:
        content = [{"type": "image_url", "image_url": {"url": url, "detail": "high"}} for url in images]
    messages = [{"role": "system", "content": READ_FORM_SYSTEM}, {"role": "user", "content": content}]
    if generate is None:
        out = _form_generate(messages, read_form_tokens(form_text and form_text[:READ_FORM_TEXT_CHARS], len(images)))
    else:
        out = generate(messages)
    if not isinstance(out, dict):
        raise DocwriterFormatError("양식 읽기 출력 형식이 다릅니다.")
    fields = [f for f in out.get("fields") or [] if isinstance(f, dict) and _text(f.get("label"))]
    return {"title": _text(out.get("title"))[:100], "fields": fields[:READ_FORM_FIELDS]}


RISK_STATUSES = ("danger", "check", "ok", "unknown")
READ_RISK_MAX_TOKENS = 2000  # 값 10여 개 + 규칙 8개 판정·근거 문장


def read_risk(rules: dict, form_text: str | None, images: list[str], generate: Generate | None = None) -> dict:
    """서류 속 위험 찾기. rules 는 app/doc_risk.prompt_rules (판정 조건만). 최종 판정은 백엔드가 다시 확인한다.
    → {"values": dict, "findings": [{"rule_id", "status", "evidence"}]}"""
    rules_text = json.dumps(rules, ensure_ascii=False)
    if form_text:
        content: object = f"rules:\n{rules_text}\n\n서류:\n{form_text[:READ_FORM_TEXT_CHARS]}"
    else:
        content = [{"type": "text", "text": f"rules:\n{rules_text}"}] + [
            {"type": "image_url", "image_url": {"url": url, "detail": "high"}} for url in images
        ]
    messages = [{"role": "system", "content": READ_RISK_SYSTEM}, {"role": "user", "content": content}]
    out = generate(messages) if generate else _form_generate(messages, READ_RISK_MAX_TOKENS)
    if not isinstance(out, dict):
        raise DocwriterFormatError("위험 찾기 출력 형식이 다릅니다.")
    ids = {r["id"] for r in rules.get("rules", [])}
    findings = [
        {"rule_id": f["rule_id"], "status": f.get("status") if f.get("status") in RISK_STATUSES else "unknown",
         "evidence": _text(f.get("evidence")) or None}
        for f in out.get("findings") or [] if isinstance(f, dict) and f.get("rule_id") in ids
    ]
    values = out.get("values") if isinstance(out.get("values"), dict) else {}
    return {"values": values, "findings": findings}
