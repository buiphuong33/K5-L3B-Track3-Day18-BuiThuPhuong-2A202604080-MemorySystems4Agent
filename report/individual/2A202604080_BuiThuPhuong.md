# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Bùi Thu Phương
- MSSV: 2A202604080
- Link repo: https://github.com/buiphuong33/K5-L3B-Track3-Day18-BuiThuPhuong-2A202604080-MemorySystems4Agent
- Commit code đã chạy: commit chứa báo cáo này (log trong `lab/results/` được tạo từ đúng code `lab/src/` của commit đó; base trước khi làm bài là `fab9df1`).
- Môi trường: Python 3.13.1, Windows 11, PowerShell 5.1, chạy offline (`LAB_FORCE_OFFLINE` không cần, không đặt `LLM_PROVIDER`).

Các lệnh để tái hiện (khi làm bài, test chạy bằng Python 3.13.1 có sẵn trên máy):

```powershell
python -m venv .venv; .venv\Scripts\Activate.ps1
python -m pip install -r lab/config/requirements.txt
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q 2>&1 | Tee-Object lab/results/pytest-core.txt
python lab/tools/test_lab.py lab/tests/student -q 2>&1 | Tee-Object lab/results/pytest-student.txt
python lab/src/benchmark.py 2>&1 | Tee-Object lab/results/benchmark.txt
```

Kết quả: `FROZEN OK 39/39`, core 27 passed, student 20 passed (4 test bắt buộc + 16 ca bổ sung), toàn bộ `python lab/tools/test_lab.py -q` 67 passed; mọi lệnh thoát với mã 0.

## Thiết kế CP1–CP3

**Ba lớp memory của Advanced** (`lab/src/agent_advanced.py`):

1. _Short-term / recent_: `CompactMemoryManager` giữ nguyên văn `compact_keep_messages` message gần nhất của từng thread.
2. _Persistent profile_: `UserProfileStore` ghi `state/profiles/<user>/User.md`, đọc lại được sau khi tạo instance mới vì nằm trên đĩa, không phải dict trong RAM.
3. _Compact summary_: khi `summary + messages` vượt `threshold_tokens`, phần message cũ (trừ recent) được chuyển vào summary gồm `Facts:` (fact rút được, cộng dồn qua các lần nén) và `Notes:` (tối đa 6 ghi chú của user; mỗi message lấy câu nhiều thông tin nhất — có số, tên riêng, lời dặn nhớ — tối đa 24 từ, bỏ trùng). Counter chỉ tăng khi thật sự có message cũ bị nén; mỗi thread có state riêng.

Mỗi lượt `_reply_offline`: `learn`: bỏ fact bị phủ nhận, ghi fact mới vào `User.md` → append vào compact memory → đo prompt = `User.md` + summary + recent (đã gồm câu user hiện tại đúng một lần) → trả lời → append câu trả lời và cộng counter.

**Baseline** (`lab/src/agent_baseline.py`) chỉ có lịch sử của thread; prompt mỗi lượt là toàn bộ lịch sử thread; không tạo `User.md`, `memory_file_size = 0`.

**Estimator** (`estimate_tokens`): `ceil(len(text.strip()) / 4)`, chuỗi rỗng/khoảng trắng = 0. Một hàm duy nhất dùng chung cho cả hai agent và benchmark.

**Định dạng hồ sơ**: markdown có cấu trúc, mỗi fact một dòng `- **<field>**: <giá trị>` theo `PROFILE_FIELDS`. Fact thường (tên, nơi ở, nghề, đồ uống, món ăn, thú cưng) thì giá trị mới **thay** giá trị cũ; preference (`response_style`, `interests`) **cộng dồn** 2 phát biểu gần nhất, vì người dùng nói style theo nhiều cách bổ sung nhau.

**Correction và nhiễu** (`extract_profile_updates`, `learn_facts`):

- Bỏ câu hỏi, kể cả khi thiếu dấu `?`.
- Tách câu thành mệnh đề; bỏ mệnh đề phủ định, quá khứ, tương lai, giả định, chuyến đi tạm thời, câu đùa, hoặc nói về người khác (“Bạn mình sống ở Vinh”).
- “Đó chỉ là câu đùa.” bỏ fact của câu liền trước. “Mình không làm X nữa.” xoá X khỏi hồ sơ dù chưa có nghề mới.
- “từ Huế sang Đà Nẵng” → Đà Nẵng. Style dài/ngắn trái nhau thì thay thế, không cộng dồn.

**Câu trả lời offline** (`answer_from_facts`, dùng chung hai agent): xác định field được hỏi bằng từ khoá, trả lời chỉ bằng giá trị fact hiện hành, không lặp lại câu user → response không vô tình chứa fact đã hết hiệu lực.

**Tách user và bảo vệ đường dẫn** (`UserProfileStore.path_for`): tên thư mục = phần đọc được + 16 ký tự SHA-256 của ID gốc. Nhờ vậy `A` và `a` không dùng chung file trên Windows; đường dẫn luôn nằm trong `root_dir`. Ghi chú tự do trong `User.md` được giữ khi cập nhật fact.

## Hai bảng benchmark CP4

Log đầy đủ: `lab/results/benchmark.txt` (threshold 600 token, keep 4 message — giá trị mặc định của `LabConfig`).

**Standard benchmark** (10 conversations, 101 turns, 14 recall questions)

| Agent    | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
| -------- | ----------------: | ----------------------: | -------------------: | ---------------: | --------------------: | ----------: |
| Baseline |              2199 |                   10044 |                 0.00 |             1.00 |                     0 |           0 |
| Advanced |              2354 |                   19206 |                 1.00 |             5.00 |                   426 |           0 |

**Long-Context Stress benchmark** (1 conversation, 16 turns, 3 recall questions)

| Agent    | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
| -------- | ----------------: | ----------------------: | -------------------: | ---------------: | --------------------: | ----------: |
| Baseline |              2538 |                   20996 |                 0.00 |             1.00 |                     0 |           0 |
| Advanced |              2629 |                    9382 |                 1.00 |             5.00 |                   416 |          13 |

**Recall**: chuẩn hoá NFC + `casefold()` cả câu trả lời và chuỗi kỳ vọng; đủ mọi chuỗi = 1, một phần = 0.5, không có hoặc expected rỗng = 0; điểm suite là trung bình theo câu hỏi.

**Response quality (0–5)** = `3 × recall` + `1` nếu thực sự trả lời (không rỗng, không phải câu “chưa có thông tin”) + `1` nếu ngắn gọn (≤ 80 token ước lượng, khớp preference “ngắn gọn” trong dataset). Đây là heuristic offline, **không** phải đánh giá ngữ nghĩa của model thật: nó không đo văn phong, độ đúng ngữ pháp hay việc trả lời có theo “3 bullet” không. Baseline được 1.00 vì nó trả lời “chưa có thông tin” (ngắn nhưng không trả lời).

**Phạm vi phép đo**:

- _Agent tokens only_: tổng `estimate_tokens(user) + estimate_tokens(response)` của mọi lượt, gồm cả lượt recall, không cộng lịch sử lặp lại.
- _Prompt tokens processed_: tổng context mỗi lượt (Baseline: toàn bộ lịch sử thread; Advanced: `User.md` + summary + recent), cộng trên training thread và mọi recall thread.
- _Memory growth_: tổng `file_size` sau − trước của các user trong suite.
- _Compactions_: tổng trên mọi thread của suite.

**Giao thức** (`run_agent_benchmark`, `run_suite`): mỗi (suite, agent) dùng một `tempfile.TemporaryDirectory` mới qua `dataclasses.replace(config, state_dir=...)`; hai agent nhận cùng conversation theo cùng thứ tự; học xong conversation nào hỏi recall ngay, mỗi câu một thread mới chưa có message; agent chỉ nhận `question`, `expected_contains` chỉ dùng trong hàm chấm; hồ sơ giữ nguyên giữa các conversation cùng suite. Test spy `test_benchmark_protocol_uses_fresh_recall_and_counts_all_threads` pass.

**Đối chiếu hai lần chạy**: chạy `python lab/src/benchmark.py` hai lần liên tiếp, so sánh output bằng `cmp` → giống hệt từng byte. Offline hoàn toàn xác định và state tạm được dọn sau mỗi suite.

## Phân tích và test CP5

**Recall qua instance mới.** Baseline = 0 ở cả hai suite vì mỗi câu recall nằm trong thread mới, Baseline không còn lịch sử nào. Advanced = 1.0 vì đọc `User.md` từ đĩa; test `test_advanced_recalls_after_instance_restart` và test cá nhân `test_cross_session_recall` đều tạo lại `AdvancedAgent` từ cùng `state_dir` rồi mới hỏi.

**Vì sao Advanced tốn hơn ở hội thoại ngắn.** Ở Standard, Advanced xử lý 19 206 prompt token, gần **1.9 lần** Baseline (10 044). Mỗi conversation chỉ ~10 câu ngắn, chưa lần nào vượt ngưỡng 600 token nên compact không xảy ra (0 compactions) — nhưng lượt nào Advanced cũng mang thêm `User.md` (tối đa khoảng 100 token) vào prompt, kể cả 14 lượt recall. Khi lịch sử còn ngắn, chi phí cố định của profile lớn hơn phần lịch sử tiết kiệm được.

**Compact thay đổi prompt load ở thread dài.** Ở Stress, mỗi turn dài vài trăm token. Prompt Baseline tăng gần bậc hai theo số lượt (lượt thứ n mang cả n−1 lượt trước) → 20 996 token. Advanced nén 13 lần, prompt mỗi lượt bị chặn quanh `profile + summary + 4 recent` → 9 382 token, còn **~45%** Baseline. Test `test_compact_reduces_prompt_load_on_long_thread` (core) và test cá nhân cùng tên (yêu cầu Advanced < ½ Baseline) xác nhận xu hướng này.

**Token hội thoại khác token prompt.** _Agent tokens only_ gần như bằng nhau (2199 vs 2354; 2538 vs 2629) vì hai agent nhận cùng input, chỉ khác câu trả lời (Advanced trả lời dài hơn khi có fact). Khác biệt chi phí thật nằm ở _prompt tokens processed_ — đó mới là thứ trả tiền khi gọi LLM thật.

**Memory growth.** `User.md` tăng 426 byte (Standard) và 416 byte (Stress). Nhỏ vì chỉ lưu fact có cấu trúc và preference giới hạn 2 phát biểu × 160 ký tự. Nếu lưu câu nguyên văn, file sẽ phình theo thời gian và chính nó trở thành chi phí prompt mỗi lượt.

**Rủi ro summary/profile giữ sai fact.**

- Extraction là quy tắc từ khoá, không hiểu nghĩa. Cách nói ngoài quy tắc có thể bị bỏ sót hoặc ghi sai. Nghề tiếng Việt và địa danh lạ chỉ nhận theo một số mẫu.
- Summary chọn một câu cho mỗi message và giữ 6 ghi chú, nên vẫn mất chi tiết.
- Một fact sai đã vào `User.md` sẽ bị lặp lại ở mọi phiên sau cho tới khi có câu đính chính khớp heuristic.
- Recall bằng so khớp chuỗi: câu trả lời chứa đúng chuỗi vẫn có thể kèm fact sai; vì vậy test correction kiểm tra cả chuỗi **không** được xuất hiện.

**Bốn test cá nhân** (`lab/tests/student/test_agents.py`, log `lab/results/pytest-student.txt`), tất cả dùng `tmp_path`:

1. `test_user_markdown_read_write_edit`: đọc user chưa có file = rỗng/0 byte; ghi, sửa đúng một lần, sửa chuỗi không còn → False; `upsert_facts` đè nghề cũ; hai user khác file; `file_size` khớp số byte UTF-8.
2. `test_compact_trigger`: ngưỡng 120 token, 13 lượt dài → ≥ 2 lần nén, thread khác vẫn 0; recent ≤ `keep_messages`; tên “Quang Minh” ở lượt đầu vẫn còn trong summary sau nhiều lần nén.
3. `test_cross_session_recall` — **ca ngoài dataset**: user “Thu Hoa”, Cần Thơ → Vũng Tàu, data engineer, nhiễu “Hải Phòng chỉ là nơi đi họp”. Baseline quên ở thread mới; Advanced instance mới trả lời đủ tên/nơi ở/nghề và không chứa Cần Thơ, Hải Phòng; user khác nhận “chưa có thông tin”.
4. `test_compact_reduces_prompt_load_on_long_thread`: 30 lượt dài → Advanced có nén, prompt < ½ Baseline; token hội thoại của cả hai ≥ tổng input.

**Lỗi đã tìm và sửa.** Lúc đầu 51 test pass, nhưng thử câu ngoài dataset vẫn thấy lỗi:

- “Bạn mình sống ở Vinh” bị ghi thành nơi ở; “không thích Python” bị ghi thành thích; “không làm data engineer nữa” lại ghi nghề đó.
- User `A` và `a` dùng chung file trên Windows; ghi fact làm mất ghi chú tự do.
- Câu yêu cầu nhắc lại không có `?` ghi đè `pet` thành “gì”.

Đã sửa và thêm `lab/tests/student/test_robustness.py`. Kiểm tra công bằng: 14 câu mới chưa dùng khi sửa cho kết quả **10/14**; bốn câu sai thuộc loại tương lai, giả định, “chưa bao giờ”, “hôm qua”. Sau khi sửa thêm thì đúng 14/14, nhưng con số này không còn độc lập vì đã sửa theo chính các câu đó. Recall hai dataset vẫn 1.0.

## Bonus và tự đánh giá

Không thực hiện bonus (B1 confidence threshold, B2 memory decay, B3 live mode). `confidence_threshold` trong config không được dùng; `_maybe_build_langchain_agent` ném `NotImplementedError`.

| Mã  | Tiêu chí                     |                                                                      Tự chấm |
| --- | ---------------------------- | ---------------------------------------------------------------------------: |
| C1  | Estimator                    |                                                                          5/5 |
| C2  | CRUD hồ sơ và đường dẫn      |                                                                        10/10 |
| C3  | Compact                      | 15/15 — giữ recent, fact, counter; chọn ghi chú nhiều thông tin; giảm prompt |
| C4  | Baseline và counter          |                                                                        10/10 |
| C5  | Persistent recall            |                                                                        15/15 |
| C6  | Correction, nhiễu, tách user |    10/10 — có rút lại fact, test ngoài dataset; giới hạn quy tắc đã nêu trên |
| C7  | Định nghĩa chỉ số            |               10/10 — đủ 6 chỉ số, công thức và giới hạn quality được ghi rõ |
| C8  | Giao thức benchmark          |                                                                        10/10 |
| C9  | Test cá nhân                 |                                                                          5/5 |
| C10 | Báo cáo và bằng chứng        |                                                                        10/10 |
|     | **Bắt buộc**                 |                                         **100/100** (tự chấm, TA quyết định) |
|     | **Bonus**                    |                                                                     **0/10** |

## AI, tài liệu tham khảo và khó khăn

- **Công cụ AI**: Claude Code (Anthropic) gợi ý code. Em đã đọc và kiểm tra lại code và viết báo cáo
- **Tài liệu**: `docs/contracts.md`, `docs/exercises.md`, `docs/RUBRIC.md`, `lab/src/vi_text.py` của đề. Không dùng dịch vụ hay API bên ngoài.
- **Khó khăn và quyết định**:
  - Phân biệt fact hiện tại với đính chính/nhiễu mà không dùng LLM → chọn tách mệnh đề và danh sách từ khoá phủ định.
  - Chọn trả lời chỉ bằng giá trị fact thay vì lặp lại câu user, để response không chứa fact cũ.
  - Chấp nhận Advanced tốn prompt hơn ở hội thoại ngắn thay vì bỏ profile khỏi prompt, vì profile là điều kiện để nhớ qua phiên.
