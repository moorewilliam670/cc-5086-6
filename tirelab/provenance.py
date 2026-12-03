"""结果来源说明与“赛道试车台”原值回查。

每次断言报告与界面 API 都附带 provenance：
- 模型版本与参数台账（params.PARAM_LEDGER 的原值）；
- git 提交/工作区状态；
- 关键文件 SHA-256（代码、参考输入、预期值、快照）；
- reference/original_values_snapshot.json 冻结的建项原值，
  试车台可用它核对“本次编辑使用的原值”是否被改动并重放。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, params as P

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REFERENCE_DIR = PROJECT_ROOT / "reference"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
SNAPSHOT_PATH = REFERENCE_DIR / "original_values_snapshot.json"

TRACKED_FILES = [
    "main.py",
    "tirelab/__init__.py",
    "tirelab/params.py",
    "tirelab/thermal.py",
    "tirelab/tires.py",
    "tirelab/track.py",
    "tirelab/scenarios.py",
    "tirelab/runner.py",
    "tirelab/advisor.py",
    "tirelab/mission.py",
    "tirelab/reference.py",
    "tirelab/fleet.py",
    "tirelab/fleet_lab.py",
    "tirelab/checks.py",
    "tirelab/provenance.py",
    "tirelab/session.py",
    "tirelab/server.py",
    "web/index.html",
    "web/app.js",
    "web/styles.css",
    "reference/reference_input.json",
    "reference/expected_temps.json",
]


def sha256_file(path: str | Path) -> str | None:
    p = Path(path)
    if not p.exists() or not p.is_file():
        return None
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def git_info() -> dict:
    def run(args: list[str]) -> str | None:
        try:
            out = subprocess.run(
                ["git", "-C", str(PROJECT_ROOT), *args],
                capture_output=True, text=True, timeout=5, check=False,
            )
            return out.stdout.strip() if out.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None

    commit = run(["rev-parse", "HEAD"])
    subject = run(["log", "-1", "--format=%s"])
    dirty = run(["status", "--porcelain"])
    return {
        "commit": commit,
        "commit_short": (commit[:12] if commit else None),
        "commit_subject": subject,
        "working_tree_dirty": bool(dirty),
        "uncommitted_entries": len(dirty.splitlines()) if dirty else 0,
    }


def file_hashes() -> dict[str, str | None]:
    return {rel: sha256_file(PROJECT_ROOT / rel) for rel in TRACKED_FILES}


def ledger_snapshot() -> list[dict]:
    return [dict(item) for item in P.PARAM_LEDGER]


def build_provenance() -> dict:
    return {
        "project": "TireTempWindowLab 轮胎温窗项目",
        "package_version": __version__,
        "model_version": P.MODEL_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": _python_version(),
        "entry_point": "python3 main.py （独立图形入口，启动本地 Web 图形界面）",
        "git": git_info(),
        "parameter_ledger": ledger_snapshot(),
        "file_sha256": file_hashes(),
        "sources": [
            {"name": "任务规格", "kind": "user-request",
             "detail": "冷热交替测试圈、双节点储热、唯一冷胎、断言与试车台回查等全部需求"},
            {"name": "tirelab/params.py 参数台账", "kind": "code",
             "detail": "全部物理常量与策略阈值的原值、单位与工程出处"},
            {"name": "reference/reference_input.json", "kind": "reference-data",
             "detail": "冷热交替测试圈参考输入（赛段/控制/测温点）"},
            {"name": "reference/expected_temps.json", "kind": "reference-output",
             "detail": "由合并稳态段精确积分独立计算的四轮入弯温度预期值"},
            {"name": "reference/original_values_snapshot.json", "kind": "snapshot",
             "detail": "建项编辑时冻结的原值台账与文件哈希，供试车台回查"},
        ],
    }


def _python_version() -> str:
    import sys
    return sys.version.split()[0]


def load_snapshot() -> dict | None:
    if SNAPSHOT_PATH.exists():
        try:
            return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
    return None


def verify_snapshot() -> dict:
    """回查当前原值与建项快照是否一致（试车台“回查本次编辑使用的原值”）。"""
    snap = load_snapshot()
    if snap is None:
        return {"snapshot_present": False, "ok": False,
                "message": "快照不存在，请运行 python3 main.py freeze 生成"}
    current_ledger = {item["key"]: item["value"] for item in P.PARAM_LEDGER}
    snap_ledger = {item["key"]: item["value"] for item in snap.get("parameter_ledger", [])}
    ledger_mismatches = []
    for key, val in snap_ledger.items():
        if key not in current_ledger or current_ledger[key] != val:
            ledger_mismatches.append({
                "key": key, "snapshot_value": val,
                "current_value": current_ledger.get(key),
            })
    hash_checks = []
    for rel, old_hash in snap.get("file_sha256", {}).items():
        new_hash = sha256_file(PROJECT_ROOT / rel)
        hash_checks.append({"file": rel, "snapshot_sha256": old_hash,
                            "current_sha256": new_hash, "match": old_hash == new_hash})
    changed = [h["file"] for h in hash_checks if not h["match"]]
    ok = not ledger_mismatches and not changed
    return {
        "snapshot_present": True,
        "ok": ok,
        "snapshot_created_at": snap.get("created_at_utc"),
        "snapshot_git_commit": snap.get("git", {}).get("commit"),
        "ledger_mismatches": ledger_mismatches,
        "changed_files": changed,
        "hash_checks": hash_checks,
        "message": ("原值台账与建项快照完全一致，可按原值重放练习场景"
                    if ok else f"台账差异 {len(ledger_mismatches)} 项，变动文件 {len(changed)} 个；"
                               "如为有意改值请重新 freeze"),
    }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
