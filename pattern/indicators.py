"""
技术指标计算模块
"""

import pandas as pd
from typing import List, Dict, Optional


def calculate_ma(df: pd.DataFrame, periods: List[int] = [5, 10, 60]) -> pd.DataFrame:
    """
    计算移动平均线

    Args:
        df: 包含 'close' 列的 DataFrame
        periods: 周期列表

    Returns:
        添加了 MA 列的 DataFrame
    """


    for period in periods:
        col_name = f'MA{period}'
        df[col_name] = df['close'].rolling(window=period).mean()

    return df


def calculate_volume_ma(df: pd.DataFrame, period: int = 5) -> pd.DataFrame:
    """
    计算成交量移动平均线

    Args:
        df: 包含 'volume' 列的 DataFrame
        period: 周期

    Returns:
        添加了 VMA 列的 DataFrame
    """

    df['VMA5'] = df['volume'].rolling(window=period).mean()
    return df


def detect_cross(
    df: pd.DataFrame,
    fast_col: str,
    slow_col: str,
    cross_type: str = 'up'
) -> List[Dict]:
    """
    检测均线金叉/死叉

    Args:
        df: DataFrame
        fast_col: 快线列名 (如 'MA5')
        slow_col: 慢线列名 (如 'MA10')
        cross_type: 'up'=金叉, 'down'=死叉

    Returns:
        List[{'index': int, 'date': str, ...}]
    """

    df = df.dropna(subset=[fast_col, slow_col])

    if cross_type == 'up':
        condition = (df[fast_col] > df[slow_col]) & (df[fast_col].shift(1) <= df[slow_col].shift(1))
    else:
        condition = (df[fast_col] < df[slow_col]) & (df[fast_col].shift(1) >= df[slow_col].shift(1))

    cross_df = df[condition]

    results = []
    for idx in cross_df.index:
        results.append({
            'index': idx,
            'date': df.loc[idx, 'date'] if 'date' in df.columns else str(idx),
            fast_col: df.loc[idx, fast_col],
            slow_col: df.loc[idx, slow_col]
        })

    return results


def detect_death_cross(df: pd.DataFrame, lookback: int = 20) -> Optional[Dict]:
    """
    在最近 lookback 天内寻找死叉点

    Returns:
        {'index': int, 'date': str, 'duck_head_high': float} 或 None
    """
    recent = df.iloc[-lookback:].copy()
    cross_list = detect_cross(recent, 'MA5', 'MA10', cross_type='down')

    if not cross_list:
        return None

    death_cross = cross_list[-1]
    death_idx = death_cross['index']

    # 计算鸭头顶高点（死叉前10天内的最高价）
    before_death = df.loc[:death_idx]
    if len(before_death) >= 10:
        duck_head_high = before_death['high'].iloc[-10:].max()
    else:
        duck_head_high = before_death['high'].max() if len(before_death) > 0 else 0

    return {
        'index': int(death_idx),
        'date': death_cross['date'],
        'duck_head_high': float(duck_head_high)
    }


def detect_golden_cross(df: pd.DataFrame, after_index: int) -> Optional[Dict]:
    """
    在死叉之后寻找金叉点

    Returns:
        {'index': int, 'date': str, 'deviation_rate': float} 或 None
    """
    after_cross = df.loc[after_index:].copy()
    cross_list = detect_cross(after_cross, 'MA5', 'MA10', cross_type='up')

    if not cross_list:
        return None

    golden_cross = cross_list[0]  # 取死叉后的第一个金叉

    # 计算偏离度
    ma5 = golden_cross['MA5']
    ma60 = df.loc[golden_cross['index'], 'MA60'] if 'MA60' in df.columns else 0

    deviation_rate = 0
    if ma60 and ma60 > 0:
        deviation_rate = (ma5 - ma60) / ma60

    return {
        'index': int(golden_cross['index']),
        'date': golden_cross['date'],
        'deviation_rate': float(deviation_rate),
        'ma5': float(ma5),
        'ma60': float(ma60) if ma60 else 0
    }