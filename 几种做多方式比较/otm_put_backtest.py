# -*- coding: utf-8 -*-
"""期货 + 买沽：平值 vs 深度虚值 历史回测（IM/MO 上市以来）。

用中金所月度归档中的 MO 实际结算价（而非 Black-76 理论价），
按标的月合约 IM 结算价作为 F0，选取最接近目标虚值档位的认沽合约，
每月到期日收盘滚动，持有到下一到期日，按指数收盘结算。

输出：深度虚值保护_回测.csv
"""
import io
import math
import os
import time
import zipfile
from datetime import datetime

import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
R = 0.015
FUT_MARGIN = 0.12
LEVERS = [0.5, 1, 1.5, 2, 2.5, 3]
TARGETS = [1.0, 0.95, 0.90, 0.85, 0.80, 0.75, 0.70]
URL = "http://www.cffex.com.cn/sj/historysj/{ym}/zip/{ym}.zip"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/108.0.0.0"}


def download_month(y, m):
    ym = "%04d%02d" % (y, m)
    for attempt in range(3):
        try:
            r = requests.get(URL.format(ym=ym), headers=HEADERS, timeout=60)
            if r.status_code == 200 and r.content[:2] == b"PK":
                return zipfile.ZipFile(io.BytesIO(r.content))
        except Exception:
            pass
        time.sleep(1.0 + attempt)
    return None


def read_day(zf, d):
    name = d.strftime("%Y%m%d") + "_1.csv"
    if name not in zf.namelist():
        return None
    try:
        txt = zf.read(name).decode("gb2312", errors="ignore")
        df = pd.read_csv(io.StringIO(txt), dtype=str)
    except Exception:
        return None
    df.columns = [str(c).strip() for c in df.columns]
    return df


def run_stats(cs, t, L):
    eq, peak, mdd = 1.0, 1.0, 0.0
    for c in cs:
        K = c["picked"][t]
        p = c["prices"][K]["px"]
        q = L / c["S0"]
        r = (q * (c["ST"] - c["F0"])
             + q * (max(K - c["ST"], 0.0) - p)
             + (1.0 - FUT_MARGIN * L - q * p) * R * c["T"])
        eq *= max(1.0 + r, 0.0)
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1.0)
    yrs = (cs[-1]["expiry"] - cs[0]["entry"]).days / 365.0
    cagr = ((eq ** (1.0 / yrs) - 1.0) * 100) if eq > 0 else -100.0
    prem = sum(c["prices"][c["picked"][t]]["px"] / c["S0"] for c in cs) / len(cs) * 100
    itm = sum(1 for c in cs if c["ST"] < c["picked"][t]) / len(cs) * 100
    return cagr, mdd * 100, prem, itm


def main():
    idx = pd.read_excel(os.path.join(ROOT, "data", "指数行情序列.xlsx"), sheet_name="000852.SH")
    idx = idx.rename(columns={"Unnamed: 0": "date"})
    idx["date"] = pd.to_datetime(idx["date"])
    close = dict(zip(idx["date"], idx["CLOSE"]))

    iv = pd.read_csv(os.path.join(ROOT, "隐含波动率", "iv_history.csv"),
                     parse_dates=["date", "expiry"])
    cycles = []
    for expiry, g in iv.sort_values("date").groupby("expiry", sort=True):
        r0 = g.iloc[0]
        entry = r0["date"]
        if entry not in close or expiry not in close:
            continue
        cycles.append({
            "entry": entry, "expiry": expiry, "S0": float(close[entry]),
            "ST": float(close[expiry]), "F0_hint": float(r0["fwd"]),
            "T": float(r0["dte"]) / 365.0,
        })

    cache = {}
    for c in cycles:
        key = (c["entry"].year, c["entry"].month)
        if key not in cache:
            cache[key] = download_month(*key)
        zf = cache[key]
        c["prices"] = {}
        if zf is None:
            continue
        df = read_day(zf, c["entry"])
        if df is None or "合约代码" not in df.columns:
            continue
        code = c["expiry"].strftime("%y%m")
        frow = df[df["合约代码"] == ("IM" + code)]
        F0 = None
        if not frow.empty:
            F0 = pd.to_numeric(frow["今结算"], errors="coerce").iloc[0]
        if pd.isna(F0) or not F0:
            F0 = c["F0_hint"]
        c["F0"] = float(F0)

        puts = df[df["合约代码"].str.match("MO%s-P-" % code, na=False)].copy()
        for _, row in puts.iterrows():
            try:
                K = int(str(row["合约代码"]).split("-")[-1])
            except Exception:
                continue
            px = pd.to_numeric(row.get("今结算"), errors="coerce")
            if pd.isna(px) or px <= 0:
                continue
            vol = pd.to_numeric(row.get("成交量"), errors="coerce")
            oi = pd.to_numeric(row.get("持仓量"), errors="coerce")
            c["prices"][K] = {
                "px": float(px),
                "vol": 0.0 if pd.isna(vol) else float(vol),
                "oi": 0.0 if pd.isna(oi) else float(oi),
            }

    # 只保留能取到全部档位的周期，保证横向可比
    valid = [c for c in cycles if c.get("prices") and c.get("F0")]
    print("原始周期 %d，取到期权报价 %d" % (len(cycles), len(valid)))

    # 每个目标档位在每周期的最近行权价
    for c in valid:
        ks = sorted(c["prices"])
        c["picked"] = {}
        for t in TARGETS:
            target = t * c["F0"]
            K = min(ks, key=lambda k: abs(k - target))
            if abs(K - target) > 300:
                continue
            c["picked"][t] = K

    # 选择覆盖率最高的公共样本（从深度到浅依次要求，70% 若覆盖不足则剔除）
    print("各档位可用周期数：", {int(t * 100): sum(t in c["picked"] for c in valid) for t in TARGETS})
    use_targets = list(TARGETS)
    while len(use_targets) > 2:
        common = [c for c in valid if all(t in c["picked"] for t in use_targets)]
        if len(common) >= 0.85 * len(valid):
            break
        use_targets.pop()
    common = [c for c in valid if all(t in c["picked"] for t in use_targets)]
    print("公共样本 %d 个周期，档位 %s" % (len(common), [int(t * 100) for t in use_targets]))
    if not common:
        return

    start, end = common[0]["entry"], common[-1]["expiry"]
    years = (end - start).days / 365.0
    rows, summary = [], []

    for t in use_targets:
        for L in LEVERS:
            eq = 1.0
            peak = 1.0
            mdd = 0.0
            rets = []
            prem_ratios = []
            itm = 0
            wipe = ""
            for c in common:
                K = c["picked"][t]
                p = c["prices"][K]["px"]
                q = L / c["S0"]
                r = (q * (c["ST"] - c["F0"])
                     + q * (max(K - c["ST"], 0.0) - p)
                     + (1.0 - FUT_MARGIN * L - q * p) * R * c["T"])
                r = max(r, -1.0)
                rets.append(r)
                prem_ratios.append(p / c["S0"])
                if c["ST"] < K:
                    itm += 1
                eq *= (1.0 + r)
                if eq <= 1e-9:
                    eq = 0.0
                    if not wipe:
                        wipe = str(c["expiry"].date())
                peak = max(peak, eq)
                mdd = min(mdd, eq / peak - 1.0)
                rows.append([
                    int(t * 100), L, str(c["expiry"].date()), round(c["F0"], 1), K,
                    round(K / c["F0"], 3), round(p, 2), round(p / c["S0"] * 100, 4),
                    round(c["ST"], 1), round(r * 100, 2), round(eq, 4),
                ])
            total = eq - 1.0
            cagr = (eq ** (1.0 / years) - 1.0) if eq > 0 else -1.0
            summary.append({
                "moneyness": int(t * 100), "L": L,
                "cagr": cagr * 100, "total": total * 100, "mdd": mdd * 100,
                "avg_prem": sum(prem_ratios) / len(prem_ratios) * 100,
                "itm": itm / len(common) * 100,
                "worst": min(rets) * 100, "wipe": wipe,
            })

    out = pd.DataFrame(rows, columns=[
        "目标虚值档位", "杠杆", "到期日", "期货价", "行权价", "K/F",
        "权利金", "权利金/指数%", "到期指数", "期间收益率%", "净值"])
    out.to_csv(os.path.join(HERE, "深度虚值保护_回测.csv"), index=False, encoding="utf-8-sig")

    s = pd.DataFrame(summary)
    print("\n区间 %s ~ %s（%.2f 年），实际 MO 结算价" % (start.date(), end.date(), years))
    print("\n年化收益（%），行=虚值档位（100=平值）")
    pv = s.pivot(index="moneyness", columns="L", values="cagr")
    print(pv.round(1).to_string())
    print("\n最大回撤（%）")
    pv2 = s.pivot(index="moneyness", columns="L", values="mdd")
    print(pv2.round(1).to_string())
    print("\n平均权利金/指数（%）、虚值到期占比（%）")
    pv3 = s[s.L == 1][["moneyness", "avg_prem", "itm"]]
    print(pv3.round(2).to_string(index=False))

    # 各档位在自己的可用样本上单独统计（用于观察 85% 等更深档位）
    print("\n各档位独立样本（周期数可能不同）")
    print("档位  周期  1x年化  2x年化  3x年化  1x回撤  2x回撤  3x回撤  平均权利金%  ITM%")
    for t in TARGETS:
        cs = [c for c in valid if t in c["picked"]]
        if len(cs) < 8:
            continue
        vals = [run_stats(cs, t, L) for L in [1, 2, 3]]
        prem, itm = vals[0][2], vals[0][3]
        print("%3d%%  %3d  %6.1f  %6.1f  %6.1f  %6.1f  %6.1f  %6.1f  %8.2f  %5.1f"
              % (t * 100, len(cs), vals[0][0], vals[1][0], vals[2][0],
                 vals[0][1], vals[1][1], vals[2][1], prem, itm))
        if t in (0.85, 0.80):
            miss = [str(c["expiry"].date()) for c in valid if t not in c["picked"]]
            print("      缺失月份：%s" % (", ".join(miss) if miss else "无"))
            for L in [1, 2, 3]:
                a = run_stats(cs, 1.0, L)
                b = run_stats(cs, t, L)
                print("      同一样本 %d×：平值年化 %.1f%%/回撤 %.1f%%；%d%%年化 %.1f%%/回撤 %.1f%%"
                      % (L, a[0], a[1], t * 100, b[0], b[1]))
    print("\n已写入 深度虚值保护_回测.csv")


if __name__ == "__main__":
    main()
