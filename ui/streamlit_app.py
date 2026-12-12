"""Streamlit console. Login and investigation screens arrive in a later step."""

import os

import streamlit as st

st.title("MarkMatch")
st.write(os.environ.get("API_BASE_URL", ""))
