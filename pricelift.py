#!/usr/bin/env python
"""pricelift: 订阅付费墙/涨价的确定性离线决策算术。

子命令：
  test       两组随机分流 A/B 的净收入/用户（NRPU）差异、置信区间、决策（SHIP/HOLD/ROLLBACK）
  breakeven  涨价后最多能丢多少转化率才不亏；保本所需新转化率
  sample     为检测给定相对 NRPU 提升，每组还需要多少用户（正态近似）

纯标准库、不调用模型、不联网。只做给定假设下的算术，不预测市场，也不替代真实实验与业务判断。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from statistics import NormalDist

__version__ = "0.1.0"
Z = NormalDist()
ASSUMPTIONS = [
    "随机分流、两组独立；每个用户最多购买一次，退款只发生在买家上",
    "净单价 = price × (1-fee) × (1-refund)；不建模税费、支付固定手续费、汇率、复购、试用到期差异",
    "NRPU 用 0/净单价 的伯努利分布近似；大样本正态近似（非 bootstrap/Bayesian）",
    "样本量是两样本均值双侧检验的正态近似，未做多重比较/序贯校正；真实业务请结合实验平台口径",
]


class InputError(ValueError):
    pass


@dataclass(frozen=True)
class ArmMetrics:
    users: int
    buyers: int
    price: float
    fee: float
    refund: float

    @property
    def conversion(self) -> float:
        return self.buyers / self.users

    @property
    def net_per_buyer(self) -> float:
        return self.price * (1.0 - self.fee) * (1.0 - self.refund)

    @property
    def nrpu(self) -> float:
        return self.conversion * self.net_per_buyer

    @property
    def var_mean(self) -> float:
        c, net = self.conversion, self.net_per_buyer
        return c * (1.0 - c) * net * net / (self.users - 1)


def _check_fractions(
    alpha: float, power: float, fee: float, refund: float, label: str = ""
):
    if not (0.0 < alpha < 1.0):
        raise InputError("alpha 必须在 (0, 1) 内")
    if not (0.0 < power < 1.0):
        raise InputError("power 必须在 (0, 1) 内")
    if not (0.0 <= fee < 1.0):
        raise InputError(f"{label}fee 必须在 [0, 1) 内（费率比例，如 0.15 表示 15%）")
    if not (0.0 <= refund < 1.0):
        raise InputError(f"{label}refund 必须在 [0, 1) 内（买家退款比例）")
    if fee + refund - fee * refund >= 1.0:
        raise InputError("fee 与 refund 组合后净收入必须为正")


def make_arm(
    users: int, buyers: int, price: float, fee: float, refund: float, label: str = ""
) -> ArmMetrics:
    if (
        isinstance(users, bool)
        or isinstance(buyers, bool)
        or not isinstance(users, int)
    ):
        raise InputError(f"{label}users 必须是正整数")
    if not isinstance(buyers, int):
        raise InputError(f"{label}buyers 必须是非负整数")
    if users < 2:
        raise InputError(f"{label}users 至少为 2 才能估计方差")
    if not (0 <= buyers <= users):
        raise InputError(f"{label}buyers 必须在 [0, users] 内")
    if not math.isfinite(price) or price <= 0:
        raise InputError(f"{label}price 必须为正数")
    _check_fractions(0.05, 0.8, fee, refund, label)
    return ArmMetrics(users, buyers, price, fee, refund)


def test_arms(
    old: ArmMetrics,
    new: ArmMetrics,
    alpha: float = 0.05,
    min_users: int = 100,
    mde_rel: float = 0.10,
    power: float = 0.8,
    currency: str = "$",
) -> dict:
    """比较两组 NRPU。返回决策、差值、置信区间、p 值与下一步所需样本量。"""
    _check_fractions(alpha, power, 0.0, 0.0)
    if min_users < 2:
        raise InputError("min-users 至少为 2")
    if not (0 <= mde_rel < 10):
        raise InputError("mde-rel 必须在 [0, 10) 内（0.10 表示相对提升 10%）")
    zc = Z.inv_cdf(1.0 - alpha / 2.0)
    delta = new.nrpu - old.nrpu
    se = math.sqrt(old.var_mean + new.var_mean)
    if se == 0:
        lo = hi = delta
        pval = 1.0 if delta == 0 else 0.0
    else:
        lo, hi = delta - zc * se, delta + zc * se
        pval = 2.0 * (1.0 - Z.cdf(abs(delta / se)))
    rel_delta = (delta / old.nrpu) if old.nrpu > 0 else None
    conv_diff = new.conversion - old.conversion
    # 两比例 z 检验（仅展示，不参与 NRPU 主决策）
    p_pool = (old.buyers + new.buyers) / (old.users + new.users)
    se_conv = math.sqrt(p_pool * (1.0 - p_pool) * (1.0 / old.users + 1.0 / new.users))
    conv_p = 1.0 if se_conv == 0 else 2.0 * (1.0 - Z.cdf(abs(conv_diff / se_conv)))

    small_sample = old.users < min_users or new.users < min_users
    if small_sample:
        decision = "HOLD"
        reason = (
            f"样本过小：每组需至少 {min_users} 用户（old={old.users}, new={new.users}）"
        )
    elif delta > 0 and lo > 0:
        decision = "SHIP"
        reason = f"新方案 NRPU 更高，且 {1 - alpha:.0%} 置信区间下限 > 0"
    elif delta < 0 and hi < 0:
        decision = "ROLLBACK"
        reason = f"新方案 NRPU 更低，且 {1 - alpha:.0%} 置信区间上限 < 0"
    else:
        decision = "HOLD"
        reason = f"NRPU 差值方向为 {'正' if delta > 0 else '负' if delta < 0 else '零'}，但 {1 - alpha:.0%} 置信区间包含 0，尚不能下结论"

    # 下一步：若为正提升，用观测到的相对提升估算所需样本；否则用 mde_rel
    target_rel = rel_delta if (rel_delta is not None and rel_delta > 0) else mde_rel
    next_users = None
    if target_rel and target_rel > 0 and old.nrpu > 0:
        try:
            next_users = required_users_per_arm(
                old.conversion, old.price, old.fee, old.refund, target_rel, alpha, power
            )
        except InputError:
            next_users = None
    return {
        "tool": "pricelift",
        "version": __version__,
        "command": "test",
        "decision": decision,
        "reason": reason,
        "currency": currency,
        "thresholds": {
            "alpha": alpha,
            "confidence": 1 - alpha,
            "min_users_per_arm": min_users,
            "planning_mde_rel": mde_rel,
            "planning_power": power,
        },
        "old": _arm_dict(old),
        "new": _arm_dict(new),
        "comparison": {
            "nrpu_diff": delta,
            "nrpu_rel_diff": rel_delta,
            "ci_low": lo,
            "ci_high": hi,
            "z_critical": zc,
            "standard_error": se,
            "p_value": pval,
            "conversion_diff": conv_diff,
            "conversion_p_value": conv_p,
        },
        "next": {
            "target_relative_lift": target_rel,
            "required_users_per_arm": next_users,
        },
        "assumptions": ASSUMPTIONS,
    }


def _arm_dict(a: ArmMetrics) -> dict:
    return {
        "users": a.users,
        "buyers": a.buyers,
        "price": a.price,
        "fee": a.fee,
        "refund": a.refund,
        "conversion": a.conversion,
        "net_per_buyer": a.net_per_buyer,
        "nrpu": a.nrpu,
        "variance_of_mean": a.var_mean,
    }


def breakeven(
    old_price: float,
    new_price: float,
    old_conv: float,
    old_fee: float = 0.0,
    new_fee: float = 0.0,
    old_refund: float = 0.0,
    new_refund: float = 0.0,
    currency: str = "$",
) -> dict:
    """新价格下，保持与旧方案相同 NRPU 所需的转化率与最大可丢转化。"""
    if not all(math.isfinite(x) and x > 0 for x in (old_price, new_price)):
        raise InputError("old-price 与 new-price 必须为正数")
    if not (0.0 < old_conv <= 1.0):
        raise InputError("old-conv 必须在 (0, 1] 内（如 0.08 表示 8%）")
    _check_fractions(0.05, 0.8, old_fee, old_refund, "old-")
    _check_fractions(0.05, 0.8, new_fee, new_refund, "new-")
    old_net = old_price * (1 - old_fee) * (1 - old_refund)
    new_net = new_price * (1 - new_fee) * (1 - new_refund)
    nrpu_old = old_conv * old_net
    be_conv = nrpu_old / new_net
    drop_abs = old_conv - be_conv
    drop_rel = drop_abs / old_conv
    return {
        "tool": "pricelift",
        "version": __version__,
        "command": "breakeven",
        "currency": currency,
        "inputs": {
            "old_price": old_price,
            "new_price": new_price,
            "old_conv": old_conv,
            "old_fee": old_fee,
            "new_fee": new_fee,
            "old_refund": old_refund,
            "new_refund": new_refund,
        },
        "old_net_per_buyer": old_net,
        "new_net_per_buyer": new_net,
        "old_nrpu": nrpu_old,
        "breakeven_conversion": be_conv,
        "max_abs_conversion_drop": drop_abs,
        "max_rel_conversion_drop": drop_rel,
        "feasible": 0.0 < be_conv <= 1.0,
        "note": (
            "新价格更高：转化率只要不低于保本转化率就不亏"
            if new_price > old_price
            else "新价格不高于旧价：保本转化率高于旧转化率，需确认可达到"
            if be_conv <= 1
            else "新净单价过低，即使 100% 转化也追不上旧 NRPU"
        ),
        "assumptions": ASSUMPTIONS,
    }


def required_users_per_arm(
    baseline_conv: float,
    price: float,
    fee: float,
    refund: float,
    mde_rel: float,
    alpha: float = 0.05,
    power: float = 0.8,
) -> int:
    """两样本均值（NRPU）双侧检验的正态近似每组样本量。"""
    if not (0.0 < baseline_conv < 1.0):
        raise InputError("conv 必须在 (0, 1) 内")
    if not math.isfinite(price) or price <= 0:
        raise InputError("price 必须为正数")
    if not (mde_rel > 0):
        raise InputError("mde-rel 必须为正数")
    _check_fractions(alpha, power, fee, refund)
    net = price * (1 - fee) * (1 - refund)
    mu = baseline_conv * net
    var = baseline_conv * (1 - baseline_conv) * net * net
    delta = mde_rel * mu
    n = 2.0 * (Z.inv_cdf(1 - alpha / 2.0) + Z.inv_cdf(power)) ** 2 * var / (delta**2)
    return max(2, int(math.ceil(n)))


def sample_plan(
    conv: float,
    price: float,
    fee: float = 0.0,
    refund: float = 0.0,
    mde_rel: float = 0.10,
    alpha: float = 0.05,
    power: float = 0.8,
    currency: str = "$",
) -> dict:
    n = required_users_per_arm(conv, price, fee, refund, mde_rel, alpha, power)
    net = price * (1 - fee) * (1 - refund)
    return {
        "tool": "pricelift",
        "version": __version__,
        "command": "sample",
        "currency": currency,
        "inputs": {
            "conv": conv,
            "price": price,
            "fee": fee,
            "refund": refund,
            "mde_rel": mde_rel,
            "alpha": alpha,
            "power": power,
        },
        "baseline_net_per_buyer": net,
        "baseline_nrpu": conv * net,
        "relative_lift": mde_rel,
        "absolute_nrpu_lift": mde_rel * conv * net,
        "required_users_per_arm": n,
        "required_total_users": 2 * n,
        "assumptions": ASSUMPTIONS,
    }


def _pct(x) -> str:
    return "—" if x is None else f"{x * 100:.2f}%"


def format_test(r: dict) -> str:
    c = r["comparison"]
    cur = r["currency"]
    a, b = r["old"], r["new"]
    lines = [
        f"pricelift · 付费墙 A/B 决策 | {r['decision']}",
        f"原因: {r['reason']}",
        f"旧: {a['buyers']}/{a['users']} 买家，转化 {_pct(a['conversion'])}，净单价 {cur}{a['net_per_buyer']:.4f}，NRPU {cur}{a['nrpu']:.4f}",
        f"新: {b['buyers']}/{b['users']} 买家，转化 {_pct(b['conversion'])}，净单价 {cur}{b['net_per_buyer']:.4f}，NRPU {cur}{b['nrpu']:.4f}",
        f"NRPU 差(新-旧): {cur}{c['nrpu_diff']:+.4f}（相对 {_pct(c['nrpu_rel_diff'])}）| {r['thresholds']['confidence']:.0%} CI [{cur}{c['ci_low']:+.4f}, {cur}{c['ci_high']:+.4f}] | p={c['p_value']:.4f}",
        f"转化率差(新-旧): {_pct(c['conversion_diff'])}（双比例 z 检验 p={c['conversion_p_value']:.4f}，仅参考）",
    ]
    nxt = r["next"]
    if nxt["required_users_per_arm"]:
        lines.append(
            f"下一步: 若要检出 {_pct(nxt['target_relative_lift'])} 的相对 NRPU 提升，每组约需 {nxt['required_users_per_arm']:,} 用户（当前 {a['users']:,}/{b['users']:,}）。"
        )
    lines.append("边界: " + ASSUMPTIONS[1] + "；" + ASSUMPTIONS[2] + "。")
    return "\n".join(lines)


def format_breakeven(r: dict) -> str:
    cur = r["currency"]
    return "\n".join(
        [
            f"pricelift · 涨价保本线 | {r['note']}",
            f"旧净单价 {cur}{r['old_net_per_buyer']:.4f}，旧 NRPU {cur}{r['old_nrpu']:.4f}；新净单价 {cur}{r['new_net_per_buyer']:.4f}",
            f"保本所需新转化率: {_pct(r['breakeven_conversion'])} | 最多可丢转化: 绝对 {_pct(r['max_abs_conversion_drop'])} / 相对 {_pct(r['max_rel_conversion_drop'])}",
            f"可行（0 < 保本转化率 <= 100%）: {'是' if r['feasible'] else '否'}",
            "边界: 只比较同一 NRPU 口径；不含税费、固定手续费、复购、长期留存与品牌影响。",
        ]
    )


def format_sample(r: dict) -> str:
    cur = r["currency"]
    return "\n".join(
        [
            "pricelift · 样本量规划（正态近似，每组）",
            f"基线: 转化 {_pct(r['inputs']['conv'])}，净单价 {cur}{r['baseline_net_per_buyer']:.4f}，NRPU {cur}{r['baseline_nrpu']:.4f}",
            f"检出目标: 相对 NRPU 提升 {_pct(r['relative_lift'])}（绝对 {cur}{r['absolute_nrpu_lift']:.4f}），alpha={r['inputs']['alpha']:g}，power={r['inputs']['power']:g}",
            f"每组至少 {r['required_users_per_arm']:,} 用户，总计 {r['required_total_users']:,} 用户（两组等分）",
            "边界: 正态近似；未做序贯/多重比较校正；真实实验请按平台口径并预留数据质量损耗。",
        ]
    )


def _add_fee_args(p, old_new: bool = True):
    p.add_argument(
        "--fee",
        type=float,
        default=0.0,
        help="买卖双方共用的平台/支付费率比例（如 0.15=15%）",
    )
    if old_new:
        p.add_argument(
            "--old-fee", type=float, default=None, help="旧方案费率（覆盖 --fee）"
        )
        p.add_argument(
            "--new-fee", type=float, default=None, help="新方案费率（覆盖 --fee）"
        )
    p.add_argument(
        "--refund", type=float, default=0.0, help="共用的买家退款比例（如 0.03=3%）"
    )
    if old_new:
        p.add_argument(
            "--old-refund",
            type=float,
            default=None,
            help="旧方案退款比例（覆盖 --refund）",
        )
        p.add_argument(
            "--new-refund",
            type=float,
            default=None,
            help="新方案退款比例（覆盖 --refund）",
        )


def build_parser():
    p = argparse.ArgumentParser(
        prog="pricelift",
        description="订阅付费墙/涨价的确定性离线决策算术：A/B 净收入检验、涨价保本线、样本量规划。",
    )
    p.add_argument("--version", action="version", version=f"pricelift {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    t = sub.add_parser("test", help="比较两组随机分流的 NRPU，给出 SHIP/HOLD/ROLLBACK")
    t.add_argument("--old-users", type=int, required=True)
    t.add_argument("--old-buyers", type=int, required=True)
    t.add_argument("--old-price", type=float, required=True)
    t.add_argument("--new-users", type=int, required=True)
    t.add_argument("--new-buyers", type=int, required=True)
    t.add_argument("--new-price", type=float, required=True)
    _add_fee_args(t)
    t.add_argument(
        "--alpha", type=float, default=0.05, help="显著性水平（默认 0.05，双侧）"
    )
    t.add_argument(
        "--min-users",
        type=int,
        default=100,
        help="每组最少用户数；不足则强制 HOLD（默认 100）",
    )
    t.add_argument(
        "--mde-rel",
        type=float,
        default=0.10,
        help="规划下一步样本量用的相对提升（正提升不可用时，默认 0.10）",
    )
    t.add_argument(
        "--power",
        type=float,
        default=0.8,
        help="规划下一步样本量用的检验力（默认 0.8）",
    )
    t.add_argument("--currency", default="$", help="仅用于显示（默认 $）")
    t.add_argument("--json", action="store_true")
    b = sub.add_parser("breakeven", help="涨价后最多能丢多少转化率才不亏")
    b.add_argument("--old-price", type=float, required=True)
    b.add_argument("--new-price", type=float, required=True)
    b.add_argument(
        "--old-conv", type=float, required=True, help="旧方案转化率（如 0.08=8%）"
    )
    _add_fee_args(b)
    b.add_argument("--currency", default="$")
    b.add_argument("--json", action="store_true")
    s = sub.add_parser("sample", help="为检出给定相对 NRPU 提升，每组所需用户数")
    s.add_argument("--conv", type=float, required=True, help="基线转化率（如 0.08=8%）")
    s.add_argument("--price", type=float, required=True)
    _add_fee_args(s, old_new=False)
    s.add_argument(
        "--mde-rel",
        type=float,
        default=0.10,
        help="希望检出的相对 NRPU 提升（默认 0.10=10%）",
    )
    s.add_argument("--alpha", type=float, default=0.05)
    s.add_argument("--power", type=float, default=0.8)
    s.add_argument("--currency", default="$")
    s.add_argument("--json", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    try:
        if args.command == "test":
            of = args.fee if args.old_fee is None else args.old_fee
            nf = args.fee if args.new_fee is None else args.new_fee
            oref = args.refund if args.old_refund is None else args.old_refund
            nref = args.refund if args.new_refund is None else args.new_refund
            old = make_arm(
                args.old_users, args.old_buyers, args.old_price, of, oref, "old-"
            )
            new = make_arm(
                args.new_users, args.new_buyers, args.new_price, nf, nref, "new-"
            )
            res = test_arms(
                old,
                new,
                args.alpha,
                args.min_users,
                args.mde_rel,
                args.power,
                args.currency,
            )
            print(
                json.dumps(res, ensure_ascii=False, indent=2)
                if args.json
                else format_test(res)
            )
        elif args.command == "breakeven":
            of = args.fee if args.old_fee is None else args.old_fee
            nf = args.fee if args.new_fee is None else args.new_fee
            oref = args.refund if args.old_refund is None else args.old_refund
            nref = args.refund if args.new_refund is None else args.new_refund
            res = breakeven(
                args.old_price,
                args.new_price,
                args.old_conv,
                of,
                nf,
                oref,
                nref,
                args.currency,
            )
            print(
                json.dumps(res, ensure_ascii=False, indent=2)
                if args.json
                else format_breakeven(res)
            )
        else:
            res = sample_plan(
                args.conv,
                args.price,
                args.fee,
                args.refund,
                args.mde_rel,
                args.alpha,
                args.power,
                args.currency,
            )
            print(
                json.dumps(res, ensure_ascii=False, indent=2)
                if args.json
                else format_sample(res)
            )
    except InputError as e:
        print(f"pricelift: 输入错误: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
