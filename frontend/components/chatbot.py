import streamlit as st

from services import api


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

        history = st.session_state.setdefault("chat_history", [])
        messages = st.container()
        question = st.chat_input("Hỏi về dữ liệu NgậpSense", key="chat_question")
        with messages:
            for role, content in history:
                with st.chat_message(role):
                    if role == "user":
                        st.text(content)
                    else:
                        st.markdown(content)
            if question and question.strip():
                question = question.strip()
                history.append(("user", question))
                with st.chat_message("user"):
                    st.text(question)
                with st.chat_message("assistant"), st.spinner("Đang truy vấn dữ liệu…"):
                    try:
                        answer = api.send_chat(question)
                    except api.ApiError as error:
                        answer = "Chatbot chưa khả dụng." if error.code == 503 else error.user_message
                    st.markdown(answer)
                history.append(("assistant", answer))
