"""Local Streamlit interface for Bash Trainer."""

from __future__ import annotations

from pathlib import Path

import httpx
import streamlit as st
import streamlit.components.v1 as components

API = "http://127.0.0.1:8765"
terminal_component = components.declare_component(
    "bash_trainer_terminal", path=str(Path(__file__).with_name("terminal_component")),
)


def _request(method: str, path: str, **kwargs):
    response = httpx.request(method, f"{API}{path}", timeout=10.0, **kwargs)
    response.raise_for_status()
    return response.json()


def _error_message(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            detail = exc.response.json().get("detail")
        except Exception:
            detail = None
        return str(detail or "L'operazione non Ã¨ riuscita.")
    if isinstance(exc, httpx.RequestError):
        return "Backend non raggiungibile. Verifica che FastAPI sia avviato e riprova."
    return "L'operazione non Ã¨ riuscita. Riprova o riavvia i servizi locali."


st.set_page_config(page_title="Bash Trainer", page_icon="âŒ¨ï¸", layout="wide")
st.title("Bash Trainer")
for key, value in (("attempt", None), ("solution", None), ("terminal_token", None), ("last_result", None)):
    if key not in st.session_state:
        st.session_state[key] = value

try:
    _request("GET", "/health")
except Exception:
    st.error("Backend non disponibile. Avvia FastAPI, poi aggiorna questa pagina.")
    st.stop()

attempt = st.session_state.attempt
if attempt is None:
    previous = st.session_state.last_result
    if previous:
        if previous["outcome"] == "SUCCESS":
            st.success(f"Esercizio completato. {previous['message']}")
        elif previous["outcome"] == "ABANDONED":
            st.info("Tentativo abbandonato.")
    st.subheader("Scegli un esercizio")
    try:
        exercises = _request("GET", "/api/exercises")["exercises"]
    except Exception as exc:
        st.error(f"Catalogo non disponibile: {_error_message(exc)}")
        st.stop()
    if not exercises:
        st.info("Nessun esercizio abilitato nel catalogo.")
    else:
        st.markdown("**Esercizi disponibili**")
        for item in exercises:
            st.write(f"- **{item['id']} · {item['title']}** — {item['category']} · {item['mode']}")
        mode = st.radio("ModalitÃ ", ["sequential", "random"], horizontal=True,
                        format_func=lambda value: "Sequenziale" if value == "sequential" else "Casuale")
        if st.button("Seleziona esercizio", type="primary"):
            try:
                chosen_id = _request("POST", "/api/exercises/select", json={"mode": mode})["exercise_id"]
                st.session_state.selected_exercise_id = chosen_id
            except Exception as exc:
                st.error(f"Selezione non riuscita: {_error_message(exc)}")
        exercise = next((item for item in exercises if item["id"] == st.session_state.get("selected_exercise_id")), None)
        if exercise:
            st.markdown(f"### {exercise['title']}")
            st.write(exercise["description"])
            st.caption(f"{exercise['category']} Â· circa {exercise['duration']} secondi Â· valutazione {exercise['mode']}")
            if st.button("Inizia esercizio", type="primary", key="start_attempt"):
                try:
                    result = _request("POST", "/api/attempts", json={"exercise_id": exercise["id"]})
                    st.session_state.attempt = {**result, "exercise": exercise,
                                                "state": result["status"]}
                    st.session_state.terminal_token = None
                    st.session_state.solution = None
                    st.session_state.last_result = None
                    st.rerun()
                except Exception as exc:
                    st.error(f"Avvio non riuscito: {_error_message(exc)}")
        else:
            st.caption("Seleziona una modalitÃ  e chiedi il prossimo esercizio.")
else:
    exercise = attempt["exercise"]
    st.subheader(exercise["title"])
    st.markdown("**Istruzioni**")
    st.write(exercise["description"])
    state = attempt["state"]
    st.info(f"Stato tentativo: {state}")
    last_result = st.session_state.last_result
    if last_result and last_result.get("attempt_id", attempt["attempt_id"]) == attempt["attempt_id"]:
        if last_result["outcome"] == "FAILED":
            st.warning(f"Non ancora completato. {last_result['message']}")
    if state == "RUNNING":
        try:
            if st.session_state.terminal_token is None:
                st.session_state.terminal_token = _request("POST", "/api/terminal-token", json={
                    "attempt_id": attempt["attempt_id"], "abandonment_token": attempt["abandonment_token"]
                })["token"]
            terminal_component(attempt_id=attempt["attempt_id"], token=st.session_state.terminal_token,
                               websocket_url=f"ws://127.0.0.1:8765/ws/attempts/{attempt['attempt_id']}",
                               key=f"terminal-{attempt['attempt_id']}", default=None)
        except Exception:
            st.error("Impossibile preparare il terminale. Abbandona il tentativo e avviane uno nuovo.")
    elif state == "COMPLETED":
        st.success(f"Esercizio completato. {last_result['message'] if last_result else ''}")
    elif state == "ABANDONED":
        st.success("Tentativo abbandonato.")
    elif state != "RUNNING":
        st.warning(f"Il tentativo non è attivo (stato: {state}).")

    if state in {"COMPLETED", "ABANDONED"}:
        if st.button("Torna alla selezione esercizi", key="return_to_catalog"):
            st.session_state.attempt = None
            st.session_state.terminal_token = None
            st.session_state.solution = None
            st.session_state.selected_exercise_id = None
            st.rerun()

    answer = None
    confirmed = True
    if exercise["mode"] == "user_input":
        answer = st.text_input(exercise.get("input_label") or "Risposta")
    elif exercise["mode"] == "self_assessment":
        confirmed = st.checkbox("Confermo di aver completato l'esercizio")

    col1, col2, col3 = st.columns(3)
    with col1:
        if st.button("Invia", type="primary", disabled=not confirmed or state != "RUNNING", key="submit_attempt"):
            try:
                result = _request("POST", "/api/attempts/submit", json={
                    "attempt_id": attempt["attempt_id"], "answer": answer,
                })
                st.session_state.last_result = {**result, "attempt_id": attempt["attempt_id"]}
                attempt["state"] = result["status"]
                if result["status"] != "RUNNING":
                    st.session_state.terminal_token = None
                st.rerun()
            except Exception as exc:
                st.error(f"Invio non riuscito: {_error_message(exc)}")
    with col2:
        if st.button("Soluzione", disabled=state != "RUNNING", key="show_solution"):
            try:
                st.session_state.solution = _request("GET", f"/api/attempts/{attempt['attempt_id']}/solution")["solution"]
            except Exception as exc:
                st.error(f"Soluzione non disponibile: {_error_message(exc)}")
    with col3:
        if st.button("Abbandona", disabled=state != "RUNNING", key="abandon_attempt"):
            try:
                result = _request("POST", "/api/attempts/abandon", json={
                    "attempt_id": attempt["attempt_id"], "token": attempt["abandonment_token"],
                })
                attempt["state"] = result["status"]
                st.session_state.last_result = {"outcome": "ABANDONED", "status": result["status"],
                                                "message": "Tentativo abbandonato."}
                st.session_state.solution = None
                st.session_state.terminal_token = None
                st.rerun()
            except Exception as exc:
                st.error(f"Abbandono non riuscito: {_error_message(exc)}")
    if st.session_state.solution:
        st.markdown("**Soluzione**")
        st.code(st.session_state.solution, language="bash")
