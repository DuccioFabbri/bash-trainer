import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import "./terminal.css";

const instances = new WeakMap();

function setStatus(element, text) {
  if (element) element.textContent = text;
}

function sendResize(instance) {
  if (instance.socket && instance.socket.readyState === WebSocket.OPEN) {
    instance.socket.send(JSON.stringify({
      type: "resize",
      cols: instance.terminal.cols,
      rows: instance.terminal.rows,
    }));
  }
}

function stopConnection(instance) {
  clearTimeout(instance.retryTimer);
  instance.retryTimer = null;
  if (instance.socket) {
    instance.socket.onclose = null;
    instance.socket.close();
    instance.socket = null;
  }
}

function connect(instance, url) {
  if (!instance.active || instance.disposed || !url) return;
  setStatus(instance.status, "Connessione alla shell...");
  const socket = new WebSocket(url);
  socket.binaryType = "arraybuffer";
  instance.socket = socket;

  socket.onopen = () => {
    socket.send(JSON.stringify({ type: "auth", token: instance.token }));
  };

  socket.onmessage = async (event) => {
    if (typeof event.data === "string") {
      let message;
      try {
        message = JSON.parse(event.data);
      } catch {
        return;
      }
      if (message.type === "ready") {
        instance.retryDelay = 500;
        setStatus(instance.status, "Shell Bash attiva");
        instance.fit.fit();
        sendResize(instance);
        // Emit an empty line if the initial Bash prompt preceded Docker attach.
        socket.send(JSON.stringify({ type: "input", data: "\r" }));
      } else if (message.type === "exited") {
        instance.active = false;
        setStatus(instance.status, "Shell terminata");
        socket.close();
      }
      return;
    }
    const bytes = event.data instanceof ArrayBuffer
      ? new Uint8Array(event.data)
      : new Uint8Array(await event.data.arrayBuffer());
    instance.terminal.write(bytes);
  };

  socket.onclose = () => {
    if (instance.socket === socket) instance.socket = null;
    if (!instance.active || instance.disposed) return;
    setStatus(instance.status, "Connessione persa; nuovo tentativo...");
    clearTimeout(instance.retryTimer);
    const delay = instance.retryDelay;
    instance.retryDelay = Math.min(instance.retryDelay * 2, 4000);
    instance.retryTimer = setTimeout(() => connect(instance, url), delay);
  };

  socket.onerror = () => setStatus(instance.status, "Errore WebSocket");
}

function updateInstance(instance, data) {
  const desiredId = data.active ? data.session_id : null;
  if (instance.sessionId !== desiredId || instance.token !== (data.token || null)) {
    stopConnection(instance);
    instance.sessionId = desiredId;
    instance.token = data.token || null;
    instance.terminal.reset();
  }

  instance.active = Boolean(data.active && instance.sessionId && instance.token);
  if (!instance.active) {
    setStatus(instance.status, "Sessione non avviata");
    return;
  }
  if (!instance.socket || instance.socket.readyState === WebSocket.CLOSED) {
    connect(instance, data.websocket_url);
  }
}

function dispose(instance) {
  instance.disposed = true;
  instance.active = false;
  stopConnection(instance);
  if (instance.resizeObserver) instance.resizeObserver.disconnect();
  instance.inputDisposable.dispose();
  instance.terminal.dispose();
}

export default function renderTerminal(component) {
  const { parentElement, data } = component;
  let instance = instances.get(parentElement);

  if (!instance) {
    const host = parentElement.querySelector("#terminal-host");
    const status = parentElement.querySelector("#terminal-status");
    const terminal = new Terminal({
      cursorBlink: true,
      convertEol: true,
      fontFamily: 'Consolas, "Cascadia Mono", monospace',
      fontSize: 14,
      scrollback: 2000,
      theme: {
        background: "#111827",
        foreground: "#e5e7eb",
        cursor: "#f9fafb",
      },
    });
    const fit = new FitAddon();
    terminal.loadAddon(fit);
    terminal.open(host);
    instance = {
      host,
      status,
      terminal,
      fit,
      socket: null,
      sessionId: null,
      token: null,
      active: false,
      retryTimer: null,
      retryDelay: 500,
      disposed: false,
      resizeObserver: null,
      inputDisposable: terminal.onData((value) => {
        if (instance.socket && instance.socket.readyState === WebSocket.OPEN) {
          instance.socket.send(JSON.stringify({ type: "input", data: value }));
        }
      }),
    };
    instance.resizeObserver = new ResizeObserver(() => {
      if (!instance.active) return;
      fit.fit();
      sendResize(instance);
    });
    instance.resizeObserver.observe(host);
    instances.set(parentElement, instance);
  }

  updateInstance(instance, data || {});
  return () => dispose(instance);
}
