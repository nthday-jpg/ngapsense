def button(app, label):
    return next(item for item in app.button if item.label == label)


def login(app, username="admin", password="valid-password"):
    app.text_input(key="auth_username").set_value(username)
    app.text_input(key="auth_password").set_value(password)
    button(app, "Đăng nhập").click().run()


def test_registration_login_email_and_logout(dashboard_session):
    app, state, requests = dashboard_session
    app.run()
    assert not app.exception and not app.dataframe and requests == []
    app.radio(key="auth_view").set_value("Đăng ký").run()
    for key, value in (
        ("auth_username", "admin"), ("auth_password", "valid-password"),
        ("auth_registration_key", "test-key"), ("auth_email", "admin@example.com"),
    ):
        app.text_input(key=key).set_value(value)
    button(app, "Đăng ký").click().run()
    assert app.success[0].value.startswith("Đăng ký thành công")
    assert [request.path for request in requests] == ["/auth/register"]

    login(app, password="wrong-password")
    assert app.error[0].value == "Tên đăng nhập hoặc mật khẩu không đúng."
    login(app)
    assert not app.exception and app.dataframe
    assert app.session_state["email"] == "admin@example.com"
    assert "auth_password" not in app.session_state
    for email in ("new@example.com", ""):
        next(item for item in app.text_input if item.label == "Email mới").set_value(email)
        button(app, "Lưu email").click().run()
        assert app.session_state["email"] == state["emails"]["admin"] == email
        assert any(item.value == f"Email đang sử dụng: {email or 'Chưa cập nhật'}" for item in app.text)

    requests.clear()
    app.button(key="logout").click().run()
    assert not app.exception and not app.dataframe and not requests
    assert "user_id" not in app.session_state and "history_readings" not in app.session_state
