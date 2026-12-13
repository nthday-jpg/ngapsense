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
| `REGISTRATION_KEY` | Bắt buộc cho xác thực. Mã bí mật cấp cho người được phép đăng ký tài khoản quản trị. |
| `JWT_SECRET` | Bắt buộc cho xác thực. Khóa riêng của FastAPI để ký và xác minh JWT. |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Cấu hình inference API tương thích OpenAI Chat Completions để bật chatbot. |
| `CHATBOT_DATABASE_URL` | URL PostgreSQL riêng của role `ngapsense_chatbot`, dùng driver `postgresql+psycopg`. |
| `MQTT_HOST`, `MQTT_PORT` | Tùy chọn, mặc định `broker.emqx.io:1883`. |
| `MQTT_TOPIC_ROOT` | Tùy chọn, mặc định `ngapsense`. Đặt riêng cho từng nhóm và khớp với `TOPIC_ROOT` trong firmware. |
| `MQTT_DEVICE_ID` | Bộ lọc của debug listener, mặc định `esp32-01-7f3a9c`. |
| `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_TO` | Tùy chọn. Điền đủ địa chỉ tài khoản Gmail, Google App Password và địa chỉ nhận để bật gửi email. |
| `API_BASE_URL` | Địa chỉ FastAPI cho Streamlit, mặc định `http://127.0.0.1:8000`. |

Chạy lệnh sau hai lần để tạo hai giá trị ngẫu nhiên khác nhau. Điền mỗi giá trị vào
một biến tương ứng trong `.env` ở thư mục gốc hoặc trong môi trường FastAPI.

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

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
để tránh lưu trùng. Sau khi đăng nhập, Streamlit đọc dashboard mỗi 5 giây và cảnh báo
mỗi 30 giây. **Làm mới dữ liệu** tải lại cả hai. Khi backend mất kết nối hoặc gián đoạn,
giao diện báo lỗi và giữ snapshot thành công gần nhất nếu có.

## Tài khoản quản trị

1. Trong Streamlit, chọn **Đăng ký** để tạo tài khoản đầu tiên. Nhập username từ 1 đến 64
   ký tự, mật khẩu ít nhất 8 ký tự, xác nhận mật khẩu và nhập `REGISTRATION_KEY` đã cấu hình.
   FastAPI lưu bản băm Argon2id trong bảng `users`. Mỗi tài khoản có đầy đủ quyền sử dụng.
2. Chọn **Đăng nhập** bằng tài khoản vừa tạo. Streamlit lưu JWT và username trong phiên
   hiện tại rồi mở dashboard.
3. Trong mục **Tài khoản**, nhấn **Đăng xuất** để xóa thông tin đăng nhập và dữ liệu theo
   dõi đã lưu trong phiên. Khi API nghiệp vụ trả `401`, Streamlit cũng xóa phiên và yêu cầu
   đăng nhập lại.

JWT được ký bằng HS256, có hiệu lực 60 phút và được xác minh theo cơ chế stateless.
JWT đã cấp vẫn có thể dùng trực tiếp tới khi hết hạn, kể cả sau khi đăng xuất hoặc xóa
tài khoản. MVP không có thu hồi token trước hạn, refresh token hay phân quyền theo vai trò.

## Chatbot truy vấn thông tin

Streamlit gửi câu hỏi và mã trạm đang chọn tới `POST /chat` cùng Bearer JWT. FastAPI gọi
model để tạo SQL, chạy một truy vấn đọc trên PostgreSQL, đóng kết nối rồi gọi model
diễn giải kết quả. Chatbot đọc trạng thái trạm, telemetry mực nước và mưa, sự kiện
cảnh báo và ngưỡng cảnh báo. Các câu hỏi có thể lọc, thống kê hoặc so sánh theo trạm
và thời gian.

### Thiết lập trên Supabase

1. Sau khi chạy `init_db`, chạy [chatbot_role.sql](backend/app/db/chatbot_role.sql) bằng tài khoản
   quản trị trong Supabase SQL Editor. Script cấp `SELECT` trên `stations`, `telemetry`, `alerts`,
   `water_alert_rules` và thêm policy đọc cho role đó ở các bảng đã bật RLS.
2. Nếu script báo quyền dư, rà soát quyền hiện hành trước khi cấp mật khẩu. Kiểm tra quyền
   trực tiếp, membership của role và các grant cho `PUBLIC`. Với bảng hoặc hàm do dự án quản lý,
   cấp quyền cần giữ cho đúng role đang sử dụng trước khi thu hồi grant rộng từ `PUBLIC`.
   Nếu schema do Supabase quản lý vẫn mở quyền cho `PUBLIC` (ví dụ `net` khi bật `pg_net`),
   chỉ bật chatbot trên cấu hình vượt qua kiểm tra. Chạy lại script sau khi thay đổi ACL,
   extension hoặc RLS. [Quyền mặc định của custom role trên Supabase](https://supabase.com/kb/troubleshooting/custom-role-inherits-privileges-that-were-not-explicitly-granted-ddaa1c)
3. Đặt mật khẩu riêng cho role qua kết nối quản trị, ví dụ dùng `\password ngapsense_chatbot`
   trong `psql`. Sao chép URL từ **Connect**, dùng `ngapsense_chatbot` cho kết nối trực tiếp
   hoặc `ngapsense_chatbot.<project-ref>` cho session pooler cổng `5432`. Thay scheme bằng
   `postgresql+psycopg`, dùng mật khẩu mới đã mã hóa URL và giữ cấu hình xác minh TLS.
   Điền URL vào `CHATBOT_DATABASE_URL`. [Kết nối PostgreSQL trên Supabase](https://supabase.com/docs/guides/database/connecting-to-postgres)
4. Điền base URL của provider (thường kết thúc bằng `/v1`), API key và model vào `LLM_BASE_URL`,
   `LLM_API_KEY` và `LLM_MODEL`. Chọn model Chat Completions hỗ trợ `max_completion_tokens`.
   Nếu model không nhận tham số `temperature`, đặt `LLM_TEMPERATURE_ZERO=false` để bỏ tham số đó.
   Model sinh JSON theo prompt và FastAPI kiểm tra bằng Pydantic. Khi thiếu cấu hình, riêng
   chatbot trả `503`.

FastAPI kiểm tra tên role thực tế rồi chỉ chạy SQL sinh ra trong transaction `READ ONLY`.
Cursor phía PostgreSQL nhận một câu truy vấn, với `statement_timeout` 3 giây. Tối đa 50 dòng
được gửi tới model. Các mặc định Supabase dành cho `PUBLIC` vẫn áp dụng khi đăng nhập
trực tiếp, gồm quyền xem catalog và tạo bảng tạm. Luồng chatbot chỉ dùng cursor đọc trong
transaction `READ ONLY`, rồi rollback và đóng kết nối.

### Sử dụng và giới hạn

Đăng nhập Streamlit, mở **Truy vấn thông tin** và nhập câu hỏi. Mở **SQL đã thực thi** để
kiểm tra câu SQL và đối chiếu câu trả lời với dashboard. Model có thể chọn sai bộ lọc hoặc
phép tính. Lượng mưa trong khoảng thời gian chỉ được suy ra khi có đủ dữ liệu counter liên
tục. Các khoảng mất mẫu và lần khởi động lại có thể khiến kết quả thiếu.

Mỗi lượt gửi câu hỏi và mã trạm tới inference provider bên ngoài. Sau khi SQL chạy thành công,
backend gửi câu hỏi, SQL và kết quả đã giới hạn để diễn giải. Mỗi lượt có tối đa hai lần gọi,
với timeout 10 giây mỗi lần và không tự thử lại.
Lịch sử chỉ phục vụ hiển thị trong phiên Streamlit và được xóa khi đăng xuất. Câu hỏi sau được
xử lý độc lập.

## MQTT

Broker công cộng dùng kết nối không xác thực và chỉ phù hợp cho mô phỏng. Topic root
riêng giúp giảm trùng topic. Publisher khác vẫn có thể giả mạo station hoặc số đo.

| Topic dưới `{root}/{device_id}/` | Payload và cách gửi |
| --- | --- |
| `telemetry` | JSON với `water_level` (cm), `rain_mm` (mm tích lũy từ khi khởi động), `rain_rate` (mm/h theo cửa sổ 60 giây), và tùy chọn `device_id`, `rssi` (dBm), `uptime_ms`. QoS 0, gửi mỗi 5 giây khi có số đo, không retain. |
| `status` | `{"online":true}` lúc kết nối và mỗi 30 giây, retain, QoS 0. Last Will là `{"online":false}`, retain, QoS 1. |
| `cmd` | Lệnh JSON điều khiển LED hoặc buzzer, QoS 0, `retain=false`. |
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

Paho tự reconnect và subscribe lại telemetry, status và ACK trong một batch. Online
status mới gia hạn heartbeat 90 giây. Bản online retained được phát lại và
telemetry đều giữ nguyên heartbeat. Offline status chuyển trạm sang offline ngay.
Backend bỏ qua telemetry retained được phát lại. MQTT QoS 0 và xử lý đồng bộ
có thể làm mất mẫu khi kết nối hoặc database gián đoạn.

### Mạch Wokwi

Để thử Wokwi, đặt `DEVICE_ID` riêng cho mỗi trạm và khớp broker và root trong
`firmware/config.h`. Chạy `uv run python firmware/bundle.py` rồi dùng
`firmware/dist/wokwi_sketch.ino`, `firmware/diagram.json` và `firmware/libraries.txt`
trong dự án ESP32 Wokwi. Firmware dùng `nlohmann-json` cho lệnh và ACK.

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

Publisher gửi vào `ngapsense/{device_id}/cmd` với QoS 0 và `retain=false`. Payload là một
đối tượng JSON UTF-8 tối đa 256 byte. Dùng UUID riêng làm `command_id` cho mỗi
lệnh để đối chiếu ACK. Firmware chấp nhận ID là chuỗi dài 1–64 byte sau khi
giải mã JSON. `action` phải là một trong ba chuỗi dưới đây.

```json
{"command_id":"550e8400-e29b-41d4-a716-446655440000","action":"led_on"}
```

| `action` | Thao tác và thời điểm ACK `success` |
| --- | --- |
| `led_on` | Bật LED, ACK sau khi đặt GPIO 32 ở mức cao. |
| `led_off` | Tắt LED, ACK sau khi đặt GPIO 32 ở mức thấp. |
| `buzzer_beep` | Phát âm 2 kHz trong 500 ms, ACK sau khi buzzer đã tắt. |

Firmware publish JSON kết quả vào `ngapsense/{device_id}/cmd/ack`.

```json
{"command_id":"550e8400-e29b-41d4-a716-446655440000","result":"success"}
```

```json
{"command_id":"550e8400-e29b-41d4-a716-446655440001","result":"error","error":"invalid_action"}
```

| Mã `error` | Ý nghĩa |
| --- | --- |
| `invalid_action` | `action` thiếu, sai kiểu hoặc khác ba chuỗi được hỗ trợ. |
| `buzzer_busy` | Một lần phát âm đang diễn ra. |
| `buzzer_unavailable` | Firmware không thể khởi tạo, bật hoặc tắt PWM cho buzzer. |

Firmware bỏ qua payload quá dài, JSON hỏng, JSON không phải đối tượng và lệnh có
`command_id` không hợp lệ. Lệnh và ACK đều dùng QoS 0 nên có thể mất khi kết nối gián đoạn.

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
foreach ($action in 'led_on', 'buzzer_beep', 'led_off', 'unknown_action') {
    $commandId = [guid]::NewGuid().ToString()
    Write-Host "$action $commandId"
    @{command_id = $commandId; action = $action} | ConvertTo-Json -Compress |
        mosquitto_pub -h broker.emqx.io -p 1883 -t $topic -q 0 -s
}
```

Quan sát LED bật rồi tắt, buzzer phát khoảng 500 ms và mỗi ACK khớp ID vừa in.
`unknown_action` trả `invalid_action`. Gửi JSON thiếu dấu `}` để kiểm tra thiết
bị giữ nguyên trạng thái và không gửi ACK. Nhấn **S** khi buzzer đang phát để
kiểm tra servo hoạt động độc lập.

## REST và lưu trữ

OpenAPI ở `/docs`. Hai endpoint xác thực nhận JSON và có thể gọi trực tiếp. Các endpoint
nghiệp vụ trong bảng bên dưới yêu cầu `Authorization: Bearer <access_token>`.

| Endpoint xác thực | Request và kết quả |
| --- | --- |
| `POST /auth/register` | Nhận `username`, `password`, `registration_key`. Trả `201` và `username` nếu thành công, `403` nếu mã sai hoặc `409` nếu username đã có. |
| `POST /auth/login` | Nhận `username`, `password`. Trả `access_token` và `token_type` là `bearer`, hoặc `401` nếu thông tin không đúng. |

Ví dụ thử API bằng PowerShell sau khi đã đăng ký tài khoản.

```powershell
$credential = Get-Credential -UserName admin -Message 'Nhập thông tin tài khoản NgậpSense'
$login = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/auth/login' `
    -ContentType 'application/json' -Body (@{
        username = $credential.UserName
        password = $credential.GetNetworkCredential().Password
    } | ConvertTo-Json)
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/dashboard' `
    -Headers @{ Authorization = "Bearer $($login.access_token)" }
```

API nghiệp vụ trả `401` nếu thiếu token, token không hợp lệ hoặc hết hạn. FastAPI trả
`503` khi xác thực cần cấu hình mà một trong hai secret chưa được thiết lập hoặc hai giá trị trùng nhau.

| Endpoint | Kết quả |
| --- | --- |
| `GET /dashboard` | Array trạm theo device ID. Mỗi trạm có `device_id`, `online`, `last_heartbeat_at` và `reading` hoặc `null`. |
| `GET /alerts` | Array tối đa 100 sự kiện toàn hệ thống, mới nhất trước. |
| `GET /stations/{device_id}/history` | Array telemetry theo timestamp và ID tăng dần. `start` và `end` có timezone, lấy cả hai đầu mút, tối đa 24 giờ. |
| `GET /stations/{device_id}/water-alert` | `{"threshold_cm":30}` hoặc `{"threshold_cm":null}`. |
| `PUT /stations/{device_id}/water-alert` | Nhận và trả `{"threshold_cm":30}`. Gửi `null` để tắt ngưỡng. |
| `POST /stations/{device_id}/command` | Nhận `{"action":"led_on"}`, `{"action":"led_off"}` hoặc `{"action":"buzzer_beep"}`. Trả kết quả được mô tả bên dưới. |
| `POST /chat` | Nhận `{"message":"Hôm nay có bao nhiêu cảnh báo?","device_id":null}`. Trả `answer` và `sql` (`null` nếu chưa chạy truy vấn thành công). |

### Điều khiển từ Streamlit

Chọn trạm ESP32 đang online trong bảng **Giám sát trạm quan trắc**. Trong
**Điều khiển thiết bị**, nhấn **Bật LED**, **Tắt LED** hoặc **Phát âm báo**.
Buzzer phát một lần trong 500 ms. Nút điều khiển bị khóa nếu trạm offline,
chưa chọn trạm, dashboard chưa xác minh được trạng thái kết nối hoặc trạm thuộc
live demo. Live demo ghi thẳng vào PostgreSQL nên không nhận lệnh MQTT.

Streamlit gọi FastAPI. FastAPI tạo UUID, gửi lệnh qua MQTT broker tới ESP32,
rồi đợi tối đa 3 giây để đối chiếu ACK theo mã trạm và UUID. Streamlit hiển thị
kết quả FastAPI trả về. Các kết quả dưới đây dùng HTTP 200.

| Response mẫu | Ý nghĩa |
| --- | --- |
| `{"command_id":"550e8400-e29b-41d4-a716-446655440000","result":"success"}` | ESP32 xác nhận đã thực thi lệnh. |
| `{"command_id":"550e8400-e29b-41d4-a716-446655440000","result":"error","error":"buzzer_busy"}` | ESP32 xác nhận lỗi và trả mã lỗi. |
| `{"command_id":"550e8400-e29b-41d4-a716-446655440000","result":"timeout"}` | FastAPI chưa nhận được ACK trong 3 giây. Lệnh có thể đã chạy nếu ACK bị mất. |

API trả HTTP 422 nếu request sai, 404 nếu trạm không tồn tại, 409 nếu trạm
offline hoặc thuộc live demo, và 503 nếu MQTT hoặc database không khả dụng.
Ứng dụng chỉ gửi lệnh khi người dùng nhấn nút và không tự gửi lại.

### Dữ liệu và cảnh báo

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
