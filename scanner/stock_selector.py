"""
选股模块
"""

import sqlite3
import pandas as pd
from typing import Optional, Callable

from core.logger import get_logger
from pattern.recognizer import recognize_old_duck


def load_kline_from_db(
    conn: sqlite3.Connection,
    stock_code: str,
    days: int = 100
):
    """
    从数据库加载股票 K 线数据（SQL 层 LIMIT 避免全量加载）

    Args:
        conn: 数据库连接
        stock_code: 股票代码
        days: 加载最近 N 天数据

    Returns:
        DataFrame 或 None
    """
    query = '''
        SELECT trade_date as date, open, high, low, close, volume, amount
        FROM daily_kline
        WHERE stock_code = ?
        ORDER BY trade_date DESC
        LIMIT ?
    '''

    df = pd.read_sql_query(query, conn, params=(stock_code, days))

    if df.empty or len(df) < 65:
        return None

    # 恢复升序排列（算法依赖 date 升序）
    df = df.sort_values('date').reset_index(drop=True)

    return df


def select_stocks(
    conn: sqlite3.Connection,
    buy_point: Optional[int] = None,
    market: Optional[str] = None,
    limit: int = 100,
    require_breakout: bool = True,
    progress_callback: Callable[[int, int], None] = None
) -> pd.DataFrame:
    """
    从数据库筛选符合老鸭头形态的股票

    Args:
        conn: 数据库连接
        buy_point: 买点类型 None=全部, 1=金叉, 2=突破
        market: 市场筛选 'SH'/'SZ'/None
        limit: 结果数量限制
        require_breakout: 是否要求鸭嘴突破
        progress_callback: 进度回调

    Returns:
        DataFrame
    """
    # 构建查询条件
    conditions = ['is_active = 1']
    params = []

    if market:
        conditions.append('market = ?')
        params.append(market)

    where_clause = ' AND '.join(conditions)

    query = f'SELECT stock_code, stock_name, market FROM stocks WHERE {where_clause}'
    stocks_df = pd.read_sql_query(query, conn, params=params)

    if stocks_df.empty:
        return pd.DataFrame()

    results = []
    total = len(stocks_df)
    scan_logger = get_logger('scanner')

    for idx, row in enumerate(stocks_df.itertuples()):
        stock_code = row.stock_code
        stock_name = row.stock_name

        if progress_callback and (idx + 1) % 50 == 0:
            progress_callback(idx + 1, total)

        # 加载 K 线数据
        df = load_kline_from_db(conn, stock_code, days=100)
        if df is None:
            continue

        # 识别形态
        pattern_result = recognize_old_duck(df, require_breakout)

        if not pattern_result.is_valid:
            continue

        # 买点过滤
        if buy_point and pattern_result.buy_point != buy_point:
            continue

        # 构建结果
        result_dict = pattern_result.to_dict()
        result_dict['股票代码'] = stock_code
        result_dict['股票名称'] = stock_name
        result_dict['市场'] = row.market

        results.append(result_dict)

        scan_logger.info(f'[OK] {stock_code} - {stock_name} [{pattern_result.stage}]')

    if not results:
        return pd.DataFrame()

    # 转换为 DataFrame 并排序
    result_df = pd.DataFrame(results)

    # 按买点优先级和偏离度排序
    result_df = result_df.sort_values(['买点', '偏离度%'], ascending=[True, True])

    # 限制数量
    if limit and len(result_df) > limit:
        result_df = result_df.iloc[:limit]

    return result_df.reset_index(drop=True)


