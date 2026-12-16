# -*- coding: utf-8 -*-
"""中证1000 做多策略历史回测（IM/MO 上市以来，月度滚动）。

数据
----
* 中证1000 指数：data/指数行情序列.xlsx -> 000852.SH
* 期货/期权：隐含波动率/iv_history.csv（每日前月合约的 fwd、ATM IV、dte、expiry）
* 区间：自 2022-07-22 起至数据中最近一个已到期的完整月度周期（随数据自动延伸）。

方法
----
* 每个到期日收盘滚动到下一月：以当日指数收盘 S0、当月期货价 F0、ATM IV 定价平值期权
  （K 取最接近 F0 的 100 点整数倍），持有到下一到期日，按指数收盘 S_T 现金结算。
* 期权价格为 Black-76 理论价（非实际成交价），未计手续费/冲击/价差。
* 期货保证金 12%、卖权保证金 15%，未用资金按 1.5% 年化；逐月复利，亏损超本金按爆仓归零。
* 组合为期货 + 1:1 名义期权；杠杆 L = 每条腿名义/本金。
"""
import csv
import json
import math
import os
from datetime import datetime

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
R = 0.015
FUT_MARGIN = 0.12
PUT_MARGIN = 0.15
LEVERS = [0.5, 1, 1.5, 2, 2.5, 3]

STRATEGIES = [
    ("futures", "期货单独"),
    ("long_call", "买入认购"),
    ("short_call", "卖出认购"),
    ("long_put", "买入认沽"),
    ("short_put", "卖出认沽"),
    ("fut_long_call", "期货+买购"),
    ("fut_short_call", "期货+卖购"),
    ("fut_long_put", "期货+买沽"),
    ("fut_short_put", "期货+卖沽"),
]


def ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def black76(F, K, T, sigma, is_call):
    if T <= 0 or sigma <= 0:
        return max((F - K) if is_call else (K - F), 0.0) * math.exp(-R * T)
    sq = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sigma * sigma * T) / sq
    d2 = d1 - sq
    disc = math.exp(-R * T)
    if is_call:
        return disc * (F * ncdf(d1) - K * ncdf(d2))
    return disc * (K * ncdf(-d2) - F * ncdf(-d1))


def period_return(key, S0, ST, F0, K, C0, P0, T, L):
    q = L / S0
    if key == "futures":
        return L * (ST - F0) / S0 + (1.0 - FUT_MARGIN * L) * R * T
    if key == "long_call":
        return q * (max(ST - K, 0.0) - C0) + (1.0 - q * C0) * R * T
    if key == "short_call":
        return q * (C0 - max(ST - K, 0.0)) + (1.0 - PUT_MARGIN * L) * R * T
    if key == "long_put":
        return q * (max(K - ST, 0.0) - P0) + (1.0 - q * P0) * R * T
    if key == "short_put":
        return q * (P0 - max(K - ST, 0.0)) + (1.0 - PUT_MARGIN * L) * R * T
    fut = q * (ST - F0)
    if key == "fut_long_call":
        return fut + q * (max(ST - K, 0.0) - C0) + (1.0 - FUT_MARGIN * L - q * C0) * R * T
    if key == "fut_short_call":
        return fut + q * (C0 - max(ST - K, 0.0)) + (1.0 - FUT_MARGIN * L - PUT_MARGIN * L) * R * T
    if key == "fut_long_put":
        return fut + q * (max(K - ST, 0.0) - P0) + (1.0 - FUT_MARGIN * L - q * P0) * R * T
    if key == "fut_short_put":
        return fut + q * (P0 - max(K - ST, 0.0)) + (1.0 - FUT_MARGIN * L - PUT_MARGIN * L) * R * T
    raise ValueError(key)


def main():
    idx = pd.read_excel(os.path.join(ROOT, "data", "指数行情序列.xlsx"), sheet_name="000852.SH")
    idx = idx.rename(columns={"Unnamed: 0": "date"})
    idx["date"] = pd.to_datetime(idx["date"])
    close = dict(zip(idx["date"], idx["CLOSE"]))

    iv = pd.read_csv(os.path.join(ROOT, "隐含波动率", "iv_history.csv"),
                     parse_dates=["date", "expiry"])
    groups = iv.sort_values("date").groupby("expiry", sort=True)
    cycles = []
    for expiry, g in groups:
        r0 = g.iloc[0]
        entry = r0["date"]
        if entry not in close or expiry not in close:
            continue
        S0 = float(close[entry])
        ST = float(close[expiry])
        F0 = float(r0["fwd"])
        T = float(r0["dte"]) / 365.0
        sigma = float(r0["iv"]) / 100.0
        K = int(round(F0 / 100.0) * 100)
        C0 = black76(F0, K, T, sigma, True)
        P0 = black76(F0, K, T, sigma, False)
        cycles.append({
            "entry": entry, "expiry": expiry, "S0": S0, "ST": ST, "F0": F0,
            "K": K, "T": T, "iv": sigma * 100, "C0": C0, "P0": P0,
            "sret": ST / S0 - 1.0,
        })

    dates = [cycles[0]["entry"]] + [c["expiry"] for c in cycles]
    years = (cycles[-1]["expiry"] - cycles[0]["entry"]).days / 365.0
    bench = [1.0]
    base = cycles[0]["S0"]
    for c in cycles:
        bench.append(c["ST"] / base)

    out = {
        "meta": {
            "start": str(cycles[0]["entry"].date()),
            "end": str(cycles[-1]["expiry"].date()),
            "cycles": len(cycles),
            "years": round(years, 2),
        },
        "dates": [str(d.date()) for d in dates],
        "levers": LEVERS,
        "benchmark": [round(v, 4) for v in bench],
        "strategies": [],
    }
    detail_rows = []
    summary_rows = []

    for key, name in STRATEGIES:
        series, stats = {}, {}
        for L in LEVERS:
            eq = [1.0]
            alive = True
            rets = []
            wipe_date = ""
            for c in cycles:
                if not alive:
                    eq.append(0.0)
                    rets.append(0.0)
                    detail_rows.append([
                        str(c["expiry"].date()), name, L, round(c["S0"], 2), round(c["ST"], 2),
                        round(c["sret"] * 100, 2), 0.0, 0.0, wipe_date,
                    ])
                    continue
                r = period_return(key, c["S0"], c["ST"], c["F0"], c["K"],
                                  c["C0"], c["P0"], c["T"], L)
                r = max(r, -1.0)
                rets.append(r)
                nxt = eq[-1] * (1.0 + r)
                if nxt <= 1e-9:
                    nxt = 0.0
                    alive = False
                    wipe_date = str(c["expiry"].date())
                eq.append(nxt)
                detail_rows.append([
                    str(c["expiry"].date()), name, L, round(c["S0"], 2), round(c["ST"], 2),
                    round(c["sret"] * 100, 2), round(r * 100, 2), round(nxt, 4), wipe_date,
                ])
            peak, mdd = 1.0, 0.0
            for v in eq:
                peak = max(peak, v)
                if peak > 0:
                    mdd = min(mdd, v / peak - 1.0)
            final = eq[-1]
            total = final - 1.0
            cagr = (final ** (1.0 / years) - 1.0) if final > 0 else -1.0
            win = sum(1 for x in rets if x > 0) / len(rets) if rets else 0.0
            stats[str(L)] = {
                "total": round(total * 100, 2),
                "cagr": round(cagr * 100, 2),
                "mdd": round(mdd * 100, 2),
                "win": round(win * 100, 1),
                "worst": round(min(rets) * 100, 2) if rets else 0.0,
                "wipeout": wipe_date,
            }
            series[str(L)] = [round(v, 4) for v in eq]
        out["strategies"].append({"key": key, "name": name, "series": series, "stats": stats})
        summary_rows.append([name] + [stats[str(L)]["cagr"] for L in LEVERS] +
                            [stats[str(L)]["mdd"] for L in LEVERS])

    with open(os.path.join(HERE, "backtest_data.js"), "w", encoding="utf-8") as f:
        f.write("// 由 backtest_long_compare.py 自动生成\n")
        f.write("window.LONG_BACKTEST = ")
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    with open(os.path.join(HERE, "历史回测明细.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["到期日", "策略", "杠杆率", "期初指数", "期末指数", "指数涨跌幅",
                    "期间收益率", "期末净值", "爆仓日"])
        w.writerows(detail_rows)

    with open(os.path.join(HERE, "历史回测汇总.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["策略"] + ["CAGR_%sx" % L for L in LEVERS] + ["MDD_%sx" % L for L in LEVERS])
        w.writerows(summary_rows)

    print("区间 %s ~ %s，%d 个月度周期，%.2f 年"
          % (out["meta"]["start"], out["meta"]["end"], len(cycles), years))
    print("\n策略             " + "".join("%9s" % (str(L) + "x") for L in LEVERS) + "   （年化%）")
    for s in out["strategies"]:
        print("%-16s" % s["name"] + "".join("%9.1f" % s["stats"][str(L)]["cagr"] for L in LEVERS))
    print("\n指数买入持有年化：%.1f%%" % (((bench[-1]) ** (1.0 / years) - 1.0) * 100))
    print("已写入 backtest_data.js / 历史回测明细.csv / 历史回测汇总.csv")


if __name__ == "__main__":
    main()
