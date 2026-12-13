import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from constants import TELEMETRY_CHART_GAP
from services import api
from utils.formatting import local_time

AI_DIR = Path(__file__).resolve().parents[2] / "AI"
HISTORY_WINDOW = timedelta(minutes=65)
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Forecast:
    device_id: str
    target_time: datetime
    current: float
    predicted: float


@st.cache_resource
def load_forecast_model():
    import joblib

    # Load only the trusted artifact shipped with the project.
    return joblib.load(AI_DIR / "random_forest_flood_model.joblib")


def station_features(readings: list[dict], end: datetime) -> pd.Series:
    data = pd.DataFrame(readings, columns=["timestamp", "water_level", "rain_mm", "uptime_ms"])
    data["timestamp"] = pd.to_datetime(data["timestamp"], format="ISO8601", utc=True)
    data = data.set_index("timestamp").sort_index(kind="stable")
    edges = pd.date_range(end=end, periods=13, freq="5min")

    # Each water reading represents its 5-minute bucket, not the preceding row.
    water = data["water_level"].astype(float)
    levels = water.resample("5min", origin=end, closed="right", label="right").last().reindex(edges)
    features = {"water_level_cm": levels.iloc[-1], "water_level_change_5m": levels.iloc[-1] - levels.iloc[-2]}
    for minutes in (5, 15, 30):
        features[f"water_level_lag_{minutes}m"] = levels.iloc[-1 - minutes // 5]

    # rain_mm is a counter. Do not subtract endpoints across a reset or missing samples.
    rain = data.dropna(subset=["rain_mm"])
    rain = rain.loc[~rain.index.duplicated(keep="last")]
    gap = rain.index.to_series().diff().gt(TELEMETRY_CHART_GAP)
    segment = (gap | rain["rain_mm"].diff().lt(0) | rain["uptime_ms"].diff().lt(0)).cumsum()
    counters = rain["rain_mm"].reindex(edges, method="ffill", tolerance=TELEMETRY_CHART_GAP)
    segments = segment.reindex(edges, method="ffill", tolerance=TELEMETRY_CHART_GAP)
    for minutes in (5, 15, 60):
        steps = minutes // 5
        if segments.iloc[-1] == segments.iloc[-1 - steps]:
            features[f"rainfall_mm_{minutes}m"] = counters.iloc[-1] - counters.iloc[-1 - steps]
    return pd.Series(features, dtype=float)


def predict_station(device_id: str) -> Forecast | None:
    now = datetime.now(UTC)
    readings = api.get_history(device_id, now - HISTORY_WINDOW, now)
    if not readings:
        return None

    # Anchor the forecast to the newest measurement, even if the station is offline.
    end = max(datetime.fromisoformat(row["timestamp"]) for row in readings)
    bundle = load_forecast_model()
    features = station_features(readings, end).reindex(bundle["feature_columns"]).fillna(0)
    prediction = bundle["model"].predict(features.to_frame().T)[0]
    return Forecast(device_id, end + timedelta(minutes=30), float(features["water_level_cm"]), float(prediction))


def render_forecast(device_id: str | None) -> None:
    with st.container(border=True, key="forecast_panel"):
        st.subheader("Dự báo mực nước", anchor="forecast")
        st.caption("Dùng số đo của trạm đang chọn trong 65 phút gần nhất. Đầu vào thiếu được điền 0.")
        result = st.session_state.get("forecast_result")
        if result is not None and (not isinstance(result, Forecast) or result.device_id != device_id):
            st.session_state.pop("forecast_result", None)
            result = None
        clicked = st.button("Dự báo mực nước sau 30 phút", key="run_forecast", disabled=device_id is None)
        if clicked and device_id is not None:
            st.session_state.pop("forecast_result", None)
            result = None
            try:
                result = predict_station(device_id)
                if result is None:
                    st.info("Trạm chưa có số đo trong 65 phút gần nhất để dự báo.")
                else:
                    st.session_state.forecast_result = result
            except api.ApiError as error:
                st.error(f"Không tải được lịch sử của trạm. {error.user_message}")
            except ImportError:
                st.error("Chưa cài thư viện AI. Chạy `uv sync --locked --group ai` rồi khởi động lại Streamlit.")
            except (OSError, ValueError, KeyError):
                logger.exception("Could not forecast from station history")
                st.error("Không thể dự báo. Hãy kiểm tra dữ liệu trạm và model trong thư mục AI/.")

        if result is not None:
            st.write(f"Mực nước đầu vào: **{result.current:.2f} cm**")
            st.metric("Mực nước dự báo sau 30 phút", f"{result.predicted:.2f} cm")
            st.caption(f"Thời điểm dự báo: {local_time(result.target_time.isoformat())} (UTC+7).")
