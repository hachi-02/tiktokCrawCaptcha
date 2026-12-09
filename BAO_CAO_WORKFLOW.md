# Báo Cáo Tổng Thể Kiến Trúc & Workflow Hệ Thống Săn Tìm, Thẩm Định Và Theo Dõi KOL Ăn Uống TikTok

> **Phạm vi tài liệu:** Tài liệu thiết kế kỹ thuật tổng thể dành cho dự án tại thư mục `d:\LOTRINH_JD\KOLCRAW_TEST_TIKTOK`, bao phủ toàn bộ luồng nghiệp vụ, kiến trúc phần mềm, lựa chọn công nghệ, cơ chế crawl TikTok Web, công thức chấm điểm 5 trụ cột (bao gồm phân tích bình luận đo độ tin tưởng), cơ chế theo dõi lúc 08:00 sáng, gửi báo cáo tự động qua **Gmail SMTP**, khóa chống xung đột và chiến lược tự động Retry khi gặp lỗi.

---

## 1. Tổng Quan Dự Án & Bức Tranh Kiến Trúc Tổng Thể

### 1.1. Mục tiêu bài toán
Hệ thống giải quyết trọn vẹn 4 bài toán cốt lõi khi tìm và vận hành chiến dịch booking KOL/KOC mảng **Ăn uống (F&B)** trên nền tảng TikTok tại Việt Nam:
1. **Tìm kiếm mở rộng không trùng lặp (Discovery):** Cho phép người dùng chọn **Khu vực địa lý** và nhập **số lượng KOL mong muốn** bất kỳ; có thể bấm chạy lại nhiều lần liên tiếp để liên tục tìm ra các gương mặt KOL mới đạt ngưỡng Follower tối thiểu (`>= 10.000`), tự động bỏ qua các kênh đã lưu trong Database.
2. **Thẩm định chất lượng & Độ tin tưởng (Multi-Pillar Evaluation):** Không chỉ nhìn số Follower hay lượt Tim bề nổi, hệ thống bóc tách **10 video gần nhất** và **bình luận thực tế dưới các video review quán ăn** để đo xem cộng đồng mạng có thực sự tin tưởng KOL này hay không (khen ngon đúng thật vs. chê dở, tố nhận PR lố). Từ đó chấm điểm thang 100 và phân hạng `S / A / B / C`.
3. **Quản lý danh sách theo dõi & Gửi báo cáo hằng ngày 08:00 sáng qua Email (Watchlist & Gmail Report):** Người dùng chọn một nhóm KOL nhất định đưa vào diện theo dõi. Đúng **08:00 sáng mỗi ngày (giờ Việt Nam)**, hệ thống tự động crawl lại nhóm KOL này để đối chiếu số liệu hôm nay với ngày hôm trước (tăng/giảm Follower, video đăng trong ngày hôm qua, biến động Engagement Rate, mức độ tăng trưởng), lưu lại bản xem trước trên Dashboard và **tự động gửi email báo cáo HTML qua Gmail SMTP** (không cần xuất file thủ công).
4. **Vận hành an toàn, chịu lỗi (Resilience & Concurrency Safety):** Cho phép crawl cập nhật lại KOL cũ bất cứ lúc nào, nhưng **khóa chặn và báo lỗi xung đột ngay lập tức** nếu người dùng thao tác trùng thời điểm hệ thống đang chạy luồng Auto-Crawl gửi báo cáo hằng ngày; đồng thời tự động **Retry tối đa 3 lần** khi gặp lỗi mạng/API/SMTP và gửi thông báo rõ nguyên nhân nếu vẫn thất bại.

### 1.2. Sơ đồ kiến trúc tổng thể

```mermaid
flowchart TD
    UI["Web Dashboard (HTML/CSS/JS)"] --> API["FastAPI REST Server và Scheduler 08h00"]
    API --> LOCK["Job Manager và Crawl Lock Manager (Chống xung đột 409)"]
    LOCK --> MODE{"Chọn nguồn dữ liệu"}
    MODE -->|"TikTok Thật"| PW["Playwright Engine (Chrome thật + Network Interception)"]
    MODE -->|"Demo Test"| DEMO["Demo Generator và Daily Simulator"]
    PW --> RETRY["Bộ điều phối Retry tối đa 3 lần (3s - 7s - 15s)"]
    RETRY -->|"Thất bại quá 3 lần"| ERR["Phân loại Mã lỗi và Gửi thông báo Dashboard"]
    RETRY -->|"Thành công (JSON sạch)"| PROC["Pipeline Tiền xử lý và Cổng lọc Ngách Ăn uống"]
    DEMO --> PROC
    PROC --> SCORE["5-Pillar Scoring Engine (Kèm Phân tích Bình luận)"]
    SCORE --> DB[("SQLite WAL Database - 8 Bảng")]
    DB --> MAIL["Gmail SMTP Email Reporter (smtplib TLS 587)"]
    DB --> UI
    ERR --> UI
    MAIL --> INBOX["Hộp thư Gmail của Người quản lý"]
    MAIL --> UI
```

---

## 2. Hệ Sinh Thái Công Nghệ Sử Dụng & Lý Do Lựa Chọn (Tech Stack)

Mỗi thành phần trong hệ thống được lựa chọn theo tiêu chí: chạy ổn định trên Windows, bám sát kiến thức crawler thực chiến (HTTP, Network Interception, Async, Upsert, Structured Output), dễ bảo trì và có lộ trình nâng cấp mượt mà lên Docker/PostgreSQL khi mở rộng quy mô.

| STT | Công nghệ / Thư viện | Vai trò trong dự án | Lý do lựa chọn kỹ thuật |
| :-: | :--- | :--- | :--- |
| 1 | **Python 3.13 + `asyncio`** | Ngôn ngữ nền tảng và điều phối tác vụ bất đồng bộ | Hệ sinh thái thư viện crawl/AI mạnh nhất; `asyncio` giúp chạy đồng thời Web Server, vòng lặp lập lịch `08:00 AM` và tác vụ Playwright trên một tiến trình thống nhất. |
| 2 | **Playwright (`launch_persistent_context` + Network Interception)** | Động cơ crawl TikTok Web thật và bắt gói JSON ẩn | Tự mở Chrome thật lưu Cookie/Session tại `user_data_dir`, để JS của TikTok tự vượt `SlardarWAF` và tự sinh chữ ký động (`X-Bogus`, `X-Gnarly`, `msToken`); code Python chỉ đứng ở tầng mạng hứng JSON sạch qua `page.on("response")`. |
| 3 | **`httpx` (Async HTTP Client)** | Giao tiếp API các mô hình LLM và tải tài nguyên phụ trợ | Hỗ trợ đầy đủ Async và HTTP/2, cú pháp gọn nhẹ, xử lý timeout chuẩn xác khi gọi Gemini hoặc OpenAI API. |
| 4 | **Pydantic v2** | Định nghĩa Schema dữ liệu và ép kiểu đầu ra AI | Đảm bảo mọi dữ liệu KOL, Video, Bình luận và kết quả chấm điểm từ LLM (`Structured JSON Output`) luôn đúng định dạng trước khi ghi xuống Database. |
| 5 | **Hybrid AI + Vietnamese Food NLP** *(Gemini / OpenAI + Từ điển Ẩm thực nội bộ)* | Phân loại ngách ăn uống và phân tích sắc thái bình luận khen/chê | Tận dụng LLM khi có API Key để hiểu ngữ cảnh sâu (bắt mỉa mai, seeding); khi không có Key vẫn chạy độc lập hoàn toàn qua bộ từ điển sắc thái Tiếng Việt chuyên F&B, không phụ thuộc và không tốn phí bắt buộc. |
| 6 | **FastAPI + Uvicorn** | Backend REST API, quản lý Job và phục vụ Web Dashboard | Hiệu năng cao, tự động validate dữ liệu đầu vào với Pydantic, tích hợp vòng lặp kiểm tra lịch `08:00 AM` sạch sẽ qua `lifespan`. |
| 7 | **SQLite (chế độ `WAL`)** | Lưu trữ KOL, Video, Bình luận, Daily Snapshots, Báo cáo Email, Log và Thông báo lỗi | Không cần cài đặt server DB ngoài lúc khởi chạy local; bật `PRAGMA journal_mode=WAL` cho phép vừa đọc Dashboard vừa ghi dữ liệu crawl đồng thời; hỗ trợ `UPSERT` (`ON CONFLICT DO UPDATE`) chống trùng tuyệt đối và dễ chuyển sang PostgreSQL. |
| 8 | **Python `smtplib` + `EmailMessage` (Gmail SMTP)** | Tự động gửi báo cáo tăng trưởng lúc 08:00 sáng qua Email | Sử dụng giao thức TLS cổng `587` (`smtp.gmail.com`) với Google App Password; biên soạn báo cáo HTML + Plain-Text rõ ràng gửi thẳng về hộp thư người quản lý ngay khi hoàn tất đối chiếu, bỏ qua bước xuất file trung gian. |
| 9 | **Semantic HTML5 / Modern CSS / Vanilla JS** | Giao diện Dashboard quản trị, bộ lọc xếp hạng, modal chi tiết và cảnh báo | Nhẹ, tải tức thì không cần bước build phức tạp, dễ kiểm soát trạng thái polling tiến độ crawl và hộp thoại báo lỗi/xung đột. |

---

## 3. Cơ Chế Crawl Dữ Liệu TikTok Web Chuyên Sâu

### 3.1. Bản chất kỹ thuật TikTok Web & Rào cản Anti-bot
Qua khảo sát thực tế bằng HTTP Client thuần (`httpx`) trên môi trường thật:
- Khi gửi `GET` trực tiếp vào trang cá nhân `https://www.tiktok.com/@tiktok`, máy chủ trả mã `200 OK` nhưng nội dung chỉ dài **1.462 bytes**, chứa thẻ `<script id="slardar-config">` (`SlardarWAF`). Đây là cơ chế **Soft-block (JavaScript Challenge)** buộc client phải thực thi JS mới nhận được dữ liệu thật.
- Các trang tìm kiếm và hashtag trả về khung HTML (~406 KB) có thẻ `<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">` nhưng **rỗng dữ liệu video/kênh**. Toàn bộ danh sách KOL, video và bình luận được tải theo cơ chế **CSR (Client-Side Rendering)** thông qua các API ẩn (`Fetch/XHR`), trong đó mỗi URL request đều gắn cặp chữ ký mã hóa theo phiên (`X-Bogus`, `X-Gnarly`, `_signature`) và cookie `msToken`.

> [!IMPORTANT]
> Vì các tham số chữ ký được sinh động bởi mã JavaScript trong trình duyệt theo từng từ khóa và vị trí cuộn (`cursor`), việc dùng `requests`, `httpx` hay `curl_cffi` gọi thẳng API ẩn sẽ bị từ chối hoặc trả mảng rỗng. **Playwright + Network Interception** giải quyết triệt để vấn đề này vì chính trình duyệt Chrome thật do Playwright điều khiển sẽ tự ký mọi request hợp lệ.

### 3.2. Bản đồ 6 Nguồn Dữ liệu / API Ẩn trên TikTok Web

| STT | Endpoint / Nguồn dữ liệu | Thời điểm kích hoạt trên trình duyệt | Trường dữ liệu "ăn tiền" thu thập được |
| :-: | :--- | :--- | :--- |
| 1 | `/api/search/item/full/` hoặc `/api/search/general/full/` | Khi tìm kiếm từ khóa khu vực trên trang `/search` | Danh sách video kèm sẵn thông tin `author` và **`authorStats.followerCount`**. Cho phép **lọc cứng `>= 10.000 followers` ngay từ vòng ngoài** mà chưa cần mở trang cá nhân của kênh nhỏ. |
| 2 | `/api/search/user/full/` | Khi chuyển sang tab Users trên trang tìm kiếm | Mảng `user_list` chứa `unique_id`, `nickname`, `signature` (bio) và `follower_count`. |
| 3 | `/api/challenge/item_list/` | Khi mở trang Hashtag ẩm thực địa phương (`/tag/...`) | Mảng video gắn hashtag kèm thông tin tác giả và lượng follower của chủ kênh. |
| 4 | `<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">` & `/api/user/detail/` | Khi điều hướng vào trang cá nhân `/@username` | Hồ sơ chuẩn xác của KOL (`webapp.user-detail`): `uniqueId`, `secUid`, `nickname`, `signature`, `bioLink.link`, `avatarLarger`, `followerCount`, `heartCount`, `videoCount`. |
| 5 | `/api/post/item_list/` | Khi tải và cuộn nhẹ trang cá nhân `/@username` | Danh sách 10–30 video mới nhất trong 1 gói JSON: `id`, `desc`, `createTime`, `stats` (`playCount`, `diggCount`, `commentCount`, `shareCount`, `collectCount`), link ảnh `cover`. |
| 6 | `/api/comment/list/?aweme_id=...` | Khi mở xem 3–5 video review quán ăn nhiều bình luận nhất của KOL | Mảng `comments` gồm `cid`, `text` (nội dung bình luận), `digg_count` (**số lượt người xem khác thả tim đồng tình với bình luận**), `reply_comment_total`, `create_time`. |

### 3.3. Luồng Crawl Theo Số lượng Tùy ý & Lặp lại Không Trùng (Multi-run Deduplication & Snowballing)

Để giải quyết triệt để tình trạng *"crawl lần 2 vẫn ra đúng 10 KOL cũ của lần 1"*, hệ thống sử dụng cơ chế **lọc trùng ngay trong khi cuộn (Streaming Deduplication)** kết hợp **xoay vòng từ khóa và nở hashtag (Snowballing)**:

```mermaid
flowchart LR
    START["User chọn Khu vực và nhập số lượng N mong muốn"] --> LOADDB["Nạp tập username đã có trong DB"]
    LOADDB --> KEY["Chọn từ khóa hoặc hashtag tiếp theo của Khu vực"]
    KEY --> SCROLL["Mở trang Search và cuộn trang lấy gói JSON ẩn"]
    SCROLL --> FILTER{"Đạt Follower tối thiểu và Chưa có trong DB?"}
    FILTER -->|"Không đạt hoặc Đã có"| CHECKEND{"Còn cuộn hoặc đổi từ khóa được?"}
    CHECKEND -->|"Còn"| SCROLL
    CHECKEND -->|"Hết nguồn"| DONE["Kết thúc với số KOL mới tìm được"]
    FILTER -->|"Đạt chuẩn KOL mới"| DEEP["Vào kênh lấy Profile - 10 Video - Top Comments"]
    DEEP --> SNOW["Nhặt hashtag ẩm thực mới vào hàng đợi từ khóa"]
    SNOW --> COUNT{"Đã gom đủ đúng N KOL mới chưa?"}
    COUNT -->|"Chưa đủ N"| SCROLL
    COUNT -->|"Đủ N kênh mới"| DONE
```

**Giải thích cơ chế vận hành:**
- Nếu lần 1 user nhập `N = 10` ở khu vực TP.HCM, hệ thống lấy 10 KOL đầu tiên phù hợp và lưu vào bảng `kols`.
- Nếu ngay sau đó (hoặc ngày hôm sau) user tiếp tục nhập `N = 10` ở cùng khu vực TP.HCM: hệ thống đối chiếu ngay tại tầng bắt gói JSON tìm kiếm, lập tức **bỏ qua 10 kênh cũ** mà không tốn thời gian vào trang cá nhân của họ, tự động cuộn sâu xuống các vị trí `cursor` tiếp theo hoặc chuyển sang từ khóa/hashtag kế tiếp trong hàng đợi (bao gồm cả hashtag mới vừa nhặt được từ video của các KOL trước — **Snowballing**) cho tới khi bắt đủ **10 KOL mới hoàn toàn**.

### 3.4. Tuân thủ An toàn Phiên & Nguyên tắc Anti-Bot
- **Persistent Session (`user_data_dir`):** Mở trình duyệt Chrome có giao diện (`headless=False`) lưu cookie vào thư mục hồ sơ riêng, giúp user chỉ cần bấm nút **"Đăng nhập phiên TikTok"** một lần để đăng nhập tài khoản phụ, mọi lần chạy sau (kể cả tự động lúc 08:00 sáng) đều tái sử dụng phiên hợp lệ này.
- **Nhịp độ tự nhiên:** Giữa mỗi lần chuyển trang cá nhân hoặc mở video lấy bình luận đều chèn thời gian nghỉ ngẫu nhiên (`3.5 – 7.0 giây`) và cuộn chuột từng đoạn tự nhiên để hạn chế tối đa kích hoạt giới hạn tốc độ (`429`).
- **Tôn trọng cơ chế bảo vệ của nền tảng:** Hệ thống **tuyệt đối không can thiệp, bấm qua hay dùng công cụ giải CAPTCHA/Slide Verify tự động**. Khi phát hiện màn hình xuất hiện khung xác thực (`#captcha_container`, `.captcha-verify-container`), crawler lập tức tạm dừng an toàn, giữ nguyên cửa sổ hoặc ghi nhận mã lỗi `SESSION_AUTH_REQUIRED` để người dùng trực tiếp xử lý trên trình duyệt.

---

## 4. Pipeline Xử Lý Dữ Liệu & Thuật Toán Chấm Điểm 5 Trụ Cột (Thang 100 Điểm)

### 4.1. Tiền xử lý & Cổng lọc Ngách Ăn uống (`Food Domain Gate`)
Trước khi chấm điểm, dữ liệu thô đi qua 4 bước làm sạch:
1. **Chuẩn hóa múi giờ:** Chuyển toàn bộ `createTime` (Unix timestamp) sang múi giờ Việt Nam `Asia/Ho_Chi_Minh` (`UTC+7`) để xác định chính xác video nào đăng trong ngày hôm qua.
2. **Bóc tách liên hệ:** Dùng Regex tự động trích xuất Email (`[\w.+-]+@[\w-]+\.[\w.-]+`), SĐT/Zalo Việt Nam (`(?:\+84|0)[35789]...`) và đường dẫn `bioLink` từ tiểu sử.
3. **Nhận diện khu vực thực tế:** Quét địa danh, tên quận/huyện đặc trưng trong `bio` và 5 caption gần nhất để gán đúng khu vực hoạt động (`hcm`, `hanoi`, `danang`, `cantho`, `haiphong`, `nationwide`).
4. **Cổng lọc Ngách Ăn uống:** Kiểm tra tỷ lệ video có nội dung ẩm thực trong 10 video gần nhất (`food_ratio >= 40%` hoặc `bio` ghi rõ chuyên ẩm thực), đồng thời phân loại vào 5 ngách con: *Food Review*, *Street Food*, *Cooking / Công thức*, *Cafe & Đồ uống*, *Mukbang*. Kênh không đạt cổng lọc bị đánh dấu `is_food_kol = False` và **khóa trần xếp hạng ở Hạng C**.

### 4.2. Công thức Chấm điểm Chi tiết 5 Tiêu chí (Tổng 100 điểm)

Tổng điểm chất lượng của một KOL là tổng trọng số của 5 trụ cột độc lập:

$$\text{Total Score} = S_{\text{Trust}} + S_{\text{Engagement}} + S_{\text{Popularity}} + S_{\text{Follower}} + S_{\text{Frequency}}$$

#### Trụ cột 1: Mức độ Tin tưởng — `Trust Score` (Tối đa 25 điểm)
Đây là chỉ số giúp doanh nghiệp tránh booking nhầm các KOL nhận tiền quảng cáo bất chấp, review "quán nào cũng khen ngon". Hệ thống lấy **3–5 video review quán ăn có nhiều bình luận nhất** của KOL, thu thập ~25–35 Top Comments mỗi video (tổng ~100–150 bình luận nổi bật).

- **Bước 1 — Phân loại sắc thái bình luận (`Sentiment Classification`):**
  Mỗi bình luận được phân loại (bằng Gemini/OpenAI LLM khi có API Key, hoặc bộ từ điển Tiếng Việt chuyên phản hồi ăn uống khi chạy offline) kèm hệ số điểm `s_i`:
  - **Tích cực (`s_i = +1.0`):** Khán giả xác nhận đã đi ăn theo và thấy ngon thật, giá hợp lý, review có tâm (*"quán này ngon thiệt", "ăn hoài không ngán", "review đúng vị", "uy tín"*).
  - **Tiêu cực (`s_i = -1.5` — phạt nặng hơn 1.5 lần):** Khán giả phản ánh dở/đắt/mất vệ sinh trái ngược lời KOL, hoặc tố nhận tiền PR lố (*"ăn dở tệ mà khen lấy khen để", "lùa gà", "quảng cáo lố", "phí tiền", "nhận book", "thấy chê nhiều mà vẫn khen"*).
  - **Trung lập (`s_i = 0`):** Hỏi địa chỉ, xin giá, tag bạn bè đi cùng (*"quán ở đâu vậy", "cho xin địa chỉ", "@tên đi ăn nè"*).
- **Bước 2 — Gia trọng theo độ đồng tình của cộng đồng (`digg_count`):**
  Một bình luận bóc phốt được 500 người thả tim đồng tình phải có sức nặng lớn hơn nhiều so với một bình luận 0 tim. Trọng số `w_i` của bình luận thứ `i` có `L_i` lượt tim là:

$$w_i = 1 + \ln(1 + L_i)$$

- **Bước 3 — Tính Chỉ số Niềm tin ròng (`Net Trust Ratio`) và quy đổi ra 25 điểm:**

$$T_{\text{ratio}} = \frac{\sum_{i \in \text{Pos,Neg}} s_i \cdot w_i}{\sum_{i \in \text{Pos,Neg}} |s_i| \cdot w_i} \in [-1,\; +1]$$

$$S_{\text{Trust}} = \text{clamp}\!\left(25 \times \frac{T_{\text{ratio}} + 0.6}{1.6},\; 0,\; 25\right)$$

*(Trường hợp kênh khóa bình luận hoặc video không có bình luận sắc thái tích cực/tiêu cực nào, hệ thống gán mức trung tính thận trọng `12.5/25 điểm` và ghi chú rõ trên hồ sơ).*

> [!TIP]
> Hệ thống lưu lại cả **tỷ lệ `% Tích cực / Trung lập / Tiêu cực`** cùng **4–5 bình luận có lượng tim cao nhất** (gồm cả lời khen và lời chê nếu có) để người quản lý đọc kiểm chứng trực tiếp bằng mắt thường khi xem chi tiết KOL.

#### Trụ cột 2: Số lượng & Tỷ lệ Tương tác — `Engagement Score` (Tối đa 25 điểm)
Kết hợp cả **chất lượng tương tác (`ER %`)** lẫn **lượng tương tác tuyệt đối** trên 10 video gần nhất để loại bỏ kênh mua follow ảo hoặc kênh view thấp nhưng bạn bè vào thả tim:

$$\text{ER}_k = \frac{\text{Likes}_k + \text{Comments}_k + \text{Shares}_k + \text{Collects}_k}{\max(\text{Views}_k, 1)} \times 100\%$$

$$S_{\text{Engagement}} = \min\!\left(\frac{\overline{\text{ER}}}{10.0},\; 1\right) \times 15 + \min\!\left(\frac{\log_{10}(\max(\overline{\text{Interactions}}, 10))}{4.5},\; 1\right) \times 10$$

- `15 điểm` cho tỷ lệ `ER` trung bình (đạt `10%+` lấy trọn 15 điểm).
- `10 điểm` cho lượng tương tác tuyệt đối trung bình mỗi video (đạt mốc ~30.000 tương tác/video lấy trọn 10 điểm).

#### Trụ cột 3: Mức độ Nổi tiếng — `Popularity Score` (Tối đa 20 điểm)
Đánh giá độ phủ sóng thực tế dựa trên 3 yếu tố: Lượt xem trung bình 10 video (`Avg Views`), Tổng lượt Tim toàn kênh (`Heart Count`), và Tỷ lệ vượt ngưỡng lan tỏa (`Viral Ratio = Avg Views / Followers`):

$$S_{\text{Popularity}} = \min\!\left(\frac{\log_{10}(\max(\overline{\text{Views}}, 100)) - 2}{4.0},\; 1\right) \times 10 + \min\!\left(\frac{\log_{10}(\max(\text{Total Hearts}, 1000)) - 3}{4.5},\; 1\right) \times 5 + \min\!\left(\frac{\text{Viral Ratio}}{1.5},\; 1\right) \times 5$$

#### Trụ cột 4: Số lượng Follow — `Follower Scale Score` (Tối đa 15 điểm)
Dùng hàm logarit mượt từ ngưỡng tối thiểu `10.000` (`10^4`) đến `1.000.000+` (`10^6`) để không tạo độ lệch cực đoan cho các kênh Mega quá lớn, đồng thời vẫn phân nhóm bộ lọc theo quy mô (`10k-50k`, `50k-200k`, `>200k`):

$$S_{\text{Follower}} = \text{clamp}\!\left(\frac{\log_{10}(\max(\text{Followers}, 10000)) - 4.0}{2.0},\; 0,\; 1\right) \times 15$$

#### Trụ cột 5: Tần suất ra video — `Frequency Score` (Tối đa 15 điểm)
Đo mức độ chăm chỉ và sự ổn định của kênh dựa trên 10 video gần nhất:
- Tính số ngày hoạt động trung bình từ khoảng thời gian giữa video cũ nhất và video mới nhất trong tập mẫu để suy ra **tốc độ ra bài (`posts_per_week`)**.
- Áp dụng **hệ số phạt độ trễ (`recency_penalty`)**: nếu bài đăng gần nhất đã cách hiện tại quá 14 ngày thì giảm dần điểm (tránh chấm điểm cao cho các kênh đã "ngủ đông" nhiều tháng).

$$S_{\text{Frequency}} = \min\!\left(\frac{\text{Posts per Week}}{4.0},\; 1\right) \times 15 \times \text{Recency Factor}$$

### 4.3. Quy tắc Phân hạng `S / A / B / C`

| Hạng | Ngưỡng điểm | Đặc điểm nhận diện & Khuyến nghị hành động |
| :-: | :-: | :--- |
| **Hạng S** | `80.0 – 100` | **KOL Chủ lực / Uy tín cao:** Chuyên sâu ăn uống, bình luận cộng đồng tin tưởng cao, view và tương tác bùng nổ, ra bài đều đặn. Ưu tiên booking hàng đầu. |
| **Hạng A** | `65.0 – 79.9` | **KOL Chất lượng tốt:** Nội dung đúng ngách, tương tác khỏe, phản hồi người xem tích cực. Rất phù hợp chạy chiến dịch phủ thương hiệu. |
| **Hạng B** | `50.0 – 64.9` | **KOL Tiềm năng / Tầm trung:** Có thể đang ở giai đoạn mới nổi hoặc độ tin tưởng ở mức trung bình, nên đưa vào diện theo dõi thêm 7 ngày trước khi chốt đơn. |
| **Hạng C** | `< 50.0` hoặc Lệch ngách | **Không ưu tiên:** Tương tác yếu, kênh bỏ đăng lâu, bị cộng đồng phản ứng tiêu cực nhiều, hoặc không chuyên về mảng ăn uống. |

---

## 5. Cơ Chế Quản Lý KOL, Theo Dõi Hằng Ngày (08:00 Sáng) & Gửi Báo Cáo Email

### 5.1. Xem hồ sơ chi tiết KOL
Khi người dùng chọn bất kỳ KOL nào trong khu quản lý, cửa sổ hồ sơ chi tiết hiển thị đầy đủ 5 khối thông tin:
1. **Thông tin định danh & Liên hệ:** Ảnh đại diện, `@username`, link kênh TikTok, khu vực, ngách con, tiểu sử, Email / SĐT / Zalo bóc tách được.
2. **Bảng điểm 5 Trụ cột:** Thanh tiến độ tách bạch rõ từng thành phần (`Tin tưởng /25`, `Tương tác /25`, `Nổi tiếng /20`, `Follow /15`, `Tần suất /15`).
3. **Khối Thẩm định Độ tin tưởng:** Thanh tỷ lệ `% Tích cực - Trung lập - Tiêu cực` và danh sách 4–5 bình luận nhiều tim nhất trích trực tiếp từ các video review gần đây.
4. **Danh sách 10 video gần nhất:** Hiển thị caption, ngày đăng (gắn nhãn nổi bật **"Đăng hôm qua"** nếu trùng ngày hôm qua), View, Tim, Comment, Share và link mở thẳng video.
5. **Biểu đồ & Bảng lịch sử biến động:** Theo dõi đường cong Follower và Engagement Rate qua các lần quét báo cáo.

### 5.2. Cơ chế chọn nhóm KOL theo dõi & Luồng Auto-Crawl 08:00 Sáng

Người dùng chủ động gạt công tắc **`Theo dõi 8h sáng (Watchlist)`** ngay trên từng dòng KOL (hoặc chọn hàng loạt). Đúng **08:00 sáng** mỗi ngày theo giờ Việt Nam (`Asia/Ho_Chi_Minh`), Scheduler kích hoạt luồng kiểm tra đối chiếu và gửi báo cáo qua Gmail:

```mermaid
sequenceDiagram
    participant SCH as Scheduler 08h00 Sang
    participant LOCK as CrawlLockManager
    participant CRW as TikTok Crawler (Retry 3 lần)
    participant DB as SQLite Snapshots
    participant MAIL as Gmail SMTP Reporter

    SCH->>LOCK: Yêu cầu khóa AUTO_DAILY_REPORT
    LOCK-->>SCH: Cấp quyền khóa thành công
    SCH->>DB: Lấy danh sách KOL có is_auto_tracked = 1
    loop Với từng KOL trong Watchlist
        SCH->>CRW: Quét Profile + 10 Video gần nhất (+ Comments nếu cần)
        CRW-->>SCH: Trả về dữ liệu mới (hoặc báo lỗi kênh sau 3 lần retry)
        SCH->>DB: Truy vấn Snapshot gần nhất trước hôm nay (snapshot_date < today)
        DB-->>SCH: Trả về số liệu ngày hôm trước (Baseline)
        SCH->>SCH: Tính Delta Follower, Video hôm qua, Delta ER, Mức tăng trưởng
        SCH->>DB: UPSERT kols, kol_videos và kol_snapshots ngày hôm nay
    end
    SCH->>MAIL: Tạo bản tin HTML + Plain-Text và lưu bảng daily_reports
    MAIL->>MAIL: Gửi qua smtp.gmail.com:587 TLS (tự Retry 3 lần nếu lỗi mạng)
    MAIL-->>DB: Cập nhật trạng thái gửi Email và ghi lỗi nếu thất bại
    SCH->>LOCK: Giải phóng khóa về trạng thái IDLE
```

### 5.3. Nội dung Báo cáo Tăng trưởng & Gửi qua Gmail SMTP
Báo cáo sau mỗi đợt 08:00 sáng tổng hợp 4 nhóm thông tin đối chiếu cho từng KOL được theo dõi:
- **Biến động Follower:** Số lượng Follower hôm nay, mức tăng/giảm tuyệt đối (`+1,450` hoặc `-120`) và `% tăng trưởng` so với ngày trước đó.
- **Hoạt động đăng video ngày hôm qua:** Đếm chính xác số video có `createTime` thuộc khoảng `00:00:00 – 23:59:59` ngày hôm qua theo giờ Việt Nam, tổng lượt xem mang về và danh sách tiêu đề/link các video đó.
- **Biến động Engagement Rate:** Tỷ lệ tương tác hiện tại và mức tăng/giảm (`+0.45%` hoặc `-0.22%`) so với bản chụp hôm qua.
- **Phân loại Mức độ Tăng trưởng Tài khoản:** Tự động gắn nhãn xu hướng theo 4 mức: **Bùng nổ**, **Tăng trưởng tốt**, **Ổn định**, **Sụt giảm**.

> [!NOTE]
> Khi chạy kiểm tra nhiều lần trong cùng 1 ngày, hệ thống luôn lấy bản chụp của **ngày liền trước (`snapshot_date < today`)** làm mốc so sánh gốc, tuyệt đối không lấy bản chụp lúc 8h sáng cùng ngày tự trừ cho chính nó (tránh lỗi bị reset biến động về `0`).

**Cơ chế gửi báo cáo trực tiếp qua Gmail (không xuất file trung gian):**
- Biên soạn email định dạng **HTML bảng biểu trực quan** (tô màu xanh cho tăng trưởng, đỏ cho sụt giảm, kèm khối tổng quan KPI và danh sách video đăng hôm qua) gửi thẳng qua `smtp.gmail.com` (cổng TLS `587`, dùng **Google App Password**).
- Lưu nguyên bản nội dung email và trạng thái gửi (`Đã gửi` / `Chưa cấu hình` / `Lỗi gửi`) vào bảng `daily_reports` để sếp có thể xem lại bất kỳ ngày nào trên Tab **Báo cáo 08:00 Sáng** hoặc bấm **"Gửi lại Gmail"** bất cứ lúc nào.

---

## 6. Cơ Chế Chống Xung Đột Tiến Trình (`Crawl Lock`) & Tự Động Retry 3 Lần

### 6.1. Làm mới KOL cũ & Chặn Xung đột Tiến trình (`HTTP 409 Conflict`)
Người dùng có thể bấm nút **"Crawl cập nhật lại"** trên từng KOL cũ hoặc chọn một nhóm KOL cũ để làm mới lại số liệu, bình luận và điểm xếp hạng bất cứ lúc nào. Tuy nhiên, vì Playwright dùng chung một phiên trình duyệt `user_data_dir` và luồng Auto-Crawl 08:00 sáng cần dữ liệu nhất quán để chốt báo cáo hằng ngày, hệ thống áp dụng máy trạng thái khóa trung tâm (`CrawlLockManager`):

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> AUTO_DAILY_REPORT : Scheduler 08h00 hoặc User chạy Báo cáo ngày
    IDLE --> MANUAL_REFRESH_KOL : User bấm Crawl cập nhật lại KOL cũ
    IDLE --> DISCOVER_NEW_KOL : User bấm Săn KOL mới theo khu vực

    AUTO_DAILY_REPORT --> IDLE : Hoàn thành lưu Snapshot và Gửi Email Báo cáo
    MANUAL_REFRESH_KOL --> IDLE : Hoàn thành cập nhật KOL cũ
    DISCOVER_NEW_KOL --> IDLE : Hoàn thành săn đủ N KOL mới

    AUTO_DAILY_REPORT --> AUTO_DAILY_REPORT : Từ chối HTTP 409 nếu User bấm cập nhật KOL cũ lúc này
```

**Cơ chế phản hồi khi xảy ra xung đột:**
- Ngay khi `CrawlLockManager` đang giữ khóa `AUTO_DAILY_REPORT`, mọi yêu cầu **"Crawl cập nhật lại KOL cũ"** (hoặc Săn KOL mới) gửi từ giao diện sẽ bị backend **chặn ngay ở tầng API với mã `409 Conflict`**.
- Dashboard lập tức bật hộp thông báo lỗi nổi bật cho người dùng biết rõ trạng thái thực tế:
  > *"Không thể crawl cập nhật KOL lúc này! Hệ thống đang trong quá trình Auto-Crawl nhóm KOL theo dõi để tổng hợp và gửi báo cáo hằng ngày (Tiến độ: X/Y KOL). Vui lòng đợi đợt báo cáo hoàn tất rồi thử lại."*

### 6.2. Tự động Retry Tối đa 3 Lần (Exponential Backoff) & Phân loại Lý do Lỗi
Mọi thao tác crawl mạng (tìm kiếm khu vực, mở profile, tải video, tải bình luận) và gửi email SMTP đều được bọc trong cơ chế thử lại tự động (**tối đa 3 lần retry** sau lần thử đầu tiên):

```mermaid
flowchart LR
    EXEC["Thực thi tác vụ Crawl hoặc Gửi Email"] --> OK{"Thành công?"}
    OK -->|"Có"| SAVE["Chấm điểm và Lưu Database"]
    OK -->|"Lỗi mạng hoặc Timeout hoặc Dữ liệu rỗng"| CHK{"Số lần Retry < 3?"}
    CHK -->|"Lần 1"| W1["Nghỉ 3 giây và Thử lại"] --> EXEC
    CHK -->|"Lần 2"| W2["Nghỉ 7 giây và Thử lại"] --> EXEC
    CHK -->|"Lần 3"| W3["Nghỉ 15 giây - Làm mới tab và Thử lần cuối"] --> EXEC
    CHK -->|"Đã quá 3 lần thất bại"| CLASS["Phân loại Mã lỗi và Lý do cụ thể"]
    CLASS --> NOTIFY["Lưu bảng error_notifications và Bắn cảnh báo lên Dashboard"]
    NOTIFY --> NEXT["Ghi nhận lỗi riêng KOL này và Tiếp tục các KOL còn lại"]
```

> [!WARNING]
> **Nguyên tắc cô lập lỗi:** Trong một đợt quét danh sách 10 KOL, nếu 1 KOL thất bại quá 3 lần (ví dụ do kênh đó vừa đổi sang chế độ Riêng tư), hệ thống chỉ ghi nhận lỗi cho riêng kênh đó và **tiếp tục quét 9 kênh còn lại**. Chỉ khi gặp lỗi toàn cục như rớt mạng hoàn toàn, phiên đăng nhập hết hạn (`SESSION_AUTH_REQUIRED`) hoặc trình duyệt bị đóng tay đột ngột thì mới dừng cả đợt quét để bảo vệ phiên.

**Bảng 7 Mã Lỗi Chi Tiết gửi cho Người dùng (sau khi quá 3 lần retry):**

| Mã lỗi (`error_code`) | Nguyên nhân kỹ thuật | Thông báo đầy đủ gửi lên Dashboard |
| :--- | :--- | :--- |
| `NETWORK_TIMEOUT` | Trang TikTok tải quá thời gian chờ hoặc mất kết nối Internet | *"Quá thời gian phản hồi từ TikTok sau 3 lần thử lại (3s / 7s / 15s). Vui lòng kiểm tra kết nối mạng."* |
| `RATE_LIMIT_429` | Server TikTok trả HTTP `429` hoặc từ chối trả API ẩn do quét quá nhanh | *"TikTok tạm giới hạn tần suất truy cập (HTTP 429) sau 3 lần thử lại. Khuyến nghị tạm nghỉ 10–15 phút."* |
| `SESSION_AUTH_REQUIRED` | Cookie hết hạn hoặc xuất hiện hộp thoại yêu cầu đăng nhập / xác thực | *"Phiên đăng nhập TikTok hết hạn hoặc cần xác thực trên trình duyệt. Vui lòng bấm 'Đăng nhập phiên TikTok' để làm mới."* |
| `KOL_NOT_FOUND_OR_PRIVATE` | Tài khoản đã đổi `@username`, bị khóa hoặc chuyển sang Riêng tư | *"Không thể lấy dữ liệu @username sau 3 lần thử: Kênh không tồn tại, đã đổi ID hoặc đang đặt Riêng tư."* |
| `DATA_PARSE_ERROR` | JSON API ẩn trả rỗng hoặc thiếu trường thông tin bắt buộc | *"Phản hồi JSON từ TikTok bị thiếu dữ liệu sau 3 lần tải lại (có thể giao diện/API vừa thay đổi)."* |
| `BROWSER_ERROR` | Cửa sổ Chrome điều khiển bị đóng đột ngột hoặc lỗi profile trình duyệt | *"Tiến trình trình duyệt bị ngắt đột ngột trong khi crawl sau 3 lần thử khôi phục."* |
| `EMAIL_SEND_FAILED` | Sai Gmail/App Password hoặc kết nối SMTP Gmail lỗi sau 3 lần thử | *"Không thể gửi báo cáo qua Gmail SMTP sau 3 lần thử lại. Kiểm tra lại App Password hoặc kết nối mạng."* |

Mỗi thông báo lỗi bao gồm đầy đủ **4 trường** *(Thời gian lỗi - Tác vụ/KOL bị lỗi - Số lần đã retry `3/3` - Mã lỗi & Hướng dẫn khắc phục)*, đồng thời lưu vào **Chuông Thông Báo trên góc Dashboard** để người dùng không bị bỏ lỡ bất kỳ lỗi nào xảy ra vào ca chạy ngầm lúc **08:00 sáng**.

---

## 7. Thiết Kế Cơ Sở Dữ Liệu (Database Schema & ER Diagram)

Cơ sở dữ liệu SQLite sử dụng **8 bảng** có quan hệ chặt chẽ để đảm bảo chống trùng lặp, truy xuất lịch sử tăng trưởng nhiều ngày, lưu trữ đầy đủ bằng chứng bình luận và lịch sử gửi báo cáo Email:

```mermaid
erDiagram
    kols ||--o{ kol_videos : "owns"
    kols ||--o{ kol_comments : "audited_by"
    kols ||--o{ kol_snapshots : "tracked_in"
    kol_videos ||--o{ kol_comments : "contains"

    kols {
        string username PK
        string nickname
        string region
        string sub_niche
        string contact_info
        int follower_count
        int heart_count
        int avg_views
        float engagement_rate
        float trust_score
        float total_score
        string tier
        string follower_tier
        bool is_auto_tracked
        datetime last_crawled_at
    }

    kol_videos {
        string video_id PK
        string username FK
        text desc
        int create_time
        int views
        int likes
        int comments
        int shares
        string video_url
    }

    kol_comments {
        string comment_id PK
        string video_id FK
        string username FK
        text comment_text
        int digg_count
        string sentiment
        float weight_score
    }

    kol_snapshots {
        int id PK
        string snapshot_date
        string username FK
        int follower_count
        int delta_followers
        float delta_followers_pct
        float engagement_rate
        float delta_engagement
        int videos_yesterday_count
        int videos_yesterday_views
        string growth_level
    }

    daily_reports {
        string report_date PK
        string subject
        string recipient_email
        string email_status
        text email_error
        text summary_json
        text html_body
        datetime sent_at
    }

    crawl_logs {
        int id PK
        string job_type
        string region
        string mode
        string status
        text summary
        datetime started_at
        datetime finished_at
    }

    error_notifications {
        int id PK
        string job_type
        string target_kol
        string error_code
        text reason
        int retry_count
        bool is_read
        datetime created_at
    }

    settings {
        string key PK
        string value
    }
```

**Điểm chốt bảo toàn dữ liệu:**
- Bảng `kols` khóa chính `username` (viết thường, bỏ ký tự `@`); khi crawl lại KOL cũ dùng `ON CONFLICT(username) DO UPDATE` để làm mới số liệu nhưng **giữ nguyên trạng thái `is_auto_tracked`** mà người dùng đã tích chọn.
- Bảng `kol_snapshots` đặt ràng buộc `UNIQUE(username, snapshot_date)` để mỗi ngày mỗi KOL chỉ có 1 bản chốt chuẩn, đồng thời bảo toàn lịch sử đối chiếu nhiều ngày.

---

## 8. Cấu Trúc Module Dự Án & Lộ Trình Triển Khai Code

Mã nguồn trong `d:\LOTRINH_JD\KOLCRAW_TEST_TIKTOK` được tổ chức theo cấu trúc module tách biệt rõ trách nhiệm:

```text
d:\LOTRINH_JD\KOLCRAW_TEST_TIKTOK\
├── requirements.txt          # Khai báo FastAPI, Uvicorn, Playwright, httpx, Pydantic, pytest
├── .env.example              # Mẫu cấu hình API Key LLM (tùy chọn) và Gmail SMTP App Password
├── regions.py                # Danh mục khu vực, từ khóa hạt giống, hashtag và nhận diện địa phương
├── db.py                     # Kết nối SQLite WAL, schema 8 bảng, UPSERT và truy vấn báo cáo/lỗi
├── sentiment.py              # Phân tích bình luận Tích cực / Tiêu cực / Trung lập + tính Trust Score
├── scorer.py                 # Tổng hợp 5 tiêu chí (100đ), phân hạng S/A/B/C và đối chiếu Snapshot
├── job_manager.py            # CrawlLockManager (khóa chống xung đột 409), Retry 3 lần & ghi nhận lỗi
├── email_reporter.py         # Biên soạn HTML Email báo cáo và gửi tự động qua Gmail SMTP (TLS 587)
├── crawler_tiktok.py         # Playwright Network Interception (Discovery + Profile + Video + Comments)
├── crawler_demo.py           # Bộ sinh dữ liệu KOL ăn uống Việt Nam + bình luận + giả lập biến động 8h sáng
├── scheduler.py              # Vòng lặp Asyncio canh đúng 08:00 sáng giờ VN chạy báo cáo cho Watchlist
├── app.py                    # FastAPI REST API + phục vụ giao diện Dashboard
├── static/
│   ├── index.html            # Giao diện Dashboard 2 tab (Quản lý xếp hạng & Báo cáo Email 8h) + Chuông lỗi + Modal
│   ├── styles.css            # Hệ thống giao diện sáng rõ, phân cấp hạng S/A/B/C và badge tăng trưởng
│   └── app.js                # Polling tiến độ real-time, thông báo xung đột 409, lọc KOL và xem trước email
└── tests/
    └── test_pipeline.py      # Bộ kiểm thử tự động pytest cho toàn bộ logic crawl, chấm điểm, khóa xung đột, retry và email
```
