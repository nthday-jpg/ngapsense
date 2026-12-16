# NgậpSense

NgậpSense là Proof of Concept để học tập, trình diễn và vấn đáp. ESP32 đo mực nước và mưa, gửi MQTT cho FastAPI, FastAPI lưu PostgreSQL, còn Streamlit dùng REST để hiển thị dữ liệu và điều khiển thiết bị. Đây là bản demo. API nghiệp vụ mở, không yêu cầu xác thực và không phù hợp để triển khai production.

## Cấu hình và chạy

Cần Python 3.13 trở lên, uv và PostgreSQL. Sao chép [mẫu cấu hình](.env.example) thành `.env` tại thư mục gốc. Backend và Streamlit đọc tệp này khi khởi động. Biến môi trường đã đặt được ưu tiên.

| Biến | Dùng để |
| --- | --- |
| `DATABASE_URL` | Kết nối PostgreSQL của backend. Dùng URL `postgresql+psycopg://…` và `sslmode=require` nếu nhà cung cấp yêu cầu. |
| `REGISTRATION_KEY` | Mã nhóm đặt để tạo tài khoản mới trên giao diện. |
| `MQTT_HOST`, `MQTT_PORT`, `MQTT_TOPIC_ROOT` | Mặc định là `broker.emqx.io`, `1883`, `ngapsense`. Đồng bộ với firmware. |
| `API_BASE_URL` | Địa chỉ FastAPI. Streamlit mặc định dùng `http://127.0.0.1:8000`. |
| `BREVO_API_KEY`, `BREVO_SENDER_EMAIL` | Tùy chọn. Khóa Brevo và email người gửi đã được xác minh. |
| `CHATBOT_DATABASE_URL` | Tùy chọn. URL PostgreSQL của tài khoản chỉ đọc dành riêng cho chatbot. |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Tùy chọn. API và tên model tương thích OpenAI Chat Completions. |

Với database mới, chạy từ thư mục gốc.

```powershell
uv sync --locked --group ai
uv run --locked --directory backend python -m app.db.init_db
```

Nhóm `ai` cài thư viện để chạy phần dự báo. Có thể bỏ nhóm này nếu chỉ trình diễn giám sát. Với database đã chạy bản dùng heartbeat, thực hiện [cập nhật schema](#cập-nhật-schema-postgresql) trước.

Mở hai terminal tại thư mục gốc.

```powershell
uv run --locked uvicorn app.main:app --app-dir backend --workers 1 --port 8000
uv run --locked streamlit run frontend/app.py --server.port 8501
```

Mở `http://localhost:8501`. Tài liệu REST nằm ở `http://localhost:8000/docs`. Dùng một FastAPI worker cho mỗi cặp database và topic root để telemetry chỉ được lưu một lần.

## Tài khoản và REST

1. Chọn **Đăng ký**, nhập username, password, xác nhận mật khẩu, mã đăng ký và email nếu cần nhận cảnh báo. PostgreSQL giữ username duy nhất và bản băm mật khẩu từ pwdlib.
2. Chọn **Đăng nhập**. FastAPI tìm tài khoản theo username, kiểm tra bản băm và trả `user_id`, `username`, `email`. Streamlit dùng `user_id` trong phiên để mở dashboard. Luồng này không dùng JWT.
3. Trong **Tài khoản**, nhập email mới và bấm **Lưu email**. Gửi chuỗi rỗng để bỏ địa chỉ nhận. **Đăng xuất** xóa phiên Streamlit, gồm thông tin tài khoản, bản ghi đã tải và hội thoại.

| Endpoint | Request hoặc kết quả |
| --- | --- |
| `POST /auth/register` | `username`, `password`, `registration_key`, `email` tùy chọn nhận giá trị mặc định rỗng. Tạo thành công trả HTTP 201. Mã sai trả 403 và username trùng trả 409. |
| `POST /auth/login` | `username`, `password`. Trả `user_id`, `username`, `email` hoặc HTTP 401 khi sai thông tin. |
| `PUT /auth/email` | `{"user_id":1,"email":"…"}`. Cập nhật theo ID và trả email đã lưu. |
| `GET /dashboard` | Mỗi trạm gồm `device_id`, `last_seen_at`, `online`, `reading` và `current_level`. |
| `GET /alerts` | Tối đa 100 sự kiện mới nhất toàn hệ thống. |
| `GET /stations/{device_id}/history` | Nhận `start` và `end`, lấy cả hai đầu mút, sắp theo timestamp rồi ID. Mốc thiếu offset được hiểu là UTC. |
| `GET/PUT /stations/{device_id}/water-alert` | Đọc hoặc ghi `watch_cm`, `warning_cm`, `danger_cm`. Response có thêm `current_level`. |
| `POST /stations/{device_id}/command` | `{"action":"led_on"}`. Trả kết quả xác nhận của thiết bị hoặc timeout. |
| `POST /chat` | `{"message":"Hôm nay có bao nhiêu cảnh báo?"}`. Trả `{"answer":"…"}`. |

## MQTT và Wokwi

Trong [firmware/config.h](firmware/config.h), đặt `DEVICE_ID` riêng và đồng bộ broker, port, topic root với FastAPI. Chạy `uv run --locked python firmware/bundle.py`, rồi đưa `firmware/dist/wokwi_sketch.ino`, [diagram.json](firmware/diagram.json) và [libraries.txt](firmware/libraries.txt) vào dự án ESP32 Wokwi. Broker công cộng phù hợp cho mô phỏng với topic root riêng.

| Topic dưới `{root}/{device_id}/` | Nội dung |
| --- | --- |
| `telemetry` | ESP32 gửi mỗi 5 giây. Ví dụ `{"water_level":null,"rain_mm":0,"rain_rate":0,"rssi":-55,"uptime_ms":120000,"boot":false}`. |
| `cmd` | Backend gửi `{"command_id":"…","action":"led_on"}` hoặc lệnh tự động `{"command_id":"…","action":"set_alert_level","level":"danger"}`. |
| `cmd/ack` | ESP32 xác nhận lệnh thủ công. Ví dụ `{"command_id":"…","result":"success","error":""}`. |

Ba topic dùng QoS 0 và không retain. Backend lấy mã trạm từ topic và bỏ qua telemetry retained. Mỗi telemetry mới cập nhật `last_seen_at` theo giờ UTC của backend và thêm một bản ghi số đo. Trạm **online** khi lần nhận gần nhất cách hiện tại **dưới 15 giây**, kể cả khi một cảm biến báo `null`. FastAPI tính `online` lúc truy vấn. Streamlit tải dashboard mỗi 5 giây, cảnh báo mỗi 30 giây, và giữ dữ liệu lần tải thành công nếu API tạm gián đoạn.

| Linh kiện Wokwi | GPIO hoặc thao tác |
| --- | --- |
| HC-SR04 | TRIG 5, ECHO 18. Mực nước xấp xỉ 100 cm trừ khoảng cách đến mặt nước. |
| Nút mô phỏng gàu lật | GPIO 23, nhấn **R**. Mỗi xung hợp lệ tính 0,2794 mm. |
| Servo và nút | PWM 25, nút GPIO 26, nhấn **S** để đổi góc 0° hoặc 180°. |
| LED đỏ | GPIO 32, qua điện trở 220 Ω. |
| Piezo buzzer | GPIO 27. |

### Điều khiển và ACK

Chọn trạm ESP32 online trên Streamlit. Năm lệnh là `led_on`, `led_off`, `led_blink`, `buzzer_beep` và `buzzer_stop`. FastAPI tạo UUID và đợi ACK tối đa 3 giây. ESP32 trả `success` với `error:""` hoặc `error` với lý do như `buzzer_unavailable` hay `buzzer_interrupted`. ACK của `buzzer_beep` được gửi sau khi tiếng bíp kết thúc. Khi chưa nhận ACK, FastAPI trả `result:"timeout"`, `error:"ack_timeout"`. Trạm offline và trạm live demo không nhận lệnh từ API.

## PostgreSQL, lịch sử và dự báo

| Bảng | Cột ứng dụng sử dụng |
| --- | --- |
| `stations` | `device_id` là khóa chính, `last_seen_at` là mốc UTC hoặc `NULL` nếu chưa nhận telemetry. |
| `telemetry` | `id`, `device_id`, `timestamp`, `water_level` (cm), `rain_mm` (mm), `rain_rate` (mm/h), `rssi` (dBm), `uptime_ms`. |
| `alerts` | `id`, `device_id`, `timestamp`, `level`, `water_level`. |
| `water_alert_rules` | `device_id`, `watch_cm`, `warning_cm`, `danger_cm`, `current_level`. |
| `users` | `id`, `username` duy nhất, `password_hash`, `email`. |

Các bảng đo và cảnh báo tham chiếu trạm qua `device_id`. Chỉ mục theo trạm, timestamp và ID hỗ trợ truy vấn lịch sử và đọc số đo mới nhất. Backend dùng SQLAlchemy ORM với một engine chung và session theo request hoặc bản tin. Dữ liệu lưu theo UTC và hiển thị theo giờ Việt Nam.

Lịch sử hỗ trợ 15 phút, 1 giờ, 6 giờ, 24 giờ, 7 ngày và 30 ngày. Mẫu nước thiếu được giữ là `null`. `rain_mm` tích lũy từ lúc ESP32 khởi động, còn `rain_rate` dùng cửa sổ 60 giây. Biểu đồ lượng mưa cộng **chênh lệch** giữa các cặp counter hợp lệ trong khoảng đã chọn. Khoảng mất mẫu và lần khởi động lại có thể làm tổng ghi nhận thấp hơn mưa thực tế.

Để dự báo, chọn trạm rồi bấm **Dự báo mực nước sau 30 phút**. Streamlit lấy lịch sử 65 phút gần nhất và dùng mô hình Random Forest có sẵn trong [AI/](AI/). Thời điểm dự báo tính từ số đo mới nhất. Đặc trưng thiếu được điền 0 ở đầu vào của mô hình. Kết quả chỉ để trình diễn và không kích hoạt cảnh báo.

### Cập nhật schema PostgreSQL

`init_db` chỉ tạo bảng thiếu. Với database còn cột `mqtt_online` và `last_heartbeat_at`, sao lưu database rồi dừng FastAPI và live demo đang ghi. Mở `psql` trên đúng database bằng tài khoản có quyền sửa bảng. Nếu chạy từ máy local với Render, dùng External Database URL.

Chạy transaction dưới đây một lần. Nó lấy thời điểm telemetry mới nhất cho từng trạm và giữ lại số đo, tài khoản, ngưỡng và sự kiện. Trạm chưa có telemetry giữ `last_seen_at = NULL`.

```sql
-- Apply to an existing database created with mqtt_online and last_heartbeat_at.
BEGIN;

ALTER TABLE public.stations ADD COLUMN IF NOT EXISTS last_seen_at timestamptz;
UPDATE public.stations AS station
SET last_seen_at = telemetry.latest
FROM (SELECT device_id, max(timestamp) AS latest FROM public.telemetry GROUP BY device_id) AS telemetry
WHERE station.device_id = telemetry.device_id AND station.last_seen_at IS NULL;

ALTER TABLE public.stations
    DROP COLUMN IF EXISTS mqtt_online,
    DROP COLUMN IF EXISTS last_heartbeat_at;

ALTER TABLE public.telemetry
    DROP CONSTRAINT IF EXISTS ck_telemetry_water_level,
    DROP CONSTRAINT IF EXISTS ck_telemetry_rain_mm,
    DROP CONSTRAINT IF EXISTS ck_telemetry_rain_rate,
    DROP CONSTRAINT IF EXISTS ck_telemetry_rain_pair,
    DROP CONSTRAINT IF EXISTS ck_telemetry_has_measurement,
    DROP CONSTRAINT IF EXISTS ck_telemetry_uptime_ms;

ALTER TABLE public.alerts DROP CONSTRAINT IF EXISTS ck_alerts_water_level;
ALTER TABLE public.water_alert_rules
    DROP CONSTRAINT IF EXISTS ck_water_alert_rules_thresholds,
    ADD CONSTRAINT ck_water_alert_rules_thresholds
        CHECK (0 < watch_cm AND watch_cm < warning_cm AND warning_cm < danger_cm);

COMMIT;
```

Khởi động lại backend, Streamlit và live demo đang dùng sau khi nâng cấp. Nạp lại firmware để ACK có đủ ba trường. Với schema cũ hơn còn dùng ngưỡng đơn hoặc chưa có `users.email`, cập nhật các cột đó trước khi chạy transaction.

## Cảnh báo mực nước và email

Trong **Trung tâm thông báo**, chọn ngưỡng theo trạm với `0 < watch_cm < warning_cm < danger_cm`. Mặc định là 10, 30 và 45 cm. Ngưỡng mới áp dụng từ số đo nước hợp lệ tiếp theo.

| Mức | Mực nước mặc định | LED | Buzzer | Servo |
| --- | --- | --- | --- | --- |
| Normal (0) | < 10 cm | Tắt | Tắt | Giữ góc |
| Watch (1) | 10 đến dưới 30 cm | Sáng | Tắt | Giữ góc |
| Warning (2) | 30 đến dưới 45 cm | Nhấp nháy | Tắt | Giữ góc |
| Danger (3) | Từ 45 cm | Nhấp nháy | 500 ms mỗi 5 giây | Mở |

Mỗi mẫu nước hợp lệ xác định cấp độ mới. Khi mức tăng, transaction lưu số đo, mức mới và một sự kiện tại cấp đích. Mẫu `null` giữ mức đang lưu. Sau commit, backend gửi lệnh thiết bị khi đổi mức hoặc khi mẫu nước hợp lệ đầu tiên sau reboot có `boot:true`. Lệnh tự động được gửi theo kiểu không chờ ACK. Các mẫu cùng mức giữ thao tác tắt LED hoặc buzzer thủ công và không tạo thêm sự kiện hay email.

Khi tăng mức từ telemetry MQTT và đã cấu hình Brevo, một worker gửi email qua HTTPS cho từng tài khoản có email khác rỗng. Thư lỗi được ghi log và worker gửi tiếp cho tài khoản sau. Email và lệnh tự động không thuộc transaction đã lưu cảnh báo.

## Chatbot Text-to-SQL

Dùng tài khoản PostgreSQL quản trị chạy [chatbot_role.sql](backend/app/db/chatbot_role.sql) sau `init_db`. Script cấp cho role `ngapsense_chatbot` quyền SELECT trên bốn bảng giám sát. Đặt mật khẩu riêng cho role bằng `\password ngapsense_chatbot` trong `psql` và dùng URL của role đó cho `CHATBOT_DATABASE_URL`. Quyền hiệu lực của role phải chặn ghi và đọc `users`. Điền ba biến `LLM_…` rồi khởi động lại backend.

Model sinh SQL hoặc trả lời cần bổ sung thông tin. Backend chạy SQL qua engine SQLAlchemy riêng với transaction chỉ đọc, timeout 3 giây và tối đa 50 dòng kết quả. Backend đưa câu hỏi và kết quả cho model diễn giải tiếng Việt, rồi Streamlit hiển thị `answer`. Nếu bước diễn giải thất bại, câu trả lời chứa kết quả truy vấn dạng JSON. Ví dụ hỏi “Trạm nào đang offline?” hoặc “Mực nước cao nhất của trạm esp32-01-7f3a9c trong 2 giờ qua là bao nhiêu?”.

## Trình diễn và kiểm thử

- **Wokwi.** Nhấn **R** để tăng counter mưa. Nhấn **S** kiểm tra nút servo. Với ngưỡng mặc định, chỉnh khoảng cách HC-SR04 95 → 85 → 65 → 50 cm để thấy bốn mức. Ở Warning, thử tắt LED và giữ mực nước cùng mức. Khi tăng lên Danger, kiểm tra LED nhấp nháy, buzzer phát và servo mở. Dừng Wokwi, đợi 15 giây từ mẫu cuối rồi kiểm tra trạng thái offline.
- **Live demo.** Chạy `uv run --locked --directory backend python -m app.db.live_demo --stations 3 --seconds 30`. Trình mô phỏng tạo hoặc tái sử dụng trạm `demo-esp32-…`, bù lịch sử 6 giờ, rồi ghi mỗi 5 giây. Trạm hết hạn online theo mẫu cuối. Live demo chỉ ghi số đo và sự kiện, không gửi lệnh hoặc email.
- **Reset dữ liệu development.** `uv run --locked --directory backend python -m app.db.reset_db` xem trước mục tiêu và số dòng. Chỉ chạy với `--confirm` sau khi đã kiểm tra đúng database và dừng các tiến trình ghi. Reset giữ tài khoản và thông tin đăng nhập.
- **Test.** Chạy `uv run --locked --group ai pytest -q`. Đặt `NGAPSENSE_TEST_POSTGRES_BIN` tới thư mục chứa executable PostgreSQL để chạy thêm integration test với cluster loopback tạm. Test mô phỏng dịch vụ Brevo và model.
