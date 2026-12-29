"""phone_bridge — talk to the Mac's JARVIS from your phone over a URL.

Runs a tiny local web server on the Mac. On the same Wi-Fi, open the printed
URL on your phone: a mobile page lets you speak (phone keyboard dictation, or a
mic button where the browser supports it) or type. Each command is injected into
the SAME live session as talking on the Mac — full tool access, actions run on
the Mac — and JARVIS's reply is shown and spoken back on the phone.

Security: a token (config "phone_token", auto-created) is required, embedded in
the URL, so only someone with the link can drive your Mac.
"""
import json
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_BASE = Path(__file__).resolve().parent.parent
_CFG  = _BASE / "config" / "api_keys.json"

_app     = None            # JarvisLive, set by main.py
_token   = ""
_port    = 8765
_server  = None
_started = False

# single pending phone request → next assistant turn is its reply
_pending   = {"active": False}
_reply_evt = threading.Event()
_reply_box = {"text": ""}


def set_app(jarvis) -> None:
    global _app
    _app = jarvis
    # The server usually starts BEFORE the app exists, so push the URL to the HUD
    # here too (once both are ready) — otherwise the 📱 PHONE QR stays empty.
    try:
        if _server is not None and jarvis is not None and getattr(jarvis, "ui", None) \
                and hasattr(jarvis.ui, "set_phone_url"):
            jarvis.ui.set_phone_url(phone_url())
    except Exception:
        pass


def _cfg() -> dict:
    try:
        return json.loads(_CFG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_token(tok: str) -> None:
    try:
        d = _cfg()
        d["phone_token"] = tok
        _CFG.write_text(json.dumps(d, indent=2), encoding="utf-8")
    except Exception:
        pass


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def on_turn_output(text: str) -> None:
    """main.py calls this after each assistant turn — fulfils a waiting phone req."""
    if _pending["active"] and not _reply_evt.is_set():
        _reply_box["text"] = text or ""
        _reply_evt.set()


def _run_command(text: str) -> str:
    """Inject the phone command into the live session (Mac tools) and wait for
    the reply. Falls back to the offline/cloud brain if the session is down."""
    text = (text or "").strip()
    if not text:
        return "Say something, sir."
    app = _app
    if app is not None and getattr(app, "session", None) is not None:
        _reply_evt.clear()
        _reply_box["text"] = ""
        _pending["active"] = True
        try:
            app._on_text_command(text)
            got = _reply_evt.wait(timeout=90)
        finally:
            _pending["active"] = False
        return _reply_box["text"] if got else "Done (no spoken reply captured)."
    # offline: local/cloud reply, no Mac tools
    try:
        from actions.telegram_bridge import _generate_reply
        return _generate_reply(text)
    except Exception:
        return "JARVIS isn't connected right now, sir."


_PAGE = """<!doctype html><html lang=en><head>
<meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1,maximum-scale=1">
<title>J.A.R.V.I.S — Remote</title>
<style>
 :root{--bg:#04080f;--pri:#00e5ff;--dim:#00a8cc;--panel:#081923;--bd:#214653;--txt:#c4dde6}
 *{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
 body{margin:0;background:var(--bg);color:var(--txt);font-family:-apple-system,system-ui,'Courier New',monospace;
      height:100dvh;display:flex;flex-direction:column}
 header{padding:14px 16px;border-bottom:1px solid var(--bd);color:var(--pri);font-weight:700;letter-spacing:2px}
 header small{display:block;color:var(--dim);font-weight:400;letter-spacing:1px;font-size:11px;margin-top:3px}
 #log{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:10px}
 .msg{max-width:85%;padding:9px 12px;border-radius:12px;line-height:1.4;font-size:15px;white-space:pre-wrap;word-wrap:break-word}
 .you{align-self:flex-end;background:#0d2b38;border:1px solid var(--bd)}
 .ai{align-self:flex-start;background:var(--panel);border:1px solid var(--bd);color:#dff2f8}
 .sys{align-self:center;color:var(--dim);font-size:12px}
 form{display:flex;gap:8px;padding:12px;border-top:1px solid var(--bd);background:#061420}
 input{flex:1;background:#000d14;color:#fff;border:1px solid var(--bd);border-radius:10px;padding:12px;font-size:16px}
 input:focus{outline:none;border-color:var(--pri)}
 button{border:none;border-radius:10px;font-size:16px;font-weight:700;padding:0 16px;color:#04080f;background:var(--pri)}
 button:active{opacity:.7}
 #mic{background:var(--dim);color:#fff;min-width:54px}
 #mic.on{background:#ff315b;color:#fff}
 .hide{display:none}
</style></head><body>
<header>⬡ J.A.R.V.I.S — REMOTE<small>speak or type — it runs on your Mac</small></header>
<div id=log></div>
<form id=f>
 <button type=button id=mic title="hold to talk">🎙</button>
 <input id=t placeholder="Speak (keyboard 🎤) or type a command…" autocomplete=off>
 <button type=submit>▸</button>
</form>
<script>
const TOKEN=new URLSearchParams(location.search).get('t')||'';
const log=document.getElementById('log'),inp=document.getElementById('t'),f=document.getElementById('f'),mic=document.getElementById('mic');
function add(cls,txt){const d=document.createElement('div');d.className='msg '+cls;d.textContent=txt;log.appendChild(d);log.scrollTop=log.scrollHeight;return d;}
function speak(t){try{const u=new SpeechSynthesisUtterance(t);u.rate=1.0;speechSynthesis.speak(u);}catch(e){}}
add('sys','Connected. At your service, sir.');
async function send(text){
  text=(text||'').trim(); if(!text)return;
  add('you',text); inp.value='';
  const w=add('ai','…');
  try{
    const r=await fetch('/api/command',{method:'POST',headers:{'Content-Type':'application/json','X-Token':TOKEN},body:JSON.stringify({text})});
    const j=await r.json();
    if(r.ok){w.textContent=j.reply||'(done)';speak(j.reply||'');}
    else{w.textContent='⚠ '+(j.error||('error '+r.status));}
  }catch(e){w.textContent='⚠ cannot reach the Mac ('+e+')';}
}
f.addEventListener('submit',e=>{e.preventDefault();send(inp.value);});
// optional live speech recognition (where the browser supports it + secure ctx)
const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
if(SR){let rec=new SR();rec.lang=navigator.language||'en-US';rec.interimResults=false;rec.continuous=false;
 let listening=false;
 rec.onresult=e=>{const t=e.results[0][0].transcript;inp.value=t;send(t);};
 rec.onend=()=>{listening=false;mic.classList.remove('on');};
 rec.onerror=()=>{listening=false;mic.classList.remove('on');};
 mic.addEventListener('click',()=>{if(listening){rec.stop();return;}try{rec.start();listening=true;mic.classList.add('on');}catch(e){}});
}else{mic.classList.add('hide');inp.placeholder='Tap 🎤 on your keyboard to speak, or type…';}
</script></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):            # silence default stderr logging
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        qtok = ""
        if "?" in self.path:
            from urllib.parse import parse_qs
            qtok = (parse_qs(self.path.split("?", 1)[1]).get("t", [""])[0])
        if path in ("/", "/index.html"):
            if qtok != _token:
                self._send(401, "<h3>Unauthorized — open the exact link from the Mac.</h3>",
                           "text/html; charset=utf-8")
                return
            self._send(200, _PAGE, "text/html; charset=utf-8")
        elif path == "/api/health":
            self._send(200, json.dumps({"ok": True}))
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/api/command":
            self._send(404, json.dumps({"error": "not found"}))
            return
        if self.headers.get("X-Token", "") != _token:
            self._send(401, json.dumps({"error": "unauthorized"}))
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            self._send(400, json.dumps({"error": "bad request"}))
            return
        text = str(body.get("text", "")).strip()
        if not text:
            self._send(400, json.dumps({"error": "empty command"}))
            return
        print(f"[PhoneBridge] 📱 {text[:80]}")
        reply = _run_command(text)
        self._send(200, json.dumps({"reply": reply}))


def start_phone_bridge() -> None:
    """Start the local phone web server (once). Prints the URL to open on the phone."""
    global _server, _started, _token, _port
    if _started:
        return
    cfg = _cfg()
    _token = str(cfg.get("phone_token", "")).strip()
    if not _token:
        _token = secrets.token_urlsafe(8)
        _save_token(_token)
    try:
        _port = int(cfg.get("phone_port", 8765))
    except Exception:
        _port = 8765

    def serve():
        global _server
        for port in range(_port, _port + 10):     # find a free port
            try:
                _server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
                break
            except OSError:
                continue
        if _server is None:
            print("[PhoneBridge] ⚠️ could not bind a port — phone bridge off.")
            return
        ip = _lan_ip()
        url = f"http://{ip}:{_server.server_address[1]}/?t={_token}"
        print("\n[PhoneBridge] 📱 Talk to JARVIS from your phone (same Wi-Fi):")
        print(f"[PhoneBridge]    {url}\n")
        try:
            if _app is not None and getattr(_app, "ui", None):
                _app.ui.write_log("SYS: Phone link ready — tap 📱 PHONE to scan the QR.")
                if hasattr(_app.ui, "set_phone_url"):
                    _app.ui.set_phone_url(url)
        except Exception:
            pass
        try:
            _server.serve_forever()
        except Exception as e:
            print(f"[PhoneBridge] stopped: {e}")

    threading.Thread(target=serve, daemon=True).start()
    _started = True


def phone_url() -> str:
    """Current phone URL (for showing in the UI), or '' if not started."""
    if _server is None or not _token:
        return ""
    return f"http://{_lan_ip()}:{_server.server_address[1]}/?t={_token}"
