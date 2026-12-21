"""Generate an offline snapshot or reuse the local Codex dashboard."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import webbrowser

# Isolated Python (-I) omits the script folder. Import only the bundled collector.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from collector import Collector, quota

TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "dashboard.html"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ADDRESS = ("127.0.0.1", 42501)
ORIGIN = "http://%s:%d" % ADDRESS
URL = ORIGIN + "/"
PROTOCOL = "codex-usage-cn-v1"


def account_quota():
    """Ask the installed Codex CLI only for the account rate-limit snapshot."""
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()/"AppData/Local")) / "OpenAI/Codex/bin"
    try:
        cli = max(base.glob("*/codex.exe"), key=lambda x: x.stat().st_mtime_ns)
        proc = subprocess.Popen([str(cli), "app-server", "--stdio"], cwd=str(Path.home()),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=NO_WINDOW)
    except (ValueError, OSError):
        return None
    def send(obj):
        proc.stdin.write((json.dumps(obj)+"\n").encode())
        proc.stdin.flush()
    timer = threading.Timer(10, proc.kill)
    timer.daemon = True
    timer.start()
    try:
        send({"method":"initialize","id":1,"params":{
            "clientInfo":{"name":"usage_viewer","title":"Usage Viewer","version":"1.0"}}})
        for line in proc.stdout:
            item = json.loads(line)
            if item.get("id") == 1:
                if item.get("error"):
                    break
                send({"method":"initialized","params":{}})
                send({"method":"account/rateLimits/read","id":2,"params":{}})
            elif item.get("id") == 2:
                result = item.get("result") or {}
                limits = (result.get("rateLimitsByLimitId") or {}).get("codex") or result.get("rateLimits")
                return quota(limits, time.time(), "account")
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    finally:
        timer.cancel()
        try:
            proc.stdin.close()
            proc.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait()
        proc.stdout.close()
    return None


def bounds(options, today):
    end = options.end or today
    return options.start or end - timedelta(days=options.days - 1), end


def summary(data, path, url=None):
    first, last = data["range"]
    rows = [r for r in data["rows"] if first <= r[0] <= last]
    current = data["quota"]
    if current:
        now = time.time()
        windows = [dict(w, reset_local=datetime.fromtimestamp(w["reset"]).isoformat(timespec="minutes")
                        if w["reset"] else None) for w in current["windows"]
                   if w["reset"] is None or w["reset"] > now]
        current = dict(current, windows=windows) if windows else None
    return dict(file=str(path), url=url, start=first, end=last, tokens=sum(x[4] for x in rows),
                cached=sum(x[6] for x in rows), outputs=sum(x[8] for x in rows),
                covered=sum(x[11] for x in rows), standard_usd=round(sum(x[10] for x in rows), 2),
                sessions=len(set(r[2] for r in rows)), quota=current, checks=data["checks"])


def render(data, endpoint=""):
    payload = json.dumps(dict(data, endpoint=endpoint), ensure_ascii=False,
                         allow_nan=False, separators=(",", ":")).replace("<", r"\u003c").replace(">", r"\u003e")
    return TEMPLATE.read_text(encoding="utf-8").replace("__REPORT_JSON__", payload)


class Dashboard:
    def __init__(self, options):
        self.options = options
        self.collector = Collector(options.home)
        self.fresh = self.report = None
        self.last_check = self.last_scan = -1000
        self.lock = threading.Lock()

    def get(self, force=False, view=None):
        with self.lock:
            if view:
                apply_view(self.options, view)
                self.report = None
            tick = time.monotonic()
            if self.report and tick - self.last_scan < (3 if force else 20):
                return self.report
            if self.options.account and tick - self.last_check >= (60 if force else 300):
                self.last_check = tick
                self.fresh = account_quota()
            data = self.collector.report(self.fresh)
            data["range"] = [x.isoformat() for x in bounds(self.options, date.fromisoformat(data["today"]))]
            data["fixed"] = bool(self.options.start or self.options.end)
            self.last_scan = time.monotonic()
            self.report = data
            return data


def profile(options):
    # Match sources without sending paths or account details to an occupied port.
    path = os.path.normcase(str(options.home.resolve()))
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:24] + ("-account" if options.account else "-local")


def apply_view(options, view):
    days = int(view["days"])
    start = date.fromisoformat(view["start"]) if view.get("start") else None
    end = date.fromisoformat(view["end"]) if view.get("end") else None
    last = end or date.today()
    if not 1 <= days <= 3660 or (start and not 0 <= (last-start).days <= 3659):
        raise ValueError("Invalid range")
    options.days, options.start, options.end = days, start, end


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def handler_for(board):
    endpoint = "/data"
    source = profile(board.options)

    class Handler(BaseHTTPRequestHandler):
        timeout = 12

        def log_message(self, *args):
            pass

        def allowed(self):
            if self.headers.get("Host") != ORIGIN[7:]:
                return False
            if self.headers.get("Origin", ORIGIN) != ORIGIN:
                return False
            # Allow explicit top-level visits, never a cross-origin embedded data read.
            if self.path == "/" and self.headers.get("Sec-Fetch-Dest") == "document":
                return True
            return self.headers.get("Sec-Fetch-Site","none") in ("none","same-origin")

        def do_GET(self):
            try:
                if not self.allowed():
                    return self.send_error(403)
                if self.path == "/":
                    return self.reply(render(board.get(), endpoint), "text/html")
                if self.path == "/health":
                    return self.reply(json.dumps({"service":PROTOCOL,"profile":source,"pid":os.getpid()}))
                if self.path in (endpoint, endpoint+"?force"):
                    return self.reply(json.dumps(board.get(self.path.endswith("?force")), allow_nan=False))
                if self.path == "/favicon.ico":
                    self.send_response(204)
                    return self.end_headers()
                self.send_error(404)
            except (OSError, ValueError):
                return

        def do_POST(self):
            # Launcher commands never come from a web page and accept no file paths.
            if (not self.allowed() or "Origin" in self.headers or "Sec-Fetch-Mode" in self.headers
                    or self.headers.get("X-Codex-Usage") != PROTOCOL):
                return self.send_error(403)
            if self.path == "/stop":
                self.reply('{"stopped":true}')
                return self.server.shutdown()
            if self.path != "/view":
                return self.send_error(404)
            try:
                n = int(self.headers.get("Content-Length","0"))
                if not 0 < n <= 256:
                    return self.send_error(400)
                view = json.loads(self.rfile.read(n))
                if not isinstance(view, dict) or "days" not in view:
                    return self.send_error(400)
                self.reply(json.dumps(board.get(force=True,view=view),allow_nan=False))
            except (TypeError,ValueError,OverflowError):
                self.send_error(400)

        def reply(self, body, mime="application/json"):
            buf = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", mime+"; charset=utf-8")
            self.send_header("Content-Length", str(len(buf)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("X-Frame-Options","DENY")
            self.end_headers()
            self.wfile.write(buf)
    return Handler


def existing(options):
    def call(method, route, body=None):
        conn = HTTPConnection(*ADDRESS, timeout=35 if route == "/view" else 4)
        try:
            conn.request(method,route,body,{"X-Codex-Usage":PROTOCOL})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError("unexpected response")
            return json.loads(response.read(4096 if route=="/health" else None))
        finally:
            conn.close()

    status = call("GET","/health")
    if not isinstance(status,dict) or status.get("service") != PROTOCOL:
        raise ValueError("unexpected service")
    if options.stop:
        return call("POST","/stop","")
    if status.get("profile") != profile(options):
        raise ValueError("different log source or mode")
    window = {k:getattr(options,k) for k in ("days","start","end")}
    return call("POST","/view",json.dumps(window,default=str))


def snapshot(data, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(data), encoding="utf-8")


def watch(options, board, path):
    try:
        server = LocalServer(ADDRESS,handler_for(board))
    except OSError:
        try:
            data = existing(options)
        except (OSError, HTTPException, ValueError):
            data = board.get()
            snapshot(data,path)
            print(json.dumps(dict(summary(data,path),error="固定端口不可用或已由其他数据源占用，已生成离线快照。")),flush=True)
            return
        snapshot(data,path)
        print(json.dumps(dict(summary(data,path,URL),reused=True)),flush=True)
        return
    with server:
        data = board.get()
        snapshot(data,path)
        print(json.dumps(dict(summary(data,path,URL),reused=False)),flush=True)
        if options.open:
            sys.stdout.close()
        server.serve_forever()


def launch():
    # Return the link promptly while a hidden child serves only this page.
    interpreter = Path(sys.executable)
    if interpreter.name.lower() == "pythonw.exe":
        interpreter = interpreter.with_name("python.exe")
    child = subprocess.Popen([str(interpreter), "-I", "-B", str(Path(__file__).resolve()),
                              *sys.argv[1:], "--watch"], creationflags=NO_WINDOW,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    line = child.stdout.readline()
    child.stdout.close()
    if not line:
        raise SystemExit("无法启动本地看板。请去掉 --open 重试，生成离线报告。")
    metadata = json.loads(line)
    target = metadata["url"] or Path(metadata["file"]).as_uri()
    try:
        if os.name == "nt":
            os.startfile(target)
            ok = True
        else:
            ok = webbrowser.open(target)
    except OSError:
        ok = False
    metadata["browser_requested"] = ok
    if sys.stdout is not None:
        print(json.dumps(metadata,ensure_ascii=False))


def main():
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home",type=Path,default=Path(os.environ.get("CODEX_HOME") or Path.home()/".codex"))
    p.add_argument("--output",type=Path,default=Path.home()/".codex-usage-cn"/"index.html")
    p.add_argument("--days",type=int,default=7)
    p.add_argument("--start",type=date.fromisoformat)
    p.add_argument("--end",type=date.fromisoformat)
    p.add_argument("--account",action="store_true",help="Query installed Windows Codex for quota")
    p.add_argument("--open",action="store_true",help="Open refreshing view in default browser")
    p.add_argument("--watch",action="store_true",help="Run local view in foreground")
    p.add_argument("--stop",action="store_true",help="Stop the local usage dashboard")
    args = p.parse_args()
    if args.stop:
        try:
            print(json.dumps(existing(args)))
        except (OSError, HTTPException, ValueError):
            raise SystemExit("未发现可停止的用量看板。")
        return
    if not 1 <= args.days <= 3660:
        p.error("--days must be between 1 and 3660")
    start, end = bounds(args, date.today())
    if end < start or (end-start).days > 3659:
        p.error("Invalid date range (limit 3660 days)")
    if args.output.suffix.lower() != ".html":
        p.error("Expected an .html output path")
    if args.open and not args.watch:
        return launch()
    board = Dashboard(args)
    path = args.output.resolve()
    if args.watch:
        watch(args, board, path)
    else:
        data = board.get()
        snapshot(data,path)
        print(json.dumps(summary(data,path),ensure_ascii=False))


if __name__ == "__main__":
    main()
