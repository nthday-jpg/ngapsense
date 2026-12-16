# NgậpSense — Hướng dẫn đọc code và chuẩn bị vấn đáp

Trình bày mỗi chức năng theo đường đi của dữ liệu. Chỉ phần tạo dữ liệu, hàm xử lý, nơi lưu và kết quả quan sát được trên giao diện hoặc thiết bị. NgậpSense là Proof of Concept học tập. Đăng nhập mở dashboard cho phiên Streamlit. API nghiệp vụ không yêu cầu xác thực và bản demo không phù hợp cho production.

| Thành viên | Luồng căn bản | Yêu cầu nâng cao |
| --- | --- | --- |
| Nguyễn Thanh Hảo | HC-SR04 → ESP32 → web | FR01, FR02, FR05, FR07, FR11 |
| Lê Minh Duy | Web → ESP32 → LED | FR03, FR04, FR08, FR09, FR10 |

## Bản đồ dùng chung

- **ESP32.** Bắt đầu từ `setup()`, `loop()` và `publishTelemetry()`. Mỗi cảm biến và cơ cấu chấp hành có tệp riêng. [main.ino](firmware/main.ino), [config.h](firmware/config.h), [diagram.json](firmware/diagram.json)
- **FastAPI.** `lifespan()` khởi động MQTT và worker email. `MqttIngestion._on_message()` nhận telemetry hoặc ACK. Session SQLAlchemy dùng một engine chung. [main.py](backend/app/main.py), [mqtt.py](backend/app/mqtt.py), [session.py](backend/app/db/session.py)
- **Streamlit.** `app.py` điều phối màn hình và lựa chọn trạm chung. `services/api.py` chứa các lệnh HTTP. [app.py](frontend/app.py), [api.py](frontend/services/api.py)
- **PostgreSQL.** `stations` lưu lần nhận cuối. `telemetry` lưu số đo UTC. `water_alert_rules` lưu ngưỡng và cấp độ hiện tại. `alerts` lưu sự kiện tăng cấp. `users` lưu tên duy nhất, mật khẩu đã băm và email. [tables.py](backend/app/models/tables.py)

| Topic dưới `{root}/{device_id}/` | Đường đi | Nội dung |
| --- | --- | --- |
| `telemetry` | ESP32 → FastAPI | Mực nước, counter mưa, cường độ mưa, RSSI, uptime và cờ boot. |
| `cmd` | FastAPI → ESP32 | `command_id` và `action`, có thêm `level` cho lệnh cảnh báo tự động. |
| `cmd/ack` | ESP32 → FastAPI | `command_id`, `result`, `error` của lệnh thủ công. |

## Nguyễn Thanh Hảo

### Căn bản — Mực nước từ HC-SR04 lên web

`readWaterLevel()` phát xung TRIG trên GPIO 5, đo ECHO trên GPIO 18. Khoảng cách là thời gian ECHO nhân 0,0343 rồi chia 2, tính theo cm. Mực nước là `max(0, 100 - khoảng cách)`. Khi thiếu echo hoặc khoảng cách ngoài phạm vi cảm biến, firmware gửi `null`. [water_sensor.h](firmware/water_sensor.h), [main.ino](firmware/main.ino)

`ingest_message()` lấy mã trạm từ topic, gán mốc UTC và lưu telemetry. `dashboard()` lấy số đo gần nhất mỗi trạm. Streamlit hiển thị dấu — nếu nước thiếu. Thử chỉnh khoảng cách 80 → 40 cm để thấy mực nước tăng từ khoảng 20 lên 60 cm. [ingestion.py](backend/app/services/ingestion.py), [stations.py](backend/app/services/stations.py), [overview.py](frontend/components/overview.py)

### FR01 — Nút nhấn và servo

`setupServoControl()` cấu hình nút **S** ở GPIO 26 và servo ở GPIO 25. Task `runServoControl()` đợi nút ổn định 30 ms, sau đó đảo vị trí 0°/180° khi nhận một lần nhấn. Lệnh Danger đặt yêu cầu mở để tác vụ servo xử lý. Tác vụ riêng vẫn đọc nút khi kết nối mạng đang chờ. Thử nhấn giữ, thả và nhấn lại hoặc thử khi Wi-Fi ngắt. [servo_control.h](firmware/servo_control.h)

### FR02 — Mô phỏng gàu lật

`onRainTip()` nhận ngắt cạnh xuống từ nút **R** GPIO 23. Nó bỏ cạnh trong cửa sổ chống dội 50 ms và lưu thời điểm xung. `readRainSensor()` dùng tổng số xung nhân 0,2794 mm để tính `rain_mm`, và số xung trong 60 giây gần nhất nhân 0,2794 × 60 để tính `rain_rate`. Nhấn ba lần, cách nhau trên 50 ms, để thấy tổng tăng khoảng 0,8382 mm. Sau 60 giây không có xung, cường độ về 0 và counter giữ nguyên. [rain_sensor.h](firmware/rain_sensor.h)

### FR05 — Lịch sử và biểu đồ

`render_history()` dùng trạm đang chọn và khoảng 15 phút đến 30 ngày. FastAPI lọc theo trạm và hai mốc, sắp theo timestamp rồi ID. Streamlit đổi sang giờ Việt Nam. Đường nước ngắt ở mẫu thiếu và khoảng mất số đo. `rainfall_buckets()` cộng chênh lệch giữa các cặp counter liên tiếp hợp lệ và bỏ qua các cặp có reset hoặc khoảng trống quá 15 giây. Thử đổi khoảng rồi bấm **Làm mới lịch sử**. Lịch sử có lần tải riêng với dashboard. [history.py](frontend/components/history.py), [stations.py](backend/app/api/stations.py), [rainfall.py](frontend/utils/rainfall.py)

### FR07 — Ngưỡng, cảnh báo và email

`set_thresholds()` kiểm tra thứ tự ba ngưỡng. `evaluate_reading()` dùng một mẫu nước để xác định mức mới, cập nhật rule và thêm một sự kiện ở cấp đích khi mức tăng. Mẫu `null` giữ cấp đang lưu. Chuyển mức cập nhật chế độ thiết bị sau commit. Mẫu cùng mức giữ thao tác thủ công, trừ lần áp dụng lại chế độ khi ESP32 báo boot. Danger yêu cầu mở servo và phát còi định kỳ. [water_alerts.py](backend/app/services/water_alerts.py), [mqtt_commands.h](firmware/mqtt_commands.h)

Khi tăng cấp từ telemetry MQTT, worker gửi riêng qua Brevo HTTPS cho từng tài khoản có email khác rỗng. Worker xử lý lỗi từng thư nên MQTT tiếp tục nhận mẫu. Thử 5 → 10 → 20 → 30 → 45 → 60 → 35 → 45 cm. Cảnh báo mới lần lượt là Watch, Warning, Danger và Danger. [email_alerts.py](backend/app/services/email_alerts.py)

### FR11 — Dự báo mực nước

Script huấn luyện dùng dữ liệu mô phỏng theo bước 5 phút, ghép các độ trễ mực nước, lượng mưa, triều và thoát nước với nhãn sau 30 phút. Nó giữ 20% cuối theo thời gian để kiểm tra, chừa sáu hàng trước điểm chia và so MAE/RMSE với baseline giữ nguyên mực nước hiện tại. Streamlit lấy 65 phút lịch sử của trạm, dựng đặc trưng với mốc 5 phút, điền 0 cho đầu vào thiếu và dự báo 30 phút sau số đo mới nhất. Chọn một trạm đã có lịch sử và chạy dự báo trên giao diện. [generate_flood_dataset.py](AI/generate_flood_dataset.py), [train_random_forest.py](AI/train_random_forest.py), [forecast.py](frontend/components/forecast.py)

## Lê Minh Duy

### Căn bản — Bật/tắt LED từ web

`render_device_control()` ánh xạ nút sang `led_on`, `led_off` hoặc `led_blink`. FastAPI kiểm tra trạm online, tạo UUID, gửi MQTT và đợi 3 giây. `handleMqttCommand()` gọi `setLedMode()` để đổi GPIO 32. ACK về cùng mã trạm và UUID giúp FastAPI trả kết quả cho Streamlit. Thành công có `error:""`. Timeout nghĩa là backend chưa nhận ACK, nên thiết bị vẫn có thể đã thực hiện lệnh. Thử bật, tắt và nhấp nháy trên trạm Wokwi online. [layout.py](frontend/components/layout.py), [mqtt.py](backend/app/mqtt.py), [mqtt_commands.h](firmware/mqtt_commands.h), [led_control.h](firmware/led_control.h)

### FR03 — Điều khiển còi piezo

`buzzer_beep` bật PWM 2 kHz trên GPIO 27. Timer tắt còi sau 500 ms ngay cả khi vòng chính chờ kết nối. Firmware trả ACK thành công sau khi còi đã tắt. `buzzer_stop` có thể ngắt tiếng bíp đang phát, dừng chế độ định kỳ, và tạo `buzzer_interrupted` cho lệnh bị ngắt. Thử bật LED rồi phát âm báo để quan sát hai đầu ra. [buzzer_control.h](firmware/buzzer_control.h), [mqtt_commands.h](firmware/mqtt_commands.h)

### FR04 — Lưu dữ liệu vào PostgreSQL

Mỗi bản tin hợp lệ tạo trạm nếu thiếu, cập nhật `last_seen_at`, thêm một dòng `Telemetry` và đánh giá mức nước trong cùng transaction. ID của trạm đến từ topic và thời gian đến từ backend. Chỉ mục `(device_id, timestamp, id)` hỗ trợ lịch sử. Hai lần gửi có thể tạo hai dòng cùng giá trị đo và khác timestamp. Thử tạo hai mốc nước khác nhau và mở kết quả endpoint history ở `/docs`. [ingestion.py](backend/app/services/ingestion.py), [tables.py](backend/app/models/tables.py)

### FR08 — Chatbot truy vấn dữ liệu

`POST /chat` nhận `message`. `answer_question()` gọi model sinh SQL hoặc giải thích vì sao chưa đủ thông tin. `read_query()` dùng engine riêng và `exec_driver_sql()`, timeout 3 giây, lấy tối đa 50 dòng để diễn giải. Role có quyền đọc bốn bảng giám sát. Bước model thứ hai diễn giải kết quả bằng tiếng Việt, API trả `answer`, và hội thoại trong Streamlit chỉ dùng để hiển thị. Thử hỏi “Trạm nào online?” và đối chiếu với dashboard. [chatbot.py](backend/app/services/chatbot.py), [chatbot_role.sql](backend/app/db/chatbot_role.sql)

### FR09 — Đăng ký, đăng nhập và tài khoản

`register()` kiểm tra mã đăng ký, băm mật khẩu với pwdlib và lưu tài khoản. `login()` tìm theo username rồi kiểm tra bản băm, trả ID, username và email. Streamlit giữ ba trường này trong phiên. `PUT /auth/email` nhận ID và email để tìm và cập nhật tài khoản. Hãy thử đăng nhập sai rồi đúng, đổi email và đăng xuất. Có thể mở `/docs` và gọi `GET /dashboard` trực tiếp vì bản demo không dùng JWT. [auth.py của FastAPI](backend/app/api/auth.py), [auth.py của Streamlit](frontend/components/auth.py)

### FR10 — Dashboard và trạng thái kết nối

Firmware gửi telemetry mỗi 5 giây. `is_online()` kiểm tra lần nhận mới nhất cách hiện tại dưới 15 giây. Một trạm có lịch sử vẫn có thể offline. Streamlit dùng trạng thái từ FastAPI và khóa lệnh nếu trạm offline, là trạm mô phỏng, hoặc lần tải mới bị lỗi. Chạy Wokwi, dừng mô phỏng rồi đối chiếu mốc `last_seen_at`, nhãn offline và nút điều khiển. [stations.py của backend](backend/app/services/stations.py), [dashboard.py](frontend/components/dashboard.py)

## Chạy thử trước buổi bảo vệ

1. Khởi động FastAPI, Streamlit và Wokwi cùng broker và topic root theo [README](README.md).
2. Chuẩn bị một trạm Wokwi cho lệnh có ACK và thử cảnh báo. Dùng live demo nếu cần nhiều trạm, lịch sử hoặc đầu vào dự báo ngay.
3. Thử một câu chatbot, một email Brevo, một lệnh LED và một lần chuyển Danger. Ghi rõ phiên bản database và môi trường thực sự dùng trong báo cáo.
