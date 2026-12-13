def test_chat_submission_is_not_repeated_on_refresh_and_logout_clears_history(dashboard):
    app, state, requests = dashboard
    app.run()
    app.selectbox(key="history_station").select("station-2").run()
    assert not state["chat_requests"]

    question = "Mực nước trạm này bao nhiêu?"
    app.chat_input(key="chat_question").set_value(question).run()
    assert not app.exception
    assert state["chat_requests"] == [{"message": question, "device_id": "station-2"}]
    assert [message.name for message in app.chat_message] == ["user", "assistant"]
    sql_panel = next(panel for panel in app.expander if panel.label == "SQL đã thực thi")
    assert sql_panel.code[0].value == "SELECT water_level FROM public.telemetry LIMIT 1"

    app.run()
    state["clock"] += 5
    app.run()
    app.button(key="refresh_live").click().run()
    assert len(state["chat_requests"]) == 1 and len(app.chat_message) == 2

    app.button(key="clear_chat").click().run()
    assert not app.chat_message and not app.session_state["chat_history"]
    assert len(state["chat_requests"]) == 1

    app.chat_input(key="chat_question").set_value(question).run()
    assert len(state["chat_requests"]) == 2 and len(app.session_state["chat_history"]) == 2
    requests.clear()
    app.button(key="logout").click().run()
    assert not app.exception and not app.chat_message and not requests
    assert "chat_history" not in app.session_state
