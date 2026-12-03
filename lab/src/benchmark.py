from __future__ import annotations

import json
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import estimate_tokens


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


COLUMNS = (
    "Agent",
    "Agent tokens only",
    "Prompt tokens processed",
    "Cross-session recall",
    "Response quality",
    "Memory growth (bytes)",
    "Compactions",
)

# Câu trả lời "từ chối / không biết" của agent offline -> không được điểm trả lời.
_REFUSAL_MARKERS = ("chưa có thông tin", "không biết", "không nhớ")
_CONCISE_TOKEN_LIMIT = 80


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def load_conversations(path: Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("conversations", [])
    return list(data)


def recall_points(answer: str, expected: list[str]) -> float:
    """1 nếu có đủ mọi chuỗi kỳ vọng, 0.5 nếu có một phần, 0 nếu không có / expected rỗng."""

    if not expected:
        return 0
    folded = _norm(answer)
    hits = sum(_norm(item) in folded for item in expected)
    if hits == len(expected):
        return 1
    return 0.5 if hits else 0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """Heuristic 0–5 (KHÔNG phải đánh giá ngữ nghĩa):

    - 3 × recall_points (đúng fact là phần nặng nhất)
    - +1 nếu thực sự trả lời (không rỗng, không phải câu từ chối)
    - +1 nếu ngắn gọn (<= 80 token ước lượng) — khớp preference "ngắn gọn" của user trong dataset
    """

    text = (answer or "").strip()
    if not text:
        return 0.0
    score = 3 * recall_points(text, expected)
    if not any(marker in _norm(text) for marker in _REFUSAL_MARKERS):
        score += 1
    if estimate_tokens(text) <= _CONCISE_TOKEN_LIMIT:
        score += 1
    return float(max(0.0, min(5.0, score)))


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """Giao thức (docs/contracts.md): nạp từng conversation vào training thread riêng, ngay sau đó
    hỏi từng câu recall trong một thread mới. Cộng counter của mọi thread (training + recall)."""

    users = list(dict.fromkeys(conv["user_id"] for conv in conversations))
    size_before = {user: agent.memory_file_size(user) for user in users}

    threads: list[str] = []
    recall_scores: list[float] = []
    quality_scores: list[float] = []

    for conv_index, conv in enumerate(conversations):
        conv_id = conv.get("id", f"conv-{conv_index}")
        user_id = conv["user_id"]

        train_thread = f"{agent_name}:{conv_id}:train"
        threads.append(train_thread)
        for turn in conv["turns"]:
            agent.reply(user_id, train_thread, turn)

        for q_index, item in enumerate(conv.get("recall_questions", [])):
            recall_thread = f"{agent_name}:{conv_id}:recall-{q_index}"
            threads.append(recall_thread)
            # Chỉ đưa câu hỏi cho agent; `expected_contains` chỉ dùng để chấm.
            answer = agent.reply(user_id, recall_thread, item["question"])["response"]
            recall_scores.append(recall_points(answer, item["expected_contains"]))
            quality_scores.append(heuristic_quality(answer, item["expected_contains"]))

    count = len(recall_scores)
    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=sum(agent.token_usage(t) for t in threads),
        prompt_tokens_processed=sum(agent.prompt_token_usage(t) for t in threads),
        recall_score=round(sum(recall_scores) / count, 4) if count else 0.0,
        response_quality=round(sum(quality_scores) / count, 4) if count else 0.0,
        memory_growth_bytes=sum(agent.memory_file_size(u) - size_before[u] for u in users),
        compactions=sum(agent.compaction_count(t) for t in threads),
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    lines = ["| " + " | ".join(COLUMNS) + " |", "|---|" + "---:|" * (len(COLUMNS) - 1)]
    for row in rows:
        lines.append(
            f"| {row.agent_name} | {row.agent_tokens_only} | {row.prompt_tokens_processed} | "
            f"{row.recall_score:.2f} | {row.response_quality:.2f} | {row.memory_growth_bytes} | {row.compactions} |"
        )
    return "\n".join(lines)


def run_suite(config, conversations: list[dict[str, Any]]) -> list[BenchmarkRow]:
    """Mỗi agent dùng một state_dir tạm mới -> không lệ thuộc lần chạy trước."""

    rows = []
    for name, cls in (("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)):
        with tempfile.TemporaryDirectory(prefix=f"day18-{name.lower()}-") as tmp:
            suite_config = replace(config, state_dir=Path(tmp))
            agent = cls(suite_config, force_offline=True)
            rows.append(run_agent_benchmark(name, agent, conversations, suite_config))
    return rows


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    root = Path(__file__).resolve().parents[2]
    config = load_config(root)

    suites = (
        ("Standard benchmark", root / "lab/raw-data/conversations.json"),
        ("Long-Context Stress benchmark", root / "lab/raw-data/advanced_long_context.json"),
    )
    print(
        f"Offline mode · compact_threshold_tokens={config.compact_threshold_tokens} · "
        f"compact_keep_messages={config.compact_keep_messages}"
    )
    for title, path in suites:
        conversations = load_conversations(path)
        turns = sum(len(c["turns"]) for c in conversations)
        questions = sum(len(c.get("recall_questions", [])) for c in conversations)
        print(f"\n## {title} ({len(conversations)} conversations, {turns} turns, {questions} recall questions)\n")
        print(format_rows(run_suite(config, conversations)))
    print("\nResponse quality = 3*recall + 1 (có trả lời) + 1 (<= 80 token); heuristic offline, không phải đánh giá ngữ nghĩa.")


if __name__ == "__main__":
    main()
