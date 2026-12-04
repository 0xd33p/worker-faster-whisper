# Hệ thống chạy như thế nào

Tài liệu này giải thích bằng ngôn ngữ thường: có những thành phần nào, deploy là gì, một file audio đi qua hệ thống ra sao, và cần cấu hình những gì từ đầu.

---

## 1. Hệ thống gồm ba phần

| Thành phần | Nói đơn giản | Làm việc gì |
| --- | --- | --- |
| **Cloudflare R2** | Một cái kho chứa file trên internet | Nhận file audio, giữ file tạm thời, trả file qua link có hạn |
| **RunPod** | Thuê máy có card đồ hoạ (GPU) theo giây | Tải file từ kho, chạy model `turbo` để chuyển lời, trả text về |
| **VPS** | Một máy chủ nhỏ luôn bật | Nhận yêu cầu từ người dùng, kiểm tra file, giữ trạng thái, trả kết quả |

Hiện tại **chưa có VPS**. Vai trò đó do một script trên máy bạn làm thay. Script chỉ chạy khi bạn gõ lệnh, còn VPS thì chạy 24/7 và phục vụ được nhiều người cùng lúc.

Điểm quan trọng: **RunPod không tự đi lấy file từ máy bạn**. Nó chỉ tải được file qua một đường link công khai có thời hạn. Vì vậy cần R2 ở giữa: máy bạn đưa file vào kho, rồi đưa cho RunPod link tải file đó.

---

## 2. Sơ đồ tổng thể

```mermaid
flowchart LR
    N["Người dùng<br/>có file audio"] --> S["Người điều phối<br/>script hoặc VPS"]
    S -->|"1. đưa file vào kho"| R["Cloudflare R2<br/>kho chứa file"]
    S -->|"2. nhờ chuyển lời"| P["RunPod<br/>máy GPU"]
    P -->|"3. tải file qua link tạm"| R
    P -->|"4. trả text"| S
    S -->|"5. trả kết quả"| N
```

---

## 3. Luồng deploy

Deploy nghĩa là: lấy code trên máy bạn, đóng gói thành một cái hộp chạy được, rồi đưa cái hộp đó lên máy chủ.

```mermaid
flowchart TD
    A["1. Bạn sửa code trên máy"] --> B["2. git push lên GitHub"]
    B --> C["3. GitHub Actions tự build<br/>đóng gói thành Docker image"]
    C --> D["4. Đẩy image lên Docker Hub<br/>nhãn dev, ci-main, v1.0.0"]
    D --> E["5. RunPod kéo image về<br/>theo mã digest cố định"]
    E --> F["6. Endpoint bật worker<br/>model turbo đã nằm sẵn trong image"]
    F --> G["7. Gửi một file audio thử"]
    G --> H{"8. Kết quả COMPLETED?"}
    H -->|"Có"| I["9. Endpoint sẵn sàng nhận job"]
    H -->|"Không"| A
```

Ai làm gì trong luồng này:

| Bước | Ai thực hiện | Ghi chú |
| --- | --- | --- |
| 1–2 | Bạn | Chỉ cần `git push` |
| 3–4 | GitHub Actions | Tự chạy, khoảng 6–8 phút, không cần bạn làm gì |
| 5 | Bạn, một lần | Dán digest vào endpoint khi tạo, hoặc khi muốn lên bản mới |
| 6 | RunPod | Tự bật worker khi có job |
| 7 | Bạn | Chạy `scripts/transcribe.py` |
| 8–9 | Bạn xác nhận | Nếu lỗi thì quay lại bước 1 |

### Điều dễ hiểu nhầm nhất

RunPod **không tự cập nhật** khi bạn push code mới. Endpoint đang gắn với một **digest** — hiểu như số hiệu của một phiên bản image đã đóng băng. Code mới lên Docker Hub dưới nhãn mới, nhưng endpoint vẫn chạy bản cũ cho đến khi bạn vào console sửa digest.

Vì vậy có ba trường hợp:

| Bạn thay đổi gì | Cần làm gì |
| --- | --- |
| Code xử lý, model, `handler.py` | Push → chờ Actions build → sửa digest trong endpoint |
| Chỉ README hoặc mô tả Hub | Tạo release mới trên GitHub |
| Không thay đổi gì | Không làm gì |

### Hai kiểu deploy, đừng lẫn

| Kiểu | Dùng cho | Cách làm |
| --- | --- | --- |
| **Endpoint riêng** | Bạn tự dùng, kiểm soát cấu hình | Tạo endpoint trong console, dán digest |
| **RunPod Hub** | Công khai để người khác bấm dùng | Cần `handler.py`, release trên GitHub, `hub.json`; RunPod tự build và review |

Hub không tạo endpoint giúp bạn. Hai việc này độc lập.

---

## 4. Luồng chạy thực tế hiện nay: một script

Đây là toàn bộ hành trình của một file audio khi bạn chạy `scripts/transcribe.py`.

```mermaid
sequenceDiagram
    participant May as Máy bạn - script
    participant R2 as Cloudflare R2
    participant RP as RunPod
    participant W as Worker GPU

    May->>R2: 1. Upload file audio
    R2-->>May: Nhận file, trả tên object
    May->>May: 2. Ký link tải có hạn 30 phút
    May->>RP: 3. Gửi job kèm link tải
    RP->>W: 4. Xếp job cho worker rảnh
    W->>R2: 5. Tải file qua link tạm
    W->>W: 6. Chuyển lời bằng model turbo
    W-->>RP: 7. Trả text
    RP-->>May: 8. Báo COMPLETED
    May->>R2: 9. Xoá file tạm
    May-->>May: 10. In transcript ra màn hình
```

Giải thích từng bước:

1. **Upload**: script đưa file lên kho R2, đặt tên ngẫu nhiên để không trùng.
2. **Ký link**: script tạo một đường link chỉ dùng được cho đúng file đó, hết hạn sau 30 phút. Ai có link cũng tải được, nhưng không sửa hay xoá được.
3. **Gửi job**: chỉ gửi link, **không gửi file**. Job vào hàng đợi của RunPod.
4. **Xếp worker**: nếu chưa có worker nào bật, RunPod khởi động một máy GPU. Đây là lúc chờ lâu nhất.
5. **Worker tải file**: worker dùng đúng link tạm đó, không cần biết mật khẩu R2.
6. **Chuyển lời**: model `turbo` chạy trên GPU.
7. **Trả text**: kết quả nhỏ nên đi thẳng trong phản hồi, không cần lưu kho.
8. **Báo xong**: script hỏi trạng thái mỗi vài giây cho đến khi có kết quả.
9. **Dọn kho**: xoá file tạm, trừ khi bạn muốn giữ.
10. **In kết quả**: transcript ra màn hình, các dòng tiến trình ra stderr.

Số đo thật từ lần chạy thử với file 0,4 MB:

| Chặng | Thời gian |
| --- | --- |
| Upload lên R2 | dưới 1 giây |
| Chờ worker khởi động (cold start) | khoảng 9 giây |
| GPU chuyển lời | khoảng 5 giây |
| **Tổng** | **khoảng 14 giây** |

Nếu worker còn thức, bỏ được 9 giây chờ. Vì vậy với web thật, nên giữ ít nhất 1 worker thường trực hoặc chấp nhận chờ ~10 giây cho job đầu tiên.

### Cách chạy

```bash
uv run --no-project --with boto3 --with requests \
  python scripts/transcribe.py ./audio.mp3
```

| Tham số | Ý nghĩa |
| --- | --- |
| `--language vi` | Báo trước ngôn ngữ, bỏ trống thì tự nhận |
| `--transcription srt` | Xuất phụ đề thay vì văn bản thường |
| `--translate` | Dịch sang tiếng Anh |
| `--vad` | Bỏ qua đoạn im lặng |
| `--prompt "..."` | Gợi ý vài từ khoá cho đoạn đầu |
| `--keep` | Giữ file trên R2 để kiểm tra |
| `--timeout 600` | Chờ tối đa 10 phút |

Transcript in ra stdout, tiến trình in ra stderr, nên lưu file được:

```bash
python scripts/transcribe.py ./audio.mp3 > transcript.txt
```

---

## 5. Luồng khi thêm VPS

VPS thêm bốn việc mà script không làm được: giấu API key khỏi người dùng, kiểm tra file trước khi tốn GPU, nhớ trạng thái job, và trả kết quả sau khi người dùng đã đóng trình duyệt.

```mermaid
sequenceDiagram
    participant U as Người dùng
    participant V as VPS
    participant R2 as Cloudflare R2
    participant RP as RunPod

    U->>V: 1. Xin gửi file
    V->>V: 2. Kiểm tra loại file và dung lượng
    V->>U: 3. Trả link upload tạm
    U->>R2: 4. Upload trực tiếp lên kho
    U->>V: 5. Báo đã upload xong
    V->>R2: 6. Kiểm tra file thật trên kho
    V->>V: 7. Lưu job với trạng thái đang chờ
    V->>RP: 8. Gửi job kèm link tải và địa chỉ webhook
    RP->>R2: 9. Worker tải file
    RP->>V: 10. Gọi webhook khi xong
    V->>RP: 11. Hỏi lại trạng thái thật
    V->>V: 12. Lưu kết quả
    U->>V: 13. Hỏi kết quả
    V-->>U: 14. Trả transcript
```

Ba chi tiết quan trọng trong sơ đồ này:

**Bước 6 — kiểm tra lại sau khi upload.** Link upload tạm không giới hạn được dung lượng, vì chỉ ký được loại file và tên file. Nên VPS phải hỏi kho xem file thật nặng bao nhiêu. Vượt mức thì xoá và báo lỗi, không gửi sang GPU.

**Bước 10 — webhook không có chữ ký.** RunPod chỉ gọi vào địa chỉ bạn đưa, không kèm bằng chứng danh tính. Nên địa chỉ webhook phải chứa một chuỗi bí mật, và quan trọng hơn: **không tin nội dung webhook gửi tới**. Chỉ dùng nó như tiếng chuông, rồi tự hỏi lại RunPod ở bước 11.

**Bước 12 — lưu ngay.** Kết quả của job chỉ nằm trên RunPod 30 phút. Quá hạn là mất. VPS phải lưu vào cơ sở dữ liệu ngay khi có kết quả.

Với VoxCPM sau này, sơ đồ giữ nguyên, chỉ thêm một bước: VPS ký thêm link upload cho worker, worker đưa file âm thanh kết quả lên R2, rồi trả về tên file.

---

## 6. Ai giữ bí mật gì

| Bí mật | Nơi lưu | Ai dùng | Có được đưa lên RunPod? |
| --- | --- | --- | --- |
| `R2_ACCESS_KEY_ID` | `.env` trên máy bạn hoặc VPS | Script, VPS | **Không** |
| `R2_SECRET_ACCESS_KEY` | `.env` trên máy bạn hoặc VPS | Script, VPS | **Không** |
| `RUNPOD_API_KEY` | `.env` trên máy bạn hoặc VPS | Script, VPS | **Không** |
| `DOCKERHUB_TOKEN` | GitHub Secrets | GitHub Actions | Không |
| `RUNPOD_API_KEY` bản cho CI | GitHub Secrets | GitHub Actions | Không |

Nguyên tắc: RunPod chỉ nhận **link tạm**, không bao giờ nhận chìa khoá kho. Nếu chìa khoá nằm trong biến môi trường của endpoint, bất kỳ ai gửi job cũng có thể đọc và ghi vào kho của bạn.

Tab **S3 API Keys** trong RunPod là chìa khoá cho kho riêng của RunPod, không liên quan R2. Không cần tạo.

---

## 7. Checklist cấu hình từ số 0

Làm theo thứ tự. Mỗi bước có một cách kiểm tra rõ ràng.

### Bước 1 — GitHub

1. Tạo repo, để **public**.
2. Vào Settings → Actions → General → bật **Allow GitHub Actions to create and approve pull requests**.
3. Thêm ba secret: `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN`, `RUNPOD_API_KEY`.
4. Thêm hai biến: `DOCKERHUB_REPO`, `DOCKERHUB_IMG`.

Kiểm tra: push một commit, tab Actions phải có workflow chạy.

### Bước 2 — Docker Hub

1. Tạo tài khoản, tạo **Access Token** quyền Read & Write.
2. Tạo repository `worker-faster-whisper`, để public.

Kiểm tra: `curl -s -o /dev/null -w '%{http_code}\n' https://hub.docker.com/v2/repositories/<user>/worker-faster-whisper/` trả `200`.

### Bước 3 — RunPod

1. Nạp tối thiểu 10 USD để mở Serverless.
2. Vào Credentials → API Keys → tạo key, bật đủ ba phần:
   - **Developer API**: Serverless Read & Write
   - **GraphQL API**: All
   - **Serverless endpoints**: Read & Write
3. Key chỉ hiện một lần, lưu ngay.

Kiểm tra: hai lệnh sau đều phải trả `200`.

```bash
curl -s -o /dev/null -w '%{http_code}\n' \
  https://api.runpod.io/v2/serverless \
  -H "Authorization: Bearer $RUNPOD_API_KEY"

curl -s -o /dev/null -w '%{http_code}\n' \
  https://api.runpod.io/graphql \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $RUNPOD_API_KEY" \
  -d '{"query":"query { myself { id } }"}'
```

### Bước 4 — Cloudflare R2

1. Bật R2, nhập thẻ.
2. Tạo bucket `whisper-jobs`, Location **Automatic**, Storage **Standard**, không bật public.
3. Copy **Account ID** ở panel Account Details.
4. Bấm **Manage API Tokens** → **Create Account API Token**:
   - Permissions: **Object Read & Write**
   - Bucket: chỉ `whisper-jobs`
   - TTL: để trống

Kiểm tra: chạy `scripts/transcribe.py` với một file nhỏ; nếu upload và xoá được là đúng.

Lưu ý: `AccessDenied` khi liệt kê toàn bộ bucket là **bình thường**, vì token chỉ có quyền trong một bucket.

### Bước 5 — Tạo endpoint

1. Serverless → New Endpoint → **Import from Docker Registry**.
2. Dán `docker.io/<user>/worker-faster-whisper@sha256:<digest>`.
3. Cấu hình: GPU 16 GB trở lên, container disk 20 GB, CUDA 12.3+, min worker 0, max 3, idle timeout 30–60 giây.
4. Không cần biến môi trường nào.

Kiểm tra: endpoint chuyển **Ready**, rồi chạy script.

### Bước 6 — `.env` trên máy bạn

```
DOCKERHUB_TOKEN=...
RUNPOD_API_KEY=...
RUNPOD_ENDPOINT_ID=...
R2_ACCOUNT_ID=...
R2_ACCESS_KEY_ID=...
R2_SECRET_ACCESS_KEY=...
R2_BUCKET_NAME=whisper-jobs
```

Đặt quyền `600`, kiểm tra đã bị gitignore.

### Bước 7 — Chạy thử

```bash
uv run --no-project --with boto3 --with requests \
  python scripts/transcribe.py ./audio.mp3
```

Kỳ vọng: các dòng `[r2]`, `[runpod]`, rồi transcript.

### Bước 8 — Công khai Hub, chỉ khi thật sự muốn

1. `handler.py` ở thư mục gốc.
2. `.runpod/hub.json` và `.runpod/tests.json`.
3. Tạo release trên GitHub.
4. Refresh trang Hub: các bước chuyển xanh, listing sang **Pending**, RunPod tự build và review.

---

## 8. Sự cố thường gặp

| Hiện tượng | Nguyên nhân | Cách xử lý |
| --- | --- | --- |
| `401` khi gửi job | Key sai hoặc thiếu quyền endpoint | Kiểm tra key, gọi `/health` |
| `403 does not grant serverless:read` | Key thiếu Developer API | Tạo key mới, bật đủ ba phần |
| `404` khi gọi endpoint | Sai endpoint ID | Copy lại ID, đúng 14 ký tự |
| `400 wait is invalid` | `runsync` cần mili giây | Dùng `/run` và hỏi trạng thái |
| Job `FAILED` | File lỗi hoặc link hết hạn | Xem log endpoint, kiểm tra file |
| Chờ lâu lần đầu | Worker chưa bật | Bình thường, khoảng 10 giây |
| `AccessDenied` khi list bucket | Token chỉ scope một bucket | Bình thường, không phải lỗi |
| Actions không tạo được PR | Chưa bật quyền | Settings → Actions → General |
