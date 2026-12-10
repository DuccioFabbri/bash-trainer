from __future__ import annotations

from pathlib import Path

import httpx
import streamlit as st


API = "http://127.0.0.1:8765"
ROOT = Path(__file__).parent
FRONTEND_DIST = ROOT / "frontend" / "dist"


def request(method: str, path: str) -> httpx.Response:
    return httpx.request(method, f"{API}{path}", timeout=5.0)


st.set_page_config(page_title="Bash Trainer - Terminal POC", layout="wide")
st.title("Bash Trainer - Terminal POC")
st.markdown("**Consegna**")
st.write("Prova a raggiungere l'inizio della riga di comando senza cancellare il testo.")

js_path = FRONTEND_DIST / "terminal.js"
css_paths = list(FRONTEND_DIST.glob("*.css"))
if not js_path.exists() or not css_paths:
    st.error("Bundle xterm.js mancante. Esegui npm install e npm run build in prototypes/terminal-poc/frontend.")
    st.stop()

try:
    response = request("GET", "/health")
    response.raise_for_status()
except Exception:
    st.error("Backend terminale non raggiungibile. Avvia il servizio FastAPI su 127.0.0.1:8765.")
    st.stop()

if "terminal_session" not in st.session_state:
    st.session_state.terminal_session = None

session = st.session_state.terminal_session
active = bool(session)

left, right = st.columns([1, 1])
with left:
    if st.button("Avvia sessione", type="primary", disabled=active):
        try:
            response = request("POST", "/api/sessions")
            response.raise_for_status()
            st.session_state.terminal_session = response.json()
            st.rerun()
        except Exception as exc:
            st.error(f"Avvio sessione non riuscito: {exc}")

with right:
    if st.button("Termina sessione", disabled=not active):
        try:
            response = request("DELETE", f"/api/sessions/{session['session_id']}")
            response.raise_for_status()
            st.session_state.terminal_session = None
            st.rerun()
        except Exception as exc:
            st.error(f"Chiusura sessione non riuscita: {exc}")

session = st.session_state.terminal_session
terminal_active = bool(session)
if session:
    try:
        response = request("GET", f"/api/sessions/{session['session_id']}")
        if response.status_code == 404:
            st.session_state.terminal_session = None
            session = None
            terminal_active = False
        else:
            response.raise_for_status()
            state = response.json()["status"]
            terminal_active = state == "active"
            st.caption("Stato sessione: attiva" if state == "active" else "Stato sessione: terminata")
    except Exception as exc:
        st.warning(f"Stato sessione non disponibile: {exc}")

if session is None:
    st.caption("Stato sessione: non avviata")
    terminal_data = {"active": False}
else:
    terminal_data = {
        "active": terminal_active,
        "session_id": session["session_id"],
        "token": session["token"],
        "websocket_url": f"ws://127.0.0.1:8765/ws/{session['session_id']}",
    }

html = """
<div class="terminal-frame">
  <div class="terminal-status" id="terminal-status">Sessione non avviata</div>
  <div class="terminal-host" id="terminal-host"></div>
</div>
"""
js = js_path.read_text(encoding="utf-8")
css = css_paths[0].read_text(encoding="utf-8")
terminal_component = st.components.v2.component(
    "bash_trainer.terminal",
    html=html,
    css=css,
    js=js,
    isolate_styles=True,
)
terminal_component(data=terminal_data, key="bash-terminal")
