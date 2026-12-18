# -*- coding: utf-8 -*-
"""四象限后 1/3/6 个月收益统计; 并按指数价格 5 年滚动分位 S 划分顶部/中部/底部交叉统计。"""
import json
import os

import numpy as np
import pandas as pd

import fetch_trend as ft

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, 'data')
OUT_CSV = os.path.join(DATA_DIR, 'quadrant_forward_stats.csv')
OUT_JS = os.path.join(DATA_DIR, 'quadrant_stats.js')

REGIME_ORDER = ['主升期', '分歧期', '蓄势期', '下行期']
POS_ORDER = ['全部', '顶部', '中部', '底部']
S_TOP = 0.7
S_BOTTOM = 0.3
NAMES = ['上证50', '沪深300', '中证500', '中证1000']
ALL_NAMES = NAMES + ['中证全指']


def regime_of(t, delta):
    if t > 0 and delta > 0:
        return '主升期'
    if t > 0 and delta <= 0:
        return '分歧期'
    if t <= 0 and delta > 0:
        return '蓄势期'
    return '下行期'


def position_of(s):
    if pd.isna(s):
        return None
    if s >= S_TOP:
        return '顶部'
    if s <= S_BOTTOM:
        return '底部'
    return '中部'


def load_blocks():
    s = open(os.path.join(DATA_DIR, 'trend_data.js'), encoding='utf-8').read()
    d = json.loads(s[s.index('=') + 1:].strip().rstrip(';'))
    blocks = {n: d['indices'][n] for n in NAMES}
    blocks['中证全指'] = d['market']
    return blocks


def load_daily():
    daily = ft.load_index_daily_from_xlsx()
    csi = pd.read_csv(os.path.join(DATA_DIR, 'csi_all_daily.csv'), index_col=0, parse_dates=True)
    daily['中证全指'] = pd.to_numeric(csi['close'], errors='coerce').dropna().sort_index()
    return daily


def last_day_on_or_before(s, dt):
    idx = s.index[s.index <= dt]
    return idx[-1] if len(idx) else None


def forward_stats(name, block, daily_all):
    daily = daily_all[name]
    df = pd.DataFrame({
        'date': block['dates'],
        'close': block['close'],
        'T': block['T'],
        'Delta': block['Delta'],
    })
    for col in ('close', 'T', 'Delta'):
        df[col] = pd.to_numeric(df[col], errors='coerce')
    df['period'] = pd.PeriodIndex(df['date'], freq='M')
    df['regime'] = [regime_of(t, de) if pd.notna(t) and pd.notna(de) else None
                    for t, de in zip(df['T'], df['Delta'])]
    # S: 指数收盘价过去 60 个月滚动分位(最少 24 个月); >=0.7 顶部, <=0.3 底部, 其余中部
    df['S'] = ft.rolling_pct(df['close'], 60, 24)
    df['position'] = [position_of(s) for s in df['S']]
    periods = list(df['period'])

    rows = []
    for h in (1, 3, 6):
        recs = []
        for _, row in df.iterrows():
            if row['regime'] is None:
                continue
            target = row['period'] + h
            if target not in periods:
                continue
            start = last_day_on_or_before(daily, row['period'].end_time.normalize())
            end = last_day_on_or_before(daily, target.end_time.normalize())
            if start is None or end is None or end <= start:
                continue
            window = daily.loc[start:end]
            ret = float(window.iloc[-1] / window.iloc[0] - 1.0)
            mdd = float((window / window.cummax() - 1.0).min())
            recs.append({
                '指数': name, '阶段': row['regime'], '位置': row['position'],
                'horizon': h, 'ret': ret, 'mdd': mdd,
                '信号月': str(row['period']), '结束月': str(target),
            })
        r = pd.DataFrame(recs)
        for pos in POS_ORDER:
            rp = r if pos == '全部' else r[r['位置'] == pos]
            for reg in REGIME_ORDER:
                x = rp[rp['阶段'] == reg]
                if len(x) == 0:
                    continue
                neg = x[x['ret'] < 0]['ret']
                rows.append({
                    '指数': name, '位置': pos, 'horizon': h, '阶段': reg,
                    '样本数': int(len(x)),
                    '平均收益%': round(x['ret'].mean() * 100, 2),
                    '中位数%': round(x['ret'].median() * 100, 2),
                    '胜率%': round((x['ret'] > 0).mean() * 100, 1),
                    '负收益概率%': round((x['ret'] < 0).mean() * 100, 1),
                    '10%分位%': round(x['ret'].quantile(0.10) * 100, 2),
                    '最差%': round(x['ret'].min() * 100, 2),
                    '负收益时平均跌幅%': round(neg.mean() * 100, 2) if len(neg) else None,
                    '平均最大回撤%': round(x['mdd'].mean() * 100, 2),
                    '最差最大回撤%': round(x['mdd'].min() * 100, 2),
                    '样本区间': f"{x['信号月'].min()}~{x['结束月'].max()}",
                })
    return rows


def main():
    blocks = load_blocks()
    daily = load_daily()
    all_rows = []
    for name, block in blocks.items():
        all_rows.extend(forward_stats(name, block, daily))
    out = pd.DataFrame(all_rows)
    out.to_csv(OUT_CSV, index=False, encoding='utf-8-sig')

    def num(v):
        return None if pd.isna(v) else float(v)

    records = []
    for _, r in out.iterrows():
        records.append({
            'name': r['指数'],
            'pos': r['位置'],
            'horizon': int(r['horizon']),
            'regime': r['阶段'],
            'n': int(r['样本数']),
            'mean': num(r['平均收益%']),
            'median': num(r['中位数%']),
            'win': num(r['胜率%']),
            'neg_prob': num(r['负收益概率%']),
            'p10': num(r['10%分位%']),
            'worst': num(r['最差%']),
            'neg_mean': num(r['负收益时平均跌幅%']),
            'avg_mdd': num(r['平均最大回撤%']),
            'worst_mdd': num(r['最差最大回撤%']),
            'range': r['样本区间'],
        })
    payload = {
        'horizons': [1, 3, 6],
        'indices': ALL_NAMES,
        'order': REGIME_ORDER,
        'pos_order': POS_ORDER,
        'pos_rule': {'top': S_TOP, 'bottom': S_BOTTOM, 'window': 60, 'min_periods': 24},
        'rows': records,
    }
    with open(OUT_JS, 'w', encoding='utf-8') as f:
        f.write('/* 四象限后 1/3/6 个月收益统计及顶/中/底交叉统计（由 趋势模型/analyze_trend.py 生成） */\n')
        f.write('window.QUADRANT_STATS = ' + json.dumps(payload, ensure_ascii=False) + ';\n')
    print('saved', OUT_CSV)
    print('saved', OUT_JS)

    show_cols = ['阶段', '样本数', '平均收益%', '中位数%', '胜率%', '10%分位%', '最差%',
                 '负收益时平均跌幅%', '平均最大回撤%', '最差最大回撤%']
    for h in (3, 6):
        print(f'\n================ {h}个月 ================')
        for name in list(blocks.keys()):
            sub = out[(out['指数'] == name) & (out['horizon'] == h) & (out['位置'] == '全部')]
            print(f'\n--- {name} ---')
            print(sub[show_cols].to_string(index=False))


if __name__ == '__main__':
    main()
