# -*- coding: utf-8 -*-
"""趋势模型（中金 2027 年度展望 · 权益市场周期模型）

趋势强弱指标 T:
  1. 月度均线偏离 = 3月均线 / 12月均线 - 1
  2. rank_trend   = 偏离值在过去 60 个月滚动窗口内的分位数(最少24个月历史)
  3. rank_rotation= 行业轮动速度在过去 60 个月滚动窗口内的分位数(最少24个月历史)
  4. T = 2 × (rank_trend - 0.5) × (1 - rank_rotation)

趋势变化指标 Delta:
  Delta = mean(T, 近3个月) - mean(T, 近12个月)

行业轮动速度(中金 2026 年度展望口径):
  各一级行业月度收益横截面排名 → 本月与上月排名变化绝对值之和
  → 取 36 个月滚动均值

数据:
  - 上证50 / 沪深300 / 中证500 / 中证1000: data/指数行情序列.xlsx (fetch_rsrs.py 每日更新)
  - 中证全指(000985): 腾讯日K(多源兜底), 本地缓存 趋势模型/data/csi_all_daily.csv
  - 行业: 申万一级 31 个行业月度收盘(申万宏源官网), 本地缓存 趋势模型/data/sw_industry_monthly.csv
    (中金原文使用中信一级 30 个行业, 此处以申万一级作代理, 仅影响 rank_rotation 的绝对数值)

输出: 趋势模型/data/trend_data.js  (window.TREND_MODEL_DATA)
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests

try:
    import urllib3
    urllib3.disable_warnings()
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA_DIR = os.path.join(HERE, 'data')
XLSX_PATH = os.path.join(ROOT, 'data', '指数行情序列.xlsx')
CSI_DAILY_CACHE = os.path.join(DATA_DIR, 'csi_all_daily.csv')
SW_MONTHLY_CACHE = os.path.join(DATA_DIR, 'sw_industry_monthly.csv')
OUT_JS = os.path.join(DATA_DIR, 'trend_data.js')

INDEXES = [
    {'name': '上证50', 'code': '000016', 'sheet': '000016', 'tx': 'sh000016'},
    {'name': '沪深300', 'code': '000300', 'sheet': '000300', 'tx': 'sh000300'},
    {'name': '中证500', 'code': '000905', 'sheet': '000905', 'tx': 'sh000905'},
    {'name': '中证1000', 'code': '000852', 'sheet': '000852', 'tx': 'sh000852'},
]
MARKET_NAME = '中证全指'
MARKET_CODE = '000985'

# 申万一级行业(31个)
SW_INDUSTRIES = [
    ('801010', '农林牧渔'), ('801030', '基础化工'), ('801040', '钢铁'), ('801050', '有色金属'),
    ('801080', '电子'), ('801880', '汽车'), ('801110', '家用电器'), ('801120', '食品饮料'),
    ('801130', '纺织服饰'), ('801140', '轻工制造'), ('801150', '医药生物'), ('801160', '公用事业'),
    ('801170', '交通运输'), ('801180', '房地产'), ('801200', '商贸零售'), ('801210', '社会服务'),
    ('801780', '银行'), ('801790', '非银金融'), ('801230', '综合'), ('801710', '建筑材料'),
    ('801720', '建筑装饰'), ('801730', '电力设备'), ('801890', '机械设备'), ('801740', '国防军工'),
    ('801750', '计算机'), ('801760', '传媒'), ('801770', '通信'), ('801950', '煤炭'),
    ('801960', '石油石化'), ('801970', '环保'), ('801980', '美容护理'),
]

PARAMS = {
    'ma_short': 3,
    'ma_long': 12,
    'pct_window': 60,
    'pct_min_periods': 24,
    'rotation_smooth': 36,
    'delta_short': 3,
    'delta_long': 12,
}

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36'
}


def now_bj():
    return datetime.now(timezone(timedelta(hours=8)))


# ----------------------------------------------------------------------
# 中证全指日线
# ----------------------------------------------------------------------
def fetch_tx_daily(sym, start='2004-01-01'):
    """腾讯日K, 单次上限约640条, 向前翻页取全历史。"""
    rows = {}
    cur_end = '2050-01-01'
    for _ in range(20):
        url = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'
        params = {'param': '%s,day,%s,%s,640,qfq' % (sym, start, cur_end)}
        r = requests.get(url, params=params, headers=HEADERS, timeout=25)
        r.raise_for_status()
        data = (r.json() or {}).get('data')
        d = data.get(sym) if isinstance(data, dict) else None
        arr = (d or {}).get('qfqday') or (d or {}).get('day') or []
        if not arr:
            break
        for p in arr:
            rows[p[0]] = float(p[2])
        first = arr[0][0]
        if first <= start or len(arr) < 600:
            break
        cur_end = (pd.to_datetime(first) - pd.Timedelta(days=1)).strftime('%Y-%m-%d')
    if not rows:
        raise ValueError('腾讯返回空数据')
    s = pd.Series(rows, dtype=float)
    s.index = pd.to_datetime(s.index)
    return s.sort_index()


def fetch_em_daily(sym):
    """东方财富日K兜底。"""
    secid = ('1.' if sym.startswith('sh') else '0.') + sym[2:]
    url = 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
    params = {
        'secid': secid, 'klt': '101', 'fqt': '0',
        'beg': '20040101', 'end': '20500101',
        'fields1': 'f1,f2,f3,f4,f5,f6',
        'fields2': 'f51,f52,f53,f54,f55,f56,f57',
    }
    r = requests.get(url, params=params, headers=HEADERS, timeout=25)
    r.raise_for_status()
    data = (r.json() or {}).get('data') or {}
    klines = data.get('klines') or []
    if not klines:
        raise ValueError('东财返回空数据')
    rows = {p.split(',')[0]: float(p.split(',')[2]) for p in klines}
    s = pd.Series(rows, dtype=float)
    s.index = pd.to_datetime(s.index)
    return s.sort_index()


def fetch_csindex_daily(symbol='000985', start='20120601'):
    """中证指数官网日线, 用于补齐腾讯/东财数据缺失的时段。"""
    url = 'https://www.csindex.com.cn/csindex-home/perf/index-perf'
    params = {
        'indexCode': symbol,
        'startDate': start,
        'endDate': now_bj().strftime('%Y%m%d'),
    }
    r = requests.get(url, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    data = (r.json() or {}).get('data') or []
    rows = {}
    for it in data:
        if not isinstance(it, dict):
            continue
        d = str(it.get('tradeDate') or '')
        c = it.get('close')
        if d and c is not None:
            rows[pd.to_datetime(d).strftime('%Y-%m-%d')] = float(c)
    if not rows:
        raise ValueError('中证指数官网返回空数据')
    s = pd.Series(rows, dtype=float)
    s.index = pd.to_datetime(s.index)
    return s.sort_index()


def load_csi_all_daily():
    """获取中证全指日线, 合并多源与本地缓存填平缺口; 全源失败时退回缓存。"""
    cached = None
    if os.path.exists(CSI_DAILY_CACHE):
        try:
            df = pd.read_csv(CSI_DAILY_CACHE, parse_dates=['date'])
            cached = df.set_index('date')['close'].astype(float).sort_index()
        except Exception as e:
            print(f'  [警告] 中证全指缓存读取失败: {e}')

    sources = [
        ('腾讯', lambda: fetch_tx_daily('sh' + MARKET_CODE)),
        ('东财', lambda: fetch_em_daily('sh' + MARKET_CODE)),
        ('中证指数', lambda: fetch_csindex_daily(MARKET_CODE)),
    ]
    fetched_parts = []
    errors = []
    for name, fn in sources:
        ok = None
        for attempt in range(2):
            try:
                s = fn()
                if s is not None and len(s) > 100:
                    print(f'  中证全指({name})获取成功: {len(s)}条 '
                          f'{s.index.min():%Y-%m-%d} ~ {s.index.max():%Y-%m-%d}')
                    ok = s
                    break
                raise ValueError('数据过少')
            except Exception as e:
                errors.append(f'{name}: {type(e).__name__}: {str(e)[:120]}')
                time.sleep(1.5 * (attempt + 1))
        if ok is not None:
            fetched_parts.append(ok)

    if fetched_parts:
        parts = ([cached] if cached is not None else []) + fetched_parts
        merged = pd.concat(parts)
        # 官方源优先覆盖同日收盘价; 缺口由其他源与缓存补齐
        merged = merged[~merged.index.duplicated(keep='last')].sort_index()
        merged.name = 'close'
        os.makedirs(DATA_DIR, exist_ok=True)
        merged.rename_axis('date').reset_index().to_csv(CSI_DAILY_CACHE, index=False)
        print(f'  中证全指合并后: {len(merged)}条 '
              f'{merged.index.min():%Y-%m-%d} ~ {merged.index.max():%Y-%m-%d}')
        return merged

    if cached is not None and len(cached) > 100:
        print('  [回退] 中证全指使用本地缓存:', ' | '.join(errors))
        return cached
    raise RuntimeError('中证全指数据全部获取失败: ' + ' | '.join(errors))


# ----------------------------------------------------------------------
# 申万一级行业月度收盘
# ----------------------------------------------------------------------
def fetch_sw_month(symbol):
    url = 'https://www.swsresearch.com/institute-sw/api/index_publish/trend/'
    r = requests.get(url, params={'swindexcode': symbol, 'period': 'MONTH'},
                     headers=HEADERS, timeout=25, verify=False)
    r.raise_for_status()
    j = r.json()
    data = j.get('data') or []
    if not data:
        raise ValueError('返回空数据')
    rows = {}
    for item in data:
        dt = str(item.get('bargaindate', ''))[:10]
        close = item.get('closeindex')
        if dt and close is not None:
            rows[dt] = float(close)
    s = pd.Series(rows, dtype=float)
    s.index = pd.to_datetime(s.index)
    s = s[~s.index.duplicated(keep='last')].sort_index()
    return s


def load_sw_monthly():
    """获取申万一级行业月度收盘, 与缓存合并; 失败的行业用缓存补。"""
    cached = None
    if os.path.exists(SW_MONTHLY_CACHE):
        try:
            cached = pd.read_csv(SW_MONTHLY_CACHE, index_col=0, parse_dates=True)
            cached.index = pd.to_datetime(cached.index)
            print(f'  申万行业缓存: {cached.shape[0]}行 × {cached.shape[1]}列')
        except Exception as e:
            print(f'  [警告] 申万行业缓存读取失败: {e}')
            cached = None

    data = {}
    fail = []
    for code, name in SW_INDUSTRIES:
        s = None
        last_err = None
        for attempt in range(3):
            try:
                s = fetch_sw_month(code)
                break
            except Exception as e:
                last_err = e
                time.sleep(1.2 * (attempt + 1))
        if s is not None and len(s) > 10:
            data[code] = s
        else:
            fail.append(f'{code}({name}): {type(last_err).__name__}')
            if cached is not None and code in cached.columns:
                data[code] = cached[code].dropna()

    df = pd.DataFrame(data).sort_index()
    if cached is not None:
        df = pd.concat([cached, df])
        df = df[~df.index.duplicated(keep='last')].sort_index()
    df = df.reindex(columns=[c for c, _ in SW_INDUSTRIES])

    ok_cols = df.notna().any().sum()
    print(f'  申万行业: {ok_cols}/{len(SW_INDUSTRIES)} 个行业可用'
          + (f' (失败/缓存回退: {len(fail)})' if fail else ''))
    if ok_cols < 27:
        raise RuntimeError('申万行业数据不足(可用 %d/31), 保留旧输出' % ok_cols)

    os.makedirs(DATA_DIR, exist_ok=True)
    df.index.name = 'date'
    df.to_csv(SW_MONTHLY_CACHE)
    return df


# ----------------------------------------------------------------------
# 指标计算
# ----------------------------------------------------------------------
def to_monthly(close):
    """日线转月线(每月最后一条), index 转为 Period[M]。"""
    s = close.copy()
    s.index = pd.to_datetime(s.index)
    s = s[~s.index.duplicated(keep='last')].sort_index()
    m = s.groupby(s.index.to_period('M')).last()
    return m


def rolling_pct(s, window=60, min_periods=24):
    """过去 window 个月滚动分位数(最少 min_periods 个有效值), 范围 [0,1]。"""
    vals = s.values.astype(float)
    out = np.full(len(vals), np.nan)
    for i in range(len(vals)):
        if np.isnan(vals[i]):
            continue
        w = vals[max(0, i - window + 1): i + 1]
        w = w[~np.isnan(w)]
        if len(w) < min_periods:
            continue
        out[i] = float((w <= vals[i]).sum()) / len(w)
    return pd.Series(out, index=s.index)


def calc_rotation(ind_monthly, current_period):
    """行业轮动速度与 5 年滚动分位数（尽量拉长历史）。

    申万分类在 2014-02 和 2021-12 发生过调整, 各行业可用历史长度不同:
      - 16 个行业有 1999-12 以来完整历史
      - 28 个行业有 2014-02 以来完整历史(剔除 2021-12 新增的 3 个分类)
    年度展望原文使用中信一级 30 个行业。为尽量延长历史又保持口径一致:
      - 2014-04 之前使用 16 个长历史行业, 排名变化之和按行业数平方量级
        (n^2-1) 折算到 28 个行业的口径;
      - 2014-04 起使用 28 个可比行业。
    拼接后统一计算 36 个月滚动均值与过去 60 个月滚动分位数(最少24个月)。
    官方序列只使用已完成月份; 另返回当前未完成月份的月内估算值。
    """
    df_all = ind_monthly.copy()
    df_all.index = pd.to_datetime(df_all.index).to_period('M')
    df_all = df_all[~df_all.index.duplicated(keep='last')].sort_index()

    stable_cols = [c for c in df_all.columns if df_all[c].notna().sum() >= 100]
    long_cols = [c for c in df_all.columns if df_all[c].notna().sum() >= 300]
    panel_new_all = df_all[stable_cols].dropna(how='any')
    panel_old = df_all[long_cols].dropna(how='any')

    def _raw_rank_change(panel):
        ret = panel.pct_change()
        ret = ret[ret.notna().sum(axis=1) >= panel.shape[1]]
        rank = ret.rank(axis=1, ascending=False, method='min')
        diff = rank.diff().abs()
        return diff.sum(axis=1, min_count=panel.shape[1] - 1)

    raw_old = _raw_rank_change(panel_old)
    raw_new = _raw_rank_change(panel_new_all)
    # 按 E[sum|Δrank|]=(n^2-1)/3 的行业数量级折算, 使 16 行业与 28 行业可比
    scale_old = (len(stable_cols) ** 2 - 1.0) / (len(long_cols) ** 2 - 1.0)
    raw_old = raw_old * scale_old

    cutoff = raw_new.first_valid_index()
    if cutoff is None:
        raw_comb = raw_old.copy()
    else:
        # 新版面板首行有效前的 NaN 不参与拼接, 避免覆盖旧面板同期有效值
        raw_comb = pd.concat([raw_old[raw_old.index < cutoff],
                              raw_new[raw_new.index >= cutoff]]).sort_index()
    raw_comb = raw_comb[~raw_comb.index.duplicated(keep='last')]

    speed_all = raw_comb.rolling(PARAMS['rotation_smooth'],
                                 min_periods=PARAMS['rotation_smooth']).mean()
    rr_all = rolling_pct(speed_all, PARAMS['pct_window'], PARAMS['pct_min_periods'])

    mask_off = raw_comb.index < current_period
    out = pd.DataFrame({
        'rotation_raw': raw_comb[mask_off],
        'rotation_speed': speed_all[mask_off],
        'rank_rotation': rr_all[mask_off],
    })

    # 当前未完成月份: 用月内最新行业收盘计算当月收益排名变化, 仅供估算
    est = None
    if current_period in raw_comb.index and not pd.isna(rr_all.loc[current_period]):
        est = {
            'month': str(current_period),
            'rotation_raw': round(float(raw_comb.loc[current_period]), 2),
            'rotation_speed': round(float(speed_all.loc[current_period]), 2),
            'rank_rotation': round(float(rr_all.loc[current_period]), 4),
        }
    return out, est


def calc_index(daily_close, rotation, rotation_est, current_period):
    """计算单个指数的月度序列与 T / Delta。"""
    m = to_monthly(daily_close)
    official = m[m.index < current_period]

    ma3 = official.rolling(PARAMS['ma_short']).mean()
    ma12 = official.rolling(PARAMS['ma_long']).mean()
    dev = ma3 / ma12 - 1.0
    rank_trend = rolling_pct(dev, PARAMS['pct_window'], PARAMS['pct_min_periods'])

    rr = rotation['rank_rotation']
    rank_rot = rr.reindex(official.index)
    T = 2.0 * (rank_trend - 0.5) * (1.0 - rank_rot)
    delta = (T.rolling(PARAMS['delta_short'], min_periods=PARAMS['delta_short']).mean()
             - T.rolling(PARAMS['delta_long'], min_periods=PARAMS['delta_long']).mean())

    df = pd.DataFrame({
        'close': official,
        'ma3': ma3,
        'ma12': ma12,
        'dev': dev,
        'rank_trend': rank_trend,
        'rank_rotation': rank_rot,
        'T': T,
        'Delta': delta,
    })

    # 当月估算: 用最新收盘作为当月值; 轮动分位优先用当月行业月内估算, 否则沿用上月
    estimate = None
    if len(m) > 0 and m.index[-1] >= current_period:
        cur_period = m.index[-1]
        cur_close = float(m.iloc[-1])
        ext = pd.concat([official, pd.Series([cur_close], index=[cur_period])])
        ext_ma3 = ext.rolling(PARAMS['ma_short']).mean()
        ext_ma12 = ext.rolling(PARAMS['ma_long']).mean()
        ext_dev = ext_ma3 / ext_ma12 - 1.0
        ext_rt = rolling_pct(ext_dev, PARAMS['pct_window'], PARAMS['pct_min_periods'])
        rr_val, rr_source = None, None
        if rotation_est and rotation_est.get('month') == str(cur_period) \
                and rotation_est.get('rank_rotation') is not None:
            rr_val, rr_source = float(rotation_est['rank_rotation']), 'mtd'
        if rr_val is None:
            last_rr = rr.dropna()
            if len(last_rr):
                rr_val, rr_source = float(last_rr.iloc[-1]), 'last_month'
        if rr_val is not None and not pd.isna(ext_rt.iloc[-1]):
            t_est = 2.0 * (float(ext_rt.iloc[-1]) - 0.5) * (1.0 - rr_val)
            t_series = pd.concat([T, pd.Series([t_est], index=[cur_period])])
            d_est = (t_series.rolling(PARAMS['delta_short'], min_periods=PARAMS['delta_short']).mean().iloc[-1]
                     - t_series.rolling(PARAMS['delta_long'], min_periods=PARAMS['delta_long']).mean().iloc[-1])
            if pd.isna(d_est):
                d_est = None
            estimate = {
                'month': str(cur_period),
                'close': round(cur_close, 2),
                'dev': round(float(ext_dev.iloc[-1]), 6),
                'rank_trend': round(float(ext_rt.iloc[-1]), 4),
                'rank_rotation': round(rr_val, 4),
                'rank_rotation_source': rr_source,
                'T': round(t_est, 4) if t_est is not None else None,
                'Delta': round(float(d_est), 4) if d_est is not None else None,
                'regime': regime_of(t_est, d_est),
            }

    return df, estimate


def regime_of(t, d):
    if t is None or d is None:
        return None
    if pd.isna(t) or pd.isna(d):
        return None
    if t > 0 and d > 0:
        return '主升期'
    if t > 0 and d <= 0:
        return '分歧期'
    if t <= 0 and d > 0:
        return '蓄势期'
    return '下行期'


def round_list(series, nd=4):
    return [None if pd.isna(v) else round(float(v), nd) for v in series]


def build_block(df, name, code, estimate):
    valid = df.dropna(subset=['T'])
    latest_row = valid.iloc[-1] if len(valid) else None
    latest = None
    if latest_row is not None:
        latest = {
            'month': str(df.index[-1]),
            'close': round(float(latest_row['close']), 2),
            'dev': round(float(latest_row['dev']), 6),
            'rank_trend': round(float(latest_row['rank_trend']), 4),
            'rank_rotation': round(float(latest_row['rank_rotation']), 4),
            'T': round(float(latest_row['T']), 4),
            'Delta': round(float(latest_row['Delta']), 4) if not pd.isna(latest_row['Delta']) else None,
            'regime': regime_of(latest_row['T'], latest_row['Delta']),
        }
    return {
        'name': name,
        'code': code,
        'dates': [str(p) for p in df.index],
        'close': round_list(df['close'], 2),
        'ma3': round_list(df['ma3'], 2),
        'ma12': round_list(df['ma12'], 2),
        'dev': round_list(df['dev'], 6),
        'rank_trend': round_list(df['rank_trend'], 4),
        'rank_rotation': round_list(df['rank_rotation'], 4),
        'T': round_list(df['T'], 4),
        'Delta': round_list(df['Delta'], 4),
        'latest': latest,
        'estimate': estimate,
    }


# ----------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------
def load_index_daily_from_xlsx():
    if not os.path.exists(XLSX_PATH):
        raise RuntimeError('缺少 %s' % XLSX_PATH)
    sheets = pd.read_excel(XLSX_PATH, index_col=0, sheet_name=None)
    out = {}
    for cfg in INDEXES:
        sheet_name = None
        for sn in sheets.keys():
            if cfg['sheet'] in sn:
                sheet_name = sn
                break
        if sheet_name is None:
            print(f'  [跳过] xlsx 中未找到 {cfg["name"]}({cfg["sheet"]})')
            continue
        df = sheets[sheet_name].copy()
        df.index = pd.to_datetime(df.index)
        col = None
        for c in df.columns:
            if str(c).upper().strip() in ('CLOSE', '收盘价', '收盘'):
                col = c
                break
        if col is None:
            print(f'  [跳过] {cfg["name"]} 缺少收盘价列')
            continue
        s = pd.to_numeric(df[col], errors='coerce').dropna()
        s = s[~s.index.duplicated(keep='last')].sort_index()
        out[cfg['name']] = s
    return out


def main():
    t0 = time.time()
    gen = now_bj()
    current_period = pd.Period(gen.strftime('%Y-%m'), freq='M')
    os.makedirs(DATA_DIR, exist_ok=True)
    print('=' * 60)
    print('趋势模型数据生成', gen.strftime('%Y-%m-%d %H:%M:%S'))
    print('=' * 60)

    print('\n[1/4] 获取中证全指日线...')
    csi_daily = load_csi_all_daily()

    print('\n[2/4] 获取申万一级行业月度数据...')
    sw_monthly = load_sw_monthly()

    print('\n[3/4] 计算行业轮动速度...')
    rotation, rotation_est = calc_rotation(sw_monthly, current_period)
    rot_valid = rotation.dropna(subset=['rank_rotation'])
    print(f'  月度轮动强度: {rotation["rotation_raw"].first_valid_index()} ~ {rotation["rotation_raw"].last_valid_index()}')
    print(f'  36月平滑轮动速度有效: {rotation["rotation_speed"].first_valid_index()} ~ {rotation["rotation_speed"].last_valid_index()}')
    print(f'  5年滚动分位有效: {rot_valid.index.min()} ~ {rot_valid.index.max()}')
    if rotation_est:
        print(f'  当月月内估算: raw={rotation_est["rotation_raw"]} speed={rotation_est["rotation_speed"]} '
              f'rank_rotation={rotation_est["rank_rotation"]}')
    print('  最近6个月:')
    print(rotation.tail(6)[['rotation_raw', 'rotation_speed', 'rank_rotation']].to_string())

    print('\n[4/4] 计算各指数 T / Delta...')
    index_daily = load_index_daily_from_xlsx()

    market_df, market_est = calc_index(csi_daily, rotation, rotation_est, current_period)
    market_block = build_block(market_df, MARKET_NAME, MARKET_CODE, market_est)

    indices = {}
    for cfg in INDEXES:
        s = index_daily.get(cfg['name'])
        if s is None or len(s) < 250:
            print(f'  [跳过] {cfg["name"]} 数据不足')
            continue
        df, est = calc_index(s, rotation, rotation_est, current_period)
        block = build_block(df, cfg['name'], cfg['code'], est)
        indices[cfg['name']] = block
        lat = block['latest'] or {}
        print(f'  {cfg["name"]}: 最新月 {lat.get("month")} T={lat.get("T")} '
              f'Delta={lat.get("Delta")} [{lat.get("regime")}]'
              + (f' | 当月估算 T={est["T"]} Delta={est["Delta"]} rank_rotation={est["rank_rotation"]}'
                 f'({est.get("rank_rotation_source")})' if est else ''))

    # 校验: 中证全指 2026-08 状态
    verify = {}
    for p in ['2026-06', '2026-07', '2026-08', '2026-09', '2026-10', '2026-11']:
        try:
            row = market_df.loc[pd.Period(p, freq='M')]
            verify[p] = {
                'T': None if pd.isna(row['T']) else round(float(row['T']), 4),
                'Delta': None if pd.isna(row['Delta']) else round(float(row['Delta']), 4),
                'regime': regime_of(row['T'], row['Delta']),
            }
        except Exception:
            pass
    print('\n  中证全指近期状态(校验):')
    for p, v in verify.items():
        print(f'    {p}: T={v["T"]} Delta={v["Delta"]} {v["regime"]}')

    rot_dates = [str(p) for p in rotation.index]
    data = {
        'generated_at': gen.strftime('%Y-%m-%d %H:%M:%S'),
        'latest_date': csi_daily.index.max().strftime('%Y-%m-%d'),
        'latest_month': market_block['latest']['month'] if market_block['latest'] else None,
        'current_month': str(current_period),
        'params': PARAMS,
        'method_notes': {
            'market_index': '中证全指(000985)',
            'industry_proxy': '申万一级行业(2014-04起28个可比行业; 此前用16个长历史行业并按行业数平方量级折算; 中金原文为中信一级30个行业)',
            'rotation_definition': '月度行业收益排名变化的绝对值之和，取36个月滚动均值，再取过去60个月滚动分位数(最少24个月)',
            'T': '2 × (rank_trend − 0.5) × (1 − rank_rotation)',
            'Delta': 'mean(T, 近3个月) − mean(T, 近12个月)',
            'estimate': '当月估算: 以最新交易日收盘作为当月值重算均线偏离与趋势分位, 并用当月截至最新交易日的行业收益估算 rank_rotation, 仅供月中参考; 月初噪声较大',
        },
        'rotation': {
            'dates': rot_dates,
            'raw': round_list(rotation['rotation_raw'], 2),
            'speed': round_list(rotation['rotation_speed'], 2),
            'rank_rotation': round_list(rotation['rank_rotation'], 4),
            'estimate': rotation_est,
        },
        'market': market_block,
        'indices': indices,
        'verification': verify,
    }

    with open(OUT_JS, 'w', encoding='utf-8') as f:
        f.write('window.TREND_MODEL_DATA = ')
        json.dump(data, f, ensure_ascii=False, allow_nan=False)
        f.write(';\n')
    print(f'\n已保存: {OUT_JS}  (耗时 {time.time() - t0:.1f}s, {os.path.getsize(OUT_JS) / 1024:.0f} KB)')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:
        print(f'\n运行出错: {e}')
        import traceback
        traceback.print_exc()
        sys.exit(1)
