import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";

let instance;
window.renderBashTerminal = ({ attempt_id, token, websocket_url }) => {
  if (instance?.attemptId === attempt_id) return;
  if (instance) { instance.socket?.close(); instance.terminal.dispose(); }
  const terminal = new Terminal({ cursorBlink: true, convertEol: true, fontSize: 14,
    fontFamily: 'Consolas, "Cascadia Mono", monospace', scrollback: 2000,
    theme: { background: "#111827", foreground: "#e5e7eb" } });
  const fit = new FitAddon(); terminal.loadAddon(fit);
  terminal.open(document.getElementById("terminal-host")); fit.fit();
  const socket = new WebSocket(websocket_url, [`bash-trainer-token.${token}`, "bash-trainer"]);
  socket.binaryType = "arraybuffer";
  const status = document.getElementById("terminal-status");
  const state = instance = { attemptId: attempt_id, terminal, fit, socket };
  terminal.onData(data => { if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "input", data })); });
  const resize = new ResizeObserver(() => {
    fit.fit();
    if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "resize", cols: terminal.cols, rows: terminal.rows }));
  });
  resize.observe(document.getElementById("terminal-host"));
  socket.onopen = () => { status.textContent = "Terminale connesso"; };
  socket.onmessage = event => {
    if (typeof event.data === "string") {
      try { const message = JSON.parse(event.data); if (message.type === "ready") return; if (message.type === "exited") { status.textContent = "Shell terminata"; return; } } catch {}
      terminal.write(event.data); return;
    }
    terminal.write(new Uint8Array(event.data));
  };
  socket.onerror = () => { status.textContent = "Connessione terminale non riuscita. Abbandona il tentativo e avviane uno nuovo."; };
  socket.onclose = () => { if (state === instance && status.textContent === "Terminale connesso") status.textContent = "Terminale disconnesso. Abbandona il tentativo e avviane uno nuovo."; };
  window.addEventListener("pagehide", () => socket.close(), { once: true });
};
