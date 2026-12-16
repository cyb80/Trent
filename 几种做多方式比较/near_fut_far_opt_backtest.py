# -*- coding: utf-8 -*-
"""期货近月滚动 + 期权远月滚动 回测（与已有组合策略对比）。

策略口径
--------
* 期货腿：始终持有最近月 IM，按月度到期日收盘滚动，月度收益 = L*(S_t1 - F_t0)/S_t0。
* 期权腿：买入平值认沽（行权价取最接近该到期月远期的 100 点整数倍），
  持有多个月不换月，到期结算后立刻买入下一份，实现“远月滚动”。
    - 次季月滚动：每次选剩余期限 >= 60 天的最早一档到期月；
    - 最远月滚动：每次选当日挂牌的最远到期月。
* 期权价格为中金所 MO 合约“今结算”实际价（非理论价），月度按同一合约结算价盯市，
  到期日结算价即内在价值，可直接用于到期赔付。
* 名义口径：期权腿在买入时按 L×本金 名义定规模 q = L/S_roll（S_roll 为买入日指数），
  持有期内单位数不变，故月度收益 = q*(P_t - P_t-1)。
* 期货保证金 12%，未用资金按 1.5% 年化；逐月复利，单月亏损超本金按爆仓归零。
* 阶段划分：对中证1000 月末收盘做 5% 阈值 zigzag。

数据
----
* 指数：data/指数行情序列.xlsx -> 000852.SH
* IM 期货全月份日收盘：data/v6_futures.csv
* 近月远期/到期日：隐含波动率/iv_history.csv
* MO 期权日结算：中金所月度归档 zip，本脚本自动下载并缓存为 MO认沽日结算缓存.csv
"""
import io
import json
import math
import os
import re
import time
import zipfile
from datetime import date, datetime, timedelta

import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
R = 0.015
FUT_MARGIN = 0.12
PUT_MARGIN = 0.15
LEVERS = [1, 2]
ZIGZAG_TH = 0.05

URL = "http://www.cffex.com.cn/sj/historysj/{ym}/zip/{ym}.zip"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/108.0.0.0 Safari/537.36"}
MO_PAT = re.compile(r"^MO(\d{2})(\d{2})-([CP])-(\d+)$")
CACHE = os.path.join(HERE, "MO认沽日结算缓存.csv")


def third_friday(y, m):
    d = date(y, m, 1)
    first_fri = 1 + (4 - d.weekday()) % 7
    return date(y, m, first_fri + 14)


def contract_expiry(code):
    """IMYYMM / MOYYMM -> 第三个星期五"""
    y = 2000 + int(code[2:4])
    m = int(code[4:6])
    return third_friday(y, m)


def zigzag(dates, prices, th=ZIGZAG_TH):
    pivots = [(dates[0], prices[0])]
    trend = 0
    ext_d, ext_p = dates[0], prices[0]
    for d, p in zip(dates[1:], prices[1:]):
        if trend >= 0:
            if p > ext_p:
                ext_d, ext_p = d, p
            elif p <= ext_p * (1 - th):
                pivots.append((ext_d, ext_p))
                trend = -1
                ext_d, ext_p = d, p
        elif trend <= 0:
            if p < ext_p:
                ext_d, ext_p = d, p
            elif p >= ext_p * (1 + th):
                pivots.append((ext_d, ext_p))
                trend = 1
                ext_d, ext_p = d, p
    if pivots[-1][0] != ext_d:
        pivots.append((ext_d, ext_p))
    if pivots[-1][0] != dates[-1]:
        pivots.append((dates[-1], prices[-1]))
    return pivots


# ---------------------------------------------------------------- MO 数据
def _months(a, b):
    out = []
    y, m = a
    while (y, m) <= b:
        out.append((y, m))
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return out


def fetch_mo_puts():
    """下载中金所月度归档，抽取 MO 认沽“今结算”，缓存到 CSV。

    历史月份已缓存则跳过；最近两个月每次重抓，以便当月新增交易日与修订能及时并入。
    """
    if os.path.exists(CACHE):
        old = pd.read_csv(CACHE, dtype={"date": str, "month": str})
        have = set(old["month"].unique())
        rows = old[["date", "code", "settle", "month"]].values.tolist()
    else:
        have, rows = set(), []

    today = date.today()
    end = (today.year, today.month)
    recent = {"%04d%02d" % end, "%04d%02d" % ((today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1))}

    idx = pd.read_excel(os.path.join(ROOT, "data", "指数行情序列.xlsx"), sheet_name="000852.SH")
    idx = idx.rename(columns={"Unnamed: 0": "date"})
    idx["date"] = pd.to_datetime(idx["date"])
    close = {d.date(): float(v) for d, v in zip(idx["date"], idx["CLOSE"])}

    for (y, m) in _months((2022, 7), end):
        ym = "%04d%02d" % (y, m)
        if ym in have and ym not in recent:
            continue
        zf = None
        for attempt in range(3):
            try:
                r = requests.get(URL.format(ym=ym), headers=HEADERS, timeout=60)
                if r.status_code == 200 and r.content[:2] == b"PK":
                    zf = zipfile.ZipFile(io.BytesIO(r.content))
                    break
            except Exception:
                pass
            time.sleep(1.0 + attempt)
        if zf is None:
            print("  [warn] %s 归档下载失败" % ym)
            continue
        if ym in have:
            rows = [r for r in rows if r[3] != ym]  # 重抓月份先移除旧行
        n = 0
        for name in sorted(zf.namelist()):
            mt = re.match(r"^(\d{8})_1\.csv$", os.path.basename(name))
            if not mt:
                continue
            d = datetime.strptime(mt.group(1), "%Y%m%d").date()
            S = close.get(d)
            try:
                txt = zf.read(name).decode("gb2312", errors="ignore")
                df = pd.read_csv(io.StringIO(txt), dtype=str)
            except Exception:
                continue
            df.columns = [str(c).strip() for c in df.columns]
            if "合约代码" not in df.columns or S is None:
                continue
            settle = df["今结算"] if "今结算" in df.columns else df.get("今收盘")
            for code, px in zip(df["合约代码"].astype(str).str.strip(), settle):
                mt2 = MO_PAT.match(code)
                if not mt2 or mt2.group(3) != "P":
                    continue
                K = int(mt2.group(4))
                if not (0.4 * S <= K <= 2.0 * S):
                    continue
                try:
                    v = float(px)
                except Exception:
                    continue
                if v > 0:
                    rows.append([d.isoformat(), code, v, ym])
                    n += 1
        print("  %s: %d 条认沽结算" % (ym, n))
        have.add(ym)

    df = pd.DataFrame(rows, columns=["date", "code", "settle", "month"]).drop_duplicates(
        subset=["date", "code"], keep="last")
    df.sort_values(["date", "code"]).to_csv(CACHE, index=False, encoding="utf-8")
    print("MO 认沽缓存：%s（%d 条）" % (os.path.basename(CACHE), len(df)))


def load_mo_puts():
    df = pd.read_csv(CACHE, dtype={"date": str})
    df["date"] = pd.to_datetime(df["date"]).dt.date
    # 实际到期日：合约在归档中的最后一个交易日（遇节假日比“第三个星期五”晚）
    last = df.groupby("code")["date"].max().to_dict()
    df["expiry"] = df["code"].map(lambda c: max(last.get(c, date(1990, 1, 1)), contract_expiry(c[:6])))
    df["K"] = df["code"].map(lambda c: int(c.split("-")[-1]))
    return df


# ---------------------------------------------------------------- 回测
def main():
    if True:
        fetch_mo_puts()

    idx = pd.read_excel(os.path.join(ROOT, "data", "指数行情序列.xlsx"), sheet_name="000852.SH")
    idx = idx.rename(columns={"Unnamed: 0": "date"})
    idx["date"] = pd.to_datetime(idx["date"])
    idx = idx.sort_values("date")
    close = {d.date(): float(v) for d, v in zip(idx["date"], idx["CLOSE"])}

    fut = pd.read_csv(os.path.join(ROOT, "data", "v6_futures.csv"), parse_dates=["date"])
    fut = fut[fut["contract"].str.startswith("IM")].copy()
    fut_last = fut.groupby("contract")["date"].max().dt.date.to_dict()
    fut["expiry"] = pd.to_datetime(fut["contract"].map(
        lambda c: max(fut_last.get(c, date(1990, 1, 1)), contract_expiry(c))))
    fut["d"] = fut["date"].dt.date
    fut_by_date = {d: g.sort_values("expiry") for d, g in fut.groupby("d")}

    mo = load_mo_puts()
    # (date, code) -> settle ; code -> expiry/K
    px = {(r.date, r.code): r.settle for r in mo.itertuples()}
    meta = {r.code: (r.expiry, r.K) for r in mo.itertuples()}
    by_date = {}
    for r in mo.itertuples():
        by_date.setdefault(r.date, []).append((r.expiry, r.K, r.code, r.settle))

    iv = pd.read_csv(os.path.join(ROOT, "隐含波动率", "iv_history.csv"), parse_dates=["date", "expiry"])
    cycles = []
    for expiry, g in iv.sort_values("date").groupby("expiry", sort=True):
        r0 = g.iloc[0]
        e0, e1 = r0["date"].date(), expiry.date()
        if e0 not in close or e1 not in close:
            continue
        cycles.append({"entry": e0, "expiry": e1, "S0": close[e0], "ST": close[e1],
                       "F0": float(r0["fwd"]), "T": float(r0["dte"]) / 365.0})
    marks = [cycles[0]["entry"]] + [c["expiry"] for c in cycles]

    def forward_on(d, exp):
        """由当日 IM 各月份收盘线性插值（基差按天数）得到 exp 到期月的远期。"""
        g = fut_by_date.get(d)
        if g is None or not len(g):
            return None
        tgt = (exp - d).days
        pts = [((row.expiry.date() - d).days, float(row.close)) for row in g.itertuples()]
        pts = sorted(set(pts))
        if len(pts) == 1:
            return pts[0][1]
        if tgt <= pts[0][0]:
            (t0, f0), (t1, f1) = pts[0], pts[1]
        elif tgt >= pts[-1][0]:
            (t0, f0), (t1, f1) = pts[-2], pts[-1]
        else:
            for i in range(len(pts) - 1):
                if pts[i][0] <= tgt <= pts[i + 1][0]:
                    (t0, f0), (t1, f1) = pts[i], pts[i + 1]
                    break
        if t1 == t0:
            return f0
        w = (tgt - t0) / (t1 - t0)
        return f0 + w * (f1 - f0)

    def pick_option(d, mode, prev_exp):
        """在 d 日选远月平值认沽。prev_exp 为上一份期权的到期日（须严格更远）。"""
        rows = by_date.get(d)
        if not rows:
            return None
        exps = sorted({e for (e, K, c, s) in rows if e > d and (prev_exp is None or e > prev_exp)})
        if not exps:
            return None
        if mode == "quarter":
            cand = [e for e in exps if (e - d).days >= 60]
            exp = cand[0] if cand else exps[-1]
        elif mode == "quarterly":
            # 固定季月（3/6/9/12）到期：取下一个季月合约
            cand = [e for e in exps if e.month in (3, 6, 9, 12)]
            exp = cand[0] if cand else exps[-1]
        else:  # farthest
            exp = exps[-1]
        F = forward_on(d, exp)
        if F is None:
            return None
        target = int(round(F / 100.0) * 100)
        cands = [(abs(K - target), K, c, s) for (e, K, c, s) in rows if e == exp]
        if not cands:
            return None
        cands.sort()
        _, K, code, settle = cands[0]
        return {"exp": exp, "K": K, "code": code, "px": settle, "F": F}

    def simulate(mode):
        """返回逐月收益（1x 基准，按 q 换算杠杆）。"""
        pos = None            # 当前持有的期权
        q = None              # 单位数 / 本金（= L/S_roll，1x 时即 1/S_roll）
        prem = None           # q*P_entry
        out = []
        for i in range(1, len(marks)):
            d0, d1 = marks[i - 1], marks[i]
            # 若手上没有期权（首月或刚好到期），在 d0 买入
            if pos is None or pos["exp"] <= d0:
                new = pick_option(d0, mode, pos["exp"] if pos else None)
                if new is None:
                    raise RuntimeError("无法在 %s 选定远月认沽（mode=%s）" % (d0, mode))
                pos = new
                q = 1.0 / close[d0]
                prem = q * new["px"]
            P0 = px[(d0, pos["code"])]
            P1 = px.get((d1, pos["code"]))
            if P1 is None:
                if pos["exp"] > d1:
                    raise RuntimeError("缺少 %s 的 %s 结算价" % (d1, pos["code"]))
                P1 = max(pos["K"] - close[d1], 0.0)
            dt = (d1 - d0).days / 365.0
            out.append({"d0": d0, "d1": d1, "S0": close[d0], "S1": close[d1],
                        "F0": cycles[i - 1]["F0"], "dP": P1 - P0, "q": q, "prem": prem,
                        "dt": dt, "code": pos["code"], "K": pos["K"], "exp": pos["exp"],
                        "P0": P0, "P1": P1, "roll": pos["exp"] >= d1})
            if pos["exp"] <= d1:
                pos = None
        return out

    def ret_row(row, L, kind):
        S0 = row["S0"]
        fut_r = L * (row["S1"] - row["F0"]) / S0
        if kind == "fut":
            return fut_r + (1 - FUT_MARGIN * L) * R * row["dt"]
        opt_r = row["q"] * L * row["dP"]
        cash = 1 - FUT_MARGIN * L - row["prem"] * L
        return fut_r + opt_r + cash * R * row["dt"]

    sims = {"quarter": simulate("quarter"), "quarterly": simulate("quarterly"),
            "farthest": simulate("farthest")}

    # 基准：近月期货 + 近月平值沽（逐月换月，同样用 MO 实际结算价）
    near_combo, near_fut = [], []
    for c in cycles:
        rows = by_date.get(c["entry"], [])
        cand = [(abs(K - int(round(c["F0"] / 100.0) * 100)), K, code, s)
                for (e, K, code, s) in rows if e == c["expiry"]]
        if not cand:
            raise RuntimeError("缺少 %s 到期 %s 的认沽报价" % (c["entry"], c["expiry"]))
        cand.sort()
        _, K, code, p0 = cand[0]
        base = {"d0": c["entry"], "d1": c["expiry"], "S0": c["S0"], "S1": c["ST"],
                "F0": c["F0"], "dt": c["T"], "q": 1.0 / c["S0"]}
        near_combo.append(dict(base, dP=max(K - c["ST"], 0.0) - p0, prem=p0 / c["S0"],
                               code=code, K=K, exp=c["expiry"], P0=p0, P1=max(K - c["ST"], 0.0)))
        near_fut.append(dict(base, dP=0.0, prem=0.0, code="", K=0, exp=c["expiry"],
                             P0=0.0, P1=0.0))

    def stats(rets):
        eq = [1.0]
        peak, mdd = 1.0, 0.0
        for r in rets:
            r = max(r, -1.0)
            eq.append(eq[-1] * (1 + r))
            peak = max(peak, eq[-1])
            if eq[-1] > 0:
                mdd = min(mdd, eq[-1] / peak - 1)
        years = (cycles[-1]["expiry"] - cycles[0]["entry"]).days / 365.0
        return {"cagr": (eq[-1] ** (1 / years) - 1 if eq[-1] > 0 else -1) * 100,
                "mdd": mdd * 100, "total": (eq[-1] - 1) * 100,
                "win": sum(1 for r in rets if r > 0) / len(rets) * 100,
                "worst": min(rets) * 100, "vol": float(pd.Series(rets).std() * 100),
                "eq": eq}

    labels = {
        "fut": "近月期货单独",
        "near_combo": "近月期货+近月平值沽(逐月)",
        "quarter": "近月期货+次季月平值沽(远月滚动)",
        "quarterly": "近月期货+季月平值沽(固定季月换仓)",
        "farthest": "近月期货+最远月平值沽(远月滚动)",
    }
    res = {}
    for L in LEVERS:
        res[("fut", L)] = stats([ret_row(r, L, "fut") for r in near_fut])
        res[("near_combo", L)] = stats([ret_row(r, L, "opt") for r in near_combo])
        res[("quarter", L)] = stats([ret_row(r, L, "opt") for r in sims["quarter"]])
        res[("quarterly", L)] = stats([ret_row(r, L, "opt") for r in sims["quarterly"]])
        res[("farthest", L)] = stats([ret_row(r, L, "opt") for r in sims["farthest"]])

    print("\n区间 %s ~ %s，%d 个月度周期" % (marks[0], marks[-1], len(cycles)))
    print("\n总体表现")
    print("%-34s %5s %8s %9s %8s %8s %8s" % ("策略", "杠杆", "年化%", "最大回撤%", "月胜率%", "最差月%", "月波动%"))
    for kind in ["fut", "near_combo", "quarter", "quarterly", "farthest"]:
        for L in LEVERS:
            s = res[(kind, L)]
            print("%-34s %4dx %8.2f %9.2f %8.1f %8.2f %8.2f"
                  % (labels[kind], L, s["cagr"], s["mdd"], s["win"], s["worst"], s["vol"]))

    # 阶段分析（按中证1000涨跌）
    piv = zigzag([pd.Timestamp(d) for d in marks], [close[d] for d in marks])
    phases = []
    rows = []
    for i in range(len(piv) - 1):
        (d0, p0), (d1, p1) = piv[i], piv[i + 1]
        d0, d1 = d0.date(), d1.date()
        sel_q = [sims["quarter"][j] for j, r in enumerate(sims["quarter"]) if d0 < r["d1"] <= d1]
        sel_q2 = [sims["quarterly"][j] for j, r in enumerate(sims["quarterly"]) if d0 < r["d1"] <= d1]
        sel_f = [sims["farthest"][j] for j, r in enumerate(sims["farthest"]) if d0 < r["d1"] <= d1]
        sel_n = [near_combo[j] for j, r in enumerate(near_combo) if d0 < r["d1"] <= d1]
        sel_p = [near_fut[j] for j, r in enumerate(near_fut) if d0 < r["d1"] <= d1]
        if not sel_q:
            continue
        row = {"阶段": "%s~%s" % (d0, d1), "指数涨跌": (p1 / p0 - 1) * 100, "月数": len(sel_q)}
        for kind, sel in [("fut", sel_p), ("near_combo", sel_n), ("quarter", sel_q),
                          ("quarterly", sel_q2), ("farthest", sel_f)]:
            eq = 1.0
            for r in sel:
                eq *= 1 + max(ret_row(r, 1, "fut" if kind == "fut" else "opt"), -1)
            row[labels[kind]] = (eq - 1) * 100
        rows.append(row)
    print("\n按中证1000涨跌分阶段（1x 复利收益%）")
    phdf = pd.DataFrame(rows)
    print(phdf.round(1).to_string(index=False))

    roll_log = []
    for key in ["quarter", "quarterly", "farthest"]:
        seq = sims[key]
        prev = None
        for r in seq:
            if prev is None or prev["exp"] != r["exp"]:
                roll_log.append({"策略": labels[key], "买入日": r["d0"], "到期日": r["exp"],
                                 "行权价": r["K"], "权利金": round(r["P0"], 1),
                                 "剩余天数": (r["exp"] - r["d0"]).days})
            prev = r
    print("\n远月期权滚动记录")
    print(pd.DataFrame(roll_log).to_string(index=False))

    # 期权成本对比
    years = (cycles[-1]["expiry"] - cycles[0]["entry"]).days / 365.0

    def cost_summary(rows):
        rolls, prev = [], None
        for r in rows:
            if prev is None or prev["exp"] != r["exp"]:
                rolls.append(r)
            prev = r
        # 期权腿净损益：持有期逐月盯市之和 = 到期赔付 - 权利金
        net = sum(r["q"] * r["dP"] for r in rows)
        return {"rolls": len(rolls),
                "premium": sum(r["prem"] for r in rolls) * 100,
                "net_annual": net * 100 / years,
                "days": sum((r["exp"] - r["d0"]).days for r in rolls) / len(rolls)}

    costs = {"near_combo": cost_summary(near_combo), "quarter": cost_summary(sims["quarter"]),
             "quarterly": cost_summary(sims["quarterly"]),
             "farthest": cost_summary(sims["farthest"])}
    print("\n期权腿成本（%d个月，1x 名义）" % len(cycles))
    print("%-34s %8s %14s %14s %10s" % ("策略", "换仓次数", "累计权利金%本金", "净损益%/年", "平均持有天"))
    for k, v in costs.items():
        print("%-34s %8d %14.1f %14.2f %10.0f"
              % (labels[k], v["rolls"], v["premium"], v["net_annual"], v["days"]))

    out = {
        "meta": {"start": str(marks[0]), "end": str(marks[-1]), "cycles": len(cycles)},
        "labels": labels,
        "stats": {"%s_%dx" % (k, L): {kk: round(vv, 3) if kk != "eq" else [round(x, 4) for x in vv]
                                      for kk, vv in s.items()}
                  for (k, L), s in res.items()},
        "costs": {labels[k]: v for k, v in costs.items()},
        "phases": rows,
        "rolls": roll_log,
    }
    with open(os.path.join(HERE, "近月期货_远月期权回测.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    phdf.to_csv(os.path.join(HERE, "近月期货_远月期权_阶段收益.csv"), index=False, encoding="utf-8-sig")
    pd.DataFrame(roll_log).to_csv(os.path.join(HERE, "近月期货_远月期权_滚动记录.csv"),
                                  index=False, encoding="utf-8-sig")

    # 供 index.html 直接引用的数据文件
    kinds = ["fut", "near_combo", "quarter", "quarterly", "farthest"]
    js = {
        "meta": {"start": str(marks[0]), "end": str(marks[-1]),
                 "cycles": len(cycles), "years": round(years, 2)},
        "dates": [str(d) for d in marks],
        "benchmark": [round(close[d] / close[marks[0]], 4) for d in marks],
        "levers": LEVERS,
        "labels": labels,
        "order": kinds,
        "stats": {k: {str(L): {kk: round(vv, 2) for kk, vv in res[(k, L)].items() if kk != "eq"}
                      for L in LEVERS} for k in kinds},
        "eq": {k: {str(L): [round(v, 4) for v in res[(k, L)]["eq"]] for L in LEVERS} for k in kinds},
        "phases": rows,
        "costs": {labels[k]: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in costs.items()},
        "rolls": roll_log,
    }
    with open(os.path.join(HERE, "far_option_backtest.js"), "w", encoding="utf-8") as f:
        f.write("// 由 near_fut_far_opt_backtest.py 自动生成\n")
        f.write("window.FAR_OPT_BACKTEST = ")
        json.dump(js, f, ensure_ascii=False, separators=(",", ":"), default=str)
        f.write(";\n")

    # 净值曲线对比图（服务器无 matplotlib/中文字体时跳过，不影响 js/json/csv 输出）
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as e:
        print("  [warn] matplotlib 不可用，跳过 PNG：%s" % e)
        plt = None
    if plt is not None:
        _plot_png(plt, marks, close, res, labels, LEVERS)
    print("\n已输出 近月期货_远月期权回测.json / 近月期货_远月期权_阶段收益.csv / "
          "近月期货_远月期权_滚动记录.csv / 近月期货_远月期权_净值对比.png")


def _plot_png(plt, marks, close, res, labels, LEVERS):
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial Unicode MS"]
    plt.rcParams["axes.unicode_minus"] = False
    x = pd.to_datetime(marks)
    fig, axes = plt.subplots(1, 2, figsize=(14.5, 6.4), dpi=170)
    colors = {"fut": "#8c8c8c", "near_combo": "#5b8ff9", "quarter": "#d62728",
              "quarterly": "#7f4fd4", "farthest": "#f39c12"}
    for ax, L in zip(axes, LEVERS):
        ax.plot(x, [close[d] / close[marks[0]] for d in marks], color="#bbbbbb",
                linewidth=1.4, linestyle=":", label="中证1000指数")
        for kind in ["fut", "near_combo", "quarter", "quarterly", "farthest"]:
            ax.plot(x, res[(kind, L)]["eq"], color=colors[kind], linewidth=1.9,
                    label="%s（%.1f%% / %.1f%%）" % (labels[kind], res[(kind, L)]["cagr"],
                                                    res[(kind, L)]["mdd"]))
        ax.set_yscale("log")
        ax.set_title("%dx 名义杠杆：净值曲线（括号内为年化/最大回撤）" % L, fontsize=12, pad=10)
        ax.grid(color="#ececec", linewidth=0.8)
        ax.set_axisbelow(True)
        for sp in ["top", "right"]:
            ax.spines[sp].set_visible(False)
        ax.legend(fontsize=8.5, frameon=False, loc="upper left")
        ax.tick_params(axis="x", labelsize=9)
    fig.suptitle("近月期货 + 远月平值认沽（远月滚动）与逐月组合对比  %s ~ %s"
                 % (str(marks[0])[:7], str(marks[-1])[:7]), fontsize=14)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(os.path.join(HERE, "近月期货_远月期权_净值对比.png"), bbox_inches="tight", facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    main()
