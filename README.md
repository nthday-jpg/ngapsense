# NgậpSense

NgậpSense là đồ án giám sát mực nước và lượng mưa. ESP32 hoặc Wokwi đo bằng HC-SR04
và mô phỏng gàu lật bằng nút nhấn. ESP32 gửi MQTT tới FastAPI, FastAPI lưu vào
PostgreSQL, và Streamlit đọc snapshot, lịch sử và cảnh báo qua REST. Servo hoạt động
tại chỗ qua nút nhấn, kể cả khi mất mạng. Live demo ghi trực tiếp vào PostgreSQL.

## Cấu hình và chạy

Cài uv và Python 3.13 trở lên. Tạo `.env` từ `.env.example` khi thiết lập lần đầu.
Các biến môi trường tiến trình được ưu tiên.

| Biến | Giá trị |
| --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://user:password@host:5432/dbname`. Mã hóa ký tự đặc biệt trong mật khẩu theo URL. |
| `MQTT_HOST`, `MQTT_PORT` | Tùy chọn, mặc định `broker.emqx.io:1883`. |
| `MQTT_TOPIC_ROOT` | Tùy chọn, mặc định `ngapsense`. Đặt riêng cho từng nhóm và khớp với `TOPIC_ROOT` trong firmware. |
| `MQTT_DEVICE_ID` | Bộ lọc của debug listener, mặc định `esp32-01-7f3a9c`. |
| `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_TO` | Tùy chọn. Điền đủ địa chỉ tài khoản Gmail, Google App Password và địa chỉ nhận để bật gửi email. |
| `API_BASE_URL` | Địa chỉ FastAPI cho Streamlit, mặc định `http://127.0.0.1:8000`. |

Chạy PostgreSQL trước khi khởi tạo bảng. Với Supabase, dùng kết nối trực tiếp hoặc
session pooler và cấu hình xác minh chứng chỉ trong URL. Ứng dụng đặt giới hạn
kết nối 3 giây, đợi pool 5 giây, chạy câu SQL 5 giây và đợi khóa 2 giây.
[Timeout cấp phiên trên Supabase](https://supabase.com/docs/guides/database/postgres/timeouts)

```powershell
uv sync --locked
uv run --directory backend python -m app.db.init_db
```

Chạy mỗi tiến trình trong một terminal riêng ở thư mục gốc.

```powershell
uv run uvicorn app.main:app --app-dir backend --workers 1 --port 8000
uv run streamlit run frontend/app.py --server.port 8501
```

Mở `http://localhost:8501`. Dùng một FastAPI worker cho mỗi cặp topic root và database
để tránh lưu trùng. Streamlit đọc dashboard mỗi 5 giây và cảnh báo mỗi 30 giây.
**Làm mới dữ liệu** tải lại cả hai. Khi một lần tải thất bại, giao diện báo lỗi và
giữ snapshot thành công gần nhất nếu có.

## MQTT

Broker công cộng dùng kết nối không xác thực và chỉ phù hợp cho mô phỏng. Topic root
riêng giúp giảm trùng topic. Publisher khác vẫn có thể giả mạo station hoặc số đo.
REST của đồ án cũng chưa xác thực.

| Topic dưới `{root}/{device_id}/` | Payload và cách gửi |
| --- | --- |
| `telemetry` | JSON với `water_level` (cm), `rain_mm` (mm tích lũy từ khi khởi động), `rain_rate` (mm/h theo cửa sổ 60 giây), và tùy chọn `device_id`, `rssi` (dBm), `uptime_ms`. QoS 0, gửi mỗi 5 giây khi có số đo, không retain. |
| `status` | `{"online":true}` lúc kết nối và mỗi 30 giây, retain, QoS 0. Last Will là `{"online":false}`, retain, QoS 1. |
| `cmd` | Lệnh JSON điều khiển LED hoặc buzzer. Gửi với `retain=false`. |
| `cmd/ack` | Kết quả thực thi lệnh, QoS 0, `retain=false`. |

Ví dụ telemetry với nước không khả dụng và hai số đo mưa bằng 0.

```json
{"water_level":null,"rain_mm":0,"rain_rate":0,"rssi":-55,"uptime_ms":120000}
```

FastAPI tự nhận diện trạm theo topic và lấy timestamp UTC lúc nhận message. Nếu
telemetry có `device_id`, giá trị phải khớp topic. Payload tối đa 4 KiB. Cả ba
field đo phải có mặt. Các giá trị số phải hữu hạn, không âm, hai field mưa phải
cùng null hoặc cùng có số, và phải có ít nhất một cảm biến cho số đo hợp lệ.
HC-SR04 không nhận echo hoặc khoảng cách ngoài phạm vi cho `null`. Mỗi lần gàu lật
được tính 0.2794 mm. Rain contact đóng liên tục 5 phút làm cả hai số đo mưa không
khả dụng. Contact hở có thể trông giống thời tiết khô.

Paho tự reconnect và subscribe lại telemetry và status trong một batch. Online
status mới gia hạn heartbeat 90 giây. Bản online retained được phát lại và
telemetry đều giữ nguyên heartbeat. Offline status chuyển trạm sang offline ngay.
Backend bỏ qua telemetry retained được phát lại. MQTT QoS 0 và xử lý đồng bộ
có thể làm mất mẫu khi kết nối hoặc database gián đoạn.

### Mạch Wokwi

Để thử Wokwi, đặt `DEVICE_ID` riêng cho mỗi trạm và khớp broker và root trong
`firmware/config.h`. Chạy `uv run python firmware/bundle.py` rồi dùng
`firmware/dist/wokwi_sketch.ino`, `firmware/diagram.json` và `firmware/libraries.txt`
trong dự án ESP32 Wokwi.

| Linh kiện | GPIO và cách nối |
| --- | --- |
| HC-SR04 | TRIG GPIO 5, ECHO GPIO 18. Chỉnh khoảng cách để đổi mực nước. |
| Nút mô phỏng gàu lật | GPIO 23, nhấn **R**. |
| Servo và nút điều khiển | PWM GPIO 25, nút GPIO 26, nhấn **S**. |
| LED cảnh báo đỏ | GPIO 32 qua điện trở 220 Ω tới anode, cathode nối GND. |
| Piezo buzzer | Chân dương (`2`) nối GPIO 27, chân âm (`1`) nối GND. |

LED và buzzer đều tắt khi khởi động. Chúng hoạt động độc lập và chỉ đổi trạng
thái theo lệnh MQTT. Có thể xem telemetry và trạng thái của một trạm bằng
`uv run python -u backend/mqtt_listener.py`.

### Lệnh LED và buzzer

Publish vào `ngapsense/{device_id}/cmd` với `retain=false`. Payload là một đối
tượng JSON UTF-8, bắt buộc có `command_id` và `action` là chuỗi không rỗng. Dùng
một `command_id` riêng cho mỗi lệnh để khớp với ACK. Firmware dùng buffer MQTT
320 byte cho cả gói, gồm header và topic. Gói vượt buffer bị bỏ qua. Hãy giữ
payload tối đa 256 byte để còn chỗ cho phần đầu gói với topic mặc định.

| `action` | Thao tác và thời điểm ACK `success` |
| --- | --- |
| `led_on` | Bật LED, ACK sau khi đặt GPIO 32 ở mức cao. |
| `led_off` | Tắt LED, ACK sau khi đặt GPIO 32 ở mức thấp. |
| `buzzer_beep` | Phát âm 2 kHz trong 500 ms, ACK sau khi buzzer đã tắt. |

Firmware publish JSON kết quả vào `ngapsense/{device_id}/cmd/ack`.

```json
{"command_id":"cmd-001","action":"led_on","result":"success"}
```

```json
{"command_id":"cmd-004","action":"unknown_action","result":"error","error":"unsupported_action"}
```

| Mã `error` | Ý nghĩa |
| --- | --- |
| `invalid_action` | `action` thiếu, rỗng, sai kiểu hoặc lặp lại trong đối tượng. ACK bỏ trường `action`. |
| `unsupported_action` | `action` là chuỗi ngoài ba lệnh được hỗ trợ. |
| `buzzer_busy` | Một lần phát âm đang diễn ra. |
| `buzzer_unavailable` | Firmware không thể khởi tạo, bật hoặc tắt PWM cho buzzer. |

JSON hỏng hoặc `command_id` thiếu, rỗng, sai kiểu hay lặp lại được ghi lỗi trên
Serial Monitor. Firmware bỏ qua lệnh và không gửi ACK khi không xác định được ID.
Kết quả được gửi một lần bằng QoS 0, vì vậy ACK có thể mất khi kết nối gián đoạn.
Tính năng điều khiển hiện có ở firmware. FastAPI và Streamlit chưa tích hợp gửi lệnh.

### Thử lệnh bằng MQTT client

Khởi động Wokwi và đợi Serial Monitor báo đã kết nối MQTT. Mở terminal thứ nhất
để nghe ACK. Thay `esp32-01-7f3a9c` bằng `DEVICE_ID` của mô phỏng nếu đã đổi.

```powershell
mosquitto_sub -h broker.emqx.io -p 1883 -t 'ngapsense/esp32-01-7f3a9c/cmd/ack' -q 0 -v
```

Trong terminal PowerShell thứ hai, chạy lần lượt các lệnh dưới đây. Các lệnh
`mosquitto_pub` dùng `retain=false` mặc định vì không có tùy chọn `-r`.

```powershell
$topic = 'ngapsense/esp32-01-7f3a9c/cmd'
'{"command_id":"cmd-001","action":"led_on"}' | mosquitto_pub -h broker.emqx.io -p 1883 -t $topic -q 0 -s
'{"command_id":"cmd-002","action":"led_off"}' | mosquitto_pub -h broker.emqx.io -p 1883 -t $topic -q 0 -s
'{"command_id":"cmd-003","action":"buzzer_beep"}' | mosquitto_pub -h broker.emqx.io -p 1883 -t $topic -q 0 -s
```

Quan sát LED bật rồi tắt, buzzer phát âm khoảng nửa giây và mỗi ACK khớp ID.
Thử bíp khi LED đang sáng để kiểm tra LED vẫn sáng. Gửi `led_off` trong lúc
buzzer phát để kiểm tra âm báo vẫn kết thúc theo bộ định thời. Thử
`{"command_id":"cmd-004","action":"unknown_action"}` để nhận ACK lỗi và gửi
JSON thiếu dấu `}` để kiểm tra Serial Monitor báo lỗi mà GPIO không đổi.

## REST và lưu trữ

OpenAPI ở `/docs`.

| Endpoint | Kết quả |
| --- | --- |
| `GET /dashboard` | Array trạm theo device ID. Mỗi trạm có `device_id`, `online`, `last_heartbeat_at` và `reading` hoặc `null`. |
| `GET /alerts` | Array tối đa 100 sự kiện toàn hệ thống, mới nhất trước. |
| `GET /stations/{device_id}/history` | Array telemetry theo timestamp và ID tăng dần. `start` và `end` có timezone, lấy cả hai đầu mút, tối đa 24 giờ. |
| `GET /stations/{device_id}/water-alert` | `{"threshold_cm":30}` hoặc `{"threshold_cm":null}`. |
| `PUT /stations/{device_id}/water-alert` | Nhận và trả `{"threshold_cm":30}`. Gửi `null` để tắt ngưỡng. |

Dashboard lấy tối đa một số đo mỗi trạm bằng `LEFT JOIN LATERAL` và chỉ mục
telemetry. Dashboard và history dùng cùng dạng bản ghi với `device_id`,
`timestamp` và các trường đo. PostgreSQL lưu mốc thời gian có timezone. Streamlit
gửi khoảng lịch sử theo UTC và hiển thị giờ Việt Nam. Biểu đồ nước ngắt ở số đo
null và khoảng trống lớn hơn 15 giây. Biểu đồ mưa cộng chênh lệch các cặp counter
hợp lệ, bỏ qua khoảng trống và lần reset, nên tổng có thể thấp hơn lượng mưa thực.

| Bảng | Cột ứng dụng sử dụng |
| --- | --- |
| `stations` | `device_id`, `mqtt_online`, `last_heartbeat_at` |
| `telemetry` | `id`, `device_id`, `timestamp`, `water_level`, `rain_mm`, `rain_rate`, `rssi`, `uptime_ms` |
| `alerts` | `id`, `device_id`, `level`, `water_level`, `timestamp` |
| `water_alert_rules` | `device_id`, `threshold_cm`, `above_threshold` |
| `users` | `id`, `username`, `password_hash` |

`init_db` dùng `create_all()` để tạo bảng thiếu. Các cột metadata nullable trong
schema PostgreSQL cũ có thể giữ nguyên. Ứng dụng đọc và ghi qua các cột trong
bảng trên. FastAPI startup không chạy DDL.

Một cảnh báo được ghi khi mực nước chuyển sang cao hơn ngưỡng. Số đo bằng hoặc
dưới ngưỡng mở lại điều kiện cảnh báo. Số đo null giữ nguyên điều kiện. Đổi ngưỡng
mở lại điều kiện, tắt ngưỡng giữ lịch sử sự kiện. Mẫu đo dao động quanh ngưỡng có
thể tạo nhiều cảnh báo.

Telemetry, trạng thái ngưỡng và sự kiện commit trong cùng transaction. Sau
commit, cảnh báo MQTT có thể được chuyển cho worker gửi Gmail qua STARTTLS
`smtp.gmail.com:587` với xác minh chứng chỉ. Người gửi là `SMTP_USERNAME`.
Queue email giới hạn, nằm trong bộ nhớ. Email có thể thất bại hoặc mất khi
tiến trình dừng. PostgreSQL giữ lịch sử cảnh báo.

## Live demo và reset development

```powershell
uv run --directory backend python -m app.db.live_demo --stations 3 --seconds 30
```

Demo mặc định tạo hoặc tái sử dụng 12 trạm có tiền tố dành riêng `demo-esp32-`.
MQTT từ namespace này bị bỏ qua. Demo ghi mỗi 5 giây, gia hạn heartbeat mỗi
30 giây và đánh dấu các trạm đang mô phỏng offline khi dừng. Advisory lock
giới hạn một simulator trên mỗi database. Demo tạo sự kiện vượt ngưỡng trong
PostgreSQL và chạy độc lập với broker và SMTP.

Để xem database và số dòng trước khi reset, chạy
`uv run --directory backend python -m app.db.reset_db`. Trên database development
đã kiểm tra và đã dừng các tiến trình ghi, có thể chạy lại với `--confirm` để xóa
dữ liệu của cả năm bảng ứng dụng, bao gồm tài khoản và ngưỡng cảnh báo.

## Kiểm thử

```powershell
uv run pytest --collect-only -q
uv run pytest -q
git diff --check
git status --short
```

Đặt `NGAPSENSE_TEST_POSTGRES_BIN` tới thư mục chứa các executable PostgreSQL để
chạy integration tests với cluster loopback tạm. Test SMTP dùng mock.
