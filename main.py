#!/usr/bin/env python3
"""TireTempWindowLab 轮胎温窗项目 · 独立图形入口。

直接运行（无参数）即启动本地图形界面并打开浏览器：

    python3 main.py                 # 启动图形入口（默认 127.0.0.1:8765）
    python3 main.py --no-browser    # 只启动服务，不自动开浏览器
    python3 main.py --port 9000

命令行工具：

    python3 main.py freeze          # 冻结参考输入/预期值/原值快照到 reference/
    python3 main.py check           # 运行全部可执行断言，写 outputs/check_report.json
    python3 main.py bench           # 打印参数台账与快照回查结果
    python3 main.py demo            # 无头跑完冷热交替测试圈，打印四轮入弯温度
"""

from __future__ import annotations

import argparse
import sys

from tirelab import __version__
from tirelab.checks import format_console, run_all_checks
from tirelab.provenance import verify_snapshot
from tirelab.reference import freeze_reference


def cmd_freeze(_args) -> int:
    summary = freeze_reference()
    print("参考值已冻结：")
    for key, path in summary.items():
        print(f"  {key}: {path}")
    verify = verify_snapshot()
    print(f"原值快照校验: ok={verify['ok']} — {verify['message']}")
    return 0 if verify["ok"] else 1


def cmd_check(_args) -> int:
    # 若参考文件尚未冻结，先自动冻结，保证断言可独立运行
    from tirelab.reference import EXPECTED_PATH, REFERENCE_INPUT_PATH
    if not REFERENCE_INPUT_PATH.exists() or not EXPECTED_PATH.exists():
        print("未发现 reference/ 参考文件，先执行 freeze ...")
        freeze_reference()
    report = run_all_checks(write_report=True)
    print(format_console(report))
    return 0 if report["summary"]["all_passed"] else 1


def cmd_bench(_args) -> int:
    from tirelab import params as P
    print(f"TireTempWindowLab v{__version__} · 模型 {P.MODEL_VERSION}")
    print(f"{'key':32s} {'value':>14s}  {'unit':<10s} meaning")
    print("-" * 96)
    for item in P.PARAM_LEDGER:
        print(f"{item['key']:32s} {str(item['value']):>14s} "
              f"{str(item.get('unit', '')):<10s} {item['meaning']}")
    verify = verify_snapshot()
    print("\n赛道试车台 · 原值回查：")
    print(f"  snapshot_present={verify.get('snapshot_present')}  ok={verify.get('ok')}")
    print(f"  {verify.get('message')}")
    if verify.get("ledger_mismatches"):
        for m in verify["ledger_mismatches"][:20]:
            print(f"  台账差异 {m['key']}: 快照={m['snapshot_value']} 当前={m['current_value']}")
    if verify.get("changed_files"):
        print(f"  变动文件: {', '.join(verify['changed_files'])}")
    return 0 if verify.get("ok") else 1


def cmd_demo(_args) -> int:
    from tirelab.runner import execute_doc
    from tirelab.track import build_main_lap
    from tirelab.mission import evaluate_mission
    doc = build_main_lap()
    res = execute_doc(doc, controls={"pit_action": doc["controls_default"]["pit_action"]})
    print("冷热交替测试圈 · 无头演示（默认策略：PIT 换唯一冷胎）")
    print(f"总时长 {res['time_s']:.0f} s；能量残差最大值 "
          f"{res['energy_residual_max_j']:.2e} J；冷胎剩余 {res['cold_sets_left']} 套")
    print(f"\n{'入弯点':<7s} {'轮':<3s} {'胎面°C':>8s} {'胎芯°C':>8s} {'μ':>7s} {'状态':<5s}")
    for rd in res["readings"]:
        for w in ("FL", "FR", "RL", "RR"):
            v = rd["wheels"][w]
            print(f"{rd['corner']:<7s} {w:<3s} {v['t_t']:8.1f} {v['t_c']:8.1f} "
                  f"{v['mu']:7.3f} {v['status']:<5s}")
    mission = evaluate_mission(res["readings"], 1.0, "done")
    print(f"\n局内目标：得分 {mission['score']} {mission['grade']}；"
          f"进度 {mission['progress']}；全温窗入弯点 {mission['all_window_corners']}/5")
    print(mission["situation"])
    return 0


def cmd_serve(args) -> int:
    from tirelab.server import serve
    serve(host=args.host, port=args.port, open_browser=not args.no_browser)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="TireTempWindowLab 轮胎温窗项目：独立图形入口 + 可执行断言 + 赛道试车台")
    parser.add_argument("--host", default="127.0.0.1", help="图形服务监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="图形服务端口（默认 8765，占用时自动回退）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("check", help="运行全部可执行断言并写 outputs/check_report.json")
    sub.add_parser("freeze", help="冻结参考输入/预期值/原值快照")
    sub.add_parser("bench", help="打印参数台账并回查原值快照")
    sub.add_parser("demo", help="无头运行主测试圈并打印四轮入弯温度")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "check":
        return cmd_check(args)
    if args.command == "freeze":
        return cmd_freeze(args)
    if args.command == "bench":
        return cmd_bench(args)
    if args.command == "demo":
        return cmd_demo(args)
    return cmd_serve(args)


if __name__ == "__main__":
    sys.exit(main())
