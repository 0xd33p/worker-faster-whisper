# Kết nối VPS với R2 và RunPod

Tài liệu dành cho lúc dựng service VPS. Đọc mục 1–3 trước khi viết code, mục 4–6 khi bắt tay vào làm.

---

## 1. VPS làm gì

Script hiện tại chạy bằng tay trên máy bạn. VPS thay nó bằng một service luôn bật, và thêm bốn việc:

| Việc | Vì sao cần VPS |
| --- | --- |
| Giấu API key | Trình duyệt không bao giờ được thấy `RUNPOD_API_KEY` hay `R2_SECRET_ACCESS_KEY` |
| Kiểm tra đầu vào | Chặn file rác, file quá lớn trước khi tốn tiền GPU |
| Nhớ trạng thái | Người dùng đóng tab vẫn phải lấy được kết quả sau |
| Chịu lỗi | Worker chết giữa chừng thì job phải chuyển sang `failed`, không treo mãi |

VPS **không** chạy model, **không** tải file audio về ổ của nó. File đi thẳng từ trình duyệt lên R2, rồi từ R2 sang worker.

---

## 2. Cần tạo những key nào

Tạo riêng cho VPS, đừng dùng lại key của CI hay của script. Mỗi service một key để khi lộ hoặc khi rotate chỉ ảnh hưởng một chỗ.

| Key | Tạo ở đâu | Quyền cần | Ghi chú |
| --- | --- | --- | --- |
| `RUNPOD_API_KEY` | RunPod → Credentials → API Keys | **Serverless endpoints: Read + Write** | Chỉ cần data plane `api.runpod.ai`. Không cần Developer API, không cần GraphQL |
| `R2_ACCESS_KEY_ID` + `R2_SECRET_ACCESS_KEY` | Cloudflare R2 → Manage API Tokens | **Object Read & Write**, scope đúng bucket `whisper-jobs` | Đủ để upload, `HeadObject`, ký presigned URL, xoá object |
| `WEBHOOK_SECRET` | Tự sinh | — | `openssl rand -hex 32` |
| `DATABASE_URL` | Postgres trên VPS | — | Mật khẩu riêng, không dùng lại ở đâu |
| `R2_ACCOUNT_ID` | R2 → Account Details | — | Không phải secret |
| `RUNPOD_ENDPOINT_ID` | RunPod → endpoint | — | Không phải secret |

### Khi nào cần thêm key

| Tình huống | Key thêm |
| --- | --- |
| VPS tự tạo/sửa/xoá endpoint | Developer API: Serverless Read + Write |
| VPS tự đặt lifecycle rule cho bucket | Cloudflare token **Admin Read & Write** cho R2 |
| VPS đọc model từ Hugging Face private | `HF_TOKEN`, nhưng hiện tại model đã nằm trong image nên **không cần** |

Nguyên tắc: **không đưa key R2 hay key RunPod vào biến môi trường của endpoint**. Endpoint chỉ nhận link tạm trong `input`.

### Rotate key

1. Tạo key mới, thêm vào `.env` của VPS.
2. Restart service, chạy một job thử.
3. Thu hồi key cũ.
4. Xoá key cũ khỏi mọi nơi đã dán.

---

## 3. Sơ đồ kết nối

```mermaid
flowchart LR
    B["Trình duyệt"]
    V["VPS<br/>FastAPI + Postgres"]
    R["Cloudflare R2<br/>bucket whisper-jobs"]
    P["RunPod endpoint"]

    B -->|"API của VPS"| V
    B -->|"upload thẳng, link tạm"| R
    V -->|"S3 API, ký link"| R
    V -->|"REST, gửi job"| P
    P -->|"tải file"| R
    P -->|"webhook kèm token"| V
```

Ba đường kết nối, ba kiểu xác thực khác nhau:

| Đường | Giao thức | Xác thực |
| --- | --- | --- |
| VPS → R2 | HTTPS, S3 API | Access key + secret, ký SigV4 |
| VPS → RunPod | HTTPS, REST `api.runpod.ai` | Bearer `RUNPOD_API_KEY` |
| RunPod → VPS | HTTPS, POST | Chuỗi bí mật trong URL webhook |

Không có đường nào cần mở cổng database ra ngoài. Postgres chỉ nghe `127.0.0.1`.

---

## 4. Hợp đồng API giữa trình duyệt và VPS

Bốn endpoint là đủ cho whisper. Giữ đơn giản, đừng thêm trước khi cần.

### `POST /jobs` — xin chỗ upload

```json
{"filename": "meeting.m4a", "content_type": "audio/mp4", "size_bytes": 10485760}
```

Trả `201`:

```json
{
  "job_id": "6f1c...",
  "upload_url": "https://whisper-jobs.<account>.r2.cloudflarestorage.com/uploads/...?X-Amz-...",
  "expires_in": 900
}
```

VPS kiểm tra `content_type` thuộc danh sách cho phép và `size_bytes` dưới mức trần **trước khi** ký. Ký PUT với `ContentType` cố định để client gửi sai loại file thì bị `403`.

### `POST /jobs/{id}/submit` — báo đã upload xong

Không cần body. VPS gọi `HeadObject` để biết dung lượng và loại file thật, vượt mức thì xoá object và trả `422`.

Trả `202`:

```json
{"job_id": "6f1c...", "status": "processing", "runpod_id": "abc-123"}
```

### `GET /jobs/{id}` — hỏi kết quả

```json
{"job_id": "6f1c...", "status": "done", "transcript": "Four score..."}
```

`status` chỉ có bốn giá trị: `pending`, `processing`, `done`, `failed`.

### `POST /hooks/runpod/{job_id}?token=...` — RunPod gọi khi xong

Không trả nội dung gì ngoài `200`. Nếu trả khác, RunPod thử lại 2 lần, mỗi lần cách 10 giây.

---

## 5. Cấu trúc dữ liệu

Chỉ một bảng là đủ cho whisper. Thêm cột khi thật sự cần, đừng đoán trước.

```sql
create table jobs (
    id           uuid primary key,
    object_key   text not null,
    status       text not null default 'pending',
    runpod_id    text,
    transcript   text,
    error        text,
    created_at   timestamptz not null default now(),
    updated_at   timestamptz not null default now()
);

create index jobs_status_idx on jobs (status);
```

Khi thêm VoxCPM, thêm cột `kind text not null default 'transcribe'` và `output_key text`. Không cần bảng mới.

---

## 6. Code mẫu

### Ký link upload và link tải

```python
import boto3
from botocore.config import Config

s3 = boto3.client(
    "s3",
    endpoint_url=f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
    aws_access_key_id=R2_ACCESS_KEY_ID,
    aws_secret_access_key=R2_SECRET_ACCESS_KEY,
    region_name="auto",
    config=Config(signature_version="s3v4"),
)

upload_url = s3.generate_presigned_url(
    "put_object",
    Params={"Bucket": BUCKET, "Key": object_key, "ContentType": content_type},
    ExpiresIn=900,
)

download_url = s3.generate_presigned_url(
    "get_object",
    Params={"Bucket": BUCKET, "Key": object_key},
    ExpiresIn=1800,
)
```

### Kiểm tra file thật sau khi upload

```python
head = s3.head_object(Bucket=BUCKET, Key=object_key)
if head["ContentLength"] > MAX_BYTES:
    s3.delete_object(Bucket=BUCKET, Key=object_key)
    raise HTTPException(422, "file too large")
if head["ContentType"] not in ALLOWED_TYPES:
    s3.delete_object(Bucket=BUCKET, Key=object_key)
    raise HTTPException(422, "unsupported content type")
```

### Gửi job kèm webhook

```python
payload = {
    "input": {"audio": download_url, "model": "turbo", "transcription": "plain_text"},
    "webhook": f"https://api.example.com/hooks/runpod/{job_id}?token={WEBHOOK_SECRET}",
    "policy": {"executionTimeout": 600000, "ttl": 3600000},
}
response = requests.post(
    f"https://api.runpod.ai/v2/{RUNPOD_ENDPOINT_ID}/run",
    headers={"Authorization": f"Bearer {RUNPOD_API_KEY}"},
    json=payload,
    timeout=30,
)
runpod_id = response.json()["id"]
```

Gửi `/run` chứ không phải `/runsync`: `/runsync` giữ kết nối suốt thời gian chạy, dễ timeout khi cold start, và không cần thiết khi đã có webhook.

### Nhận webhook, nhưng không tin nội dung

```python
@app.post("/hooks/runpod/{job_id}")
def runpod_hook(job_id: str, token: str):
    if not hmac.compare_digest(token, WEBHOOK_SECRET):
        raise HTTPException(401)

    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(404)
    if job["status"] == "done":
        return {"ok": True}

    status = requests.get(
        f"https://api.runpod.ai/v2/{RUNPOD_ENDPOINT_ID}/status/{job['runpod_id']}",
        headers={"Authorization": f"Bearer {RUNPOD_API_KEY}"},
        timeout=30,
    ).json()

    if status["status"] == "COMPLETED":
        db.mark_done(job_id, status["output"]["transcription"])
        s3.delete_object(Bucket=BUCKET, Key=job["object_key"])
    elif status["status"] in ("FAILED", "CANCELLED", "TIMED_OUT"):
        db.mark_failed(job_id, status.get("error", status["status"]))

    return {"ok": True}
```

Ba điểm bắt buộc trong đoạn này:

1. So sánh token bằng `hmac.compare_digest`, không dùng `==`.
2. Không đọc `transcript` từ body webhook. Luôn hỏi lại `/status`, vì webhook không có chữ ký.
3. Kiểm tra `status == "done"` trước khi ghi, vì webhook có thể đến 2–3 lần.

### Khi chưa có domain

Dùng polling thay webhook, chạy được ngay không cần SSL:

```python
while True:
    status = get_status(runpod_id)
    if status["status"] in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
        break
    time.sleep(interval)
    interval = min(interval * 1.6, 30)
```

Chạy polling trong background task, đừng chặn request của người dùng. Đổi sang webhook sau chỉ là thêm một endpoint và bỏ vòng lặp.

---

## 7. Bảo mật

| Rủi ro | Cách chặn |
| --- | --- |
| Ai đó gửi file 2 GB | Client khai báo size, và `HeadObject` kiểm tra lại sau upload |
| Upload sai loại file | Ký PUT kèm `ContentType`, gửi sai thì R2 trả `403` |
| Link upload bị chia sẻ | Hết hạn sau 15 phút, key chứa `job_id` ngẫu nhiên |
| Webhook giả | Token bí mật trong URL, và luôn hỏi lại `/status` |
| Token lộ trong log | Cấu hình reverse proxy không log query string của `/hooks` |
| Job treo tốn tiền | `executionTimeout` 10 phút trong `policy` |
| Spam tạo job | Rate limit theo IP và theo tài khoản ở tầng VPS |
| Key lộ khi rotate | Mỗi service một key, rotate độc lập |

Thêm hai điều dễ bỏ sót:

- **Đừng nhận URL tuỳ ý từ người dùng.** Chỉ nhận file upload. Nếu cho phép `audio_url`, kẻ xấu có thể bắt worker tải địa chỉ nội bộ của bạn (SSRF).
- **Giới hạn thời lượng audio**, không chỉ dung lượng. File 200 MB nén tốt có thể dài vài giờ, tốn GPU gấp nhiều lần dự kiến. Dùng `ffprobe` trên VPS hoặc chặn theo dung lượng chặt hơn.

---

## 8. `.env` mẫu trên VPS

```
RUNPOD_API_KEY=
RUNPOD_ENDPOINT_ID=
R2_ACCOUNT_ID=
R2_ACCESS_KEY_ID=
R2_SECRET_ACCESS_KEY=
R2_BUCKET_NAME=whisper-jobs
WEBHOOK_SECRET=
DATABASE_URL=postgresql://whisper:...@127.0.0.1:5432/whisper
PUBLIC_BASE_URL=https://api.example.com
MAX_UPLOAD_MB=200
```

Quyền `600`, chủ sở hữu là user chạy service. Không commit. Nếu dùng Docker, truyền qua `env_file`, đừng bake vào image.

---

## 9. Checklist go-live

| Bước | Kiểm tra |
| --- | --- |
| Domain trỏ về VPS | `dig +short api.example.com` ra đúng IP |
| TLS | `curl -I https://api.example.com/health` trả `200` |
| Postgres chỉ nghe local | `ss -lntp` không thấy `0.0.0.0:5432` |
| Service tự khởi động lại | `systemctl restart whisper-api`, gọi `/health` |
| Log có timestamp và `job_id` | Gửi một job, tìm được trong log |
| Job thử đầu tiên | Upload → submit → nhận webhook → `done` |
| Job lỗi | Gửi file rác, phải thành `failed`, R2 sạch |
| Webhook sai token | Gọi bằng token sai, phải trả `401` |
| Dọn rác | Bật lifecycle rule cho `uploads/` và `results/` |
| Backup | `pg_dump` hằng ngày, giữ 7 bản |

---

## 10. Thứ tự làm

1. Dựng Postgres + FastAPI, chỉ có `/health`.
2. Làm `POST /jobs` và `POST /jobs/{id}/submit`, chạy được với R2.
3. Gửi job sang RunPod, dùng polling để có kết quả.
4. Thêm webhook, giữ polling làm dự phòng.
5. Thêm rate limit và kiểm tra thời lượng.
6. Mới thêm VoxCPM như một `kind` thứ hai.

Đừng làm cả sáu bước trong một lần. Mỗi bước chạy được với một job thật rồi mới sang bước sau.
