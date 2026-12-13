import streamlit as st

from services import api


def render_water_alert(device_id: str | None) -> None:
    if device_id is None:
        st.info("Chưa có trạm để thiết lập ngưỡng cảnh báo.")
        return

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

    with st.form(f"water_alert_form_{device_id}"):
        watch = st.number_input("Ngưỡng theo dõi (cm)", value=float(settings["watch_cm"]))
        warning = st.number_input("Ngưỡng cảnh báo (cm)", value=float(settings["warning_cm"]))
        danger = st.number_input("Ngưỡng nguy hiểm (cm)", value=float(settings["danger_cm"]))
        submit = st.form_submit_button("Lưu ngưỡng")
        restore = st.form_submit_button("Khôi phục mặc định")
    if submit or restore:
        thresholds = (10.0, 30.0, 45.0) if restore else (watch, warning, danger)
        try:
            settings = api.save_water_alert(device_id, *thresholds)
            st.session_state.water_alert_snapshot = (device_id, settings)
            if restore:
                st.rerun()
            st.success("Đã lưu ngưỡng cảnh báo.")
        except api.ApiError as error:
            st.error(f"Không lưu được ngưỡng cảnh báo. {error.user_message}")

    st.caption(
        f"Đang áp dụng {settings['watch_cm']:g} cm, {settings['warning_cm']:g} cm và {settings['danger_cm']:g} cm."
    )
