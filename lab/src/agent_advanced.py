from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    CompactMemoryManager,
    UserProfileStore,
    answer_from_facts,
    estimate_tokens,
    extract_profile_updates,
)
from model_provider import build_chat_model


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


class AdvancedAgent:
    """Agent B: recent messages + persistent User.md + compact summary."""

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}
        # Live mode là bonus, chưa bật.
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        return self._reply_offline(user_id, thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        return self.compact_memory.compaction_count(thread_id)

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        # 1-2. Rút fact ổn định, ghi xuống User.md (fact mới đè fact cũ cùng key).
        updates = extract_profile_updates(message)
        self.profile_store.learn(user_id, message)

        # 3. Đưa message vào compact memory (có thể kích hoạt nén).
        self.compact_memory.append(thread_id, "user", message)

        # 4. Prompt = User.md + summary + recent (đã gồm user hiện tại).
        prompt_tokens = self._estimate_prompt_context_tokens(user_id, thread_id)

        # 5. Trả lời từ bộ nhớ.
        response = self._offline_response(user_id, thread_id, message)

        # 6. Lưu câu trả lời và cập nhật counter.
        self.compact_memory.append(thread_id, "assistant", response)
        self.thread_prompt_tokens[thread_id] = self.thread_prompt_tokens.get(thread_id, 0) + prompt_tokens
        self.thread_tokens[thread_id] = (
            self.thread_tokens.get(thread_id, 0) + estimate_tokens(message) + estimate_tokens(response)
        )
        return {"response": response, "prompt_tokens": prompt_tokens, "profile_updates": updates, "mode": "offline"}

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        ctx = self.compact_memory.context(thread_id)
        total = estimate_tokens(self.profile_store.read_text(user_id))
        total += estimate_tokens(str(ctx["summary"]))
        total += sum(estimate_tokens(m["content"]) for m in ctx["messages"])  # type: ignore[union-attr]
        return total

    def _offline_response(self, user_id: str, thread_id: str, message: str) -> str:
        # User.md là nguồn duy nhất: fact đã rút lại không thể sống lại từ summary cũ.
        facts = self.profile_store.facts(user_id)
        return answer_from_facts(message, facts)

    def _maybe_build_langchain_agent(self):
        raise NotImplementedError("Live mode là bonus, chưa triển khai.")
