from __future__ import annotations

import unicodedata
from dataclasses import replace
from pathlib import Path

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import UserProfileStore, estimate_tokens


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def make_config(tmp_path: Path):
    """Config cô lập: state nằm trong tmp_path, ngưỡng compact nhỏ để nén xảy ra sớm."""

    base = load_config(tmp_path)
    return replace(
        base,
        state_dir=tmp_path / "state",
        compact_threshold_tokens=120,
        compact_keep_messages=2,
        live_mode=False,
    )


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    store = UserProfileStore(tmp_path / "profiles")
    assert store.read_text("minh") == ""
    assert store.file_size("minh") == 0

    path = store.write_text("minh", "# User Profile\n- **location**: Cần Thơ\n")
    assert path.name == "User.md" and path.exists()
    assert path.resolve().is_relative_to((tmp_path / "profiles").resolve())

    assert store.edit_text("minh", "Cần Thơ", "Vũng Tàu") is True
    assert store.edit_text("minh", "Cần Thơ", "x") is False  # không còn chuỗi cũ
    assert "Vũng Tàu" in store.read_text("minh") and "Cần Thơ" not in store.read_text("minh")

    # upsert: fact mới đè fact cũ cùng key, user khác không bị ảnh hưởng
    store.upsert_facts("minh", {"profession": "data engineer"})
    store.upsert_facts("minh", {"profession": "MLOps engineer"})
    store.upsert_facts("hoa", {"location": "Hải Phòng"})
    assert store.facts("minh")["profession"] == "MLOps engineer"
    assert "data engineer" not in store.read_text("minh")
    assert store.facts("hoa") == {"location": "Hải Phòng"}
    assert store.path_for("minh") != store.path_for("hoa")
    assert store.file_size("minh") == len(store.read_text("minh").encode("utf-8"))


def test_compact_trigger(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    agent = AdvancedAgent(config, force_offline=True)
    agent.reply("minh", "long", "Mình tên là Quang Minh.")
    for index in range(12):
        agent.reply("minh", "long", f"Ghi chú dài số {index} về pipeline dữ liệu và kiểm thử tích hợp. " * 4)
    agent.reply("minh", "short", "Xin chào")

    assert agent.compaction_count("long") >= 2
    assert agent.compaction_count("short") == 0  # counter riêng theo thread
    ctx = agent.compact_memory.context("long")
    assert len(ctx["messages"]) <= config.compact_keep_messages
    assert ctx["messages"][-1]["role"] == "assistant"
    assert "quang minh" in _norm(ctx["summary"])  # fact cũ sống sót qua nhiều lần nén


def test_cross_session_recall(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    # Ca ngoài dataset: địa danh khác, nghề khác, có đính chính và nhiễu.
    for agent in (baseline, advanced):
        agent.reply("hoa", "learn", "Mình tên là Thu Hoa. Mình đang sống ở Cần Thơ và làm data engineer.")
        agent.reply("hoa", "learn", "Mình không còn ở Cần Thơ nữa, giờ mình chuyển sang sống ở Vũng Tàu.")
        agent.reply("hoa", "learn", "Hải Phòng chỉ là nơi đi họp thôi.")

    question = "Mình tên gì, đang ở đâu và làm nghề gì?"
    assert "thu hoa" not in _norm(baseline.reply("hoa", "new", question)["response"])

    restarted = AdvancedAgent(config, force_offline=True)  # instance mới, cùng state_dir
    answer = _norm(restarted.reply("hoa", "new", question)["response"])
    assert "thu hoa" in answer and "vũng tàu" in answer and "data engineer" in answer
    assert "cần thơ" not in answer and "hải phòng" not in answer
    assert restarted.reply("khac", "new", question)["response"].startswith("Mình chưa có")


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    text = "Báo cáo vận hành dài về hàng đợi, retry và giám sát chi phí. " * 8
    for index in range(30):
        baseline.reply("ops", "long", f"{text}{index}")
        advanced.reply("ops", "long", f"{text}{index}")

    assert advanced.compaction_count("long") > 0
    assert baseline.compaction_count("long") == 0
    base_load = baseline.prompt_token_usage("long")
    adv_load = advanced.prompt_token_usage("long")
    assert 0 < adv_load < base_load / 2
    # Token hội thoại tính cùng estimator và gần như bằng nhau giữa hai agent
    assert advanced.token_usage("long") >= 30 * estimate_tokens(text)
    assert baseline.token_usage("long") >= 30 * estimate_tokens(text)
