const DATA = 0x00;
const RESIZE = 0x01;
const NOTICE = 0x02;
const enc = new TextEncoder();

export async function openTerminal(wsUrl, mountEl) {
  const [{ Terminal }, { FitAddon }] = await Promise.all([
    import("https://esm.sh/@xterm/xterm@5"),
    import("https://esm.sh/@xterm/addon-fit@0.10"),
  ]);

  const term = new Terminal({
    cursorBlink: true,
    fontFamily: "monospace",
    fontSize: 14,
    theme: { background: "#000000" },
  });
  const fit = new FitAddon();
  term.loadAddon(fit);
  term.open(mountEl);
  fit.fit();

  const ws = new WebSocket(wsUrl);
  ws.binaryType = "arraybuffer";

  const send = (op, bytes) => {
    const out = new Uint8Array(bytes.length + 1);
    out[0] = op;
    out.set(bytes, 1);
    if (ws.readyState === WebSocket.OPEN) ws.send(out);
  };

  const sendResize = () =>
    send(RESIZE, enc.encode(JSON.stringify({ cols: term.cols, rows: term.rows })));

  ws.onopen = () => {
    sendResize();
    term.focus();
  };

  term.onData((d) => send(DATA, enc.encode(d)));

  ws.onmessage = (e) => {
    const buf = new Uint8Array(e.data);
    const op = buf[0];
    const payload = buf.slice(1);
    if (op === DATA) {
      term.write(payload);
    } else if (op === NOTICE) {
      try {
        const msg = JSON.parse(new TextDecoder().decode(payload));
        if (msg.msg) term.write(`\r\n[${msg.msg}]\r\n`);
      } catch {
        /* ignore malformed notices */
      }
    }
  };

  ws.onclose = () => term.write("\r\n[session ended]\r\n");

  const ro = new ResizeObserver(() => {
    fit.fit();
    sendResize();
  });
  ro.observe(mountEl);

  return { term, ws, dispose: () => ro.disconnect() };
}
