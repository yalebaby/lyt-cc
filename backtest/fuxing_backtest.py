"""
福星高照策略回测 — 涨停放量十字星 + 热点板块过滤
"""

import io
import sys
import sqlite3
from datetime import datetime

import baostock as bs
import pandas as pd

from core.database import DB_PATH

TOP_N = 3
FWD_DAYS = [1, 3, 5]


def _get_industry_map() -> dict:
    old = sys.stdout
    sys.stdout = io.StringIO()
    bs.login()
    sys.stdout = old
    m = {}
    rs = bs.query_stock_industry()
    while rs.next():
        row = rs.get_row_data()
        code = row[1].split('.')[1]
        ind = row[3]
        if ind:
            m[code] = ind
    bs.logout()
    return m


def run_backtest_v1(version: str = "v1", hot_top_n: int = TOP_N):
    """
    回测福星高照策略。

    version: "v1" 或 "v1_hot"
    返回回测结果 dict
    """
    print(f"福星高照策略回测 ({version})")
    print(f"开始: {datetime.now().strftime('%H:%M:%S')}")

    industry_map = _get_industry_map() if version == "v1_hot" else {}
    if version == "v1_hot":
        print(f"行业映射: {len(industry_map)} 只股票")

    conn = sqlite3.connect(DB_PATH)

    # 加载股票
    stocks_df = pd.read_sql(
        "SELECT stock_code, stock_name FROM stocks WHERE is_active = 1",
        conn,
    )
    stocks_df = stocks_df[~stocks_df['stock_name'].str.contains('ST', na=False)]
    stocks_df = stocks_df[stocks_df['stock_code'].str.match(r'^(60|00)\d{4}$')]
    print(f"股票总数: {len(stocks_df)}")

    # 加载 K 线
    print("加载 K 线数据...")
    kline = pd.read_sql(
        "SELECT stock_code, trade_date, open, high, low, close, volume "
        "FROM daily_kline ORDER BY stock_code, trade_date",
        conn,
    )
    conn.close()

    for col in ['open', 'high', 'low', 'close', 'volume']:
        kline[col] = pd.to_numeric(kline[col], errors='coerce')
    kline = kline[kline['volume'] > 0].reset_index(drop=True)
    kline['pctChg'] = kline.groupby('stock_code')['close'].transform(lambda x: x.pct_change() * 100)
    print(f"K 线总数: {len(kline)}")

    # v1_hot: 打行业标签 + 预计算每日行业热度
    daily_hot = {}
    if version == "v1_hot":
        kline['industry'] = kline['stock_code'].map(industry_map)
        kline_with_ind = kline[kline['industry'].notna()].copy()

        daily_ind = kline_with_ind.groupby(['trade_date', 'industry']).agg(
            avg_pct=('pctChg', 'mean'),
            cnt=('pctChg', 'count'),
        ).reset_index()
        daily_ind = daily_ind[daily_ind['cnt'] >= 3]
        daily_ind['rank'] = daily_ind.groupby('trade_date')['avg_pct'].rank(
            ascending=False, method='min'
        )
        daily_hot = daily_ind[daily_ind['rank'] <= hot_top_n].groupby(
            'trade_date'
        )['industry'].apply(set).to_dict()

    # 构建股票 K 线字典
    stock_klines = {}
    for code, group in kline.groupby('stock_code'):
        stock_klines[code] = group.reset_index(drop=True)

    # 扫描信号
    print("扫描信号...")
    all_signals = []
    total = len(stocks_df)

    for idx, (_, srow) in enumerate(stocks_df.iterrows()):
        code = srow['stock_code']
        name = srow['stock_name']
        ind = industry_map.get(code) if version == "v1_hot" else None

        df = stock_klines.get(code)
        if df is None or len(df) < 3:
            continue
        if version == "v1_hot" and ind is None:
            continue

        for i in range(2, len(df)):
            today = df.iloc[i]
            yesterday = df.iloc[i - 1]

            # v1 条件
            if yesterday['pctChg'] < 9.8:
                continue
            today_body = abs(today['close'] - today['open'])
            today_range = today['high'] - today['low']
            if today_range <= 0 or today_body >= today_range * 0.3:
                continue
            if abs(today['pctChg']) > 3:
                continue
            if today['volume'] <= yesterday['volume']:
                continue
            if today['close'] < yesterday['low']:
                continue

            # v1_hot: 热点过滤
            if version == "v1_hot":
                date_str = str(today['trade_date'])
                hot_set = daily_hot.get(date_str, set())
                if ind not in hot_set:
                    continue

            signal = {
                'stock_code': code,
                'stock_name': name,
                'signal_date': str(today['trade_date']),
                'entry_close': round(float(today['close']), 2),
                'defense': round(float(yesterday['low']), 2),
            }

            for fwd in FWD_DAYS:
                if i + fwd < len(df):
                    fwd_row = df.iloc[i + fwd]
                    signal[f'return_{fwd}d'] = round(
                        (fwd_row['close'] / today['close'] - 1) * 100, 2
                    )
                else:
                    signal[f'return_{fwd}d'] = None

            all_signals.append(signal)

        if (idx + 1) % 500 == 0:
            print(f"  进度: {idx + 1}/{total} | 信号: {len(all_signals)}")

    # 统计
    print(f"\n回测完成 | 总信号: {len(all_signals)}")

    if not all_signals:
        print("无信号")
        return {}

    df_res = pd.DataFrame(all_signals)
    df_res['year'] = df_res['signal_date'].str[:4]

    print(f"\n--- 整体表现 ---")
    for fwd in FWD_DAYS:
        col = f'return_{fwd}d'
        valid = df_res[df_res[col].notna()]
        if valid.empty:
            continue
        wins = (valid[col] > 0).sum()
        total_v = len(valid)
        print(f"\n  {fwd} 日后:")
        print(f"    样本: {total_v}")
        print(f"    胜率: {wins / total_v * 100:.1f}% ({wins}/{total_v})")
        print(f"    平均: {valid[col].mean():+.2f}%")
        print(f"    中位: {valid[col].median():+.2f}%")
        print(f"    最大: {valid[col].max():+.2f}%")
        print(f"    最小: {valid[col].min():+.2f}%")

    # 按年份 (3日)
    if 'return_3d' in df_res.columns:
        print(f"\n--- 按年份 (3日) ---")
        yearly = df_res[df_res['return_3d'].notna()].groupby('year').agg(
            信号数=('return_3d', 'count'),
            胜率=('return_3d', lambda x: (x > 0).mean() * 100),
            平均收益=('return_3d', 'mean'),
        ).round(2)
        print(yearly.to_string())

    # 保存结果
    csv_name = f"fxgz_backtest_{version}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    df_res.to_csv(csv_name, index=False, encoding='utf-8-sig')
    print(f"\n结果已保存: {csv_name} ({len(df_res)} 条)")

    return df_res.to_dict('records') if not df_res.empty else {}
