# NgậpSense — Hướng dẫn đọc code và vấn đáp

Trình bày mỗi chức năng theo đường đi của dữ liệu, từ thao tác đầu vào tới kết quả thấy trên thiết bị, PostgreSQL hoặc website. NgậpSense là Proof of Concept. Đăng nhập mở dashboard của phiên Streamlit. API nghiệp vụ mở trong môi trường demo.

| Thành viên | Luồng căn bản | Yêu cầu nâng cao |
| --- | --- | --- |
| Nguyễn Thanh Hảo | CB1 · HC-SR04 → ESP32 → web | FR01, FR02, FR05, FR07, FR11 |
| Lê Minh Duy | CB2 · Web → ESP32 → LED | FR03, FR04, FR08, FR09, FR10 |

## Bản đồ dùng chung

- **ESP32.** `setup()` khởi tạo cảm biến, task điều khiển và mạng. `loop()` chốt khoảng đo mỗi 5 giây và gửi khi MQTT kết nối. [main.ino](firmware/main.ino), [diagram.json](firmware/diagram.json)
- **FastAPI.** `lifespan()` khởi động MQTT và worker email. MQTT nhận `ngapsense/{device_id}/telemetry` và gửi `ngapsense/{device_id}/cmd`. SQLAlchemy dùng chung engine ứng dụng với một session cho mỗi request hoặc bản tin. [main.py](backend/app/main.py), [mqtt.py](backend/app/mqtt.py), [session.py](backend/app/db/session.py)
- **PostgreSQL.** `stations` chứa ngưỡng và cấp hiện tại. `telemetry` lưu số đo UTC. `alerts` lưu các lần tăng cấp. `users` giữ tên đăng nhập duy nhất, hash mật khẩu và email. [tables.py](backend/app/models/tables.py)
- **Streamlit.** Một fragment gọi `GET /dashboard` mỗi 5 giây. Dashboard có danh sách trạm, số đo mới nhất, ngưỡng của từng trạm và 100 cảnh báo gần nhất. Chọn trạm để xem lịch sử, chạy dự báo và điều khiển đúng thiết bị. [dashboard.py](frontend/components/dashboard.py), [stations.py](backend/app/api/stations.py)

## Nguyễn Thanh Hảo

### CB1 — Mực nước từ HC-SR04 lên web

HC-SR04 phát TRIG trên GPIO 5 và đo ECHO ở GPIO 18. Khoảng cách bằng thời gian ECHO nhân 0,0343 rồi chia 2, tính theo cm. Mực nước là `max(0, 100 - khoảng cách)`. Timeout hoặc khoảng cách ngoài tầm đo tạo `null`. FastAPI lấy mẫu mới nhất của từng trạm, Streamlit hiển thị số đo hợp lệ và dùng dấu — cho giá trị thiếu. Thử chỉnh khoảng cách 80 → 40 cm để thấy mực nước tăng từ khoảng 20 lên 60 cm. [water_sensor.h](firmware/water_sensor.h), [main.ino](firmware/main.ino), [dashboard.py](frontend/components/dashboard.py)

### FR01 — Nút S và servo

Task `runLocalControls()` đợi nút GPIO 26 ổn định 30 ms rồi đảo vị trí 0°/180° trên GPIO 25. Task tiếp tục đọc nút khi Wi-Fi hoặc MQTT đang chờ kết nối. Lệnh Danger đặt yêu cầu mở servo để cùng task xử lý. Thử nhấn phím **S** khi ngắt broker. [servo_control.h](firmware/servo_control.h)

### FR02 — Lượng mưa và cường độ mưa

Nút **R** ở GPIO 23 được đọc mỗi vòng `loop()`, chờ ổn định 50 ms để bỏ dội và chỉ tính một lần ở cạnh xuống HIGH → LOW. Giữ nút qua 50 ms không tính thêm; mỗi lần nhấn hợp lệ tính 0,2794 mm. `readRainSensor()` lấy số xung mới bằng tổng hiện tại trừ tổng ở lần chốt trước. `rain_delta_mm` là lượng mưa của khoảng vừa đo và `rain_rate` là nó chia cho thời gian thực của khoảng rồi quy đổi sang mm/h. Ví dụ ba lần nhấn trong khoảng 5 giây cho 0,8382 mm và khoảng 603,5 mm/h. Firmware vẫn chốt khoảng khi mất MQTT nên các khoảng đó không xuất hiện trong lịch sử. [rain_sensor.h](firmware/rain_sensor.h), [main.ino](firmware/main.ino)

### FR05 — Lịch sử và biểu đồ

API history nhận trạm và hai mốc thời gian. Hai biểu đồ Plotly hiển thị mực nước và mưa theo giờ Việt Nam. Lượng mưa lấy trực tiếp từ `rain_delta_mm`. Tổng chỉ gồm mẫu nhận được. Số 0 là khoảng đã quan sát không mưa. Khi đổi trạm hoặc phạm vi, Streamlit lấy lịch sử phù hợp. Nút **Làm mới lịch sử** tải thêm mẫu mới. [stations.py](backend/app/api/stations.py), [history.py](frontend/components/history.py)

### FR07 — Ngưỡng, cảnh báo và email

API lưu ngưỡng theo thứ tự `0 < watch_cm < warning_cm < danger_cm`, mặc định 10, 30 và 45 cm. `store_reading()` so mẫu nước với ba ngưỡng trên trạm và lưu cấp 0/1/2/3 tương ứng Normal/Watch/Warning/Danger. Khi tăng cấp, transaction thêm một sự kiện ở mức mới. Sau commit, MQTT gửi lệnh nếu đổi cấp hoặc ESP32 báo boot có mẫu nước hợp lệ. Tắt LED hoặc còi thủ công giữ hiệu lực khi cấp không đổi. Danger bật LED nhấp nháy, còi định kỳ và mở servo. [ingestion.py](backend/app/services/ingestion.py), [mqtt_commands.h](firmware/mqtt_commands.h)

Worker gửi email bằng **Brevo HTTPS API** đến từng tài khoản có email khi tăng cấp. Bản báo cáo cần ghi cơ chế này ở mục gửi email. Thử mực nước 5 → 10 → 20 → 30 → 45 → 60 → 35 → 45 cm. Sự kiện mới lần lượt là Watch, Warning, Danger và Danger. [mqtt.py](backend/app/mqtt.py), [email_alerts.py](backend/app/services/email_alerts.py)

### FR11 — Dự báo sau 30 phút

Mô hình Random Forest có sẵn trong `AI/`. Script huấn luyện dùng dữ liệu tổng hợp bước 5 phút, ghép độ trễ mực nước, lượng mưa, triều và thoát nước với nhãn sau 30 phút. Streamlit đọc 65 phút lịch sử của trạm, dùng `rain_delta_mm` cho đầu vào các cửa sổ mưa, điền 0 vào feature thiếu theo logic của mô hình và dự báo 30 phút sau mẫu cuối. Thử chọn một trạm live demo rồi bấm dự báo. [train_random_forest.py](AI/train_random_forest.py), [forecast.py](frontend/components/forecast.py)

## Lê Minh Duy

### CB2 — Điều khiển LED từ web

Streamlit gửi `led_on`, `led_off` hoặc `led_blink` tới FastAPI. FastAPI kiểm tra trạm tồn tại, online và là trạm thật, rồi publish JSON trên topic `cmd`. Firmware nhận lệnh và gọi `setLedMode()` để đổi GPIO 32. Website hiện **Đã gửi lệnh** sau khi API publish thành công. [dashboard.py](frontend/components/dashboard.py), [mqtt.py](backend/app/mqtt.py), [led_control.h](firmware/led_control.h)

### FR03 — Điều khiển còi piezo

`buzzer_beep` chọn OneShot, `buzzer_stop` chọn Off. Danger chọn Periodic, phát PWM 2 kHz trong 500 ms mỗi 5 giây. Task điều khiển kiểm tra thời gian bằng `millis()` nên việc phát âm không chặn vòng mạng hay nút S. Thử bật LED rồi phát và dừng còi, quan sát LED giữ chế độ. [buzzer_control.h](firmware/buzzer_control.h), [mqtt_commands.h](firmware/mqtt_commands.h)

### FR04 — Lưu dữ liệu vào PostgreSQL

`ingest_message()` lấy mã trạm từ topic, parse JSON, tìm hoặc tạo trạm rồi gọi `store_reading()`. Telemetry, cấp hiện tại và sự kiện tăng cấp commit trong cùng transaction. Chỉ mục `(device_id, timestamp, id)` phục vụ tra mẫu cuối và lịch sử theo trạm. Live demo dùng chung hàm lưu và sinh giá trị mới sau mỗi 5 giây. [ingestion.py](backend/app/services/ingestion.py), [live_demo.py](backend/app/db/live_demo.py), [tables.py](backend/app/models/tables.py)

### FR08 — Chatbot truy vấn dữ liệu

`POST /chat` nhận câu hỏi. Model sinh một câu SQL từ schema ba bảng giám sát. `read_query()` chạy SQL bằng tài khoản PostgreSQL dành riêng cho chatbot, trong transaction chỉ đọc, timeout 3 giây. Model nhận tối đa 50 dòng để diễn giải bằng tiếng Việt. Thử câu hỏi về số đo gần nhất, tổng mưa ghi nhận và các trạm offline. [chatbot.py](backend/app/services/chatbot.py), [chatbot_role.sql](backend/app/db/chatbot_role.sql)

### FR09 — Đăng ký, đăng nhập và tài khoản

`register()` kiểm tra mã đăng ký và băm mật khẩu với pwdlib. `login()` kiểm tra hash rồi trả ID, username và email để Streamlit mở phiên. Người dùng cập nhật email trong **Tài khoản**. Đăng xuất xóa thông tin phiên và hội thoại. [auth.py của FastAPI](backend/app/api/auth.py), [auth.py của Streamlit](frontend/components/auth.py)

### FR10 — Dashboard và trạng thái kết nối

FastAPI so timestamp của mẫu mới nhất với thời điểm hiện tại. Trạm có mẫu mới dưới 15 giây là online. Dừng Wokwi, đợi qua mốc đó và quan sát dashboard chuyển offline ở lần cập nhật kế tiếp. Polling tải trạm và cảnh báo cùng nhau. Lịch sử chỉ tải khi đổi trạm, đổi khoảng hoặc yêu cầu làm mới. Dự báo và chatbot chỉ chạy khi có thao tác. [stations.py](backend/app/api/stations.py), [dashboard.py](frontend/components/dashboard.py)

## Chạy thử trước buổi bảo vệ

1. Chạy FastAPI, Streamlit và Wokwi theo [README](README.md). Dùng live demo để có sẵn lịch sử và đầu vào dự báo.
2. Thử hai nút S/R, lệnh LED và buzzer, thay ngưỡng từng trạm và chuyển sang Danger. Dừng Wokwi để thấy trạm offline.
3. Thử chatbot, email Brevo và dự báo 30 phút. Ghi rõ môi trường và dịch vụ thực sự được kiểm tra trong báo cáo.
