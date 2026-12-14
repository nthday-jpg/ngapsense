# NgậpSense

NgậpSense là đồ án giám sát mực nước và lượng mưa. ESP32 trong Wokwi đo bằng HC-SR04
và mô phỏng gàu lật bằng nút nhấn. ESP32 gửi MQTT tới FastAPI, FastAPI lưu vào
PostgreSQL, và Streamlit đọc snapshot, lịch sử và cảnh báo qua REST. Khi trạm đổi
mức cảnh báo, FastAPI gửi chế độ điều khiển mới tới ESP32. Nút servo tại chỗ
hoạt động kể cả khi mất mạng. Live demo ghi trực tiếp vào PostgreSQL.

## Cấu hình và chạy

Cài uv và Python 3.13 trở lên. Tạo `.env` từ `.env.example` khi thiết lập lần đầu.
Các biến môi trường tiến trình được ưu tiên.

| Biến | Giá trị |
| --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://user:password@host:5432/dbname?sslmode=require`. Mã hóa ký tự đặc biệt trong mật khẩu theo URL. |
| `REGISTRATION_KEY` | Bắt buộc cho xác thực. Mã bí mật cấp cho người được phép đăng ký tài khoản quản trị. |
| `JWT_SECRET` | Bắt buộc cho xác thực. Khóa riêng của FastAPI để ký và xác minh JWT. |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Cấu hình inference API tương thích OpenAI Chat Completions để bật chatbot. |
| `CHATBOT_DATABASE_URL` | URL kết nối trực tiếp của role `ngapsense_chatbot`, dùng scheme `postgresql://`. |
| `MQTT_HOST`, `MQTT_PORT` | Tùy chọn, mặc định `broker.emqx.io:1883`. |
| `MQTT_TOPIC_ROOT` | Tùy chọn, mặc định `ngapsense`. Đặt riêng cho từng nhóm và khớp với `TOPIC_ROOT` trong firmware. |
| `BREVO_API_KEY`, `BREVO_SENDER_EMAIL` | Tùy chọn. Điền API key và địa chỉ người gửi đã xác minh trên Brevo để gửi email qua HTTPS. |
| `API_BASE_URL` | Địa chỉ FastAPI cho Streamlit, mặc định `http://127.0.0.1:8000`. |

Chạy lệnh sau hai lần để tạo hai giá trị ngẫu nhiên khác nhau. Điền mỗi giá trị vào
một biến tương ứng trong `.env` ở thư mục gốc hoặc trong môi trường FastAPI.

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Dùng URL trực tiếp của PostgreSQL trên Render. Khi chạy từ máy local, dùng hostname
đầy đủ trong **External Database URL** cùng `sslmode=require`. Dịch vụ Render cùng
vùng có thể dùng **Internal Database URL**. Backend giới hạn kết nối 3 giây, đợi
pool 5 giây, mỗi câu SQL 5 giây và đợi khóa 2 giây.
[Kết nối Render Postgres](https://render.com/docs/postgresql-creating-connecting)

```powershell
uv sync --locked
uv run --directory backend python -m app.db.init_db
```

Với database đã có tài khoản, chạy [migration email](#thêm-email-cho-tài-khoản) trước khi cập nhật FastAPI.

Chạy mỗi tiến trình trong một terminal riêng ở thư mục gốc.

```powershell
uv run uvicorn app.main:app --app-dir backend --workers 1 --port 8000
uv run streamlit run frontend/app.py --server.port 8501
```

Mở `http://localhost:8501`. Dùng một FastAPI worker cho mỗi cặp topic root và database
để tránh lưu trùng. Sau khi đăng nhập, Streamlit đọc dashboard mỗi 5 giây và cảnh báo
mỗi 30 giây. **Làm mới dữ liệu** tải lại cả hai. Khi backend mất kết nối hoặc gián đoạn,
giao diện báo lỗi và giữ snapshot thành công gần nhất nếu có.

## Dự báo mực nước theo trạm

Cài thêm thư viện bằng `uv sync --locked --group ai` rồi chạy Streamlit như trên.
Sau khi đăng nhập, chọn trạm rồi bấm **Dự báo mực nước sau 30 phút**. Streamlit lấy
lịch sử 65 phút gần nhất của trạm qua API hiện có và dự báo cho thời điểm 30 phút
sau số đo mới nhất. Đầu vào thiếu được điền `0`, kể cả mực triều và trạng thái
thoát nước chưa có trong telemetry. Không cần đọc CSV khi dự báo. Model được huấn
luyện trên dữ liệu mô phỏng; kết quả chỉ để tham khảo và không tạo cảnh báo.

## Tài khoản quản trị

1. Trong Streamlit, chọn **Đăng ký** để tạo tài khoản đầu tiên. Nhập username từ 1 đến 64
   ký tự, mật khẩu ít nhất 8 ký tự, xác nhận mật khẩu và nhập `REGISTRATION_KEY` đã cấu hình.
   Có thể điền **Email nhận cảnh báo (không bắt buộc)**.
   FastAPI lưu bản băm Argon2id trong bảng `users`. Mỗi tài khoản có đầy đủ quyền sử dụng.
2. Chọn **Đăng nhập** bằng username và mật khẩu. Streamlit lưu JWT, username và email
   trong phiên hiện tại rồi mở dashboard.
3. Mục **Tài khoản** hiển thị email đang sử dụng. Nhập email mới rồi bấm **Lưu email**.
   Để trống ô và lưu để ngừng nhận thư ở địa chỉ cũ, nếu địa chỉ đó chưa được tài khoản khác sử dụng.
4. Nhấn **Đăng xuất** để xóa thông tin đăng nhập và dữ liệu theo
   dõi đã lưu trong phiên. Khi API nghiệp vụ trả `401`, Streamlit cũng xóa phiên và yêu cầu
   đăng nhập lại.

JWT được ký bằng HS256, có hiệu lực 60 phút và được xác minh theo cơ chế stateless.
JWT đã cấp vẫn có thể dùng trực tiếp cho API nghiệp vụ tới khi hết hạn, kể cả
sau khi đăng xuất hoặc xóa tài khoản. MVP không có thu hồi token trước hạn,
refresh token hay phân quyền theo vai trò.

## Chatbot truy vấn thông tin

Streamlit gửi `{"message":"…"}` tới `POST /chat` cùng Bearer JWT. Mỗi câu hỏi độc lập
với lựa chọn trạm trên dashboard. Nhập mã trạm trong câu hỏi khi cần, ví dụ **Số đo
mực nước mới nhất của trạm esp32-01-7f3a9c là bao nhiêu?** Khi câu hỏi cần một trạm
mà chưa có mã trạm, chatbot yêu cầu chỉ rõ.

### Thiết lập trên Render

1. Chạy `init_db` để tạo đủ năm bảng NgậpSense. Dùng `psql` với tài khoản quản trị
   trên đúng database để chạy [chatbot_role.sql](backend/app/db/chatbot_role.sql).
   Script cấp quyền đọc `stations`, `telemetry`, `alerts` và `water_alert_rules`.
2. Kiểm tra quyền hiệu lực bằng các truy vấn metadata bên dưới, gồm cả quyền từ
   `PUBLIC`. Rà soát các hàm tùy chỉnh mà role gọi được, đặc biệt là hàm
   `SECURITY DEFINER` hoặc extension truy cập dịch vụ khác. Xác minh ảnh hưởng
   với các role đang dùng trước khi thay đổi grant.
3. Sau khi xác nhận quyền, đặt mật khẩu riêng bằng `\password ngapsense_chatbot`.
   Dùng URL `postgresql://...` của role này cho `CHATBOT_DATABASE_URL`. Giữ hostname
   đầy đủ và `sslmode=require` nếu dùng URL external. Đăng nhập thử bằng role riêng,
   kiểm tra `session_user`, `current_user` và quyền đọc bốn bảng.
4. Cấu hình demo với `LLM_BASE_URL=https://api.openai.com/v1`, `LLM_MODEL=gpt-5.4-mini`
   và API key của bạn trong `LLM_API_KEY`. Khi thiếu cấu hình, riêng endpoint chatbot
   trả `503`. [GPT-5.4 mini và Chat Completions](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

Role cần có `rolcanlogin = true`, các cờ còn lại bằng `false` và danh sách
membership rỗng. Kết quả quyền quan hệ cần đúng bốn bảng nghiệp vụ với `can_read`
bằng `true` và `can_write` bằng `false`. Quyền tạo đối tượng database và schema
cần bằng `false`. Rà soát mọi hàm ngoài catalog xuất hiện ở truy vấn cuối.

```sql
SELECT rolcanlogin, rolinherit, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
FROM pg_roles WHERE rolname = 'ngapsense_chatbot';

SELECT roleid::regrole FROM pg_auth_members WHERE member = 'ngapsense_chatbot'::regrole;

SELECT has_database_privilege('ngapsense_chatbot', current_database(), 'CREATE') AS database_create,
       has_schema_privilege('ngapsense_chatbot', 'public', 'CREATE') AS public_create;

WITH permissions AS (
    SELECT n.nspname, c.relname,
           has_any_column_privilege('ngapsense_chatbot', c.oid, 'SELECT') AS can_read,
           has_any_column_privilege('ngapsense_chatbot', c.oid, 'INSERT, UPDATE, REFERENCES') OR
               has_table_privilege('ngapsense_chatbot', c.oid, 'DELETE, TRUNCATE, TRIGGER') AS can_write
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND has_schema_privilege('ngapsense_chatbot', n.oid, 'USAGE')
)
SELECT * FROM permissions WHERE can_read OR can_write;

SELECT p.oid::regprocedure, p.prosecdef
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND has_schema_privilege('ngapsense_chatbot', n.oid, 'USAGE')
  AND has_function_privilege('ngapsense_chatbot', p.oid, 'EXECUTE');
```

Backend xác minh role thực tế rồi chạy một câu SQL qua cursor phía PostgreSQL trong
transaction `READ ONLY`. Mỗi câu SQL có timeout 3 giây. Kết quả tối đa 50 dòng và
24 KiB JSON. Kết nối đóng trước lần gọi model diễn giải. Role vẫn xem được catalog
theo quyền mặc định. Hiệu lực của `READ ONLY` với dữ liệu bên ngoài phụ thuộc các
hàm mà role có thể thực thi.

### Sử dụng và giới hạn

Đăng nhập Streamlit, mở **Truy vấn thông tin** và nhập câu hỏi. Mở **SQL đã thực thi** để
kiểm tra câu SQL và đối chiếu câu trả lời với dashboard. Model có thể chọn sai bộ lọc hoặc
phép tính. Lượng mưa trong khoảng thời gian chỉ được suy ra khi có đủ dữ liệu counter liên
tục. Các khoảng mất mẫu và lần khởi động lại có thể khiến kết quả thiếu.

Backend gửi mỗi câu hỏi tới inference provider để tạo SQL. Sau khi SQL chạy thành công,
backend gửi câu hỏi, SQL và kết quả đã giới hạn để diễn giải. Nếu bước diễn giải thất bại,
chatbot hiển thị kết quả truy vấn dưới dạng JSON. Mỗi lượt gọi inference provider tối đa hai lần,
với timeout 30 giây mỗi lần và không tự thử lại. Giới hạn đầu ra là 2.048 token khi tạo SQL
và 1.024 token khi diễn giải. Backend đặt `reasoning_effort=low` cho cả hai lần gọi OpenRouter.
Streamlit chờ tối đa 75 giây cho mỗi yêu cầu chat.
Lịch sử chỉ phục vụ hiển thị trong phiên Streamlit và được xóa khi đăng xuất. Câu hỏi sau được
xử lý độc lập.

## MQTT

Broker công cộng dùng kết nối không xác thực và chỉ phù hợp cho mô phỏng. Topic root
riêng giúp giảm trùng topic. Publisher khác vẫn có thể giả mạo station hoặc số đo.

| Topic dưới `{root}/{device_id}/` | Payload và cách gửi |
| --- | --- |
| `telemetry` | JSON với `water_level` (cm), `rain_mm` (mm tích lũy từ khi khởi động), `rain_rate` (mm/h theo cửa sổ 60 giây), và tùy chọn `rssi` (dBm), `uptime_ms`, `boot`. QoS 0, gửi mỗi 5 giây khi có kết nối, không retain. |
| `status` | `{"online":true}` lúc kết nối và mỗi 30 giây, retain, QoS 0. Last Will là `{"online":false}`, retain, QoS 1. |
| `cmd` | Lệnh JSON thủ công hoặc đặt mức cảnh báo, QoS 0, `retain=false`. |
| `cmd/ack` | Kết quả thực thi lệnh thủ công, QoS 0, `retain=false`. |

Ví dụ telemetry với nước không khả dụng và hai số đo mưa bằng 0.

```json
{"water_level":null,"rain_mm":0,"rain_rate":0,"rssi":-55,"uptime_ms":120000}
```

FastAPI dùng mã trạm từ topic và timestamp UTC lúc nhận. Payload tối đa 4 KiB.
Cả ba trường đo phải có mặt. PostgreSQL bảo đảm số đo hữu hạn, không âm, hai trường
mưa cùng có giá trị hoặc cùng null, và bản ghi có ít nhất một số đo khả dụng.
HC-SR04 cho `null` khi thiếu echo hoặc khoảng cách ngoài phạm vi. Mỗi lần nhấn nút
mưa được tính 0.2794 mm. Giữ nút chỉ tính một lần. Firmware mô phỏng luôn gửi
cặp số đo mưa, bằng 0 lúc khởi động chưa có lần nhấn nào.
ESP32 gửi `"boot":true` trong bản telemetry đầu tiên có mực nước hợp lệ mà
MQTT publish thành công. Khi chỉ kết nối mạng lại, firmware giữ cờ đã gửi.

Paho tự reconnect và subscribe lại telemetry, status và ACK trong một batch. Online
status mới gia hạn heartbeat 90 giây. Bản online retained được phát lại và
telemetry đều giữ nguyên heartbeat. Offline status chuyển trạm sang offline ngay.
Backend bỏ qua telemetry retained được phát lại. MQTT QoS 0 và xử lý đồng bộ
có thể làm mất mẫu khi kết nối hoặc database gián đoạn.

### Mạch Wokwi

Để thử Wokwi, đặt `DEVICE_ID` riêng cho mỗi trạm và khớp broker và root trong
`firmware/config.h`. Chạy `uv run --locked python firmware/bundle.py` rồi dùng
`firmware/dist/wokwi_sketch.ino`, `firmware/diagram.json` và `firmware/libraries.txt`
trong dự án ESP32 Wokwi. Firmware dùng `nlohmann-json` cho telemetry, lệnh và ACK.

| Linh kiện | GPIO và cách nối |
| --- | --- |
| HC-SR04 | TRIG GPIO 5, ECHO GPIO 18. Chỉnh khoảng cách để đổi mực nước. |
| Nút mô phỏng gàu lật | GPIO 23, nhấn **R**. |
| Servo và nút điều khiển | PWM GPIO 25, nút GPIO 26, nhấn **S**. |
| LED cảnh báo đỏ | GPIO 32 qua điện trở 220 Ω tới anode, cathode nối GND. |
| Piezo buzzer | Chân dương (`2`) nối GPIO 27, chân âm (`1`) nối GND. |

LED và buzzer đều tắt khi khởi động. Chúng hoạt động độc lập và chỉ đổi trạng
thái theo lệnh MQTT. Để xem telemetry và trạng thái của một trạm, dùng
`mosquitto_sub -h broker.emqx.io -t 'ngapsense/esp32-01-7f3a9c/+' -v`.

### Lệnh điều khiển

Publisher gửi vào `ngapsense/{device_id}/cmd` với QoS 0 và `retain=false`. Payload là một
đối tượng JSON UTF-8 nằm trong giới hạn bộ đệm MQTT. Dùng UUID riêng làm `command_id` cho mỗi
lệnh để đối chiếu ACK. Firmware chấp nhận ID là chuỗi dài 1–64 byte sau khi
giải mã JSON.

```json
{"command_id":"550e8400-e29b-41d4-a716-446655440000","action":"led_on"}
```

| `action` | Thao tác và thời điểm ACK `success` |
| --- | --- |
| `led_on` | Bật LED, ACK sau khi đặt GPIO 32 ở mức cao. |
| `led_off` | Tắt LED, ACK sau khi đặt GPIO 32 ở mức thấp. |
| `led_blink` | Chuyển LED sang nhấp nháy, bật 500 ms rồi tắt 500 ms. |
| `buzzer_beep` | Phát âm 2 kHz trong 500 ms, ACK sau khi buzzer đã tắt. |
| `buzzer_stop` | Dừng beep hiện tại và hủy chế độ phát định kỳ. |

Mỗi lần chuyển mức hoặc khôi phục sau reboot gửi một lệnh tự động trên cùng topic. Trường `level` nhận
`normal`, `watch`, `warning` hoặc `danger`.

```json
{"command_id":"550e8400-e29b-41d4-a716-446655440002","action":"set_alert_level","level":"danger"}
```

Firmware áp dụng chế độ trong bảng [Dữ liệu và cảnh báo](#dữ-liệu-và-cảnh-báo).
Backend phát lệnh tự động sau commit và tiếp tục xử lý MQTT ngay. Cơ chế chờ ACK
chỉ áp dụng cho lệnh thủ công.

Firmware publish JSON kết quả vào `ngapsense/{device_id}/cmd/ack`.

```json
{"command_id":"550e8400-e29b-41d4-a716-446655440000","result":"success"}
```

```json
{"command_id":"550e8400-e29b-41d4-a716-446655440001","result":"error","error":"invalid_action"}
```

| Mã `error` | Ý nghĩa |
| --- | --- |
| `invalid_action` | `action` thiếu, sai kiểu hoặc không được hỗ trợ. |
| `buzzer_interrupted` | Một beep thủ công đang chạy bị lệnh mới thay thế. |
| `buzzer_unavailable` | Firmware không thể khởi tạo, bật hoặc tắt PWM cho buzzer. |

Firmware bỏ qua JSON hỏng, JSON không phải đối tượng và lệnh có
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
foreach ($action in 'led_on', 'led_blink', 'led_off', 'buzzer_beep', 'buzzer_stop', 'unknown_action') {
    $commandId = [guid]::NewGuid().ToString()
    Write-Host "$action $commandId"
    @{command_id = $commandId; action = $action} | ConvertTo-Json -Compress |
        mosquitto_pub -h broker.emqx.io -p 1883 -t $topic -q 0 -s
    Start-Sleep -Seconds 1
}
```

Quan sát LED bật rồi tắt, buzzer phát khoảng 500 ms và mỗi ACK khớp ID vừa in.
`unknown_action` trả `invalid_action`. Gửi JSON thiếu dấu `}` để kiểm tra thiết
bị giữ nguyên trạng thái và không gửi ACK. Nhấn **S** khi buzzer đang phát để
kiểm tra servo hoạt động độc lập.

### Thử cảnh báo tự động trên Wokwi

Dùng database thử nghiệm, FastAPI và Streamlit kết nối cùng broker/root với
firmware. Chọn trạm Wokwi trên dashboard và giữ ba ngưỡng mặc định.
Mực nước xấp xỉ 100 cm trừ khoảng cách cài trên HC-SR04. Đợi ít nhất một bản
telemetry sau mỗi lần đổi khoảng cách và đối chiếu mực nước dashboard.

1. Chỉnh khoảng cách 95 → 85 → 65 cm để lần lượt thấy Normal, Watch và Warning.
   Ở Warning, LED nhấp nháy. Bấm **Tắt LED**, rồi chỉnh khoảng cách về 60 cm và
   kiểm tra LED vẫn tắt trong Warning.
2. Chỉnh về 50 cm để vào Danger. Kiểm tra LED nhấp nháy trở lại, servo mở và
   buzzer phát 500 ms mỗi 5 giây. Bấm **Dừng âm báo** khi buzzer đang phát, rồi
   giữ mực nước ở Danger thêm ít nhất 5 giây để kiểm tra buzzer vẫn im. Nhấn
   nút **S** để kiểm tra servo có thể đóng rồi mở lại.
3. Chỉnh lại 65 cm rồi 95 cm để về Warning và Normal. Kiểm tra buzzer tắt, LED
   lần lượt nhấp nháy rồi tắt, servo giữ vị trí và bảng cảnh báo chỉ ghi ba lần tăng mức.
4. Từ Normal, chỉnh trực tiếp về 50 cm. Kiểm tra chỉ có thêm một sự kiện Danger
   và một bản tin `set_alert_level` với `level: "danger"` trên topic `cmd`.
5. Đặt `"distance":"50"` trong `attrs` của HC-SR04 ở `diagram.json` rồi khởi
   động lại Wokwi với cùng `DEVICE_ID`. Số đo đầu tiên vẫn ở Danger. Serial Monitor
   hiển thị `"boot":true` ở mẫu nước hợp lệ đầu tiên. LED, buzzer và servo trở về
   chế độ Danger sau một lệnh tự động. Số sự kiện Danger trong **Cảnh báo gần đây**
   giữ nguyên. Các mẫu tiếp theo cùng mức giữ nguyên cả chế độ điều khiển hiện tại.
   [Thuộc tính HC-SR04 trong Wokwi](https://docs.wokwi.com/parts/wokwi-hc-sr04#attributes)

## REST và lưu trữ

OpenAPI ở `/docs`. Các endpoint nghiệp vụ và `PUT /auth/email` yêu cầu
`Authorization: Bearer <access_token>`.

| Endpoint xác thực | Request và kết quả |
| --- | --- |
| `POST /auth/register` | Nhận `username`, `password`, `registration_key` và `email` tùy chọn. Trả `201` và `username` nếu thành công, `403` nếu mã sai hoặc `409` nếu username đã có. |
| `POST /auth/login` | Nhận `username`, `password`. Trả `access_token`, `token_type` là `bearer` và `email`, hoặc `401` nếu thông tin không đúng. |
| `PUT /auth/email` | Nhận và trả `{"email":"…"}`. Chấp nhận chuỗi rỗng. Chỉ cập nhật tài khoản xác định bởi JWT. |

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
| `GET /dashboard` | Array trạm theo device ID. Mỗi trạm có `device_id`, `online`, `last_heartbeat_at`, `current_level` và `reading` (bản ghi hoặc `null`). |
| `GET /alerts` | Array tối đa 100 sự kiện toàn hệ thống, mới nhất trước. |
| `GET /stations/{device_id}/history` | Array telemetry theo timestamp và ID tăng dần. `start` và `end` có timezone, lấy cả hai đầu mút, tối đa 24 giờ. |
| `GET /stations/{device_id}/water-alert` | Trả ngưỡng đang áp dụng, ví dụ `{"watch_cm":10,"warning_cm":30,"danger_cm":45,"current_level":0}`. |
| `PUT /stations/{device_id}/water-alert` | Nhận `{"watch_cm":10,"warning_cm":30,"danger_cm":45}` và trả cấu hình với `current_level`. Ngưỡng có hiệu lực khi đánh giá mẫu nước hợp lệ tiếp theo. |
| `POST /stations/{device_id}/command` | Nhận JSON có `action` là `led_on`, `led_off`, `led_blink`, `buzzer_beep` hoặc `buzzer_stop`. |
| `POST /chat` | Nhận `{"message":"Hôm nay có bao nhiêu cảnh báo?"}`. Trả `answer` và `sql` (`null` nếu chưa chạy truy vấn thành công). |

### Điều khiển từ Streamlit

Chọn trạm ESP32 đang online trong ô **Trạm quan trắc**. Trong
**Điều khiển thiết bị**, dùng **Bật LED**, **Tắt LED**, **LED nhấp nháy**,
**Phát âm báo** hoặc **Dừng âm báo**. Nút điều khiển bị khóa nếu trạm offline,
chưa chọn trạm, dashboard chưa xác minh được trạng thái kết nối hoặc trạm thuộc
live demo. Live demo ghi thẳng vào PostgreSQL nên không nhận lệnh MQTT.

Streamlit gọi FastAPI. FastAPI tạo UUID, gửi lệnh qua MQTT broker tới ESP32,
rồi đợi tối đa 3 giây để đối chiếu ACK theo mã trạm và UUID. Streamlit hiển thị
kết quả FastAPI trả về. Các kết quả dưới đây dùng HTTP 200.

| Response mẫu | Ý nghĩa |
| --- | --- |
| `{"command_id":"550e8400-e29b-41d4-a716-446655440000","result":"success"}` | ESP32 xác nhận đã thực thi lệnh. |
| `{"command_id":"550e8400-e29b-41d4-a716-446655440000","result":"error","error":"buzzer_interrupted"}` | ESP32 báo beep bị lệnh khác thay thế. |
| `{"command_id":"550e8400-e29b-41d4-a716-446655440000","result":"timeout"}` | FastAPI chưa nhận được ACK trong 3 giây. Lệnh có thể đã chạy nếu ACK bị mất. |

API trả HTTP 422 nếu request sai, 404 nếu trạm không tồn tại, 409 nếu trạm
offline hoặc thuộc live demo, 503 khi MQTT hoặc database gián đoạn, và 500 khi lưu trữ gặp lỗi nội bộ.
Lệnh thủ công chỉ thay chế độ của thiết bị tương ứng. Chế độ đó có hiệu lực đến
khi có lệnh mới cho thiết bị hoặc trạm chuyển mức cảnh báo. Dashboard hiển thị
mức đã lưu của trạm và kết quả ACK cho thao tác thủ công.

### Dữ liệu và cảnh báo

Dashboard lấy tối đa một số đo mỗi trạm bằng `LEFT JOIN LATERAL` và chỉ mục
telemetry. Dashboard và history dùng cùng dạng bản ghi với `device_id`,
`timestamp` và các trường đo. PostgreSQL lưu mốc thời gian có timezone. Streamlit
dùng cùng trạm đã chọn cho lịch sử, ngưỡng cảnh báo và điều khiển. Chọn lịch sử
15 phút, 1 giờ, 6 giờ hoặc 24 giờ. Streamlit gửi khoảng lịch sử theo UTC và hiển thị
giờ Việt Nam. Biểu đồ nước ngắt ở số đo
null và khoảng trống lớn hơn 15 giây. Biểu đồ mưa cộng chênh lệch các cặp counter
hợp lệ, bỏ qua khoảng trống và lần reset, nên tổng có thể thấp hơn lượng mưa thực.

| Bảng | Cột ứng dụng sử dụng |
| --- | --- |
| `stations` | `device_id`, `mqtt_online`, `last_heartbeat_at` |
| `telemetry` | `id`, `device_id`, `timestamp`, `water_level`, `rain_mm`, `rain_rate`, `rssi`, `uptime_ms` |
| `alerts` | `id`, `device_id`, `level`, `water_level`, `timestamp` |
| `water_alert_rules` | `device_id`, `watch_cm`, `warning_cm`, `danger_cm`, `current_level` |
| `users` | `id`, `username`, `password_hash`, `email` |

`init_db` dùng `create_all()` để tạo bảng thiếu. Các cột metadata nullable trong
schema PostgreSQL cũ có thể giữ nguyên. Ứng dụng đọc và ghi qua các cột trong
bảng trên. FastAPI startup không chạy DDL.

Mỗi trạm mặc định dùng 10, 30 và 45 cm. Trong **Trung tâm thông báo**, chọn ba
giá trị hữu hạn thỏa `0 < watch_cm < warning_cm < danger_cm` rồi lưu.
**Khôi phục mặc định** lưu lại bộ ngưỡng 10/30/45 cm cho trạm đã chọn.

| `current_level` | Mực nước | LED | Buzzer | Servo |
| --- | --- | --- | --- | --- |
| 0 · Normal | Dưới Watch | Tắt | Tắt | Giữ nguyên |
| 1 · Watch | Từ Watch đến dưới Warning | Sáng liên tục | Tắt | Giữ nguyên |
| 2 · Warning | Từ Warning đến dưới Danger | Nhấp nháy | Tắt | Giữ nguyên |
| 3 · Danger | Từ Danger trở lên | Nhấp nháy | 500 ms mỗi 5 giây | Mở |

Telemetry và mức hiện tại commit trong cùng transaction, kèm một sự kiện ở mức
đích khi mức tăng. Mẫu null giữ nguyên mức. Sau commit, mỗi lần đổi mức gửi một
lệnh, kể cả khi giảm mức. Lệnh thủ công có hiệu lực trong cùng mức. Nếu mẫu
`boot:true` có mực nước hợp lệ cùng mức đã lưu, backend gửi lại chế độ hiện tại
và chỉ ghi telemetry. Nếu mẫu đó đổi mức, backend xử lý như một lần chuyển mức.

### Email cảnh báo

Khi số đo MQTT làm trạm tăng lên mức Theo dõi, Cảnh báo hoặc Nguy hiểm, backend
ghi sự kiện rồi đưa email vào hàng đợi. Email worker đọc các địa chỉ đã lưu trong
tài khoản, loại trùng và gửi riêng cho từng người. Nội dung gồm mã trạm, mức,
mực nước, ngưỡng và thời điểm UTC. Live demo chỉ lưu sự kiện.

1. Trong Brevo, mở **Settings → Senders, Domains, IPs → Senders**, chọn **Add a sender**
   và hoàn tất xác minh địa chỉ gửi. [Hướng dẫn xác minh người gửi](https://help.brevo.com/hc/en-us/articles/208836149-Create-a-new-sender-From-name-and-From-email)
2. Tạo và sao chép khóa tại [Brevo API Keys](https://app.brevo.com/settings/keys/api).
3. Trong **Environment** của dịch vụ FastAPI trên Render, đặt `BREVO_API_KEY` bằng khóa vừa tạo
   và `BREVO_SENDER_EMAIL` bằng email đã xác minh. Áp dụng cấu hình trên lần deploy mới.
   Nếu chạy FastAPI local, điền hai biến này trong `.env` rồi khởi động lại backend.
   [Cấu hình biến môi trường trên Render](https://render.com/docs/configure-environment-variables)
4. Lưu email nhận trong tài khoản NgậpSense. Dùng trạm MQTT đi từ dưới 10 cm lên
   từ 10 cm trở lên với ngưỡng mặc định, rồi kiểm tra email **NgậpSense: Theo dõi**.

MVP chấp nhận khả năng mất thư khi địa chỉ sai, dịch vụ gửi lỗi, hàng đợi RAM đầy hoặc
tiến trình dừng. MQTT QoS 0 có thể làm mất mẫu boot hoặc lệnh. Nước dao động qua
ngưỡng có thể tạo nhiều sự kiện tăng mức liên tiếp.

### Migration PostgreSQL trên Render

#### Thêm email cho tài khoản

Với database Render đã có bảng `public.users` và chưa có cột `email`, chạy lệnh
sau một lần trước khi cập nhật backend. Từ máy local, mở `psql` với **External
Database URL**, `sslmode=require` và tài khoản có quyền sửa bảng.

```sql
ALTER TABLE public.users
ADD COLUMN IF NOT EXISTS email TEXT NOT NULL DEFAULT '';
```

Các tài khoản hiện có giữ nguyên ID, username và mật khẩu, với email mặc định rỗng.
Với database mới, `init_db` tạo sẵn cột này.

#### Nâng cấp từ ngưỡng đơn

Áp dụng một lần cho database đã có `water_alert_rules` với `threshold_cm` và
`above_threshold`. Với database mới, dùng `init_db` để tạo schema hiện tại.

1. Sao lưu database. Tạm dừng FastAPI và live demo dùng schema cũ, rồi kết nối
   database Render bằng tài khoản có quyền sửa bảng. Từ máy local, dùng
   **External Database URL** dạng `postgresql://…?sslmode=require`.
2. Chạy transaction sau trong phiên `psql` đã kết nối đúng database.

   ```sql
   BEGIN;

   ALTER TABLE public.water_alert_rules
       DROP COLUMN threshold_cm,
       DROP COLUMN above_threshold,
       ADD COLUMN watch_cm double precision NOT NULL DEFAULT 10,
       ADD COLUMN warning_cm double precision NOT NULL DEFAULT 30,
       ADD COLUMN danger_cm double precision NOT NULL DEFAULT 45,
       ADD COLUMN current_level integer NOT NULL DEFAULT 0,
       ADD CONSTRAINT ck_water_alert_rules_thresholds CHECK (
           0 < watch_cm AND watch_cm < warning_cm AND warning_cm < danger_cm
           AND COALESCE(danger_cm - danger_cm, -1) = 0
       ),
       ADD CONSTRAINT ck_water_alert_rules_current_level CHECK (current_level BETWEEN 0 AND 3);

   COMMIT;
   ```

3. Kiểm tra bảng có `watch_cm`, `warning_cm`, `danger_cm`, `current_level`.
   Sau đó triển khai backend, Streamlit và nạp bundle firmware mới trước khi
   tiếp tục gửi telemetry.

Migration thay toàn bộ cấu hình ngưỡng đơn cũ bằng 10/30/45 cm và đặt các rule
đã có về Normal. Telemetry, tài khoản và lịch sử trong `alerts` được giữ lại.
Số đo hợp lệ tiếp theo đánh giá mức mới và có thể tạo một sự kiện ngay nếu đạt
ngưỡng Watch trở lên. `create_all()` chỉ tạo bảng thiếu.

## Live demo và reset development

```powershell
uv run --directory backend python -m app.db.live_demo --stations 3 --seconds 30
```

Demo mặc định tạo hoặc tái sử dụng 12 trạm có tiền tố dành riêng `demo-esp32-`.
Khi khởi động, demo bù số đo theo nhịp 5 giây cho các khoảng trống trong 6 giờ
gần nhất để xem biểu đồ lịch sử. Các mẫu đã có được giữ lại và mẫu bù không tạo
cảnh báo. Sau đó demo ghi số đo mỗi 5 giây, gia hạn heartbeat mỗi 30 giây và
đánh dấu các trạm đang mô phỏng offline khi dừng. Advisory lock giới hạn một
simulator trên mỗi database. MQTT từ namespace này bị bỏ qua. Demo tạo sự kiện
khi số đo trực tiếp tăng mức cảnh báo và chạy độc lập với broker và hệ thống gửi email.

Để xem database và số dòng trước khi reset, chạy
`uv run --directory backend python -m app.db.reset_db`. Trên database development
đã kiểm tra và đã dừng các tiến trình ghi, có thể chạy lại với `--confirm` để xóa
dữ liệu trạm, số đo, cảnh báo và ngưỡng cảnh báo. Tài khoản hiện có vẫn đăng nhập
được bằng cùng tên người dùng và mật khẩu.

## Thử nghiệm AI tùy chọn

`AI/` chứa dữ liệu tổng hợp và mô hình Random Forest thử nghiệm dự báo mực nước sau
30 phút. Phần này chạy độc lập và chưa được nghiệm thu với telemetry của MVP.
Dùng `uv sync --locked --group ai` khi cần các phụ thuộc của script AI.

## Kiểm thử

```powershell
uv run pytest --collect-only -q
uv run pytest -q
git diff --check
git status --short
```

Đặt `NGAPSENSE_TEST_POSTGRES_BIN` tới thư mục chứa các executable PostgreSQL để
chạy integration tests với cluster loopback tạm. Test gửi email giả lập API Brevo.
