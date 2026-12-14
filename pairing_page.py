"""
pairing_page.py - pairing screens for the Presenter.

* write_page(): a full-screen local HTML page (file://) showing the pairing
  code, "Paired to ...", or "Waiting for settings".
* overlay_script(): JavaScript that puts a small pairing banner over the
  page being presented (used by legacy devices that are still presenting).
"""

import html
import json
import os

PAIR_URL_TEXT = "rrdev.brycelongacre.com/kiosk → Add device"
PAGE_FILE = os.path.abspath("pairing.html")
OVERLAY_ID = "rrkiosk-pair-overlay"

_STYLE = """
html,body{margin:0;height:100%;background:#0f1115;color:#f2f2f2;
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;cursor:none}
.wrap{height:100%;display:flex;flex-direction:column;align-items:center;
  justify-content:center;text-align:center;gap:3vh}
.label{font-size:3.2vh;color:#a8adb7}
.code{font-size:16vh;font-weight:700;letter-spacing:1.2vh;
  font-family:ui-monospace,Menlo,Consolas,monospace}
.url{font-size:4vh}
.small{font-size:2.6vh;color:#a8adb7}
.ok{font-size:7vh;font-weight:600}
"""


def _countdown_js(expires_at):
    return f"""
<script>
(function(){{
  var end = {float(expires_at) * 1000:.0f};
  var el = document.getElementById('countdown');
  function tick(){{
    var s = Math.max(0, Math.round((end - Date.now()) / 1000));
    el.textContent = 'Code expires in ' + Math.floor(s / 60) + ':' +
      ('0' + (s % 60)).slice(-2);
  }}
  tick(); setInterval(tick, 1000);
}})();
</script>"""


def _write(body, extra=""):
    page = (f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<title>Kiosk pairing</title><style>{_STYLE}</style></head>"
            f"<body><div class='wrap'>{body}</div>{extra}</body></html>")
    tmp = PAGE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(page)
    os.replace(tmp, PAGE_FILE)
    return "file://" + PAGE_FILE


def write_code_page(code, expires_at, device_id, message=""):
    """Full-screen pairing code. Returns the file:// URL."""
    body = (
        f"<div class='label'>Pair this display at</div>"
        f"<div class='url'>{html.escape(PAIR_URL_TEXT)}</div>"
        f"<div class='code'>{html.escape(code)}</div>"
        f"<div class='small' id='countdown'></div>"
        f"<div class='small'>Device {html.escape(device_id)}"
        f"{' &middot; ' + html.escape(message) if message else ''}</div>"
    )
    return _write(body, _countdown_js(expires_at))


def write_message_page(title, detail=""):
    """Full-screen status message (e.g. "Waiting for settings")."""
    body = f"<div class='ok'>{html.escape(title)}</div>"
    if detail:
        body += f"<div class='small'>{html.escape(detail)}</div>"
    return _write(body)


def write_paired_page(account_name):
    return write_message_page(f"Paired to {account_name}",
                              "Loading presentation…")


def overlay_script(code, expires_at):
    """
    JS that adds (or updates) a small fixed banner with the pairing code.
    Safe to run repeatedly; values are JSON-encoded.
    """
    return f"""
(function(){{
  var id = {json.dumps(OVERLAY_ID)};
  var code = {json.dumps(code)};
  var url = {json.dumps(PAIR_URL_TEXT)};
  var end = {float(expires_at) * 1000:.0f};
  var el = document.getElementById(id);
  if (!el) {{
    el = document.createElement('div');
    el.id = id;
    el.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;' +
      'background:rgba(15,17,21,.92);color:#f2f2f2;padding:12px 16px;' +
      'border-radius:10px;font:14px system-ui,sans-serif;line-height:1.4;' +
      'box-shadow:0 4px 18px rgba(0,0,0,.4);pointer-events:none';
    (document.body || document.documentElement).appendChild(el);
  }}
  if (window.__rrkioskTimer) clearInterval(window.__rrkioskTimer);
  function draw(){{
    var s = Math.max(0, Math.round((end - Date.now()) / 1000));
    el.innerHTML = '';
    var a = document.createElement('div'); a.textContent = 'Pair at ' + url;
    var b = document.createElement('div');
    b.style.cssText = 'font:700 26px ui-monospace,Consolas,monospace;letter-spacing:2px';
    b.textContent = code;
    var c = document.createElement('div'); c.style.opacity = '.7';
    c.textContent = 'Expires in ' + Math.floor(s / 60) + ':' + ('0' + (s % 60)).slice(-2);
    el.appendChild(a); el.appendChild(b); el.appendChild(c);
  }}
  draw(); window.__rrkioskTimer = setInterval(draw, 1000);
}})();
"""


def overlay_present_script():
    return f"return !!document.getElementById({json.dumps(OVERLAY_ID)});"


def remove_overlay_script():
    return f"""
(function(){{
  var el = document.getElementById({json.dumps(OVERLAY_ID)});
  if (el) el.remove();
  if (window.__rrkioskTimer) clearInterval(window.__rrkioskTimer);
}})();
"""
