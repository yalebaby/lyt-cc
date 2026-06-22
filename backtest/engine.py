"""
老鸭头形态回测引擎

遍历历史数据，模拟在买点信号出现时买入、持有 N 天后卖出，
统计胜率、平均收益率等指标。
"""

import sqlite3
import pandas as pd
import numpy as np
from datetime import datetime
from dataclasses import dataclass, field
from typing import List, Optional

from core.logger import get_logger
from pattern.recognizer import recognize_old_duck

logger = get_logger(__name__)


@dataclass
class TradeRecord:
    """单笔交易记录"""
    stock_code: str = ''
    stock_name: str = ''
    entry_date: str = ''
    exit_date: str = ''
    entry_price: float = 0.0
    exit_price: float = 0.0
    buy_point: int = 0
    stage: str = ''
    return_pct: float = 0.0      # 收益率 %
    holding_days: int = 0


@dataclass
class BacktestResult:
    """回测结果汇总"""
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    avg_return: float = 0.0      # 平均收益率 %
    median_return: float = 0.0
    max_return: float = 0.0
    min_return: float = 0.0
    std_return: float = 0.0
    profit_factor: float = 0.0   # 总盈利 / 总亏损
    avg_holding_days: float = 0.0
    details: List[TradeRecord] = field(default_factory=list)


def _load_all_klines(conn: sqlite3.Connection) -> dict:
    """一次加载所有股票 K 线 + 行业分类，避免 N+1 查询。"""
    logger.info('加载全市场 K 线数据...')
    df = pd.read_sql_query('''
        SELECT d.stock_code, s.stock_name, d.trade_date as date,
               d.open, d.high, d.low, d.close, d.volume, d.amount
        FROM daily_kline d
        JOIN stocks s ON d.stock_code = s.stock_code
        WHERE s.is_active = 1
        ORDER BY d.stock_code, d.trade_date ASC
    ''', conn)

    # 加载行业数据
    ind_df = pd.read_sql_query(
        'SELECT stock_code, industry_name FROM stock_industry', conn
    )
    industry_map = dict(zip(ind_df['stock_code'], ind_df['industry_name']))

    # 构建行业分组 {industry: [codes]}
    industry_groups = {}
    for code, ind in industry_map.items():
        industry_groups.setdefault(ind, []).append(code)

    result = {}
    for code, group in df.groupby('stock_code'):
        group = group.reset_index(drop=True)
        stock_name = group['stock_name'].iloc[0]
        group = group.drop(columns=['stock_code', 'stock_name'])
        result[code] = {
            'name': stock_name,
            'df': group,
            'industry': industry_map.get(code, ''),
        }
    logger.info(f'已加载 {len(result)} 只股票的数据, {len(industry_groups)} 个行业')
    return result, industry_map, industry_groups


def _check_signal(df_slice: pd.DataFrame, require_breakout: bool) -> Optional[dict]:
    """检查截至当前日期的数据是否有买入信号。"""
    result = recognize_old_duck(df_slice, require_breakout=require_breakout)
    if result.is_valid and result.buy_point > 0:
        return {
            'buy_point': result.buy_point,
            'stage': result.stage,
            'entry_price': float(df_slice.iloc[-1]['close']),
            'deviation_rate': result.deviation_rate,
            'volume_ratio': result.volume_ratio,
        }
    return None


def _calc_sector_perf_at_day(
    day_idx: int, all_stocks: dict, industry_groups: dict,
    sector_lookback: int, cache: dict
) -> dict:
    """计算某天各行业最近 sector_lookback 天的平均涨幅，结果缓存在 cache 中。"""
    if day_idx in cache:
        return cache[day_idx]

    ind_rets = {ind: [] for ind in industry_groups}
    market_rets = []

    for code, info in all_stocks.items():
        df = info['df']
        if day_idx < sector_lookback or day_idx >= len(df):
            continue
        start_p = df.iloc[day_idx - sector_lookback]['close']
        end_p = df.iloc[day_idx]['close']
        if start_p > 0:
            ret = (end_p - start_p) / start_p
            market_rets.append(ret)
            ind = info.get('industry', '')
            if ind in ind_rets:
                ind_rets[ind].append(ret)

    result = {}
    for ind, rets in ind_rets.items():
        if rets:
            result[ind] = float(np.mean(rets))
    result['__market__'] = float(np.mean(market_rets)) if market_rets else 0
    cache[day_idx] = result
    return result


def run_backtest(
    conn: sqlite3.Connection,
    buy_point: Optional[int] = None,
    holding_days: int = 10,
    stop_loss: Optional[float] = None,
    hot_sector_pct: Optional[float] = None,
    sector_lookback: int = 20,
    min_data_days: int = 100,
    skip_days_after_signal: int = 5,
    progress_callback=None,
) -> BacktestResult:
    """
    运行老鸭头形态回测。

    对每只股票，从第 min_data_days 天开始逐日滑动窗口，
    检测是否出现买点信号，模拟买入并持有 holding_days 天后卖出。

    Args:
        conn: 数据库连接
        buy_point: 买点筛选 (1=金叉, 2=突破, None=全部)
        holding_days: 持有天数
        stop_loss: 止损百分比，如 5 表示 -5% 止损（检查每日最低价）
        hot_sector_pct: 热点板块筛选（取涨幅前 N% 的板块，如 20 表示前 20%）
        sector_lookback: 板块热度回溯天数
        min_data_days: 最小数据天数（用于计算 MA60 等指标）
        skip_days_after_signal: 信号后跳过天数（避免重叠信号）
        progress_callback: 进度回调 (current, total)

    Returns:
        BacktestResult
    """
    all_stocks, industry_map, industry_groups = _load_all_klines(conn)
    trades: List[TradeRecord] = []
    total = len(all_stocks)
    sector_cache = {}  # {day_idx: {industry: avg_return}}

    for idx, (code, info) in enumerate(all_stocks.items()):
        df = info['df']
        name = info['name']

        if len(df) < min_data_days:
            continue

        if progress_callback:
            progress_callback(idx + 1, total)

        last_signal_idx = -skip_days_after_signal

        # 从 min_data_days 开始滑动窗口
        for i in range(min_data_days, len(df)):
            # 跳过上次信号后的冷却期
            if i - last_signal_idx < skip_days_after_signal:
                continue

            df_slice = df.iloc[:i + 1].reset_index(drop=True)
            signal = _check_signal(df_slice, require_breakout=True)

            if signal is None:
                continue
            if buy_point and signal['buy_point'] != buy_point:
                continue
            if hot_sector_pct and code in industry_map:
                industry = industry_map[code]
                perf = _calc_sector_perf_at_day(i, all_stocks, industry_groups,
                                                sector_lookback, sector_cache)
                if industry not in perf:
                    continue
                # 按行业涨幅排序，取前 hot_sector_pct%
                sorted_inds = sorted(perf.items(), key=lambda x: x[1], reverse=True)
                # 排除 __market__
                ind_ranks = [(ind, r) for ind, r in sorted_inds if ind != '__market__']
                threshold_idx = max(1, int(len(ind_ranks) * hot_sector_pct / 100))
                hot_set = {ind for ind, _ in ind_ranks[:threshold_idx]}
                if industry not in hot_set:
                    continue

            # 需要足够的未来数据来持有
            exit_idx = i + holding_days
            if exit_idx >= len(df):
                continue

            entry_price = signal['entry_price']
            stop_price = entry_price * (1 - stop_loss / 100) if stop_loss else 0
            actual_exit_idx = exit_idx
            actual_holding = holding_days

            # 扫描持有期内是否触发止损
            if stop_loss:
                for j in range(i + 1, exit_idx + 1):
                    if df.iloc[j]['low'] <= stop_price:
                        actual_exit_idx = j
                        actual_holding = j - i
                        break

            exit_price = float(df.iloc[actual_exit_idx]['close'])
            ret = (exit_price - entry_price) / entry_price * 100

            trades.append(TradeRecord(
                stock_code=code,
                stock_name=name,
                entry_date=str(df.iloc[i]['date']),
                exit_date=str(df.iloc[actual_exit_idx]['date']),
                entry_price=round(entry_price, 2),
                exit_price=round(exit_price, 2),
                buy_point=signal['buy_point'],
                stage=signal['stage'],
                return_pct=round(ret, 2),
                holding_days=actual_holding,
            ))

            last_signal_idx = i

    # 汇总统计
    result = BacktestResult()
    if not trades:
        logger.warning('回测未产生任何交易信号')
        return result

    returns = np.array([t.return_pct for t in trades])
    total_profit = returns[returns > 0].sum() if returns[returns > 0].sum() else 0
    total_loss = abs(returns[returns < 0].sum()) if returns[returns < 0].sum() else 0

    result.total_trades = len(trades)
    result.wins = int((returns > 0).sum())
    result.losses = int((returns <= 0).sum())
    result.win_rate = round(result.wins / result.total_trades * 100, 2)
    result.avg_return = round(float(returns.mean()), 2)
    result.median_return = round(float(np.median(returns)), 2)
    result.max_return = round(float(returns.max()), 2)
    result.min_return = round(float(returns.min()), 2)
    result.std_return = round(float(returns.std()), 2)
    result.profit_factor = round(total_profit / total_loss, 2) if total_loss > 0 else float('inf')
    result.avg_holding_days = round(float(np.mean([t.holding_days for t in trades])), 1)
    result.details = trades

    return result


def print_backtest_result(result: BacktestResult, stop_loss: Optional[float] = None):
    """格式化输出回测结果。"""
    sep = '=' * 50
    print(f'\n{sep}')
    print('  老鸭头形态回测结果' + (f' (止损 -{stop_loss}%)' if stop_loss else ''))
    print(sep)
    print(f'  总交易次数:    {result.total_trades}')
    print(f'  盈利次数:      {result.wins}')
    print(f'  亏损次数:      {result.losses}')
    print(f'  ─────────────────────────────')
    print(f'  胜率:          {result.win_rate}%')
    print(f'  平均收益率:    {result.avg_return}%')
    print(f'  中位数收益率:  {result.median_return}%')
    print(f'  最大收益:      {result.max_return}%')
    print(f'  最大亏损:      {result.min_return}%')
    print(f'  收益标准差:    {result.std_return}%')
    print(f'  盈亏比:        {result.profit_factor}')
    print(f'  持有天数:      {result.avg_holding_days}')
    print(sep)

    if result.total_trades > 0:
        # 按买点分类
        df = pd.DataFrame([{
            '买点': t.buy_point,
            '阶段': t.stage,
            '收益率': t.return_pct,
        } for t in result.details])

        for bp, group in df.groupby('买点'):
            grp_returns = group['收益率']
            wins = (grp_returns > 0).sum()
            total = len(grp_returns)
            print(f'\n  买点{bp} ({group.iloc[0]["阶段"]}):')
            print(f'    交易次数: {total} | 胜率: {wins/total*100:.1f}% | '
                  f'平均收益: {grp_returns.mean():.2f}%')

        # 按收益率排序展示最佳/最差交易
        sorted_trades = sorted(result.details, key=lambda t: t.return_pct, reverse=True)
        print(f'\n  最佳 5 笔交易:')
        for t in sorted_trades[:5]:
            print(f'    [+{t.return_pct:+.2f}%] {t.stock_code} {t.stock_name} '
                  f'({t.entry_date} → {t.exit_date})')

        print(f'\n  最差 5 笔交易:')
        for t in sorted_trades[-5:]:
            print(f'    [{t.return_pct:+.2f}%] {t.stock_code} {t.stock_name} '
                  f'({t.entry_date} → {t.exit_date})')
