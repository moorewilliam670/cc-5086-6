"""本地图形入口的 HTTP 服务（Python 标准库，无第三方依赖）。

路由：
    GET  /                          web/index.html
    GET  /app.js /styles.css       前端资源
    GET  /api/meta                 场景目录 + 模型/版本信息
    GET  /api/state                当前会话聚合快照（前端轮询）
    POST /api/session/load          加载场景 {scenario_id}
    POST /api/session/control       播放/暂停/重置/节奏/冷却/停站/切换胎组
    POST /api/session/advance       推进仿真 {seconds}
    POST /api/check                运行全部可执行断言并写报告
    GET  /api/report               读取最近一次断言报告
    GET  /api/bench                赛道试车台：参数台账 + 快照回查 + 来源哈希
    POST /api/bench/replay         用冻结参考输入的原值独立重放预期温度
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import __version__, params as P
from . import provenance as Prov
from .checks import run_all_checks
from .reference import (EXPECTED_PATH, REFERENCE_INPUT_PATH, compute_expected,
                        load_expected, load_reference_input)
from .scenarios import list_scenarios
from .session import SESSION

WEB_DIR = Prov.PROJECT_ROOT / "web"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


class _Handler(BaseHTTPRequestHandler):
    server_version = f"TireTempWindowLab/{__version__}"

    # 静默常规访问日志（需要时可打开）
    def log_message(self, fmt, *args):  # noqa: A003
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    # ------------------------------------------------------------ 工具
    def _send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._send_json({"error": f"资源不存在: {path.name}"}, 404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    # ------------------------------------------------------------ GET
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route = parsed.path
        try:
            if route in ("/", "/index.html"):
                self._send_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            elif route == "/app.js":
                self._send_file(WEB_DIR / "app.js",
                                "application/javascript; charset=utf-8")
            elif route == "/styles.css":
                self._send_file(WEB_DIR / "styles.css", "text/css; charset=utf-8")
            elif route == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            elif route == "/api/meta":
                self._send_json(self._meta())
            elif route == "/api/state":
                self._send_json(SESSION.snapshot())
            elif route == "/api/report":
                if Prov.OUTPUTS_DIR.joinpath("check_report.json").exists():
                    self._send_json(json.loads(
                        (Prov.OUTPUTS_DIR / "check_report.json").read_text("utf-8")))
                else:
                    self._send_json({"present": False,
                                     "message": "尚无报告，调用 POST /api/check 或运行 python3 main.py check"})
            elif route == "/api/bench":
                self._send_json(self._bench())
            else:
                self._send_json({"error": "未知路由", "route": route}, 404)
        except Exception as exc:  # 任何后端异常都以 JSON 返回，便于前端展示
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    # ------------------------------------------------------------ POST
    def do_POST(self) -> None:  # noqa: N802
        route = urlparse(self.path).path
        body = self._read_json_body()
        try:
            if route == "/api/session/load":
                scenario_id = body.get("scenario_id", "main_lap")
                snap = SESSION.load(scenario_id, controls=body.get("controls"))
                self._send_json({"ok": True, "state": snap})
            elif route == "/api/session/control":
                self._handle_control(body)
            elif route == "/api/session/advance":
                seconds = float(body.get("seconds", 1.0))
                seconds = max(0.0, min(600.0, seconds))
                self._send_json({"ok": True, "state": SESSION.advance(seconds)})
            elif route == "/api/check":
                report = run_all_checks(write_report=True)
                self._send_json({"ok": report["summary"]["all_passed"],
                                "report": report})
            elif route == "/api/bench/replay":
                self._send_json(self._bench_replay())
            else:
                self._send_json({"error": "未知路由", "route": route}, 404)
        except Exception as exc:
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    # ------------------------------------------------------------ 业务聚合
    def _handle_control(self, body: dict) -> None:
        action = body.get("action", "")
        if action == "play":
            SESSION.play()
        elif action == "pause":
            SESSION.pause()
        elif action == "reset":
            SESSION.reset()
        elif action == "set_pace":
            SESSION.set_pace(float(body.get("pace", 1.0)))
        elif action == "add_cooling":
            SESSION.add_cooling(float(body.get("seconds", 15.0)))
        elif action == "decide_pit":
            SESSION.decide_pit(str(body.get("pit_action", "stay")))
        elif action == "set_active_pack":
            SESSION.set_active_pack(str(body.get("pack_id", "")))
        elif action == "step":
            SESSION.pause()
            SESSION.advance(float(body.get("seconds", 1.0)))
        else:
            self._send_json({"error": f"未知控制动作: {action}"}, 400)
            return
        self._send_json({"ok": True, "state": SESSION.snapshot()})

    @staticmethod
    def _meta() -> dict:
        return {
            "project": "TireTempWindowLab 轮胎温窗项目",
            "package_version": __version__,
            "model_version": P.MODEL_VERSION,
            "entry": "python3 main.py",
            "scenarios": list_scenarios(),
            "windows": {"tread": [P.TREAD_WINDOW_LO, P.TREAD_WINDOW_HI],
                        "core": [P.CORE_WINDOW_LO, P.CORE_WINDOW_HI]},
            "cold_sets_available": P.COLD_SETS_AVAILABLE,
            "tolerance_c": P.REFERENCE_TOL_C,
            "ledger_count": len(P.PARAM_LEDGER),
            "routes": ["/api/meta", "/api/state", "/api/session/load",
                       "/api/session/control", "/api/session/advance",
                       "/api/check", "/api/report", "/api/bench",
                       "/api/bench/replay"],
        }

    @staticmethod
    def _bench() -> dict:
        prov = Prov.build_provenance()
        return {
            "ledger": P.PARAM_LEDGER,
            "snapshot_verify": Prov.verify_snapshot(),
            "git": prov["git"],
            "file_sha256": prov["file_sha256"],
            "reference_input_sha256": Prov.sha256_file(REFERENCE_INPUT_PATH),
            "expected_temps_sha256": Prov.sha256_file(EXPECTED_PATH),
            "snapshot_path": str(Prov.SNAPSHOT_PATH),
            "reference_dir": str(Prov.REFERENCE_DIR),
            "sources": prov["sources"],
        }

    @staticmethod
    def _bench_replay() -> dict:
        """用冻结的参考输入原值重新跑独立精确积分，并与冻结预期逐值比对。"""
        if not REFERENCE_INPUT_PATH.exists():
            return {"ok": False, "message": "参考输入不存在，请先 python3 main.py freeze"}
        doc = load_reference_input()
        fresh = compute_expected(doc)
        frozen = load_expected() if EXPECTED_PATH.exists() else None
        max_dt = None
        if frozen is not None:
            fmap = {(r["corner"], w): r["wheels"][w]
                    for r in frozen["readings"] for w in ("FL", "FR", "RL", "RR")}
            nmap = {(r["corner"], w): r["wheels"][w]
                    for r in fresh["readings"] for w in ("FL", "FR", "RL", "RR")}
            max_dt = max(abs(nmap[k][tk] - fmap[k][tk])
                         for k in fmap for tk in ("t_t", "t_c"))
        return {"ok": True, "max_temp_diff_vs_frozen_c": max_dt,
                "replayed": {"input_version": doc.get("input_version"),
                             "segments": len(doc["segments"]),
                             "readings": fresh["readings"],
                             "pit_events": fresh["pit_events"]},
                "message": ("重放结果与冻结预期完全一致（浮点级）"
                            if max_dt is not None and max_dt < 1e-6
                            else f"重放与冻结预期最大偏差 {max_dt}°C")}


def build_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> tuple[ThreadingHTTPServer, str]:
    """创建服务器；端口被占用时自动回退到空闲端口。返回 (server, actual_url)。"""
    httpd = None
    actual_port = port
    for candidate in ([port] if port else []) + [0]:
        try:
            httpd = ThreadingHTTPServer((host, candidate), _Handler)
            actual_port = httpd.server_address[1]
            break
        except OSError:
            if candidate == 0:
                raise
            continue
    httpd.daemon_threads = True
    url = f"http://{host}:{actual_port}/"
    return httpd, url


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
          open_browser: bool = True, verbose: bool = False) -> str:
    httpd, url = build_server(host, port)
    httpd.verbose = verbose  # type: ignore[attr-defined]
    print("=" * 70)
    print("  TireTempWindowLab · 轮胎温窗项目 独立图形入口已启动")
    print(f"  图形界面: {url}")
    print("  打开后默认加载「冷热交替测试圈」并自动开始；Ctrl+C 停止服务")
    print("=" * 70)
    if open_browser:
        def _open():
            try:
                import webbrowser
                webbrowser.open(url)
            except Exception:
                pass
        threading.Timer(0.6, _open).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止图形服务。")
    finally:
        httpd.server_close()
    return url
