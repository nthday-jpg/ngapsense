DATA_SNAPSHOTS = {"dashboard_data", "alerts_data", "history_snapshot", "water_alert_snapshot"}
SESSION_KEYS = DATA_SNAPSHOTS | {"access_token", "username", "email"}


def button(app, label):
    return next(item for item in app.button if item.label == label)


def login(app, username="admin", password="valid-password"):
    app.text_input(key="auth_username").set_value(username)
    app.text_input(key="auth_password").set_value(password)
    button(app, "Đăng nhập").click().run()


def test_registration_and_login_gate_dashboard_until_authenticated(dashboard_session):
    app, _, requests = dashboard_session
    app.run()
    assert not app.exception and not app.dataframe and requests == []
    assert [item.key for item in app.text_input] == ["auth_username", "auth_password"]

    app.radio(key="auth_view").set_value("Đăng ký").run()
    for confirmation in ("different-password", "valid-password"):
        app.text_input(key="auth_username").set_value("admin")
        app.text_input(key="auth_password").set_value("valid-password")
        app.text_input(key="auth_confirmation").set_value(confirmation)
        app.text_input(key="auth_registration_key").set_value("test-key")
        app.text_input(key="auth_email").set_value("admin@example.com")
        button(app, "Đăng ký").click().run()
        assert not app.exception and not app.dataframe
        assert not app.session_state["auth_password"]
        assert "auth_registration_key" not in app.session_state or not app.session_state["auth_registration_key"]
        if confirmation == "different-password":
            assert app.error[0].value == "Mật khẩu xác nhận không khớp."
            assert requests == []

    assert app.success[0].value.startswith("Đăng ký thành công")
    assert [request.path for request in requests] == ["/auth/register"]
    assert app.radio(key="auth_view").value == "Đăng nhập"

    login(app, password="wrong-password")
    assert app.error[0].value == "Tên đăng nhập hoặc mật khẩu không đúng."
    assert not app.warning and not app.session_state["auth_password"]
    assert [request.path for request in requests] == ["/auth/register", "/auth/login"]

    login(app)
    assert not app.exception and app.dataframe
    assert app.session_state["username"] == "admin"
    assert app.session_state["email"] == "admin@example.com"
    assert app.session_state["access_token"]
    assert "auth_password" not in app.session_state
    assert [request.path for request in requests[:4]] == ["/auth/register", "/auth/login", "/auth/login", "/dashboard"]


def test_account_saves_and_clears_email_without_refetch(dashboard):
    app, state, requests = dashboard
    app.run()
    for email in ("new@example.com", ""):
        requests.clear()
        next(item for item in app.text_input if item.label == "Email mới").set_value(email)
        button(app, "Lưu email").click().run()
        assert not app.exception
        assert app.session_state["email"] == state["emails"]["admin"] == email
        assert any(item.value == f"Email đang sử dụng: {email or 'Chưa cập nhật'}" for item in app.text)
        assert [request.path for request in requests] == ["/auth/email"]


def test_logout_clears_session_and_reloads_data_for_next_account(dashboard):
    app, state, requests = dashboard
    app.run()
    assert all(key in app.session_state for key in DATA_SNAPSHOTS)

    requests.clear()
    app.button(key="logout").click().run()
    assert not app.exception and not app.dataframe and requests == []
    assert all(key not in app.session_state for key in SESSION_KEYS)
    state["stations"] = []

    login(app, username="other-admin")
    assert not app.exception and app.session_state["username"] == "other-admin"
    assert app.session_state["dashboard_data"] == {}
    assert [request.path for request in requests] == ["/auth/login", "/dashboard", "/alerts"]


def test_business_401_returns_to_login_without_loading_other_data(dashboard):
    app, state, requests = dashboard
    app.run()
    state["http_errors"]["/dashboard"] = 401
    requests.clear()

    app.button(key="refresh_live").click().run()
    assert not app.exception and not app.dataframe
    assert "Phiên đăng nhập" in app.warning[0].value
    assert app.radio(key="auth_view").value == "Đăng nhập"
    assert all(key not in app.session_state for key in SESSION_KEYS)
    assert [request.path for request in requests] == ["/dashboard"]
