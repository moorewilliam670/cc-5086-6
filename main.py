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
    python3 main.py fleet           # 无头演示后台车队分档热模型与磨耗/成本核算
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


def cmd_fleet(_args) -> int:
    import json
    from tirelab import fleet_lab as FL
    from tirelab.track import cold_double_hairpin_segments

    print("=" * 78)
    print("  后台车队分档热模型 · 无头演示")
    print("=" * 78)

    pair = FL.build_background_pair()
    print("\n[1] 背景两车（同初温 110°C，只改前一弯受热时长 4s/8s）")
    for cid, rep in pair.wear_report().items():
        print(f"  {cid} {rep['title']}：确认磨耗={rep['confirmed_wear']}")
    print("  成本：", json.dumps(pair.cost_report(), ensure_ascii=False))

    pending = FL.build_pending_fleet()
    print("\n[2] 压低预算 → 未决磨耗")
    for ev in pending.pending_events:
        print(f"  {ev['car_id']}/{ev['wheel']} 区间 {ev['uncertain_interval_c']}°C "
              f"跨越磨耗阈值，保留未决（临时磨耗 {ev['provisional_wear']}）")

    cold = FL.build_cold_window_fleet()
    print("\n[3] 冷胎高滑移段温窗跨越强制精算（首次超限轮）")
    for ev in cold.window_cross_events:
        print(f"  {ev['car_id']}/{ev['wheel']}：粗档峰值 {ev['coarse_peak_tt']}°C → "
              f"细算峰值 {ev['fine_peak_tt']}°C，消耗 {ev['steps']} 细步")

    eq = FL.equivalence_experiment(cold_double_hairpin_segments(), init=(28.0, 28.0))
    print("\n[4] 小规模冷热交替圈等价性")
    print(f"  分档 vs 全程细算最大偏差 {eq['max_tiered_vs_fine_c']}°C；"
          f"纯粗档偏差 {eq['max_coarse_vs_fine_c']}°C；"
          f"细算占比 {eq['cost']['fine_fraction']}")

    load = FL.scaled_load_experiment(n_cars=20, cycles=5)
    print("\n[5] 放大负载（20 车 × 5 循环）")
    print(f"  细算 {load['fine_steps_tiered']} / 全程 {load['fine_steps_all_fine_baseline']} 步，"
          f"节省 {load['step_saving_fraction']*100:.1f}%，墙钟 {load['wallclock_s']}s")
    print("  仍须回到完整计算的数据：")
    for item in load["still_require_full_fine"]:
        print(f"    - {item}")

    local = FL.local_recompute_experiment()
    print("\n[6] 长直道 COOL 末端改抓地：局部重算 vs 全程记录")
    print(f"  入弯温度最大偏差 {local['max_temp_diff_c']}°C；"
          f"细算步数 {local['local_fine_steps_per_wheel']} vs {local['full_fine_steps_per_wheel']}")

    change = FL.biggest_entry_change_experiment()
    bt = change["biggest_track_location"]
    print("\n[7] 同输入重跑：四轮入弯温度变化最大地点")
    print(f"  重跑确定性偏差 {change['rerun_deterministic_max_diff_c']}°C；"
          f"赛道最大跳变 {bt['from']}→{bt['to']} Δ{bt['delta_c']}°C")

    pv = FL.player_view_wear_monotonicity()
    print("\n[8] 玩家视角：磨耗不可逆")
    print(f"  胎面冷却回落={pv['tread_cooled_down']}；磨耗单调={pv['wear_monotonic']}；"
          f"磨耗轮 μ 无凭空恢复={pv['no_grip_recovery_from_wear']}")
    print("=" * 78)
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
    sub.add_parser("fleet", help="无头演示后台车队分档热模型、磨耗与成本核算")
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
    if args.command == "fleet":
        return cmd_fleet(args)
    return cmd_serve(args)


if __name__ == "__main__":
    sys.exit(main())
