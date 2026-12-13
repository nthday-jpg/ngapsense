import logging
from pathlib import Path

import pandas as pd
import streamlit as st

AI_DIR = Path(__file__).resolve().parents[2] / "AI"
logger = logging.getLogger(__name__)


@st.cache_resource
def load_forecast_model():
    import joblib

    # Load only the trusted artifact shipped with the project.
    return joblib.load(AI_DIR / "random_forest_flood_model.joblib")


def predict_sample() -> tuple[float, float]:
    bundle = load_forecast_model()
    sample = pd.read_csv(AI_DIR / "flood_dataset.csv", nrows=1)
    if sample.empty:
        raise ValueError("No sample in flood_dataset.csv")

    sample["drainage_restricted"] = sample["drainage_status"].eq("restricted").astype(int)
    features = sample[bundle["feature_columns"]]
    prediction = bundle["model"].predict(features)[0]
    return float(sample["water_level_cm"].iloc[0]), float(prediction)


def render_forecast() -> None:
    with st.container(border=True, key="forecast_panel"):
        st.subheader("Dự báo mực nước", anchor="forecast")
        st.caption("Demo trên dữ liệu mô phỏng (CSV), không dùng số đo của trạm đang chọn.")
        if st.button("Dự báo mực nước sau 30 phút", key="run_forecast"):
            st.session_state.pop("forecast_result", None)
            try:
                st.session_state.forecast_result = predict_sample()
            except ImportError:
                st.error("Chưa cài thư viện AI. Chạy `uv sync --locked --group ai` rồi khởi động lại Streamlit.")
            except (OSError, ValueError, KeyError):
                logger.exception("Could not forecast from the demo CSV")
                st.error("Không thể dự báo. Hãy kiểm tra CSV và model trong thư mục AI/.")

        if (result := st.session_state.get("forecast_result")) is not None:
            current, predicted = result
            st.write(f"Mực nước đầu vào: **{current:.2f} cm**")
            st.metric("Mực nước dự báo sau 30 phút", f"{predicted:.2f} cm")
