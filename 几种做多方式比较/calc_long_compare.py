# -*- coding: utf-8 -*-
"""中证1000 三种做多方式比较：股指期货 / 买入认购 / 卖出认沽。

动态口径（每次运行取最新交易日）
--------------------------------
* 现指 S0：data/指数行情序列.xlsx 的 000852.SH 最新收盘。
* 到期月：中金所月度归档中最新交易日在挂的 IM 合约（通常为当季 4 个到期月）。
* F / K / 权利金 / IV：该交易日 IM 期货结算价、最接近期货价的 MO 平值认购/认沽结算价，
  IV 由认购与认沽结算价 Black-76 反解后取平均。
* 杠杆 L = 名义敞口 / 自有资金；未用资金按年化 1.5% 计息。
* 收益 = 期末权益 / 期初本金 - 1；亏损超过本金按 -100% 计（爆仓）。

数据源：中金所官方月度归档 zip，复用 隐含波动率/fetch_iv.py 的下载与解析。
"""
import csv
import importlib.util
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
MULT_IM, MULT_MO = 200, 100

# 以下由 load_latest_market() 在 main() 开头填充
BASE_DATE = ""
S0 = 0.0
EXPIRIES = []
PRICE_MIN = 0
PRICE_MAX = 0
LEVELS = []


def _load_fetch_iv():
    path = os.path.join(ROOT, "隐含波动率", "fetch_iv.py")
    spec = importlib.util.spec_from_file_location("fetch_iv", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_spot():
    """000852.SH 收盘价，返回 {date: close}。"""
    raw = pd.read_excel(os.path.join(ROOT, "data", "指数行情序列.xlsx"), sheet_name="000852.SH")
    d = pd.to_datetime(raw["Unnamed: 0"], errors="coerce")
    close = pd.to_numeric(raw["CLOSE"], errors="coerce")
    out = {}
    for dd, c in zip(d, close):
        if pd.notna(dd) and pd.notna(c):
            out[dd.date()] = float(c)
    return out


def _recent_months(n=4):
    now = datetime.now()
    y, m = now.year, now.month
    out = []
    for _ in range(n):
        out.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


def load_latest_market():
    """返回 (trade_date, S0, EXPIRIES)；找不到可用数据时抛 RuntimeError。"""
    global BASE_DATE, S0, EXPIRIES, PRICE_MIN, PRICE_MAX, LEVELS
    fiv = _load_fetch_iv()
    spot = _load_spot()
    if not spot:
        raise RuntimeError("指数行情序列.xlsx 中没有 000852.SH 收盘价")

    trade_date, day_df = None, None
    for y, m in _recent_months(4):
        rows = fiv._load_month(y, m)
        if not rows:
            continue
        for d, df in sorted(rows, key=lambda x: x[0], reverse=True):
            if d not in spot:
                continue
            # 只取同时有 IM 期货结算价的日期
            has_im = any(fiv.IM_PAT.match(str(c)) and pd.notna(s) for c, s in zip(df["code"], df["settle"]))
            if has_im:
                trade_date, day_df = d, df
                break
        if trade_date is not None:
            break
    if trade_date is None:
        raise RuntimeError("中金所归档中未找到与指数收盘匹配的交易日")

    S0 = float(spot[trade_date])
    BASE_DATE = trade_date.isoformat()

    im = {}
    for code, settle in zip(day_df["code"], day_df["settle"]):
        if pd.isna(settle) or settle <= 0:
            continue
        mt = fiv.IM_PAT.match(str(code).strip())
        if mt:
            im[(2000 + int(mt.group(1)), int(mt.group(2)))] = float(settle)

    opts = {}
    for code, settle in zip(day_df["code"], day_df["settle"]):
        if pd.isna(settle) or settle <= 0:
            continue
        mt = fiv.MO_PAT.match(str(code).strip())
        if not mt:
            continue
        ym = (2000 + int(mt.group(1)), int(mt.group(2)))
        opts.setdefault(ym, {})[(int(mt.group(4)), mt.group(3) == "C")] = float(settle)

    exps = []
    for (y, m), F in im.items():
        exp = fiv._third_friday(y, m)
        dte = (exp - trade_date).days
        if dte < 1 or (y, m) not in opts:
            continue
        om = opts[(y, m)]
        K0 = int(round(F / 100.0) * 100)
        if (K0, True) in om and (K0, False) in om:
            K = K0
        else:
            cands = sorted({k for (k, c) in om if (k, True) in om and (k, False) in om},
                           key=lambda k: abs(k - F))
            if not cands:
                continue
            K = cands[0]
        C0, P0 = om[(K, True)], om[(K, False)]
        T = dte / 365.0
        ivs = [v for v in (fiv.implied_vol(F, K, T, R, C0, True),
                           fiv.implied_vol(F, K, T, R, P0, False)) if v]
        if not ivs:
            continue
        iv = sum(ivs) / len(ivs) * 100.0
        key = "%02d%02d" % (y % 100, m)
        exps.append((exp, key, exp.isoformat(), "IM%s / MO%s" % (key, key), dte,
                     round(F, 1), K, round(iv, 2), round(C0, 1), round(P0, 1)))
    if not exps:
        raise RuntimeError("最新交易日 %s 没有可配对的 IM/MO 合约" % BASE_DATE)

    exps.sort(key=lambda x: x[0])
    EXPIRIES = [e[1:] for e in exps]

    PRICE_MIN = int(math.floor(S0 * 0.4 / 500.0) * 500)
    PRICE_MAX = int(math.ceil(S0 * 2.5 / 500.0) * 500)
    LEVELS = list(range(PRICE_MIN, PRICE_MAX + 1, 500))
    return trade_date, S0, EXPIRIES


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
    load_latest_market()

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

    print("数据基准日 %s  现指 %.2f  点位区间 %d ~ %d（%d 档）"
          % (BASE_DATE, S0, PRICE_MIN, PRICE_MAX, len(LEVELS)))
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
