# Handoff — Theme Image Set Studio (`AI_Social`)

> **Snapshot:** `2026-12-24`  
> **Branch:** `main`  
> **Latest pushed commit:** `b7752ff` (`csv logic update`)

---

## 1. Tổng quan & Trạng thái hiện tại

### Các mốc commit gần nhất trên `origin/main`
| Commit | Nội dung chính |
| :--- | :--- |
| `b7752ff` | `csv logic update` — thêm domain `portrait_model`, định tuyến ngầm cho Category `Fashions`, 3 Sub-Gate trong `modules/tag_mapper.py` & `frontend/src/services/studioApi.ts` |
| `0273f27` | `ref update` — triển khai `Ref → Prompt` (`modules/reverse_prompt.py`), Vibe-First DNA V2.1, toggle `match_ref_orientation`, fix Turn-0 CDP (`cdp_text_turns.py`), chặn vẽ placeholder rác (`job_runner.py`, `prompt_planner.py`, `server.py`, UI) |
| `a9a8828` | `logic fixed, unlock cap` — gỡ giới hạn batch, thêm `custom_axis_2`, xóa sample/example trên UI, tách `cdp_text_turns.py` & dọn lint với `deslop-please`, nâng cấp Muse Vision Turn-2 tag mapping |
| `6d865ed` | `update muse workflow` — tối ưu luồng Muse & SEO |
| `f23d818` | `muse update` — tích hợp Muse CDP & cải tiến chất lượng |
| `e3dc5cc` | `bug fix again` — sửa lỗi planner/export/config |

### ⚠️ 2 file code đang có thay đổi local CHƯA commit/push
Trước khi chạy trên máy khác hoặc bàn giao cho phiên làm việc mới, **bắt buộc commit & push 2 file sau**:
1. **`modules/image_providers/browser_cdp_provider.py`**
   - Fix lỗi `is_flat_art` cướp prompt ảnh chụp (các từ màu/vật thể nền như `charcoal`, `pastel`, `illustration`, `pencil`, `acrylic` khiến Muse vẽ thành tranh màu nước/chì).
   - Bổ sung `has_own_optics` cho nhánh `is_human` để giữ nguyên thông số quang học của prompt V2.1 (không ép ngược `f/5.6 (no heavy bokeh)` hay `zero studio glow`).
2. **`modules/tag_mapper.py`**
   - Chuyển quy tắc chặn `review_hold` (74 tag) thành `_RE_PM_REVIEW_HOLD` ngay trong code để CSV 1 cột `tag_name` hoạt động giống hệt CSV 4 cột.
   - Thêm `_RE_PM_FEMALE_STRICT` và mở rộng `_RE_PM_FEMALE` (`bikinis?`, `curvy`, `plus\s+size`) giúp nhận diện giới tính chính xác mà không cần cột `gender` trong CSV (`Plus Size Male Model` → `male`; `Blonde Plus Size Model`, `Korean Plus Size Model`, `Curvy Model`, `Supermodels In Bikinis`, `Ladies Photoshoot Poses` → `female`).

### Các file dữ liệu local (bị `.gitignore` chặn trong `data/` và `database/`, KHÔNG lên Git)
| File | Kích thước / Trạng thái | Ghi chú |
| :--- | :--- | :--- |
| `data/tag_taxonomy.csv` | `2,178` tag · **1 cột `tag_name`** (`44,194` bytes) | 1,784 tag Sheet27 gốc verbatim + 394 tag người mẫu/chân dung chuẩn **Title Case thông minh** |
| `data/tag_taxonomy_backup_1784.csv` | `1,784` tag (`37,474` bytes) | Backup nguyên bản Sheet27 gốc để đối chiếu hồi quy |
| `database/studio.db` | SQLite local | Chứa lịch sử job, ref, cache `reverse_dna`, API key — **KHÔNG được mutate khi test** |

---

## 2. Kiến trúc các nâng cấp chính đã triển khai

### A. Muse CDP Workflow & Turn-1 Prompt Adapter
- **Files:** `modules/image_providers/browser_cdp_provider.py`, `modules/image_providers/cdp_worker.py`, `modules/image_providers/cdp_text_turns.py`
- **Muse Vision Turn-2 SEO:** Tự động bật khi `model == "chrome-cdp/muse"` và `metadata_provider == "auto"` — gửi kèm vocab đã lọc domain để chọn tối đa `tag_mapping_max_tags` (mặc định `5`).
- **Tách `cdp_text_turns.py`:** Gồm các helper CDP stateless (`run_metadata_via_cdp_turn`, `run_batch_text_via_cdp_turn`, `run_batch_metadata_via_cdp_turn`), xóa triệt để lỗi `module-cycle` giữa `image_providers` ↔ `metadata_writer`.
- **Sửa độ ổn định Turn-0 (`run_batch_text_via_cdp_turn`):**
  - Tự động mở Chrome slot khi chưa kết nối (`_resolve_slot_id_for_port` + `launch_chrome_slot`) — fix lỗi Shot `#1` rớt ở `0ms`.
  - `_has_complete_json(text)`: chỉ trả về sớm khi DOM chứa JSON dict/list đầy đủ & parse được (hỗ trợ fenced block + trailing comma), **không** trả về JSON cắt dở lúc `streaming=True`.
  - Bailout ảnh nhầm đã sửa từ `elapsed >= 12.0` → chỉ cắt khi `attached_ref and elapsed >= 22.0 and not streaming and action_bar and curr_img_count > prev_img_count and "{" not in latest_text and "[" not in latest_text`.
- **Sửa lỗi Muse vẽ tranh (`_adapt_prompt_for_muse`):**
  - Thêm `is_photo_prompt` guard: prompt có tín hiệu ảnh chụp (`photograph`, `photo`, `portrait`, `selfie`, `smartphone`, `35mm`, `film`, `camera`, `editorial`, `headshot`, `photoshoot`, `snapshot`, `lookbook`, `candid`, `silver-gelatin`, `flash press`, `studio portrait`, `dslr`, `polaroid`, `lens`) → `is_flat_art = False` tuyệt đối.
  - Siết regex `is_flat_art` chỉ bắt cụm chất liệu vẽ thật (`watercolor`, `pencil drawing/sketch`, `charcoal drawing/sketch/portrait`, `acrylic painting/portrait/canvas`, `oil painting`, `pastel drawing/painting/chalk`, `gouache`, `flash sheet`, `flat 2d`, `tattoo flash`, `woodblock`, `linocut`, `ink wash`, `hand-drawn sketch/illustration`, `line drawing`, `digital illustration`, `(?<!framed\s)(?:sketch|drawing)`).
  - Thêm `has_own_optics` trên nhánh `is_human`: giữ nguyên lens optics/color grade/lighting của prompt V2.1 với đuôi trung tính (`"Authentic real-life photograph faithful to the described lens optics, color grade, and lighting, zero CGI sheen or illustration style, no borders or text."`); chỉ dùng fallback candid `f/5.6` cho prompt người ngắn/thường.
  - **Kết quả kiểm chứng thực tế** trên 55 prompt từ Jobs `#272` (`ulzzang girl`), `#268` (`80s/90s Supermodel`), `#267` (`Beach Bikini Photoshoot`), `#266` (`Vintage Fashion Portrait Photography`): giảm từ `17/55` bị hijack → **`0/55`** (`0%`), trong khi 4/4 prompt tranh vẽ 2D thật vẫn kích hoạt `is_flat_art`.

### B. Vibe-First Universal Reverse DNA V2.1 (`reference_mode = "ref_to_prompt"`)
- **Files:** `modules/reverse_prompt.py`, `modules/prompt_planner.py`, `modules/job_runner.py`, `server.py`, `frontend/src/components/studio/ReversePromptPanel.tsx`, `frontend/src/components/studio/CreateScreen.tsx`, `frontend/src/components/studio/PlanScreen.tsx`, `frontend/src/services/studioApi.ts`
- **Luồng 3 bước tách biệt:**
  1. `Turn-0`: Đính ảnh ref vào Muse CDP (`engine="muse_cdp"` mặc định, tự retry 1 lần nếu rỗng/JSON lỗi, fallback `vision_api`) → trích xuất **7 lớp Vibe-First DNA** → sinh prompt mới thuần văn bản → cache DNA vào `references.metadata_json["reverse_dna"]` kèm `md5` và `schema_version = 2`.
  2. `Turn-1`: Mở New Chat trên Muse, **vẽ thuần prompt** (`active_ref_path = None`, không đính lại ảnh ref gốc).
  3. `Turn-2`: Thu metadata SEO & chọn tag từ `data/tag_taxonomy.csv` ngay trong cùng phiên Muse.
- **7 trường DNA V2.1 (`REVERSE_DNA_FIELDS`, `REVERSE_DNA_SCHEMA_VERSION = 2`):**
  1. `era_medium_aesthetic` (thập niên, thể loại, chất liệu/film stock)
  2. `color_tone_optics` (lifted matte blacks, rolled-off highlights, micro-contrast, halation/bloom, grain, 2–4 tông màu chủ đạo)
  3. `lighting_mood` (nguồn/hướng sáng, luminance key: high-key / mid-key / low-key / hazy backlit)
  4. `framing_camera` (cự ly/crop, góc máy, độ sâu trường ảnh, negative space)
  5. `subject_cast` (solo / couple / family of N hoặc cận cảnh tay/tóc/chân; tuổi trưởng thành, giới tính, sắc tộc, vóc dáng, đặc điểm tóc/hình xăm)
  6. `pose_expression` (hình học cơ thể cụ thể: trọng tâm, góc vai/hông, tay/chân, hướng nhìn)
  7. `outfit_and_scene` (trang phục + bối cảnh giữ nguyên luminance & họ màu nền của ref khi `SHIFT`)
- **4 Preset (tự migrate ngược từ config/preset V1 6 trường):**
  - `editorial_vibe_lock` *(mặc định)* — khóa 5 trục vibe/ánh sáng/khung/dáng, `shift` `subject_cast` & `outfit_and_scene`
  - `pose_study_lock` — khóa hình học dáng & quang học, `wild` `subject_cast`
  - `headshot_commercial` — khóa lighting/framing/clean optics thương mại, `wild` `subject_cast`
  - `full_scene_remix` — giữ `era_medium_aesthetic` + `color_tone_optics`, đổi mạnh người/dáng/nền
- **Quy tắc chống generic AI / giữ vibe ref:**
  - Câu 1 **bắt buộc** mở đầu bằng `era_medium_aesthetic` + `color_tone_optics` + `lighting_mood` trước khi tả chủ thể.
  - **Topic-Invariant Traits:** giữ giới tính, sắc tộc, nhóm tuổi trưởng thành, vóc dáng (`plus size`, `curvy`, `muscular`, `maternity`), đặc điểm tóc/hình xăm từ `theme`.
  - Bỏ ép cứng boilerplate `"unretouched skin pores"`, `"stray hairs"`, `"35mm snapshot"` vào mọi ảnh; giữ nguyên các từ quang học nhiếp ảnh thật (`soft focus`, `halation`, `glow`, `studio beauty`, `matte`, `dreamy`, `creamy bokeh`).
  - Sanitizer chỉ lọc từ nhựa AI (`airbrushed skin`, `plastic skin`, `perfectly symmetrical face`, `hyper-realistic`, `8k`, `hdr`, `octane`, `cgi`).
  - Footer trung tính: `Format: {ratio_desc}; authentic photograph, no text, borders, or watermarks.`
- **`Match Ref Orientation` (`match_ref_orientation`, mặc định `True`):**
  - Dùng hàm thuần `resolve_ref_matched_aspect_ratio(...)` đặt tại **`modules/prompt_planner.py`** (tránh `module-cycle` vì `reverse_prompt.py` import từ `prompt_planner.py`).
  - Khớp hướng dọc/ngang/vuông của ảnh ref để Muse không phải bịa thêm 50% nền thừa.
- **Chặn vẽ placeholder rác:**
  - Trong `plan_job_variations(...)` (`ref_to_prompt`), `prompt_final` tạm là chuỗi sạch `[Pending Ref → Prompt analysis] ...` (không nhúng axis cũ từ job trước).
  - Trong `job_runner.py`, nếu Turn-0 vẫn thất bại sau 1x retry + fallback → đánh dấu generation `failed` (`"skipped drawing unanalyzed placeholder"`) để post-run audit tự thử lại, không vẽ mù.
  - Bỏ qua kiểm tra `prior_same_prompt` trên job `ref_to_prompt`.

### C. Hệ thống Tag Mapping `2,178` Tag & Nhánh `portrait_model`
- **Files:** `modules/tag_mapper.py`, `modules/metadata_parser.py`, `frontend/src/services/studioApi.ts`, `data/tag_taxonomy.csv`
- **Định dạng CSV sạch 1 cột `tag_name` (`UTF-8`, `\n`, không dấu phẩy thừa):**
  - `1,784` tag gốc Sheet27 giữ nguyên verbatim 100% (`0` hồi quy domain, `0` cờ giả `review_hold`).
  - `394` tag mới từ bộ `human_model_keywords_full.csv` chuẩn hóa **Title Case thông minh** (ví dụ: `80s Supermodels`, `90s Supermodel`, `Supermodels From The 80's`, `America's Next Top Model Cycle 5`, `Live Bikini Ebony Model 10year`, `Artstation - New Reference Pack Sculpturesque Male Poses Free Download`, `Vintage Fashion Portrait Photography`, `Korean Male Model`).
  - Bộ đọc `_parse_csv_rows` vẫn tương thích ngược nếu sau này upload CSV có thêm cột `model_group`, `gender`, `auto_map_policy`.
- **Thống kê domain hiện tại (2,178 tổng):**
  - `portrait_model`: **394** *(74 gắn cờ `review_hold` trong code, 320 active)*
  - `fashion`: **64** *(giữ nguyên 100% bộ `A Line ...`, `Abercrombie ...`, `Adidas ...`)*
  - `soft_universal`: **71** (`Fashion`, `Vintage`, `Retro`, `Aesthetic`, màu sắc cơ bản...)
  - Các domain còn lại giữ nguyên: `animal: 472`, `living_room: 251`, `flower: 238`, `anime_popculture: 187`, `tattoo: 166`, `art_drawing: 111`, `car_vehicle: 87`, `other_hard: 77`, `nail: 50`, `nature_landscape: 10`.
- **Định tuyến ngầm khi chỉ có duy nhất Category `Fashions`:**
  - `detect_job_tag_domain(...)`: khi `category == "Fashions"` và `primary_tag`/`theme` khớp `_RE_DOM_PORTRAIT_MODEL` (không khớp `_RE_DOM_ART`) → tự chuyển ngầm sang `portrait_model`.
  - Các job quần áo thuần (`A Line White Dress`, `Adidas Jacket`...) vẫn giữ nguyên `fashion`.
  - `Acrylic Portrait Painting` vẫn giữ nguyên `art_drawing` (`_RE_DOM_ART` ưu tiên trước `_RE_DOM_PORTRAIT_MODEL`).
- **4 lớp lọc trong `portrait_model` (áp dụng đồng bộ ở `rank_csv_tag_candidates`, `build_vision_tag_vocabulary`, `select_and_format_mapped_tags`, `map_tags_for_generation`):**
  1. **Gender Gate:** `_RE_PM_MALE`, `_RE_PM_FEMALE_STRICT`, `_RE_PM_FEMALE` — khóa chặt nam/nữ/multi.
  2. **Sensitive Gate:** `bikini / swimsuit / swimwear / bathing suit / lingerie / underwear / undergarments / boudoir / gravure` chỉ mở khi job/ảnh có tín hiệu đó.
  3. **Multi Gate:** `couple / duo / family` chỉ mở cho ảnh nhiều người.
  4. **Headshot Gate:** `headshot / corporate / business professional / actor` chỉ mở cho job headshot.
  5. **`_RE_PM_REVIEW_HOLD` (74 tag):** chặn tự động khỏi auto-map (kể cả khi AI truyền vào `ai_selected`) gồm: từ khóa trẻ vị thành niên/unsafe (`teen`, `10 year`, `tween`, `nn`...), game/3D/sketch/sản phẩm/rác (`dti`, `gta 5`, `iron man`, `artstation`, `sketch`, `tote`, `lipstick`...), người thật/TV show/brand-contest (`america's next top model`, `kylie jenner`, `calvin klein`, `abercrombie`...). Vẫn xuất hiện trong `search_taxonomy_tags(...)` với `review_hold: True` để user kiểm tra thủ công.

### D. Nâng cấp Studio UX, Uncap Batch, Custom Axis #2 & Deslop (`a9a8828`)
- Gỡ cap import `[:24]`, `le=1000`, `le=50` ở planner, API và UI.
- Thêm `custom_axis_2` + `custom_axis_2_label` + `enabled_axes.custom_axis_2` xuyên suốt backend/frontend.
- Gỡ toàn bộ sample/placeholder ví dụ khỏi `CreateScreen`, `PlanScreen`, `ExternalAiImportDialog`, `SubjectTagsPicker`, `SettingsPanel`.
- Dọn mã thừa bằng `deslop-please`: `0` `module-cycle`, `0` `field-leak`, `0` `tangle` (chỉ còn 1 cảnh báo kiến trúc cũ `shallow-module` ở `config.py`).

---

## 3. Hướng dẫn đồng bộ & chạy sang máy khác (Gắn CSV riêng)

> **Quan trọng:** Vì `data/` nằm trong `.gitignore`, **file `data/tag_taxonomy.csv` không tự theo Git**. Bạn chọn gắn CSV riêng nên thực hiện đúng 4 bước sau:

1. **Trên máy hiện tại — commit & push 2 file đang chờ:**
   ```bash
   git add modules/image_providers/browser_cdp_provider.py modules/tag_mapper.py
   git commit -m "fix muse flat art hijack and move review-hold rules into code"
   git push origin main
   ```
   *(Kiểm tra `git status` chắc chắn không add `data/`, `database/studio.db`, hay `HANDOFF.md` nếu không muốn đẩy tài liệu nội bộ.)*

2. **Trên máy mới — kéo code & build lại:**
   ```bash
   git pull origin main   # hoặc git clone nếu máy mới hoàn toàn
   ./setup.sh             # macOS/Linux (hoặc .\setup.ps1 trên Windows)
   # hoặc nếu chỉ cập nhật frontend:
   cd frontend && npm run build
   ```

3. **Gắn CSV riêng lên máy mới:**
   - Copy `data/tag_taxonomy.csv` (`2,178` dòng, 1 cột `tag_name`) từ máy này sang máy mới.
   - Upload qua **Settings → Tag Taxonomy CSV → Upload CSV** hoặc thả trực tiếp vào `<repo>/data/tag_taxonomy.csv`.

4. **Kiểm tra xác nhận trên máy mới:**
   - **Settings → Tag Mapping:** hiển thị **`2,178` tags**, `Tag Mapping = ON`, `AI Vision Rerank = ON`, `Max Tags = 5`.
   - Dropdown **Tag Domain** có mục **`Portrait / Model / Poses`**.
   - **Activity Console** trên ảnh đầu tiên chạy bằng Muse hiển thị: `Collected Turn-2 Vision metadata (#001, 5 tags picked).`

---

## 4. Lệnh kiểm thử & xác minh (Verification Runbook)

```bash
# 1. Biên dịch nhanh các module cốt lõi
.venv/bin/python3 -m py_compile \
  modules/image_providers/browser_cdp_provider.py \
  modules/image_providers/cdp_text_turns.py \
  modules/reverse_prompt.py \
  modules/tag_mapper.py \
  modules/job_runner.py \
  modules/prompt_planner.py \
  server.py

# 2. Audit đầy đủ 4 module của Studio
.venv/bin/python3 scripts/run_module_audit.py --module all

# 3. Kiểm tra thống kê taxonomy & định tuyến portrait_model
.venv/bin/python3 -c '
from modules import tag_mapper as tm
tm.invalidate_tag_taxonomy_cache()
s = tm.get_tag_taxonomy_stats()
print("clean:", s["clean_tags"], "soft:", s["soft_tags"], "review_hold:", s["review_hold_tags"])
print("portrait_model:", s["domain_counts"].get("portrait_model"), "fashion:", s["domain_counts"].get("fashion"))
assert s["clean_tags"] == 2178
assert s["domain_counts"]["portrait_model"] == 394
assert s["review_hold_tags"] == 74
assert tm.detect_job_tag_domain({"category": "Fashions", "primary_tag": "Vintage Fashion Portrait Photography"}) == "portrait_model"
assert tm.detect_job_tag_domain({"category": "Fashions", "primary_tag": "A Line White Dress"}) == "fashion"
print("TAG MAPPER CHECK PASSED")
'

# 4. Kiểm tra kiến trúc với deslop-please (nếu đã cài tại /tmp/deslop-tool/bin/deslop-please)
/tmp/deslop-tool/bin/deslop-please --lang python --ignore wide-directory,long-file

# 5. Build frontend TypeScript + Vite
cd frontend && npm run build
```

---

## 5. Lưu ý vận hành & Nguyên tắc cho người/agent tiếp nhận

1. **An toàn database:** Không bao giờ ghi/mutate `database/studio.db` trong unit test — luôn dùng `tempfile.TemporaryDirectory()` + `DatabaseManager(tmp_path)`.
2. **Tránh circular import:** Không import `modules.reverse_prompt` ở top-level `modules/prompt_planner.py` (giữ `resolve_ref_matched_aspect_ratio` trong `prompt_planner.py` và các helper CDP text trong `cdp_text_turns.py`).
3. **Bảo toàn dữ liệu gốc:** Không chỉnh sửa `data/tag_taxonomy_backup_1784.csv` (bản đối chiếu hồi quy 1,784 tag gốc) hay file nguồn `human_model_keywords_full.csv` trong Downloads.
4. **Kiểm duyệt tag `review_hold`:** User có thể mở trực tiếp `data/tag_taxonomy.csv` (1 cột `tag_name`) để xóa bớt bất kỳ tag nào không muốn giữ; code `tag_mapper.py` vẫn hoạt động chính xác 100% mà không cần chỉnh sửa thêm.
5. **Thử nghiệm tiếp theo nên chạy:**
   - Chạy lại một job `Ref → Prompt` thực tế (ví dụ `ulzzang girl` hoặc `Vintage Fashion Portrait Photography`) sau khi push fix `is_flat_art` để xác nhận **0% ảnh bị biến thành tranh vẽ** và chất ảnh giữ sát vibe ref V2.1.
   - Đảm bảo 2 file uncommitted ở Mục 1 được commit & push trước khi đồng bộ sang máy khác.
