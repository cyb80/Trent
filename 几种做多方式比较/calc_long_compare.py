# -*- coding: utf-8 -*-
"""中证1000 三种做多方式比较：股指期货 / 买入认购 / 卖出认沽。

到期日可选为 2026-11-24 实际在挂的 4 个 IM/MO 到期月：
    2612(2026-12-18) / 2701(2027-01-15) / 2703(2027-03-19) / 2706(2027-06-18)

数据口径
--------
* 现指 S0 = 5799.01（2026-11-24 收盘）。
* 各到期月 IM 期货、MO 平值期权均取 2026-11-24 中金所结算价（同源归档）。
* 期权行权价 K 取最接近该月期货结算价的 100 点整数倍。
* 杠杆 L = 名义敞口 / 自有资金；未用资金按年化 1.5% 计息。
* 收益 = 期末权益 / 期初本金 - 1；亏损超过本金按 -100% 计（爆仓）。

自检：本文件的期货/期权结算价与 ATM IV 由 _iv_by_expiry.py 从
http://www.cffex.com.cn/sj/historysj/202611/zip/202611.zip 提取。
"""
import csv
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))

BASE_DATE = "2026-11-24"
S0 = 5799.01
R = 0.015
FUT_MARGIN = 0.12
PUT_MARGIN = 0.15
LEVERS = [0.5, 1, 1.5, 2, 2.5, 3]
MULT_IM, MULT_MO = 200, 100

# 实际在挂到期月（2026-11-24 中金所结算价）
EXPIRIES = [
    # key, 到期日, 合约, 剩余自然日, IM结算, K, ATM IV, 认购结算, 认沽结算
    ("2612", "2026-12-18", "IM2612 / MO2612", 24, 5730.2, 5700, 37.60, 235.2, 206.2),
    ("2701", "2027-01-15", "IM2701 / MO2701", 52, 5675.0, 5700, 36.03, 296.2, 315.2),
    ("2703", "2027-03-19", "IM2703 / MO2703", 115, 5572.0, 5600, 33.39, 401.6, 417.8),
    ("2706", "2027-06-18", "IM2706 / MO2706", 206, 5404.4, 5400, 31.19, 519.6, 497.0),
]

# 点位区间：0.4 倍向下、2.5 倍向上取整到 500 的整数倍
PRICE_MIN = int(math.floor(S0 * 0.4 / 500.0) * 500)
PRICE_MAX = int(math.ceil(S0 * 2.5 / 500.0) * 500)
LEVELS = list(range(PRICE_MIN, PRICE_MAX + 1, 500))


def ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def black76(F, K_, T_, r_, sigma_, is_call):
    if sigma_ <= 0 or T_ <= 0:
        return max((F - K_) if is_call else (K_ - F), 0.0) * math.exp(-r_ * T_)
    sq = sigma_ * math.sqrt(T_)
    d1 = (math.log(F / K_) + 0.5 * sigma_ * sigma_ * T_) / sq
    d2 = d1 - sq
    disc = math.exp(-r_ * T_)
    if is_call:
        return disc * (F * ncdf(d1) - K_ * ncdf(d2))
    return disc * (K_ * ncdf(-d2) - F * ncdf(-d1))


def make_methods(F, K, C0, P0, T):
    carry = R * T

    def ret_futures(S, L):
        return L * (S - F) / S0 + (1.0 - FUT_MARGIN * L) * carry

    def ret_call(S, L):
        q = L / S0
        return q * max(S - K, 0.0) + (1.0 - q * C0) * (1.0 + carry) - 1.0

    def ret_put(S, L):
        q = L / S0
        return q * (P0 - max(K - S, 0.0)) + (1.0 - PUT_MARGIN * L) * carry

    def be(kind, L):
        if kind == "futures":
            return F - S0 * (1.0 - FUT_MARGIN * L) * carry / L
        if kind == "call":
            return K + C0 * (1.0 + carry) + S0 * carry / L
        return K - P0 - S0 * (1.0 - PUT_MARGIN * L) * carry / L

    def zp(kind, L):
        if kind == "futures":
            s = F - S0 * (1.0 - FUT_MARGIN * L) * carry / L - S0 / L
        elif kind == "put":
            s = K - P0 - S0 * (1.0 - PUT_MARGIN * L) * carry / L - S0 / L
        else:
            return None
        return s if s > 0 else None

    specs = [
        ("futures", "买入股指期货(IM)", ret_futures),
        ("call", "买入认购期权(MO)", ret_call),
        ("put", "卖出认沽期权(MO)", ret_put),
    ]
    out = []
    for key, name, fn in specs:
        mat, wiped, maxloss = {}, {}, {}
        for L in LEVERS:
            vals, flags = [], []
            for S in LEVELS:
                raw = fn(S, L)
                flags.append(raw <= -1.0)
                vals.append(max(raw, -1.0))
            mat[str(L)] = [round(v * 100, 2) for v in vals]
            wiped[str(L)] = flags
            maxloss[str(L)] = round(max(fn(0, L), -1.0) * 100, 2)
        out.append({
            "key": key, "name": name, "returns": mat, "wiped": wiped,
            "breakeven": {str(L): round(be(key, L), 1) for L in LEVERS},
            "zero_point": {str(L): (round(zp(key, L), 1) if zp(key, L) else None) for L in LEVERS},
            "maxloss": maxloss,
        })
    return out, carry


COMBO_SPECS = [
    ("fut_long_call", "期货+买购", "long_call"),
    ("fut_short_call", "期货+卖购", "short_call"),
    ("fut_long_put", "期货+买沽", "long_put"),
    ("fut_short_put", "期货+卖沽", "short_put"),
]


def make_combos(F, K, C0, P0, T):
    """做多期货 + 1:1 名义期权。杠杆 L = 每条腿名义/本金（组合总名义 2L）。"""
    carry = R * T

    def ret(kind, S, L):
        q = L / S0
        fut = q * (S - F)
        if kind == "long_call":
            opt = q * (max(S - K, 0.0) - C0)
            free = 1.0 - FUT_MARGIN * L - q * C0
        elif kind == "short_call":
            opt = q * (C0 - max(S - K, 0.0))
            free = 1.0 - FUT_MARGIN * L - PUT_MARGIN * L
        elif kind == "long_put":
            opt = q * (max(K - S, 0.0) - P0)
            free = 1.0 - FUT_MARGIN * L - q * P0
        else:
            opt = q * (P0 - max(K - S, 0.0))
            free = 1.0 - FUT_MARGIN * L - PUT_MARGIN * L
        return fut + opt + free * carry

    out = []
    for key, name, kind in COMBO_SPECS:
        mat, wiped = {}, {}
        for L in LEVERS:
            vals, flags = [], []
            for S in LEVELS:
                raw = ret(kind, S, L)
                flags.append(raw <= -1.0)
                vals.append(max(raw, -1.0))
            mat[str(L)] = [round(v * 100, 2) for v in vals]
            wiped[str(L)] = flags
        out.append({"key": key, "name": name, "returns": mat, "wiped": wiped})
    return out


def main():
    data = {
        "base_date": BASE_DATE,
        "params": {
            "S0": round(S0, 2), "r": R * 100,
            "fut_margin": FUT_MARGIN * 100, "put_margin": PUT_MARGIN * 100,
            "mult_im": MULT_IM, "mult_mo": MULT_MO,
            "price_min": PRICE_MIN, "price_max": PRICE_MAX, "level_step": 500,
            "min_ratio": 40, "max_ratio": 250,
        },
        "levels": LEVELS,
        "levers": LEVERS,
        "expiries": [],
    }
    rows = []
    combo_rows = []

    for key, edate, code, days, F, K, iv, C0, P0 in EXPIRIES:
        T = days / 365.0
        methods, carry = make_methods(F, K, C0, P0, T)
        combos = make_combos(F, K, C0, P0, T)
        # 单独做多期货作为组合对比基准
        combos.append({"key": "futures", "name": "期货单独",
                       "returns": methods[0]["returns"], "wiped": methods[0]["wiped"]})
        cross = {
            "fut_vs_put": round(F + P0 + 0.03 * S0 * carry, 1),
            "fut_vs_call": round(F - C0 * (1.0 + carry) + FUT_MARGIN * S0 * carry, 1),
            "call_vs_put": round(K - P0 - C0 * (1.0 + carry) + PUT_MARGIN * S0 * carry, 1),
        }
        sens = []
        for d in (-5, 0, 5):
            sg = max(0.05, iv / 100.0 + d / 100.0)
            c = black76(F, K, T, R, sg, True)
            p = black76(F, K, T, R, sg, False)
            sens.append({
                "sigma": round(sg * 100, 2),
                "call0": round(c, 1), "put0": round(p, 1),
                "call_premium_pct": round(c / S0 * 100, 2),
                "put_premium_pct": round(p / S0 * 100, 2),
            })
        data["expiries"].append({
            "key": key, "label": edate, "code": code, "days": days,
            "T": round(T, 5), "F": F, "K": K, "iv": iv,
            "call0": C0, "put0": P0,
            "call_premium_pct": round(C0 / S0 * 100, 2),
            "put_premium_pct": round(P0 / S0 * 100, 2),
            "basis_pct": round((F / S0 - 1.0) * 100, 2),
            "basis_ann": round(((F / S0) ** (365.0 / days) - 1.0) * 100, 2),
            "methods": methods, "crossovers": cross, "iv_sens": sens,
            "combos": combos,
        })
        for m in methods:
            for L in LEVERS:
                for i, S in enumerate(LEVELS):
                    rows.append([
                        edate, m["name"], L, S,
                        round(S / S0 - 1.0, 6),
                        m["returns"][str(L)][i] / 100.0,
                        int(m["wiped"][str(L)][i]),
                    ])
        for c in combos:
            for L in LEVERS:
                for i, S in enumerate(LEVELS):
                    combo_rows.append([
                        edate, c["name"], L, S,
                        round(S / S0 - 1.0, 6),
                        c["returns"][str(L)][i] / 100.0,
                        int(c["wiped"][str(L)][i]),
                    ])

    with open(os.path.join(HERE, "收益率矩阵.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["到期日", "做多方式", "杠杆率", "到期时中证1000", "相对现指涨跌幅", "收益率", "是否爆仓"])
        for r in rows:
            w.writerow([r[0], r[1], r[2], r[3], "%.2f%%" % (r[4] * 100),
                        "%.2f%%" % (r[5] * 100), "是" if r[6] else ""])

    with open(os.path.join(HERE, "组合收益率矩阵.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["到期日", "组合方式", "杠杆率", "到期时中证1000", "相对现指涨跌幅", "收益率", "是否爆仓"])
        for r in combo_rows:
            w.writerow([r[0], r[1], r[2], r[3], "%.2f%%" % (r[4] * 100),
                        "%.2f%%" % (r[5] * 100), "是" if r[6] else ""])

    with open(os.path.join(HERE, "参数与假设.json"), "w", encoding="utf-8") as f:
        json.dump({"base_date": BASE_DATE, "params": data["params"],
                   "expiries": [{k: e[k] for k in ("key", "label", "code", "days", "T", "F", "K", "iv",
                                                    "call0", "put0", "basis_pct", "basis_ann", "crossovers")}
                                for e in data["expiries"]]},
                  f, ensure_ascii=False, indent=2)

    with open(os.path.join(HERE, "data.js"), "w", encoding="utf-8") as f:
        f.write("// 由 calc_long_compare.py 自动生成\n")
        f.write("window.LONG_COMPARE = ")
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    print("现指 %.2f  点位区间 %d ~ %d（%d 档）" % (S0, PRICE_MIN, PRICE_MAX, len(LEVELS)))
    for e in data["expiries"]:
        print("\n%s %s（%d天, T=%.3f） F=%.1f K=%d IV=%.2f%% C=%.1f P=%.1f"
              % (e["key"], e["label"], e["days"], e["T"], e["F"], e["K"], e["iv"], e["call0"], e["put0"]))
        print("  贴水 %.2f%%（年化 %.2f%%）  交点: 买购/卖沽 %.0f, 期货/买购 %.0f, 期货/卖沽 %.0f"
              % (e["basis_pct"], e["basis_ann"], e["crossovers"]["call_vs_put"],
                 e["crossovers"]["fut_vs_call"], e["crossovers"]["fut_vs_put"]))
        for m in e["methods"]:
            print("  %-14s BE(L3)=%5.0f  爆仓线(L3)=%s  最大亏损(L3)=%.1f%%"
                  % (m["name"], m["breakeven"]["3"],
                     ("%.0f" % m["zero_point"]["3"]) if m["zero_point"]["3"] else "—",
                     m["maxloss"]["3"]))
    print("\n已写入 收益率矩阵.csv / 组合收益率矩阵.csv / 参数与假设.json / data.js")


if __name__ == "__main__":
    main()
