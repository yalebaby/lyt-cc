"""
福星高照策略模块 — 涨停放量十字星选股

策略版本:
  v1:     昨天涨停(≥9.8%) + 今天十字星(实体<全幅30%) + 放量 + 不破涨停板最低价
  v1_hot: v1 + 当日热点行业过滤（涨幅前3行业）
"""

import io
import sys
import sqlite3
from typing import Optional

import baostock as bs
import pandas as pd

from core.database import DB_PATH


# ============================
# 策略判定
# ============================

def check_fuxing_gaozhao(df: pd.DataFrame):
    """
    v1 原始版 — 昨天涨停 + 今天十字星 + 放量

    条件:
        1. 昨天涨停 >= 9.8%
        2. 今天十字星（实体 < 全幅 30%）
        3. 今天涨跌幅 < 3%
        4. 今天成交量 > 昨天（放量）
        5. 今天收盘未跌破涨停板最低价
    """
    if df is None or len(df) < 3:
        return False, None

    d = df.reset_index(drop=True)
    for col in ['open', 'high', 'low', 'close', 'volume', 'pctChg']:
        d[col] = pd.to_numeric(d[col], errors='coerce')

    yesterday = d.iloc[-2]
    today = d.iloc[-1]

    if yesterday['pctChg'] < 9.8:
        return False, None

    today_body = abs(today['close'] - today['open'])
    today_range = today['high'] - today['low']
    if today_range <= 0 or today_body >= today_range * 0.3:
        return False, None

    if abs(today['pctChg']) > 3:
        return False, None

    if today['volume'] <= yesterday['volume']:
        return False, None

    defense_point = yesterday['low']
    if today['close'] < defense_point:
        return False, None

    return True, round(float(defense_point), 2)


def check_fuxing_gaozhao_v1_hot(df: pd.DataFrame, extra: dict = None):
    """
    v1_hot — 涨停放量十字星 + 热点板块过滤

    extra = {'industry': '行业名', 'hot_set': {'行业1', '行业2', ...}}
    """
    hit, defense = check_fuxing_gaozhao(df)
    if not hit:
        return False, None, ""

    if extra:
        industry = extra.get('industry')
        hot_set = extra.get('hot_set')
        if hot_set is not None and industry:
            if industry not in hot_set:
                return False, None, ""

    return True, defense, "热点+福星高照"


# ============================
# 行业分类 & 热点板块
# ============================

def get_industry_map() -> dict:
    """
    从 baostock 获取行业分类映射。
    返回 {纯代码: 行业名}，如 {'600000': 'J66货币金融服务'}
    """
    old_stdout = sys.stdout
    sys.stdout = io.StringIO()
    lg = bs.login()
    sys.stdout = old_stdout

    if lg.error_code != '0':
        print(f"Baostock 登录失败: {lg.error_msg}")
        return {}

    mapping = {}
    try:
        rs = bs.query_stock_industry()
        while rs.next():
            row = rs.get_row_data()
            code = row[1].split('.')[1]
            industry = row[3]
            if industry:
                mapping[code] = industry
    finally:
        bs.logout()

    return mapping


def compute_hot_industries(
    kline_data: dict,
    industry_map: dict,
    trade_date: str,
    top_n: int = 3,
) -> set:
    """
    计算指定交易日涨幅前 N 的热点行业。

    kline_data: {symbol: DataFrame}
    industry_map: {纯代码: 行业名}
    trade_date: 交易日 YYYY-MM-DD
    """
    today_data = []
    for symbol, df in kline_data.items():
        if df is None or df.empty:
            continue
        last = df.iloc[-1]
        if str(last['date']) != trade_date:
            continue
        pure_code = symbol.split('.')[1]
        industry = industry_map.get(pure_code)
        if not industry:
            continue
        today_data.append({
            'symbol': symbol,
            'industry': industry,
            'pctChg': pd.to_numeric(last['pctChg'], errors='coerce'),
        })

    if not today_data:
        return set()

    ind_df = pd.DataFrame(today_data)
    ind_stats = ind_df.groupby('industry').agg(
        avg_pct=('pctChg', 'mean'),
        count=('pctChg', 'count'),
    ).reset_index()

    ind_stats = ind_stats[ind_stats['count'] >= 3].sort_values('avg_pct', ascending=False)
    return set(ind_stats.head(top_n)['industry'].tolist())


# ============================
# 数据加载
# ============================

def _read_kline_from_db(conn, stock_codes: list = None) -> pd.DataFrame:
    """
    从 old_duck.db 读取 K 线数据，统一计算 pctChg。
    stock_codes: 纯数字代码列表
    返回列: symbol, date, open, high, low, close, volume, pctChg
    """
    if stock_codes:
        placeholders = ','.join('?' * len(stock_codes))
        df = pd.read_sql(
            f"SELECT stock_code, trade_date, open, high, low, close, volume "
            f"FROM daily_kline WHERE stock_code IN ({placeholders}) "
            f"ORDER BY stock_code, trade_date",
            conn, params=stock_codes,
        )
    else:
        df = pd.read_sql(
            "SELECT stock_code, trade_date, open, high, low, close, volume "
            "FROM daily_kline ORDER BY stock_code, trade_date",
            conn,
        )

    if df.empty:
        return df

    df = df.rename(columns={'stock_code': 'symbol', 'trade_date': 'date'})

    for col in ['open', 'high', 'low', 'close', 'volume']:
        df[col] = pd.to_numeric(df[col], errors='coerce')

    # 过滤停牌
    df = df[df['volume'] > 0].reset_index(drop=True)

    # 按每只股票计算 pctChg
    df['pctChg'] = df.groupby('symbol')['close'].transform(lambda x: x.pct_change() * 100)

    return df


def batch_get_ohlcv(conn, symbols: list = None) -> dict:
    """
    从 old_duck.db 批量读取股票 K 线。
    symbols 格式: ['sh.600000', 'sz.000001', ...]
    返回 {symbol: DataFrame} 字典
    """
    pure_codes = [s.split('.')[1] for s in symbols] if symbols else None
    code_to_symbol = {s.split('.')[1]: s for s in symbols} if symbols else {}

    df = _read_kline_from_db(conn, pure_codes)
    if df.empty:
        return {}

    if code_to_symbol:
        df['symbol'] = df['symbol'].map(code_to_symbol)

    result = {}
    for symbol, group in df.groupby('symbol'):
        result[symbol] = group.reset_index(drop=True)
    return result


def get_all_a_shares(conn) -> pd.DataFrame:
    """
    从 stocks 表获取沪深主板股票列表。
    返回列: code (带 sh./sz. 前缀), code_name
    """
    df = pd.read_sql(
        "SELECT stock_code, stock_name, market FROM stocks WHERE is_active = 1",
        conn,
    )

    if df.empty:
        return pd.DataFrame(columns=['code', 'code_name'])

    # 过滤 ST
    df = df[~df['stock_name'].str.contains('ST', na=False)]

    # 仅保留主板: 沪市 60xxxx / 深市 00xxxx
    df = df[df['stock_code'].str.match(r'^(60|00)\d{4}$')]

    # 转成 baostock 兼容格式
    def _to_bs_code(code: str, market: str) -> str:
        return ('sh.' if market == 'SH' else 'sz.') + code

    df['code'] = df.apply(lambda r: _to_bs_code(r['stock_code'], r['market']), axis=1)
    df['code_name'] = df['stock_name']
    df = df[['code', 'code_name']].reset_index(drop=True)
    return df


# ============================
# 扫描入口
# ============================

def scan_market(conn, stock_codes: list, shares_df=None, version: str = "v1") -> list:
    """
    批量加载 K 线数据后顺序扫描。

    version: "v1" 或 "v1_hot"
    返回: [{'code', 'name', 'defense_point', 'signal'}, ...]
    """
    results = []
    total = len(stock_codes)

    # 名称映射
    name_map = {}
    if shares_df is not None:
        for _, r in shares_df.iterrows():
            name_map[r['code']] = r['code_name']

    # 批量加载 K 线
    kline_data = batch_get_ohlcv(conn, stock_codes)

    # 确定最新交易日
    expected_date = None
    for df in kline_data.values():
        if df is not None and len(df) > 0:
            d = df['date'].iloc[-1]
            if expected_date is None or d > expected_date:
                expected_date = d

    # v1_hot: 预加载行业分类和热点板块
    hot_set = None
    industry_of = {}
    if version == "v1_hot":
        industry_map = get_industry_map()
        for sym in stock_codes:
            pure = sym.split('.')[1]
            ind = industry_map.get(pure)
            if ind:
                industry_of[sym] = ind

        if expected_date:
            hot_set = compute_hot_industries(kline_data, industry_map, expected_date, top_n=3)

    stale_count = 0
    for i, code in enumerate(stock_codes):
        name = name_map.get(code, code)
        df = kline_data.get(code)
        if df is None or len(df) < 3:
            continue
        if expected_date and df['date'].iloc[-1] != expected_date:
            stale_count += 1
            continue

        try:
            if version == "v1_hot":
                extra = {'industry': industry_of.get(code), 'hot_set': hot_set}
                hit, defense, signal = check_fuxing_gaozhao_v1_hot(df, extra)
                if hit:
                    results.append({'code': code, 'name': name, 'defense_point': defense, 'signal': signal})
            else:
                hit, defense = check_fuxing_gaozhao(df)
                if hit:
                    results.append({'code': code, 'name': name, 'defense_point': defense, 'signal': '福星高照'})
        except Exception:
            pass

    return results
