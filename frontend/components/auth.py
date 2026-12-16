import streamlit as st

from services import api

LOGIN = "Đăng nhập"
REGISTER = "Đăng ký"
AUTH_ERRORS = {
    401: "Tên đăng nhập hoặc mật khẩu không đúng.",
    403: "Mã đăng ký không đúng.",
    409: "Tên đăng nhập đã được sử dụng.",
}


def submit_auth(registering: bool) -> None:
    state = st.session_state
    username = state.pop("auth_username")
    password = state.pop("auth_password")
    try:
        if registering:
            confirmation = state.pop("auth_confirmation")
            registration_key = state.pop("auth_registration_key")
            email = state.pop("auth_email")
            if password != confirmation:
                state.auth_error = "Mật khẩu xác nhận không khớp."
                return
            api.register(username, password, registration_key, email)
            state.auth_view = LOGIN
            state.auth_notice = "Đăng ký thành công. Hãy đăng nhập bằng tài khoản vừa tạo."
        else:
            result = api.login(username, password)
            state.update(result)
    except api.ApiError as error:
        state.auth_error = AUTH_ERRORS.get(error.code, error.user_message)


def render_auth() -> None:
    state = st.session_state
    st.title("NGAP Sense", anchor=False)
    registering = st.radio("Tài khoản", [LOGIN, REGISTER], key="auth_view", horizontal=True) == REGISTER
    if error := state.pop("auth_error", None):
        st.error(error)
    if notice := state.pop("auth_notice", None):
        st.success(notice)

    with st.form("registration" if registering else "login", clear_on_submit=True, width=420):
        st.text_input("Tên đăng nhập", key="auth_username")
        st.text_input("Mật khẩu", key="auth_password", type="password")
        if registering:
            st.text_input("Xác nhận mật khẩu", key="auth_confirmation", type="password")
            st.text_input("Mã đăng ký", key="auth_registration_key", type="password")
            st.text_input("Email nhận cảnh báo (không bắt buộc)", key="auth_email")
        st.form_submit_button(REGISTER if registering else LOGIN, on_click=submit_auth, args=(registering,))
