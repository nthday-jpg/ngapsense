import streamlit as st

from services import api

SECTIONS = {
    "overview": "Tổng quan",
    "stations": "Trạm quan trắc",
    "forecast": "Dự báo mực nước",
    "history": "Dữ liệu lịch sử",
    "alerts": "Cảnh báo",
    "notifications": "Thông báo",
    "control": "Điều khiển",
    "accounts": "Tài khoản",
    "query": "Truy vấn thông tin",
}


def render_sidebar() -> None:
    with st.sidebar:
        st.header("NGAP Sense", anchor=False)
        st.markdown("\n\n".join(f"[{label}](#{anchor})" for anchor, label in SECTIONS.items()))


def render_account() -> None:
    with st.container(border=True, key="account_panel"):
        st.subheader("Tài khoản", anchor="accounts")
        with st.form("account_email", clear_on_submit=True):
            email = st.text_input("Email mới", help="Để trống rồi lưu để xóa email.")
            if st.form_submit_button("Lưu email"):
                try:
                    st.session_state.email = api.save_email(st.session_state.user_id, email)
                except api.ApiError as error:
                    st.error(error.user_message)
                else:
                    st.success("Đã lưu email.")
        st.text(f"Email đang sử dụng: {st.session_state.get('email') or 'Chưa cập nhật'}")
        st.button("Đăng xuất", key="logout", on_click=st.session_state.clear)
