"""HTML for the embedded browser terminal."""

import json


MAX_OUTPUT_CHARS = 200_000


def terminal_html(attempt_id: str, token: str) -> str:
    """Build the terminal iframe document with bounded output retention."""
    payload = json.dumps({"attempt": attempt_id, "token": token})
    return f"""
<div style="font:14px sans-serif;color:#eee;background:#111;padding:12px;border-radius:8px">
  <div id="status">Connessione terminale…</div>
  <pre id="out" style="height:260px;overflow:auto;white-space:pre-wrap"></pre>
  <input id="cmd" style="width:100%;padding:8px;background:#222;color:#fff;border:1px solid #555" placeholder="Scrivi un comando e premi Invio">
</div>
<script>
const p={payload}; const out=document.getElementById('out'), status=document.getElementById('status');
const maxOutputChars={MAX_OUTPUT_CHARS};
const ws=new WebSocket('ws://127.0.0.1:8765/ws/attempts/'+p.attempt,['bash-trainer-token.'+p.token,'bash-trainer']);
ws.binaryType='arraybuffer'; ws.onopen=()=>status.textContent='Terminale connesso';
ws.onerror=()=>status.textContent='Connessione terminale non riuscita';
ws.onmessage=e=>{{ if(typeof e.data==='string'){{try{{const m=JSON.parse(e.data);if(m.type==='ready')return;}}catch{{}}}}
 let text=typeof e.data==='string'?e.data:new TextDecoder().decode(e.data);
 out.textContent=(out.textContent+text).slice(-maxOutputChars);out.scrollTop=out.scrollHeight; }};
document.getElementById('cmd').addEventListener('keydown',e=>{{if(e.key==='Enter'&&ws.readyState===1){{ws.send(JSON.stringify({{type:'input',data:e.target.value+'\\n'}}));e.target.value='';}}}});
window.addEventListener('beforeunload',()=>ws.close());
</script>"""
