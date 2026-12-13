import streamlit as st

from constants import RECENT_ALERT_LIMIT
from services.api import ApiError
from utils.formatting import local_time

ALERT_LEVELS = {"watch": "🟡 Theo dõi", "warning": "🟠 Cảnh báo", "danger": "🔴 Nguy hiểm"}
CURRENT_LEVELS = ("🟢 Bình thường", ALERT_LEVELS["watch"], ALERT_LEVELS["warning"], ALERT_LEVELS["danger"])


def render_alerts(alerts: list[dict] | None, error: ApiError | None) -> None:
    st.caption(f"Tối đa {RECENT_ALERT_LIMIT} sự kiện gần nhất toàn hệ thống.")
    if error is not None:
        st.warning(f"Cảnh báo chưa cập nhật được. {error.user_message}")
        if alerts is not None:
            st.caption("Đang hiển thị cảnh báo từ lần tải cuối.")
    if alerts:
        st.dataframe([
            {
                "Mã trạm": alert["device_id"],
                "Mức cảnh báo": ALERT_LEVELS[alert["level"]],
                "Mực nước (cm)": alert["water_level"],
                "Thời điểm (UTC+7)": local_time(alert["timestamp"]),
            }
            for alert in alerts
        ], hide_index=True, width="stretch")
    elif alerts is not None:
        st.info("Lần tải cuối chưa ghi nhận cảnh báo." if error else "Chưa ghi nhận cảnh báo.")
