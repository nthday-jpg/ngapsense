# NgậpSense — Hướng dẫn đọc code và chuẩn bị vấn đáp

Khi trình bày một luồng, đi theo thứ tự: **thao tác đầu vào → hàm xử lý → dữ liệu truyền giữa các tầng → đầu ra quan sát được**. Mỗi mục bên dưới chỉ ra file và hàm cần mở, kèm một thao tác demo và câu hỏi dễ gặp.

| Thành viên | Luồng căn bản | Yêu cầu nâng cao |
| --- | --- | --- |
| Nguyễn Thanh Hảo | HC-SR04 → ESP32 → web | FR01, FR02, FR05, FR07; FR11 thử nghiệm |
| Lê Minh Duy | Web → ESP32 → LED | FR03, FR04, FR08, FR09, FR10 |

**Điểm cần thống nhất với báo cáo:** Mạch Wokwi hiện dùng **nút nhấn R**, không dùng công tắc gạt hay RK400-04 thật. Cloud trong [README](README.md#cấu-hình-và-chạy) được hướng dẫn trên **Render PostgreSQL**, không có tích hợp riêng với Supabase; nếu nhóm triển khai ở nơi khác, ghi theo nơi thực tế. FR08 hiện dùng **LLM sinh SQL và diễn giải kết quả**, không phải chatbot lệnh đơn giản. FR09 có một loại tài khoản quản trị, **không có phân quyền theo vai trò**. Nút thật trên giao diện là **Bật LED** và **Phát âm báo**. FR02 còn hiển thị dữ liệu mưa lên frontend; FR06 không triển khai, nên danh sách nhảy từ FR05 sang FR07. Khi bàn giao FR04–FR05, Duy trình bày phần **lưu**, Hảo trình bày phần **đọc và vẽ**; cả hai nên biết điểm nối là bảng `telemetry`.

## Bản đồ dùng chung

- **ESP32:** Mở [`firmware/main.ino`](firmware/main.ino) ở `setup()` và `loop()`, rồi vào từng file `.h`. [`firmware/config.h`](firmware/config.h) chứa `DEVICE_ID`, topic root và các chu kỳ; [`firmware/diagram.json`](firmware/diagram.json) cho thấy linh kiện và dây nối. `firmware/dist/wokwi_sketch.ino` là bản gộp để chạy, không phải điểm bắt đầu để đọc code.
- **FastAPI:** [`backend/app/main.py`](backend/app/main.py) → `lifespan()` khởi động MQTT client và worker SMTP nếu được cấu hình. [`backend/app/mqtt.py`](backend/app/mqtt.py) nhận bản tin; [`backend/app/api/stations.py`](backend/app/api/stations.py) định nghĩa API đọc dữ liệu và gửi lệnh. ESP32 không gọi REST; Streamlit không kết nối broker hay database trực tiếp.
- **Streamlit:** [`frontend/app.py`](frontend/app.py) dựng trang và chọn trạm. [`frontend/services/api.py`](frontend/services/api.py) là nơi đối chiếu endpoint và payload. Đọc nhanh hợp đồng REST tại `/docs` của FastAPI.

| Topic dưới `{root}/{device_id}/` | Bên gửi → bên nhận | Nội dung để chỉ trên màn hình |
| --- | --- | --- |
| `telemetry` | ESP32 → FastAPI | `water_level` (cm), `rain_mm` (mm tích lũy), `rain_rate` (mm/h), `rssi`, `uptime_ms`; gửi mỗi 5 giây khi kết nối |
| `status` | ESP32/broker → FastAPI | Heartbeat online mỗi 30 giây, hoặc Last Will offline do broker phát |
| `cmd` | FastAPI → ESP32 | `command_id` và `action` |
| `cmd/ack` | ESP32 → FastAPI | `command_id`, `result` và `error` nếu có |

## Nguyễn Thanh Hảo

### Căn bản — Đo mực nước: HC-SR04 → web

1. [`firmware/water_sensor.h`](firmware/water_sensor.h) → `readWaterLevel()`: phát xung TRIG (GPIO 5), đo thời gian ECHO (GPIO 18). Khoảng cách = `duration × 0.0343 / 2` cm vì âm thanh đi và về; mực nước = `max(0, 100 - khoảng cách)` cm. Không có echo hoặc khoảng cách ngoài 2–400 cm thì trả giá trị báo lỗi nội bộ.
2. [`firmware/main.ino`](firmware/main.ino) → `loop()`: đo mỗi giây, dùng số đo mới nhất để gửi mỗi 5 giây; đổi giá trị lỗi thành JSON `null`, không biến lỗi đo thành mực nước 0 cm.
3. [`backend/app/mqtt.py`](backend/app/mqtt.py) → `_on_message()` → [`backend/app/services/ingestion.py`](backend/app/services/ingestion.py) → `ingest_message()`: lấy mã trạm từ topic, lấy giờ UTC lúc backend nhận, kiểm tra dữ liệu rồi lưu. [`backend/app/services/stations.py`](backend/app/services/stations.py) → `dashboard()` lấy bản ghi mới nhất mỗi trạm cho `GET /dashboard`.
4. [`frontend/services/monitoring.py`](frontend/services/monitoring.py) → `update_snapshots()` gọi API; [`frontend/components/overview.py`](frontend/components/overview.py) → `render_overview()` đọc `reading.water_level` và hiện `—` nếu không có số đo.

**Demo:** Chọn đúng trạm, đổi khoảng cách HC-SR04 từ 80 cm xuống 40 cm. Chỉ JSON trong Serial Monitor, rồi theo dõi thẻ mực nước từ khoảng 20 cm lên 60 cm sau chu kỳ gửi và tải lại. **Hỏi: Vì sao giảm khoảng cách mà mực nước tăng?** Vì cảm biến đo khoảng cách từ vị trí lắp đến mặt nước, không đo từ đáy.

### FR01 — Nút nhấn → ESP32 → servo

Mở [`firmware/servo_control.h`](firmware/servo_control.h): `setupServoControl()` cấu hình nút GPIO 26 ở `INPUT_PULLUP`, gắn servo GPIO 25, đặt góc đóng 0° rồi tạo task FreeRTOS riêng. `runServoControl()` đọc mức LOW khi nhấn, chờ trạng thái ổn định 30 ms rồi đảo biến `open` **khi chuyển sang nhấn**, không đảo khi nhả. `localServo.write()` chọn 180° hoặc 0°.

**Demo:** Nhấn **S**, giữ rồi nhả; servo chỉ mở một lần. Nhấn lần nữa để đóng. **Hỏi: Mất mạng có điều khiển được không?** Có, nút và servo xử lý tại ESP32; task riêng không phải chờ vòng lặp thử kết nối mạng. Không có lệnh web hay phép đo vị trí thực trong luồng này.

### FR02 — Nút mô phỏng gàu lật → ESP32 → web

1. [`firmware/rain_sensor.h`](firmware/rain_sensor.h) → `setupRainSensor()` đăng ký ngắt cạnh xuống tại GPIO 23; `onRainTip()` bỏ qua các cạnh cách nhau dưới 50 ms, tăng bộ đếm và ghi thời điểm xung vào bộ đệm vòng. `readRainSensor()` đọc trạng thái dùng chung trong vùng khóa trước khi tính số đo.
2. `rain_mm = tổng số xung × 0.2794`; `rain_rate = số xung trong 60 giây gần nhất × 0.2794 × 60` (mm/h). [`firmware/main.ino`](firmware/main.ino) gửi hai giá trị trong cùng JSON với nước; backend nhận và lưu theo luồng căn bản. `render_overview()` hiển thị `rain_mm` trên frontend; FR05 còn vẽ lượng mưa theo khoảng thời gian.

**Demo:** Nhấn–nhả **R** ba lần, cách nhau trên 50 ms. So với lúc trước, JSON tăng `rain_mm` khoảng 0,8382 mm và thẻ web tăng khoảng 0,84 mm. **Hỏi: Giữ nút có tăng liên tục không?** Không, ngắt theo cạnh, không theo mức. **Hỏi: Sau 60 giây không mưa thì sao?** `rain_rate` về 0, còn `rain_mm` giữ nguyên tới khi ESP32 khởi động lại.

### FR05 — PostgreSQL cloud → FastAPI → biểu đồ Plotly

1. [`frontend/components/history.py`](frontend/components/history.py) → `render_history()` lấy trạm đã chọn, dựng khoảng 15 phút/1 giờ/6 giờ/24 giờ; [`frontend/services/api.py`](frontend/services/api.py) → `get_history()` gửi `start`, `end` theo UTC vào `GET /stations/{device_id}/history`.
2. [`backend/app/api/stations.py`](backend/app/api/stations.py) → `history()` kiểm tra khoảng không quá 24 giờ; [`backend/app/services/stations.py`](backend/app/services/stations.py) → `history()` lọc theo trạm và thời gian, sắp xếp tăng dần theo `timestamp`, rồi `id`.
3. `plot_readings()` dùng `water_trace()` vẽ đường mực nước theo giờ Việt Nam; không nối qua mẫu `null` hoặc khoảng trống trên 15 giây. Biểu đồ cột mưa lấy chênh lệch giữa hai số đếm hợp lệ qua [`frontend/utils/rainfall.py`](frontend/utils/rainfall.py) → `rainfall_buckets()`, không cộng trực tiếp `rain_mm` và không tính cặp qua lần reset hoặc mất mẫu.

**Demo:** Đổi mực nước vài lần, nhấn R, đợi có mẫu rồi bấm **Làm mới lịch sử**. Hiện biểu đồ và đổi khoảng thời gian. **Hỏi: Sao số mới có trên dashboard nhưng chưa vào biểu đồ?** Lịch sử giữ lần truy vấn riêng, nạp lại khi đổi trạm, đổi khoảng hoặc bấm làm mới; nó không chạy theo vòng poll dashboard.

### FR07 — Vượt ngưỡng → ghi sự kiện → gửi email

1. [`frontend/components/notifications.py`](frontend/components/notifications.py) → `render_water_alert()` chỉnh ngưỡng theo trạm qua `GET/PUT /stations/{device_id}/water-alert`. [`backend/app/services/water_alerts.py`](backend/app/services/water_alerts.py) → `set_threshold()` ghi `WaterAlertRule`; `null` tắt ngưỡng nhưng không xóa lịch sử.
2. `ingest_message()` gọi `evaluate_reading()` → `_evaluate_rule()`. Chỉ khi chuyển sang **lớn hơn** ngưỡng mới ghi `Alert` mức `WARNING`. Số đo bằng hoặc dưới ngưỡng cho phép cảnh báo lần sau; số đo `null` không đổi trạng thái. Telemetry, rule và sự kiện nằm trong cùng transaction.
3. Sau commit, `_on_message()` gọi `EmailAlerts.enqueue()` nếu SMTP được cấu hình. [`backend/app/services/email_alerts.py`](backend/app/services/email_alerts.py) → worker `_run()` → `send_alert()` gửi Gmail SMTP qua STARTTLS. Web đọc `GET /alerts` và vẽ danh sách qua [`frontend/components/alerts.py`](frontend/components/alerts.py) → `render_alerts()`.

**Demo:** Với ngưỡng 30 cm, tạo lần lượt 20 → 40 → 45 → 30 → 40 cm; đợi mỗi mức được gửi. Chỉ hai lần vượt tạo sự kiện. Dùng trạm Wokwi và hộp thư demo đã cấu hình, không dùng `live_demo` để chứng minh gửi email. **Hỏi: SMTP hỏng thì có mất cảnh báo không?** Không mất sự kiện đã commit; thư có thể không đến vì hàng đợi chỉ ở RAM và không bảo đảm gửi lại.

### FR11 — Thử nghiệm dự báo mực nước sau 30 phút

1. [`AI/generate_flood_dataset.py`](AI/generate_flood_dataset.py) tạo dữ liệu tổng hợp theo bước 5 phút. [`AI/train_random_forest.py`](AI/train_random_forest.py) → `main()` ghép mực nước hiện tại, các độ trễ, biến mưa, triều và thoát nước với nhãn `water_level_future_30m`. Giữ 20% cuối để test, bỏ sáu hàng ngay trước mốc chia để nhãn train không lấn sang test. `evaluate()` in MAE và RMSE (cm), so với baseline lấy mực nước hiện tại làm dự báo, rồi script lưu model qua [`AI/model_utils.py`](AI/model_utils.py).
2. [`frontend/components/forecast.py`](frontend/components/forecast.py) → `predict_station()` lấy 65 phút lịch sử qua API; `station_features()` dựng đặc trưng theo mốc 5 phút. Model `.joblib` nhận đặc trưng đúng thứ tự; trường thiếu được điền 0. Kết quả ứng với **30 phút sau số đo mới nhất**, không nhất thiết 30 phút sau lúc bấm nút. Streamlit dự báo từ lịch sử trạm, không đọc CSV lúc chạy.

**Demo:** Cài `uv sync --locked --group ai`, chạy lại Streamlit, chọn trạm có lịch sử rồi bấm **Dự báo mực nước sau 30 phút**. Chuẩn bị kết quả MAE/RMSE của cả model và baseline từ một lần chạy script huấn luyện. **Hỏi: Sao không chia ngẫu nhiên?** Khi dự báo, dữ liệu dùng để học phải có trước dữ liệu dùng để kiểm tra. Kết quả trên dữ liệu tổng hợp không chứng minh độ chính xác ngoài thực tế; giá trị dự báo không kích hoạt cảnh báo.

## Lê Minh Duy

### Căn bản — Bật/tắt LED: web → ESP32 → LED → ACK

1. [`frontend/components/layout.py`](frontend/components/layout.py) → `render_device_control()` ánh xạ nút sang `led_on`/`led_off`. [`frontend/services/api.py`](frontend/services/api.py) → `send_command()` gọi `POST /stations/{device_id}/command` kèm Bearer JWT.
2. [`backend/app/api/stations.py`](backend/app/api/stations.py) → `send_command()` dùng `require_commandable_station()` kiểm tra trạm tồn tại, online, không thuộc live demo; trả kết nối DB trước khi chờ ACK. [`backend/app/mqtt.py`](backend/app/mqtt.py) → `MqttIngestion.send_command()` tạo UUID, publish QoS 0, không retain, chờ tối đa 3 giây.
3. [`firmware/main.ino`](firmware/main.ino) → `onMqttMessage()` → [`firmware/mqtt_commands.h`](firmware/mqtt_commands.h) → `handleMqttCommand()` kiểm tra JSON rồi gọi [`firmware/led_control.h`](firmware/led_control.h) → `setLed()`, đổi mức GPIO 32. Firmware gửi ACK sau khi đặt GPIO; `_receive_ack()` ghép theo cặp `(device_id, command_id)`, rồi Streamlit hiện kết quả.

**Demo:** Chọn trạm Wokwi online, bấm **Bật LED** rồi **Tắt LED**; chỉ cả đèn trên mạch và phản hồi web. **Hỏi: Timeout có nghĩa là đèn chắc chắn không bật?** Không, có thể lệnh đã thực thi nhưng mất ACK. Web không tự gửi lại; báo thành công dựa vào ACK của firmware, không phải tín hiệu đo ánh sáng từ đèn.

### FR03 — Web → còi piezo, độc lập với LED

Đọc chung đường đi của LED đến `handleMqttCommand()`, nhưng với action `buzzer_beep`. [`firmware/buzzer_control.h`](firmware/buzzer_control.h) → `startBuzzer()` mở PWM GPIO 27 ở 2 kHz và dùng timer một lần để gọi `stopBuzzer()` sau 500 ms. `publishBuzzerAckIfFinished()` trong [`firmware/mqtt_commands.h`](firmware/mqtt_commands.h) gửi ACK thành công sau khi tắt còi, không phải ngay khi nhận lệnh. Nếu đang phát mà nhận lệnh mới, firmware có thể trả `buzzer_busy`.

**Demo:** Bật LED, bấm **Phát âm báo**, nghe tiếng ngắn và quan sát LED vẫn sáng. **Hỏi: Tại sao dùng timer thay vì `delay(500)`?** Để không chặn vòng lặp chính trong lúc phát âm. Còi và LED dùng GPIO khác nhau; vượt ngưỡng FR07 không tự bật còi hay LED.

### FR04 — Lưu lịch sử mực nước và mưa lên cloud

1. [`backend/app/db/session.py`](backend/app/db/session.py) → `get_engine()` lấy kết nối theo `DATABASE_URL`; [`backend/app/db/init_db.py`](backend/app/db/init_db.py) tạo bảng thiếu. [`backend/app/models/tables.py`](backend/app/models/tables.py) có `Station`, `Telemetry`, `Alert`, `WaterAlertRule`, `User`.
2. [`backend/app/mqtt.py`](backend/app/mqtt.py) → `_on_message()` đưa telemetry vào [`backend/app/services/ingestion.py`](backend/app/services/ingestion.py) → `ingest_message()`. Sau kiểm tra topic và schema [`TelemetryData`](backend/app/schemas/telemetry.py), tạo trạm nếu chưa có, thêm một dòng `Telemetry` trong transaction. `device_id` liên kết `stations`; `timestamp` có múi giờ, do backend gán lúc nhận.
3. Chỉ mục `(device_id, timestamp, id)` hỗ trợ tra theo trạm và thời gian. `Telemetry` có ràng buộc số đo hữu hạn, không âm; hai trường mưa phải cùng có hoặc cùng thiếu và phải có ít nhất một loại số đo khả dụng. Mỗi mẫu hợp lệ thêm một dòng, không ghi đè số cũ.

**Demo:** Sau khi đổi mức nước và tạo xung mưa, chỉ ít nhất hai dòng cùng mã trạm với timestamp khác nhau trên cloud hoặc trong kết quả history. **Hỏi: Backend khởi động lại có mất lịch sử?** Không, số đo nằm trong PostgreSQL; nhưng mẫu gửi trong lúc ngắt kết nối có thể mất vì telemetry dùng QoS 0, không retain.

### FR08 — Chatbot truy vấn dữ liệu hệ thống

1. [`frontend/components/chatbot.py`](frontend/components/chatbot.py) → `render_chatbot()` gửi câu hỏi qua `api.send_chat()` → [`backend/app/api/chatbot.py`](backend/app/api/chatbot.py) → `POST /chat` có JWT.
2. [`backend/app/services/chatbot.py`](backend/app/services/chatbot.py) → `answer_question()` gọi model để tạo SQL hoặc hỏi lại nếu thiếu thông tin. `_read_query()` truy vấn PostgreSQL bằng role riêng kiểm tra lúc kết nối, transaction read-only và timeout 3 giây. [`backend/app/db/chatbot_role.sql`](backend/app/db/chatbot_role.sql) cấu hình quyền đọc 4 bảng nghiệp vụ, không cấp quyền đọc `users`.
3. Backend giới hạn kết quả (tối đa 50 dòng và 24 KiB dữ liệu JSON) trước khi gọi model diễn giải, rồi trả `answer` và `sql` nếu SQL đã chạy thành công. Không gọi endpoint dashboard để lấy dữ liệu; lịch sử trên web chỉ để hiển thị, không gửi lại làm ngữ cảnh.

**Demo:** Hỏi “Số đo mực nước gần nhất của trạm `<mã-trạm>` là bao nhiêu?”, mở **SQL đã thực thi** rồi đối chiếu kết quả với dashboard. Chạy thử với cấu hình chatbot trước buổi bảo vệ; thiếu cấu hình trả `503`. **Hỏi: FR08 khác FR11 ở đâu?** FR08 dùng LLM trả lời từ dữ liệu đã lưu, có thể chọn sai bộ lọc hoặc phép tính; FR11 dùng Random Forest do nhóm huấn luyện để dự báo số đo trong tương lai.

### FR09 — Đăng ký, đăng nhập, bảo vệ API

1. [`frontend/components/auth.py`](frontend/components/auth.py) → `submit_auth()` gọi API đăng ký/đăng nhập. [`backend/app/api/auth.py`](backend/app/api/auth.py) → `register()` kiểm tra `REGISTRATION_KEY`, băm mật khẩu bằng Argon2id rồi lưu `username` và `password_hash` trong bảng `users`. `login()` tìm tài khoản, xác minh mật khẩu với bản băm rồi cấp JWT.
2. [`backend/app/core/auth.py`](backend/app/core/auth.py) → `create_access_token()` ký HS256, hạn 60 phút; `require_auth()` xác minh chữ ký và hạn trên router nghiệp vụ. [`frontend/services/api.py`](frontend/services/api.py) → `get_json()` gắn `Authorization: Bearer …`; nếu API nghiệp vụ trả `401`, xóa phiên để yêu cầu đăng nhập lại.

**Demo:** Đăng nhập sai rồi đúng; đăng xuất để thấy giao diện quay về form. Có thể mở `/docs` và gọi `GET /dashboard` chưa gắn token để thấy `401`. **Hỏi: Kiểm tra quyền ở UI hay API?** UI chỉ ẩn trang; FastAPI mới chặn request thiếu token. Mọi tài khoản đã đăng ký có cùng quyền; đăng xuất xóa phiên Streamlit, không thu hồi JWT đã cấp. Bảo vệ REST không đồng nghĩa broker MQTT công cộng đã được xác thực.

### FR10 — Website quản lý tự xây, trạng thái online/offline

1. [`frontend/app.py`](frontend/app.py) dùng chung lựa chọn trạm cho lịch sử, dự báo, ngưỡng và điều khiển. [`frontend/components/dashboard.py`](frontend/components/dashboard.py) → `dashboard()` gọi `update_snapshots()` trong fragment; dashboard tải mỗi 5 giây, cảnh báo mỗi 30 giây. [`frontend/components/stations.py`](frontend/components/stations.py) vẽ bảng và chi tiết trạm. Không dùng Node-RED.
2. [`firmware/mqtt_connection.h`](firmware/mqtt_connection.h) → `ensureMqtt()` đăng ký Last Will `online:false` và gửi online khi kết nối. `loop()` gửi heartbeat `online:true` định kỳ. `ingest_message()` cập nhật `mqtt_online` và `last_heartbeat_at` khi nhận heartbeat online mới; bản online retained phát lại không gia hạn, telemetry cũng không gia hạn. Bản tin offline hạ cờ ngay khi backend nhận.
3. [`backend/app/services/stations.py`](backend/app/services/stations.py) → `_online()` yêu cầu cờ còn bật **và** mốc nhận heartbeat còn mới (dưới 90 giây). UI hiển thị `online` từ API. Nếu backend không tải được, UI giữ snapshot gần nhất, ghi rõ lỗi và khóa điều khiển, thay vì coi mọi trạm là offline.

**Demo:** Cho Wokwi kết nối, chỉ heartbeat trên dashboard; dừng mô phỏng, đợi Last Will hoặc đợi hết hạn heartbeat rồi kiểm tra nút điều khiển bị khóa. **Hỏi: Có số đo gần nhất mà trạm vẫn offline được không?** Có, lịch sử số đo và trạng thái kết nối là hai dữ liệu khác nhau.

## Chạy thử trước buổi bảo vệ

1. Làm theo [README — Cấu hình và chạy](README.md#cấu-hình-và-chạy): khởi tạo database demo, chạy FastAPI một worker và Streamlit. Đối chiếu broker/topic root giữa backend và `firmware/config.h`; nếu sửa firmware nguồn, chạy `uv run python firmware/bundle.py` rồi cập nhật sketch Wokwi. Đăng nhập trước và không chiếu `.env`, JWT hay khóa dịch vụ.
2. Dùng **cùng một trạm Wokwi**: Hảo đổi khoảng cách, nhấn S/R để chứng minh đầu vào; Duy bấm LED/còi và chỉ ACK; Duy chỉ các dòng đã lưu, Hảo mở biểu đồ và tạo một lần vượt ngưỡng. Sau đó demo chatbot, đăng nhập, trạng thái mất kết nối và dự báo nếu đã chuẩn bị. Trạm `demo-esp32-*` chỉ ghi thẳng DB, không chứng minh được MQTT, điều khiển hay SMTP.
3. Nếu demo trục trặc, lần theo tầng: **Serial Monitor có JSON? → backend có nhận đúng topic và ghi đúng mã trạm? → API có trả dữ liệu? → UI đang chọn đúng trạm và còn phiên không?** Với lệnh, kiểm tra thêm ACK; với email, phân biệt sự kiện đã lưu và thư đã đến.
4. Khi cần giải thích tình huống biên, mở test tương ứng: [ingestion](backend/tests/test_ingestion.py), [MQTT/ACK](backend/tests/test_mqtt.py), [ngưỡng/email](backend/tests/test_water_alerts.py), [lịch sử](frontend/tests/test_history.py), [chatbot](backend/tests/test_chatbot.py), [xác thực](backend/tests/test_auth.py), [dashboard](frontend/tests/test_dashboard.py), [dự báo](frontend/tests/test_forecast.py). Test thay thế dịch vụ ngoài không phải bằng chứng đã gửi email thật hay đã chạy trên cloud.
