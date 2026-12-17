"""Local exercise selection and attempt workflow."""

from __future__ import annotations

import httpx
import streamlit as st
import streamlit.components.v1 as components
from pathlib import Path


API = "http://127.0.0.1:8765"
terminal_component = components.declare_component(
    "bash_trainer_terminal",
    path=str(Path(__file__).with_name("terminal_component")),
)


def _request(method: str, path: str, **kwargs):
    response = httpx.request(method, f"{API}{path}", timeout=10.0, **kwargs)
    response.raise_for_status()
    return response.json()


st.set_page_config(page_title="Bash Trainer", page_icon="⌨️", layout="wide")
st.title("Bash Trainer")

if "attempt" not in st.session_state:
    st.session_state.attempt = None
if "solution" not in st.session_state:
    st.session_state.solution = None
if "terminal_token" not in st.session_state:
    st.session_state.terminal_token = None

try:
    _request("GET", "/health")
except Exception:
    st.error("Backend non disponibile. Avvia prima il servizio FastAPI su 127.0.0.1:8765.")
    st.stop()

attempt = st.session_state.attempt
if attempt is None:
    previous = st.session_state.get("last_result")
    if previous:
        if previous["outcome"] == "SUCCESS":
            st.success(previous["message"])
        else:
            st.info(previous["message"])
    st.subheader("Scegli un esercizio")
    try:
        exercises = _request("GET", "/api/exercises")["exercises"]
    except Exception as exc:
        st.error(f"Catalogo non disponibile: {exc}")
        st.stop()
    if not exercises:
        st.info("Nessun esercizio abilitato nel catalogo.")
    else:
        labels = {f"{item['id']} · {item['title']} ({item['category']})": item for item in exercises}
        selected = st.selectbox("Esercizi", list(labels))
        exercise = labels[selected]
        st.write(exercise["description"])
        st.caption(f"Durata stimata: {exercise['duration']} secondi · Modalità: {exercise['mode']}")
        if st.button("Inizia esercizio", type="primary"):
            try:
                result = _request("POST", "/api/attempts", json={"exercise_id": exercise["id"]})
                st.session_state.attempt = {**result, "exercise": exercise}
                st.session_state.terminal_token = None
                st.session_state.solution = None
                st.session_state.last_result = None
                st.rerun()
            except Exception as exc:
                st.error(f"Avvio non riuscito: {exc}")
else:
    exercise = attempt["exercise"]
    st.subheader(exercise["title"])
    st.markdown(exercise["description"])
    try:
        if st.session_state.terminal_token is None:
            st.session_state.terminal_token = _request("POST", "/api/terminal-token", json={
                "attempt_id": attempt["attempt_id"], "abandonment_token": attempt["abandonment_token"]
            })["token"]
        terminal_component(
            attempt_id=attempt["attempt_id"],
            token=st.session_state.terminal_token,
            key=f"terminal-{attempt['attempt_id']}",
            default=None,
        )
    except Exception as exc:
        st.warning(f"Terminale non disponibile: {exc}")

    answer = None
    if exercise["mode"] == "user_input":
        answer = st.text_input(exercise.get("input_label") or "Risposta")
    col1, col2, col3 = st.columns(3)
    with col1:
        if st.button("Invia", type="primary"):
            try:
                result = _request("POST", "/api/attempts/submit", json={"attempt_id": attempt["attempt_id"], "answer": answer})
                st.session_state.last_result = result
                if result["outcome"] == "SUCCESS":
                    st.session_state.attempt = None
                    st.session_state.terminal_token = None
                    st.success(result["message"])
                else:
                    st.warning(result["message"])
                st.rerun()
            except Exception as exc:
                st.error(f"Invio non riuscito: {exc}")
    with col2:
        if st.button("Mostra soluzione"):
            try:
                st.session_state.solution = _request("GET", f"/api/attempts/{attempt['attempt_id']}/solution")["solution"]
            except Exception as exc:
                st.error(f"Soluzione non disponibile: {exc}")
    with col3:
        if st.button("Abbandona"):
            try:
                _request("POST", "/api/attempts/abandon", json={"attempt_id": attempt["attempt_id"], "token": attempt["abandonment_token"]})
                st.session_state.attempt = None
                st.session_state.solution = None
                st.session_state.terminal_token = None
                st.rerun()
            except Exception as exc:
                st.error(f"Abbandono non riuscito: {exc}")
    if st.session_state.solution:
        st.code(st.session_state.solution, language="bash")
