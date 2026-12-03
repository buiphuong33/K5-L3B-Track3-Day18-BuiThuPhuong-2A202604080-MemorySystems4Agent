"""Test hồi quy bổ sung: các lỗi tìm được bằng câu ngoài dataset."""
import pytest

from agent_advanced import AdvancedAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore, estimate_tokens, extract_profile_updates


@pytest.mark.parametrize("text", [
    "Bạn mình sống ở Vinh.",
    "Mình mới về quê ở Cần Thơ ăn Tết.",
    "Mình không thích Python.",
    "Mình không làm data engineer nữa.",
    "Mình có sống ở Huế không",
    "Hôm qua mình ở Hà Nội để gặp khách hàng.",
    "Mình sẽ chuyển sang Tokyo vào năm sau.",
    "Giả sử mình làm product manager thì sao.",
    "Mình làm product manager. Đó chỉ là câu đùa.",
])
def test_noise_is_not_stored(text):
    assert extract_profile_updates(text) == {}


@pytest.mark.parametrize("text,expected", [
    ("Mình tên Lan.", {"name": "Lan"}),
    ("Mình đang làm kế toán ở Nam Định.", {"profession": "kế toán", "location": "Nam Định"}),
    ("Nghề của mình là giáo viên.", {"profession": "giáo viên"}),
    ("Món ăn yêu thích của mình là phở, không phải bún.", {"favorite_food": "phở"}),
])
def test_other_phrasings(text, expected):
    assert extract_profile_updates(text) == expected


def test_retracted_fact_is_removed(tmp_path):
    agent = AdvancedAgent(load_config(tmp_path), force_offline=True)
    agent.profile_store = UserProfileStore(tmp_path / "profiles")
    agent.reply("u", "t", "Mình làm data engineer.")
    agent.reply("u", "t", "Mình không làm data engineer nữa.")
    assert "data engineer" not in agent.reply("u", "new", "Mình làm nghề gì?")["response"]


def test_case_variants_are_separate_users_and_free_notes_survive(tmp_path):
    store = UserProfileStore(tmp_path)
    store.write_text("A", "Ghi chú tự do")
    assert store.read_text("a") == ""
    store.upsert_facts("A", {"name": "An"})
    assert "Ghi chú tự do" in store.read_text("A") and store.facts("A") == {"name": "An"}


def test_summary_keeps_informative_note_and_is_shorter():
    manager = CompactMemoryManager(threshold_tokens=80, keep_messages=2)
    old = ["Nội dung phụ không quan trọng lắm. " * 8 + "Deadline dự án Alpha là ngày 5 tháng 3."]
    old += ["Nội dung phụ. " * 20 + str(i) for i in range(12)]
    for text in old:
        manager.append("t", "user", text)
    summary = manager.context("t")["summary"]
    assert "Alpha là ngày 5 tháng 3" in summary
    assert estimate_tokens(summary) < sum(map(estimate_tokens, old)) / 2
