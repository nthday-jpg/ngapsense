import streamlit as st

from services import api


def render_water_alert(station_ids: list[str]) -> None:
    if not station_ids:
        st.info("Chưa có trạm để thiết lập ngưỡng cảnh báo.")
        return

    device_id = st.selectbox("Trạm cảnh báo", station_ids, key="water_alert_station")
    reload_settings = st.button("Tải lại cấu hình", key="reload_water_alert")
    snapshot = st.session_state.get("water_alert_snapshot")
    if reload_settings or snapshot is None or snapshot[0] != device_id:
        try:
            settings = api.get_water_alert(device_id)
        except api.ApiError as error:
            st.warning(f"Chưa tải được ngưỡng cảnh báo. {error.user_message}")
            return
        st.session_state.water_alert_snapshot = (device_id, settings)
    else:
        settings = snapshot[1]

    saved = settings["threshold_cm"]
    with st.form(f"water_alert_form_{device_id}"):
        enabled = st.checkbox("Bật ngưỡng cảnh báo", value=saved is not None)
        threshold = st.number_input("Ngưỡng mực nước (cm)", min_value=0.0, value=saved if saved is not None else 30.0)
        submit = st.form_submit_button("Lưu ngưỡng")
    if submit:
        try:
            settings = api.save_water_alert(device_id, threshold if enabled else None)
            st.session_state.water_alert_snapshot = (device_id, settings)
            saved = settings["threshold_cm"]
            st.success("Đã lưu ngưỡng cảnh báo." if saved is not None else "Đã tắt ngưỡng cảnh báo.")
        except api.ApiError as error:
            st.error(f"Không lưu được ngưỡng cảnh báo. {error.user_message}")

    st.caption(f"Ngưỡng đang áp dụng: {saved:g} cm." if saved is not None else "Chưa bật ngưỡng cho trạm này.")
    if settings["email_configured"]:
        st.caption("Đã cấu hình SMTP. Hệ thống thử gửi email khi mực nước vượt ngưỡng. Khi nước xuống bằng hoặc dưới ngưỡng, đợt vượt ngưỡng tiếp theo sẽ tạo cảnh báo mới.")
    else:
        st.caption("Chưa cấu hình tài khoản và địa chỉ nhận email trong .env. Cảnh báo vẫn được lưu trên web.")
