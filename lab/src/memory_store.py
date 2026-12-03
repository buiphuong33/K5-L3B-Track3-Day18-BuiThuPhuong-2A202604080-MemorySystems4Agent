from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}

PROFILE_HEADER = "# User Profile\n"
# Preference có thể nêu theo nhiều cách bổ sung nhau -> cộng dồn thay vì ghi đè.
ACCUMULATIVE_FIELDS = {"response_style", "interests"}


# ---------------------------------------------------------------------------
# Token estimator (dùng chung cho mọi agent và benchmark)
# ---------------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    """Ước lượng token xác định: ~4 ký tự / token, tối thiểu 1 cho chuỗi có nội dung."""

    stripped = (text or "").strip()
    if not stripped:
        return 0
    return max(1, math.ceil(len(stripped) / 4))


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


# ---------------------------------------------------------------------------
# User.md store
# ---------------------------------------------------------------------------

_FACT_LINE = re.compile(r"^- \*\*(?P<key>[a-z_]+)\*\*: (?P<value>.*)$")


@dataclass
class UserProfileStore:
    """Persistent storage for `User.md`: mỗi user một file `<root>/<slug>/User.md`."""

    root_dir: Path

    def __post_init__(self) -> None:
        self.root_dir = Path(self.root_dir)

    def path_for(self, user_id: str) -> Path:
        raw = unicodedata.normalize("NFC", str(user_id or ""))
        if not raw.strip():
            raise ValueError(f"Empty user id: {user_id!r}")
        slug = re.sub(r"[^a-z0-9_-]+", "_", raw.lower()).strip("_")[:40] or "user"
        # Luôn kèm hash của ID gốc: "A"/"a" không trùng trên Windows, tránh tên cấm như "con".
        slug = f"{slug}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}"
        path = (self.root_dir / slug / "User.md").resolve()
        if not path.is_relative_to(self.root_dir.resolve()):
            raise ValueError(f"User id escapes root: {user_id!r}")
        return path

    def read_text(self, user_id: str) -> str:
        path = self.path_for(user_id)
        return path.read_bytes().decode("utf-8") if path.exists() else ""

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        if not search_text:
            return False
        content = self.read_text(user_id)
        if search_text not in content:
            return False
        self.write_text(user_id, content.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        path = self.path_for(user_id)
        return path.stat().st_size if path.exists() else 0

    # --- helpers có cấu trúc cho Advanced agent --------------------------------
    def facts(self, user_id: str) -> dict[str, str]:
        result: dict[str, str] = {}
        for line in self.read_text(user_id).splitlines():
            match = _FACT_LINE.match(line.strip())
            if match:
                result[match.group("key")] = match.group("value")
        return result

    def upsert_facts(self, user_id: str, updates: dict[str, str]) -> bool:
        """Ghi/đè fact; fact mới thay fact cũ cùng key. Trả True nếu file thay đổi."""

        if not updates:
            return False
        current = self.facts(user_id)
        return self._save(user_id, current, merge_facts(current, updates))

    def learn(self, user_id: str, message: str) -> bool:
        """Rút fact (và fact bị phủ nhận) từ một message rồi lưu."""

        current = self.facts(user_id)
        return self._save(user_id, current, learn_facts(current, message))

    def _save(self, user_id: str, current: dict[str, str], merged: dict[str, str]) -> bool:
        if merged == current:
            return False
        # Giữ các dòng ghi chú tự do đã có trong User.md.
        other = [x for x in self.read_text(user_id).splitlines() if x.strip() and not _FACT_LINE.match(x.strip())]
        ordered = [k for k in PROFILE_FIELDS if k in merged] + [k for k in merged if k not in PROFILE_FIELDS]
        lines = (other or [PROFILE_HEADER.strip()]) + [f"- **{key}**: {merged[key]}" for key in ordered]
        self.write_text(user_id, "\n".join(lines) + "\n")
        return True


def merge_facts(current: dict[str, str], updates: dict[str, str]) -> dict[str, str]:
    merged = dict(current)
    for key, value in updates.items():
        if not value:
            continue
        if key in ACCUMULATIVE_FIELDS and merged.get(key):
            # Preference cộng dồn 2 phát biểu gần nhất; style dài/ngắn trái nhau thì thay thế.
            parts = [p for p in merged[key].split(" | ") if _fold(p) != _fold(value)]
            if key == "response_style":
                parts = [p for p in parts if _wants_long(p) == _wants_long(value)]
            value = " | ".join((parts + [value])[-2:])
        merged[key] = value
    return merged


def learn_facts(current: dict[str, str], message: str) -> dict[str, str]:
    """Bỏ fact bị phủ nhận ("không làm X nữa") rồi gộp fact mới."""

    kept = {k: v for k, v in current.items() if (k, _fold(v)) not in _retractions(message)}
    return merge_facts(kept, extract_profile_updates(message))


# ---------------------------------------------------------------------------
# Extraction heuristic
# ---------------------------------------------------------------------------

# Phủ định, quá khứ, giả định, chuyến đi tạm thời, câu đùa -> không phải fact hiện tại.
_NEGATIVE = re.compile(
    r"\b(?:không|chưa|chẳng)\s+(?:còn|sống|ở|làm|phải|thích|nuôi|có|là|quan tâm)\b"
    r"|\b(?:chỉ là|đùa|nếu|đừng|lúc đầu|trước đó|trước đây|hồi trước|ngày trước)\b"
    r"|\b(?:đi|ra|vào|bay ra) họp\b|\bcông tác\b|\bdu lịch\b|\bvề quê\b|\băn tết\b|\bghé\b|\bđi chơi\b"
    r"|\btừng\b(?!\s+bước)"
    r"|\b(?:sẽ|ước|giả sử|giá mà|dự định|định (?=chuyển|dọn|sống|làm|ở)|bao giờ|hôm qua|hôm kia|tối qua)\b"
)
_RETRACT = re.compile(r"\b(?:không|chẳng)\s+(?:còn\s+)?(?:sống|ở|làm|là|nuôi)\b")
_THIRD = re.compile(
    r"^(?:(?:vợ|chồng|bố|ba|mẹ|anh trai|chị gái|em gái|em trai|sếp|đồng nghiệp|hàng xóm|bạn thân)\b"
    r"|(?:bạn|anh|chị|em) (?:của )?(?:mình|tôi)\b)"
)
_FIRST = re.compile(r"^(?:(?:còn|giờ|hiện|thì) )*(?:mình|tôi)\b")
_CLAUSE_SPLIT = re.compile(r"\s*(?:[,;:]|\bnhưng\b|\bchứ\b|\bmặc dù\b|\bdù\b|\bcòn (?=mình\b|tôi\b))\s*", re.IGNORECASE)
_TITLES = (
    r"(?:(?:[A-Za-z]+\s+){1,3}?(?:engineer|manager|scientist|developer|analyst|designer|architect)\b"
    r"|(?:giáo viên|giảng viên|sinh viên|lập trình viên|nhân viên(?: \w+)?|bác sĩ|dược sĩ|y tá|luật sư"
    r"|kế toán|kiến trúc sư|kỹ sư(?: \w+){0,2}|nhà báo|nhà thiết kế|đầu bếp)\b)"
)
_PROFESSION = re.compile(r"\b(?:làm|là|sang|nghề|nghề nghiệp)\s+(?:nghề\s+|một\s+|vị trí\s+)?(" + _TITLES + ")", re.IGNORECASE)
_CAPITALS = r"([^\W\d_a-zà-ỹ]\w*(?:\s+[^\W\d_a-zà-ỹ]\w*)*)"
_PLACE_CUE = re.compile(
    r"(?:\bở|\btại|\b(?:chuyển|dọn)(?: nhà)? (?:sang|tới|đến|về|vào|ra)|\bsang|\bnơi ở.*\blà|\bnhà.*\blà)\s*$"
)
_TECH = re.compile(r"\b(?:python|ai|mlops|rag|llm|agent|machine learning|data|java|rust|golang|docker|kubernetes)\b")
_STYLE = re.compile(r"\b(?:ngắn|gọn|bullet|dài|chi tiết)\b")


def _wants_long(style: str) -> bool:
    return re.search(r"\b(?:dài|chi tiết)\b", _fold(style)) is not None and "ngắn" not in _fold(style)


def _is_question(sentence: str) -> bool:
    """Câu hỏi / yêu cầu nhắc lại, kể cả khi thiếu dấu '?'."""
    folded = _fold(sentence).strip().rstrip(".!")
    return (
        folded.endswith("?")
        or re.search(r"\b(?:gì|thế nào|ở đâu)\b", folded) is not None
        or re.search(r"\b(?:không|chưa|nào|phải không)$", folded) is not None
        or (re.match(r"(?:nhắc lại|tóm tắt)\b", folded) is not None and ":" not in folded)
    )


def _has_negative(text: str) -> bool:
    return _NEGATIVE.search(_fold(text)) is not None


def _own_clauses(sentence: str) -> list[str]:
    """Các mệnh đề nói về chính user; bỏ mệnh đề nói về người khác."""
    result, third = [], False
    for clause in (c.strip() for c in _CLAUSE_SPLIT.split(sentence)):
        if not clause:
            continue
        folded = _fold(clause)
        if _THIRD.match(folded):
            third = True
        elif _FIRST.match(folded):
            third = False
        if not third:
            result.append(clause)
    return result


def _clause_name(clause: str) -> str | None:
    match = re.search(
        r"(?:\b(?i:mình|tôi)\s+tên(?:\s+là)?|^(?i:tên)(?:\s+(?:của\s+)?(?:mình|tôi))?(?:\s+là)?"
        r"|\b(?i:tên)\s+(?:của\s+)?(?:mình|tôi)\s+là)\s+" + _CAPITALS, clause)
    if not match:
        return None
    words = []
    for word in match.group(1).split():
        if not word[0].isupper():
            break
        words.append(word)
    return " ".join(words) or None


def _clause_location(clause: str) -> str | None:
    found = None
    clause = normalize_text(clause)
    for location, pos in find_known_locations(clause):
        prefix = _fold(clause[:pos])
        if not re.search(r"\btừ\s*$", prefix) and _PLACE_CUE.search(prefix):
            found = location
    if found is None:  # địa danh ngoài danh sách: chỉ nhận khi nói rõ là nơi sống / chuyển đến
        match = re.search(
            r"\b(?:sống\s+(?:ở|tại)|(?:chuyển|dọn)(?:\s+nhà)?\s+(?:sang|tới|đến|về|vào|ra)(?:\s+ở)?)\s+" + _CAPITALS, clause)
        if match and not _PROFESSION.search(clause[match.start():]) and match.group(1)[0].isupper():
            found = " ".join(w for w in match.group(1).split() if w[0].isupper())
            if _TECH.search(_fold(found)):
                found = None
    return found


def _retractions(message: str) -> set[tuple[str, str]]:
    """Cặp (field, giá trị đã casefold) mà user nói không còn đúng."""
    result: set[tuple[str, str]] = set()
    for sentence in split_sentences(message):
        if _is_question(sentence):
            continue
        for clause in _own_clauses(sentence):
            folded = _fold(clause)
            if not _RETRACT.search(folded):
                continue
            result.update(("location", _fold(x)) for x, _ in find_known_locations(clause))
            result.update(("profession", _fold(m.group(1))) for m in _PROFESSION.finditer(clause))
            pet = _PET.search(clause)
            if pet:
                result.add(("pet", _fold(pet.group(1))))
    return result


_PET = re.compile(r"\bnuôi\s+(?:một\s+)?(?:bé\s+|con\s+|chú\s+)?(\w+(?:\s+tên\s+(?:là\s+)?\w+)?)", re.IGNORECASE)


def _sentence_facts(sentence: str) -> dict[str, str]:
    facts: dict[str, str] = {}
    own = _own_clauses(sentence)
    # "Mình đùa thôi, mình làm X": cả câu là đùa, trừ khi user khẳng định lại bằng "vẫn".
    if own and re.match(r"(?:mình|tôi) (?:chỉ )?(?:nói )?đùa", _fold(own[0])) and "vẫn" not in _fold(sentence):
        return {}
    good = [c for c in own if not _has_negative(c)]
    for clause in good:
        name = _clause_name(clause)
        if name:
            facts["name"] = name
        location = _clause_location(clause)
        if location:
            facts["location"] = location
        for match in _PROFESSION.finditer(clause):
            facts["profession"] = match.group(1).strip()
        for key, label in (("favorite_drink", "đồ uống"), ("favorite_food", "món ăn")):
            match = re.search(
                label + r" yêu thích(?:\s+(?:của (?:mình|tôi)|hiện tại|mới|giờ|bây giờ|vẫn))*\s+là\s+(.+?)[.!]*$",
                clause, re.IGNORECASE)
            if match:
                facts[key] = match.group(1).strip()
        pet = _PET.search(clause)
        if pet:
            facts["pet"] = pet.group(1)

    text = ", ".join(good)
    if "trả lời" in _fold(text):
        style = re.sub(r"^.*trả lời[\s,]*", "", text, flags=re.IGNORECASE).rstrip(".! ")
        if _STYLE.search(_fold(style)):
            facts["response_style"] = style[:160]

    own_text = ", ".join(own)
    interest = re.search(r"\b(thích|quan tâm(?:\s+\w+)*?\s+(?:đến|tới))\s+(.+?)[.!]*$", own_text, re.IGNORECASE)
    if interest and not _has_negative(own_text[: interest.end(1)]) and _TECH.search(_fold(interest.group(2))):
        facts["interests"] = interest.group(2)[:160]
    return facts


def extract_profile_updates(message: str) -> dict[str, str]:
    """Rút fact hiện tại của chính user; bỏ câu hỏi, phủ định, người khác và nhiễu."""

    facts: dict[str, str] = {}
    before_previous: dict[str, str] = {}
    for sentence in split_sentences(message):
        if re.match(r"(?:đó|nãy|vừa rồi|mình|tôi)\b.{0,20}\bđùa\b", _fold(sentence)) and not _sentence_facts(sentence):
            facts = dict(before_previous)  # "… Đó chỉ là câu đùa." -> bỏ fact của câu liền trước
            continue
        before_previous = dict(facts)
        if not _is_question(sentence):
            facts = merge_facts(facts, _sentence_facts(sentence))
    return facts


# ---------------------------------------------------------------------------
# Compact memory
# ---------------------------------------------------------------------------

_NOTE_WORDS = 24


def _note(message: dict[str, str]) -> str:
    """Câu nhiều thông tin nhất (số, tên riêng, lời dặn nhớ) thay vì chỉ lấy đầu message."""
    best, best_score = "", -1
    for sentence in split_sentences(message.get("content", "")):
        words = sentence.split()[:_NOTE_WORDS]
        score = _note_score(" ".join(words))
        if score > best_score:
            best, best_score = " ".join(words) + ("…" if len(sentence.split()) > _NOTE_WORDS else ""), score
    return f"{message.get('role', 'user')}: {best}" if best else ""


def _note_score(text: str) -> int:
    words = text.split()
    score = 2 * sum(any(ch.isdigit() for ch in w) for w in words)
    score += sum(w[0].isupper() for w in words[1:])
    return score + 3 * len(re.findall(r"\b(?:nhớ|deadline|quan trọng|quyết định|bài học)\b", _fold(text)))


def _add_notes(notes: list[str], messages: list[dict[str, str]], limit: int) -> list[str]:
    result = list(notes)
    for message in messages:
        note = _note(message)
        # Câu trả lời của agent lặp lại hồ sơ/ack nên không cần chiếm chỗ ghi chú.
        if note and note not in result and message.get("role") == "user":
            result.append(note)
    while len(result) > max(1, limit):  # bỏ ghi chú ít thông tin nhất, hoà thì bỏ cũ nhất
        result.pop(min(range(len(result)), key=lambda k: (_note_score(result[k]), k)))
    return result


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """Tóm tắt heuristic: fact hiện hành + các ghi chú nhiều thông tin nhất."""

    facts: dict[str, str] = {}
    for message in messages:
        if message.get("role") == "user":
            facts = learn_facts(facts, message.get("content", ""))
    return _render_summary(facts, _add_notes([], messages, max_items))


def _render_summary(facts: dict[str, str], notes: list[str]) -> str:
    lines: list[str] = []
    if facts:
        lines.append("Facts: " + "; ".join(f"{PROFILE_FIELDS.get(k, k)}: {v}" for k, v in facts.items()))
    if notes:
        lines.append("Notes: " + " | ".join(notes))
    return "\n".join(lines)


@dataclass
class CompactMemoryManager:
    """Giữ recent messages nguyên văn; khi vượt ngưỡng, dồn phần cũ vào summary."""

    threshold_tokens: int
    keep_messages: int
    max_notes: int = 6
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def _thread(self, thread_id: str) -> dict[str, object]:
        if thread_id not in self.state:
            self.state[thread_id] = {"messages": [], "summary": "", "compactions": 0, "facts": {}, "notes": []}
        return self.state[thread_id]

    def context_tokens(self, thread_id: str) -> int:
        thread = self._thread(thread_id)
        total = estimate_tokens(str(thread["summary"]))
        return total + sum(estimate_tokens(m["content"]) for m in thread["messages"])  # type: ignore[index]

    def append(self, thread_id: str, role: str, content: str) -> None:
        thread = self._thread(thread_id)
        thread["messages"].append({"role": role, "content": content})  # type: ignore[union-attr]
        if self.context_tokens(thread_id) > self.threshold_tokens:
            self._compact(thread)

    def _compact(self, thread: dict[str, object]) -> None:
        messages: list[dict[str, str]] = thread["messages"]  # type: ignore[assignment]
        keep = max(0, self.keep_messages)
        old = messages[:-keep] if keep else list(messages)
        if not old:
            return  # phần recent tự nó đã vượt ngưỡng: không có gì để nén
        facts: dict[str, str] = thread["facts"]  # type: ignore[assignment]
        for message in old:
            if message["role"] == "user":
                facts = learn_facts(facts, message["content"])
        notes = _add_notes(thread["notes"], old, self.max_notes)  # type: ignore[arg-type]
        thread["facts"], thread["notes"] = facts, notes
        thread["messages"] = messages[len(old):]
        thread["summary"] = _render_summary(facts, notes) or "Notes: lịch sử cũ không có nội dung cần giữ."
        thread["compactions"] = int(thread["compactions"]) + 1  # type: ignore[arg-type]

    def context(self, thread_id: str) -> dict[str, object]:
        thread = self._thread(thread_id)
        return {
            "messages": [dict(m) for m in thread["messages"]],  # type: ignore[union-attr]
            "summary": str(thread["summary"]),
            "compactions": int(thread["compactions"]),  # type: ignore[arg-type]
        }

    def compaction_count(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        return int(thread["compactions"]) if thread else 0  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Offline answering (dùng chung cho Baseline và Advanced để so sánh công bằng)
# ---------------------------------------------------------------------------

_FIELD_KEYWORDS = {
    "name": ("tên", "là ai"),
    "location": ("ở đâu", "nơi ở", "sống", "còn ở", "đang ở"),
    "profession": ("nghề", "làm gì", "công việc"),
    "response_style": ("style", "kiểu trả lời", "cách trả lời"),
    "favorite_drink": ("đồ uống", "uống gì"),
    "favorite_food": ("món ăn", "ăn gì"),
    "pet": ("nuôi", "thú cưng"),
    "interests": ("quan tâm", "là ai"),
}
_RECALL_CUES = ("nhắc lại", "là gì", "tóm tắt", "nhớ lại", "bạn biết", "cho mình biết")


def is_recall_request(message: str) -> bool:
    folded = _fold(message)
    return "?" in message or any(cue in folded for cue in _RECALL_CUES)


def requested_fields(message: str) -> list[str]:
    folded = _fold(message)
    return [key for key, words in _FIELD_KEYWORDS.items() if any(w in folded for w in words)]


def answer_from_facts(message: str, facts: dict[str, str]) -> str:
    """Trả lời xác định: chỉ nêu giá trị fact hiện hành, không lặp lại câu của user."""

    if not is_recall_request(message):
        return "Đã ghi nhận."
    known = [(k, facts[k]) for k in requested_fields(message) if facts.get(k)]
    if not known:
        return "Mình chưa có thông tin này trong bộ nhớ."
    return "; ".join(f"{PROFILE_FIELDS[k]}: {v}" for k, v in known) + "."
