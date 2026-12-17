# NgậpSense

Proof of Concept quan trắc ngập. ESP32 gửi số đo qua MQTT. FastAPI lưu PostgreSQL và nhận thao tác từ Streamlit qua REST. Streamlit giữ phiên đăng nhập cho buổi trình diễn. Các endpoint nghiệp vụ mở trong môi trường demo.

## Cấu hình và chạy

Cần Python 3.13 trở lên, uv và PostgreSQL. Sao chép [.env.example](.env.example) thành `.env` ở thư mục gốc. Biến môi trường đã đặt được ưu tiên. Dùng `sslmode=require` trong URL PostgreSQL nếu nhà cung cấp yêu cầu.

| Biến | Mục đích |
| --- | --- |
| `DATABASE_URL` | Kết nối PostgreSQL của ứng dụng bằng `postgresql+psycopg://…`. |
| `REGISTRATION_KEY` | Mã để đăng ký tài khoản trên giao diện. |
| `MQTT_HOST`, `MQTT_PORT`, `MQTT_TOPIC_ROOT` | Mặc định `broker.emqx.io`, `1883`, `ngapsense`. Đồng bộ với firmware. |
| `API_BASE_URL` | URL FastAPI mà Streamlit gọi, mặc định `http://127.0.0.1:8000`. |
| `BREVO_API_KEY`, `BREVO_SENDER_EMAIL` | Khóa Brevo và email người gửi đã xác minh. Để trống nếu trình diễn không gửi thư. |
| `CHATBOT_DATABASE_URL` | URL PostgreSQL của role chỉ đọc dành cho chatbot. |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Cấu hình model tương thích OpenAI Chat Completions. |

Tạo một database demo trống trong PostgreSQL, trỏ `DATABASE_URL` tới đó rồi chạy từ thư mục gốc.

```powershell
uv sync --locked --group ai
uv run --locked --directory backend python -m app.db.init_db
```

Với database đang dùng schema cũ, xem [migration](#migration-từ-schema-9388c1f). `init_db` chỉ tạo bảng thiếu. Nhóm dependency `ai` dùng để tải và chạy mô hình có sẵn.

Chạy hai lệnh sau trong hai terminal.

```powershell
uv run --locked uvicorn app.main:app --app-dir backend --workers 1 --port 8000
uv run --locked streamlit run frontend/app.py --server.port 8501
```

Mở `http://localhost:8501`. Tài liệu REST ở `http://localhost:8000/docs`. Chạy một tiến trình FastAPI cho mỗi cặp database và topic root để tránh lưu lặp telemetry.

## Firmware và MQTT

Đặt `DEVICE_ID` riêng và đồng bộ broker, port, topic root trong [config.h](firmware/config.h). Chạy `uv run --locked python firmware/bundle.py`. Đưa `firmware/dist/wokwi_sketch.ino`, [diagram.json](firmware/diagram.json) và [libraries.txt](firmware/libraries.txt) vào dự án ESP32 Wokwi.

| Topic | Ví dụ payload |
| --- | --- |
| `ngapsense/{device_id}/telemetry` | `{"water_level":18.5,"rain_mm":0.5588,"rain_delta_mm":0.2794,"rain_rate":201.168,"uptime_ms":50000,"boot":false}` |
| `ngapsense/{device_id}/cmd` | `{"action":"led_on"}` hoặc `{"action":"set_alert_level","level":3}` |

Cả hai topic dùng QoS 0, không retain. Streamlit báo **Đã gửi lệnh** khi FastAPI publish thành công. Trạm offline và trạm `demo-esp32-…` không nhận lệnh từ API.

| Linh kiện | GPIO và thao tác |
| --- | --- |
| HC-SR04 | TRIG 5, ECHO 18. Mực nước tính bằng 100 cm trừ khoảng cách tới mặt nước. Timeout hoặc kết quả ngoài dải cảm biến gửi `null`. |
| Nút gàu lật | GPIO 23, phím **R**. Mỗi xung qua debounce 50 ms tương ứng 0,2794 mm. |
| Servo và nút | Servo PWM 25, nút GPIO 26, phím **S** đổi giữa 0° và 180° kể cả khi mất mạng. |
| LED | GPIO 32. Các lệnh `led_on`, `led_off`, `led_blink`. |
| Piezo | GPIO 27. `buzzer_beep` phát 500 ms, `buzzer_stop` tắt. Hai lệnh này chỉ tác động còi. |

Firmware chốt khoảng đo mưa khoảng 5 giây, kể cả khi không kết nối MQTT. `rain_mm` tích lũy từ lúc khởi động, `rain_delta_mm` bằng số xung mới nhân 0,2794 mm và `rain_rate = rain_delta_mm × 3600000 / elapsed_ms`. Mưa trong mẫu gửi hụt không có mặt trong lịch sử. Giá trị 0 biểu thị một khoảng đã đo và không có xung.

## Dữ liệu, dashboard và dự báo

| Bảng | Cột |
| --- | --- |
| `stations` | `device_id` (PK), `watch_cm`, `warning_cm`, `danger_cm`, `current_level`. |
| `telemetry` | `id` (Integer PK), `device_id` (FK), `timestamp`, `water_level`, `rain_mm`, `rain_delta_mm`, `rain_rate`, `uptime_ms`. |
| `alerts` | `id`, `device_id` (FK), `level` (Integer), `water_level`, `timestamp`. |
| `users` | `id`, `username` duy nhất, `password_hash`, `email`. |

Backend lưu thời điểm nhận mẫu theo UTC. Chỉ mục `telemetry(device_id, timestamp, id)` phục vụ đọc mẫu mới nhất và lọc lịch sử. Trạm online nếu mẫu mới nhất cách hiện tại dưới 15 giây, kể cả khi mực nước của mẫu là `null`. Streamlit tải `/dashboard` mỗi 5 giây và giữ lần tải lịch sử theo trạm và khoảng thời gian đã chọn cho tới khi người xem đổi lựa chọn hoặc bấm **Làm mới lịch sử**.

Biểu đồ Plotly hiển thị giờ Việt Nam. Tổng mưa cộng `rain_delta_mm` của các mẫu nhận được trong khoảng truy vấn. Khoảng không có quan sát có thể khiến tổng thấp hơn thực tế. Khi đổi trạm, cấu hình ngưỡng, lịch sử và lệnh điều khiển đều theo trạm mới.

Bấm **Dự báo mực nước sau 30 phút** để chạy Random Forest từ [AI/](AI/). Streamlit lấy 65 phút lịch sử. Mốc dự báo là 30 phút sau mẫu cuối. Đầu vào mưa cho các cửa sổ 5/15/60 phút lấy từ `rain_delta_mm`. Các feature, gói mô hình, cách xử lý feature thiếu và giao diện dự báo giữ nguyên. Dự báo chỉ để hiển thị.

| Endpoint | Dữ liệu |
| --- | --- |
| `GET /dashboard` | `stations` gồm ngưỡng, `current_level`, `online`, `reading`. `alerts` có tối đa 100 sự kiện mới nhất. |
| `GET /stations/{device_id}/history` | `start`, `end` theo ISO 8601. Bao gồm hai đầu mút, sắp theo timestamp rồi ID. Mốc thiếu offset được hiểu là UTC. |
| `PUT /stations/{device_id}/water-alert` | `watch_cm`, `warning_cm`, `danger_cm`. |
| `POST /stations/{device_id}/command` | `{"action":"led_on"}` và trả `{"status":"sent"}` nếu publish thành công. |
| `POST /auth/register` | `username`, `password`, `registration_key`, `email` tùy chọn. Mật khẩu băm bằng Argon2 qua pwdlib. |
| `POST /auth/login` | `username`, `password`. Trả `user_id`, `username`, `email`. |
| `PUT /auth/email` | `user_id`, `email`. Chuỗi rỗng bỏ địa chỉ nhận. |
| `POST /chat` | `{"message":"Hôm nay có bao nhiêu cảnh báo?"}` và trả `{"answer":"…"}`. |

### Migration từ schema 9388c1f

Sao lưu PostgreSQL, xác minh tên database và dừng tiến trình FastAPI, live demo đang ghi. Chạy transaction một lần bằng tài khoản sở hữu bảng. Với Render, dùng External Database URL khi kết nối từ máy local. Migration giữ tài khoản, telemetry, lịch sử cảnh báo và cấu hình ngưỡng. Các bản ghi cũ có `rain_delta_mm = NULL` vì firmware trước đó chỉ ghi counter. Cột và sequence ID telemetry phải còn nằm trong phạm vi Integer của PostgreSQL.

```sql
BEGIN;

ALTER TABLE public.stations
    ADD COLUMN watch_cm double precision NOT NULL DEFAULT 10,
    ADD COLUMN warning_cm double precision NOT NULL DEFAULT 30,
    ADD COLUMN danger_cm double precision NOT NULL DEFAULT 45,
    ADD COLUMN current_level integer NOT NULL DEFAULT 0;

UPDATE public.stations AS station
SET watch_cm = rule.watch_cm,
    warning_cm = rule.warning_cm,
    danger_cm = rule.danger_cm,
    current_level = rule.current_level
FROM public.water_alert_rules AS rule
WHERE station.device_id = rule.device_id;

ALTER TABLE public.stations
    DROP COLUMN last_seen_at,
    DROP COLUMN IF EXISTS status_at,
    DROP COLUMN IF EXISTS fw,
    DROP COLUMN IF EXISTS uptime_ms,
    DROP COLUMN IF EXISTS rssi,
    DROP COLUMN IF EXISTS water_sensor_status,
    DROP COLUMN IF EXISTS rain_sensor_status;
DROP TABLE public.water_alert_rules;

ALTER TABLE public.telemetry
    ADD COLUMN rain_delta_mm double precision,
    DROP COLUMN rssi,
    ALTER COLUMN id TYPE integer;
ALTER SEQUENCE public.telemetry_id_seq AS integer;

ALTER TABLE public.alerts
    DROP CONSTRAINT ck_alerts_level,
    ALTER COLUMN level TYPE integer USING (
        CASE level WHEN 'watch' THEN 1 WHEN 'warning' THEN 2 WHEN 'danger' THEN 3 END
    );
DROP INDEX public.ix_alerts_device_timestamp;
CREATE INDEX ix_alerts_timestamp ON public.alerts (timestamp, id);

COMMIT;
```

Cập nhật FastAPI, Streamlit và firmware cùng đợt với migration. Nếu dùng chatbot, chạy lại [chatbot_role.sql](backend/app/db/chatbot_role.sql) trên database đã cập nhật.

## Cảnh báo và email

Ngưỡng theo trạm phải thỏa `0 < watch_cm < warning_cm < danger_cm`. Ngưỡng mới áp dụng ở mẫu nước hợp lệ tiếp theo.

| Mức | Mực nước mặc định | LED | Còi | Servo |
| --- | --- | --- | --- | --- |
| Normal (0) | Dưới 10 cm | Tắt | Tắt | Giữ góc |
| Watch (1) | 10 đến dưới 30 cm | Sáng | Tắt | Giữ góc |
| Warning (2) | 30 đến dưới 45 cm | Nhấp nháy | Tắt | Giữ góc |
| Danger (3) | Từ 45 cm | Nhấp nháy | 500 ms mỗi 5 giây | Mở |

Backend lưu telemetry và cập nhật cấp trong cùng transaction. Nước `null` giữ cấp hiện tại. Sau commit, backend gửi lệnh khi đổi cấp hoặc ở mẫu nước hợp lệ đầu tiên báo `boot:true`. Cùng cấp giữ thao tác thủ công trên LED và còi. Chỉ tăng cấp mới lưu sự kiện và chuyển việc gửi cho worker.

Email gửi qua **Brevo HTTPS API** đến từng tài khoản có email. Worker ghi log thư lỗi và tiếp tục với người nhận kế tiếp. Nếu bản báo cáo ghi Gmail SMTP, cập nhật theo cơ chế Brevo trong [email_alerts.py](backend/app/services/email_alerts.py).

## Chatbot Text-to-SQL

Sau khi tạo bảng, dùng tài khoản PostgreSQL quản trị chạy [chatbot_role.sql](backend/app/db/chatbot_role.sql). Đặt mật khẩu bằng `\password ngapsense_chatbot` trong `psql`. Dùng thông tin của role này cho `CHATBOT_DATABASE_URL`. Role đọc được ba bảng giám sát, không có quyền ghi hoặc đọc `users`. Điền biến `LLM_…` và khởi động lại FastAPI.

Model sinh một câu SQL từ câu hỏi. Backend chạy qua engine riêng, transaction chỉ đọc và timeout 3 giây, lấy tối đa 50 dòng để model diễn giải thành tiếng Việt. Thử hỏi “Trạm nào online?” hoặc “Tổng mưa ghi nhận của trạm demo-esp32-01 trong giờ qua là bao nhiêu?”.

## Trình diễn và kiểm thử

- **Live demo.** `uv run --locked --directory backend python -m app.db.live_demo --seconds 30` chạy mặc định 12 trạm từ `demo-esp32-01` đến `demo-esp32-12`. Dùng `--stations 3` để chạy thử với ba trạm. Mỗi trạm mới có hai giờ lịch sử và nhận mẫu mỗi 5 giây. Các lần sau ghi nối tiếp từ thời điểm chạy. Simulator chỉ lưu telemetry và sự kiện.
- **Wokwi.** Nhấn **R** xem lượng mưa trong từng khoảng, nhấn **S** đổi góc servo. Chỉnh khoảng cách HC-SR04 95 → 85 → 65 → 50 cm để kiểm tra bốn cấp. Thử tắt LED ngay ở Warning rồi giữ mực nước cùng cấp. Khi chuyển Danger, kiểm tra LED nhấp nháy, còi định kỳ và servo mở. Dừng Wokwi, đợi 15 giây từ mẫu cuối rồi kiểm tra offline.
- **Test.** Chạy `uv run --locked --group ai pytest -q`. Đặt `NGAPSENSE_TEST_POSTGRES_BIN` tới thư mục executable PostgreSQL để chạy cả kiểm thử tích hợp trên cluster tạm ở loopback. Kiểm thử dùng Brevo và model sinh SQL giả lập.
- **Xóa dữ liệu demo thủ công.** Chỉ chạy trên database demo đã được sao lưu, sau khi xác minh `SELECT current_database();` và dừng các tiến trình ghi. `TRUNCATE public.alerts, public.telemetry, public.stations RESTART IDENTITY;` xóa toàn bộ trạm, lịch sử và cảnh báo trong database đích. Bảng `users` giữ tài khoản.
