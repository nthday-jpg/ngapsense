import streamlit as st

from services import api


def _render_message(role: str, content: str, sql: str | None = None) -> None:
    with st.chat_message(role):
        if role == "user":
            st.text(content)
        else:
            st.markdown(content)
        if sql:
            with st.expander("SQL đã thực thi"):
                st.code(sql, language="sql")


def render_chatbot() -> None:
    with st.container(border=True, key="query_panel"):
        st.subheader("Truy vấn thông tin với chatbot", anchor="query")
        with st.expander("Câu hỏi mẫu"):
            st.markdown("""
- Số đo mực nước mới nhất ở trạm esp32-01-7f3a9c là bao nhiêu?
- Trạm nào có mực nước cao nhất trong 2 giờ qua?
- Hôm nay có bao nhiêu cảnh báo?
- Có những trạm nào đang offline?
- So sánh mực nước trung bình của các trạm.
""")
        if st.button("Xóa hội thoại", key="clear_chat"):
            st.session_state.pop("chat_history", None)

        history: list[dict] = st.session_state.setdefault("chat_history", [])
        messages = st.container()
        question = st.chat_input("Hỏi về dữ liệu NgậpSense", max_chars=500, key="chat_question")
        with messages:
            for message in history:
                _render_message(**message)
            if question and question.strip():
                question = question.strip()
                history.append({"role": "user", "content": question})
                _render_message("user", question)
                with st.spinner("Đang truy vấn dữ liệu…"):
                    try:
                        response = api.send_chat(question)
                    except api.ApiError as error:
                        detail = "Chatbot chưa khả dụng." if error.code == 503 else error.user_message
                        response = {"answer": detail, "sql": None}
                reply = {"role": "assistant", "content": response["answer"], "sql": response["sql"]}
                history.append(reply)
                _render_message(**reply)
