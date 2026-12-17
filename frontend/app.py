import streamlit as st

from components.auth import render_auth
from components.chatbot import render_chatbot
from components.dashboard import dashboard
from components.layout import render_sidebar


if __name__ == "__main__":
    st.set_page_config(page_title="NGAP Sense", layout="wide")
    if not st.session_state.get("user_id"):
        render_auth()
        st.stop()

    render_sidebar()
    dashboard()
    render_chatbot()
