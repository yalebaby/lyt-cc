"""
数据更新模块

两种模式：
  - 日常增量：多线程并发，每只股票仅拉取缺失数据
  - 历史回填：单线程逐只拉取，跳过 DataFrame 中间步骤以提速

注意：baostock 在 Windows 上多进程同时登录可能导致挂起，
      因此回填模式使用单线程保持一个会话。
"""

import os
import sqlite3
from typing import List, Dict, Tuple
from datetime import datetime, timedelta
from core.logger import get_logger
from core.database import get_last_dates_batch
from .baostock_api import (
    login_baostock, logout_baostock, to_bs_code,
    query_stock_list, query_stock_industries, get_latest_trade_date,
    BaostockIPBlacklistedError, _IP_BLACKLISTED_CODE,
)

logger = get_logger(__name__)

_NUM_PROCESSES = min(os.cpu_count() or 4, 8)
_BATCH_SIZE = 50000  # 批量写入行数
_MAX_RETRIES = 3     # 单只股票最大重试次数


def _bulk_insert_klines(conn: sqlite3.Connection, data: list) -> None:
    """批量写入 K 线数据（带事务包裹）"""
    conn.execute('BEGIN')
    try:
        conn.executemany('''
            INSERT OR REPLACE INTO daily_kline
            (stock_code, trade_date, open, high, low, close, volume, amount)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', [(d['stock_code'], d['trade_date'], d['open'], d['high'], d['low'],
               d['close'], d['volume'], d.get('amount')) for d in data])
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# ── 日常增量：多进程 ──


def _fetch_kline_worker(tasks: list) -> list:
    """多进程 worker：独立 login，拉取一批股票的 K 线数据。

    tasks: [(pure_code, start_date, end_date), ...]
    返回: [{stock_code, trade_date, open, ...}, ...]
    """
    import baostock as bs
    lg = bs.login()
    if lg.error_code == _IP_BLACKLISTED_CODE:
        raise BaostockIPBlacklistedError()
    results = []
    try:
        for pure_code, start, end in tasks:
            bs_code = to_bs_code(pure_code)
            rs = bs.query_history_k_data_plus(
                bs_code,
                "date,code,open,high,low,close,volume,amount",
                start_date=start, end_date=end,
                frequency='d', adjustflag='3',
            )
            if rs.error_code != '0':
                continue
            while rs.next():
                row = rs.get_row_data()
                try:
                    results.append({
                        'stock_code': pure_code,
                        'trade_date': row[0],
                        'open': float(row[2]),
                        'high': float(row[3]),
                        'low': float(row[4]),
                        'close': float(row[5]),
                        'volume': float(row[6]),
                        'amount': float(row[7]) if row[7] else None,
                    })
                except (ValueError, IndexError) as e:
                    logger.warning(f'K线数据解析异常 {pure_code}: {e}')
                    continue
    finally:
        try:
            bs.logout()
        except Exception:
            pass
    return results


def sync_today_incremental(
    conn: sqlite3.Connection,
    trade_date: str,
) -> Dict:
    """
    多进程并行增量拉取最新日 K 线。

    对于每只活跃股票，仅拉取 MAX(last_date+1, trade_date) → trade_date 区间。
    """
    cursor = conn.execute('SELECT stock_code FROM stocks WHERE is_active = 1')
    all_codes = [row[0] for row in cursor.fetchall()]

    # 获取每只股票本地最新日期
    last_dates = get_last_dates_batch(conn)

    # 构建增量任务：只处理需要更新的股票
    tasks = []
    for code in all_codes:
        last = last_dates.get(code)
        if last and last >= trade_date:
            continue  # 已是最新
        start = trade_date if not last else (
            (datetime.strptime(last, '%Y-%m-%d') + timedelta(days=1)).strftime('%Y-%m-%d')
        )
        tasks.append((code, start, trade_date))

    if not tasks:
        logger.info('所有股票已是最新，无需更新')
        return {'success': 0, 'failed': 0, 'total': 0}

    logger.info(f'需要增量更新 {len(tasks)}/{len(all_codes)} 只股票，启动 {_NUM_PROCESSES} 进程...')

    from multiprocessing import Pool

    # 按进程数分块
    chunk_size = max(1, len(tasks) // _NUM_PROCESSES)
    chunks = [tasks[i:i + chunk_size] for i in range(0, len(tasks), chunk_size)]

    all_rows = []
    with Pool(processes=_NUM_PROCESSES) as pool:
        for batch in pool.map(_fetch_kline_worker, chunks):
            all_rows.extend(batch)

    # 写入数据库（事务包裹）
    if all_rows:
        logger.info(f'写入 {len(all_rows)} 条 K 线数据到数据库...')
        _bulk_insert_klines(conn, all_rows)

    success = len(set(d['stock_code'] for d in all_rows))
    failed = len(tasks) - len(all_rows)

    logger.info(f'增量更新完成 — 成功: {success} 只 | 失败: {failed} 只 | 数据: {len(all_rows)} 条')
    return {'success': success, 'failed': failed, 'total': len(tasks)}


# ── 历史回填：单线程（Windows 兼容）──


def _fetch_stock_kline(
    bs_code: str, start_date: str, end_date: str
) -> list:
    """拉取单只股票 K 线，连接断开时自动重登录 + 重试。"""
    import baostock as bs
    import time

    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            rs = bs.query_history_k_data_plus(
                bs_code,
                "date,code,open,high,low,close,volume,amount",
                start_date=start_date, end_date=end_date,
                frequency='d', adjustflag='3',
            )
            if rs.error_code == '0':
                rows = []
                while rs.next():
                    rows.append(rs.get_row_data())
                return rows

            # baostock 会话过期，重登录后重试
            if rs.error_code == _IP_BLACKLISTED_CODE:
                raise BaostockIPBlacklistedError()
            if attempt < _MAX_RETRIES:
                logger.warning(f'{bs_code} 查询异常 {rs.error_code}，第 {attempt} 次重试...')
                try:
                    bs.logout()
                except Exception:
                    pass
                bs.login()
                time.sleep(1)
        except (OSError, ConnectionError) as e:
            if attempt < _MAX_RETRIES:
                logger.warning(f'{bs_code} 连接断开 ({type(e).__name__})，第 {attempt} 次重试...')
                try:
                    bs.logout()
                except Exception:
                    pass
                bs.login()
                time.sleep(3 * attempt)  # 退避等待
            else:
                raise
    return []


def backfill_all_stocks(
    conn: sqlite3.Connection,
    symbols: List[str],
    start_date: str,
    end_date: str,
) -> Dict:
    """
    单线程回填全市场历史 K 线。

    保持单一 baostock 会话，逐只拉取，跳过 DataFrame 中间步骤。
    每 200 只输出一次进度日志。

    为什么不使用多进程：baostock 在 Windows 上多进程并发登录会导致挂起。
    """
    import baostock as bs

    lg = bs.login()
    if lg.error_code == _IP_BLACKLISTED_CODE:
        raise BaostockIPBlacklistedError()
    if lg.error_code != '0':
        logger.error(f'baostock 登录失败: {lg.error_msg}')
        return {'success': 0, 'skipped': 0, 'failed': len(symbols), 'klines_added': 0}

    success = 0
    skipped = 0
    failed = 0
    all_data = []
    total = len(symbols)
    log_step = 200
    _start_time = datetime.now()

    try:
        for i, symbol in enumerate(symbols):
            bs_code = to_bs_code(symbol)
            try:
                rows = _fetch_stock_kline(bs_code, start_date, end_date)

                if not rows:
                    skipped += 1
                    continue

                # 直接在原始 row 数据上清洗，避免 DataFrame 开销
                for row in rows:
                    try:
                        close_val = float(row[5])
                        vol_val = float(row[6])
                        if close_val <= 0 or vol_val <= 0:
                            continue
                        all_data.append({
                            'stock_code': symbol,
                            'trade_date': row[0],
                            'open': float(row[2]),
                            'high': float(row[3]),
                            'low': float(row[4]),
                            'close': close_val,
                            'volume': vol_val,
                            'amount': float(row[7]) if row[7] else None,
                        })
                    except (ValueError, IndexError) as e:
                        logger.warning(f'数据解析异常 {symbol}: {e}')
                        continue

                success += 1

                # 分批写入，防止内存堆积
                if len(all_data) >= _BATCH_SIZE:
                    _bulk_insert_klines(conn, all_data)
                    all_data.clear()

            except Exception as e:
                logger.warning(f'回填失败 {symbol}（已重试{_MAX_RETRIES}次）: {e}')
                failed += 1

            if (i + 1) % log_step == 0:
                elapsed = (datetime.now() - _start_time).total_seconds()
                rate = (i + 1) / elapsed if elapsed > 0 else 0
                logger.info(
                    f'回填进度: {i+1}/{total} | '
                    f'成功 {success} 跳过 {skipped} 失败 {failed} | '
                    f'{rate:.1f} 只/秒'
                )

    finally:
        try:
            bs.logout()
        except Exception as e:
            logger.warning(f'baostock 登出异常: {e}')

    # 写入剩余数据
    if all_data:
        logger.info(f'写入 {len(all_data)} 条剩余 K 线数据到数据库...')
        _bulk_insert_klines(conn, all_data)

    logger.info(
        f'回填完成 — 成功: {success} | 跳过: {skipped} | '
        f'失败: {failed} | 数据: {len(all_data)} 条'
    )
    return {
        'success': success,
        'skipped': skipped,
        'failed': failed,
        'klines_added': len(all_data),
    }


# ── 股票列表同步 ──


def update_stock_list(
    conn: sqlite3.Connection,
    force: bool = False,
) -> Dict:
    """
    从 baostock 同步股票列表到本地数据库。

    与旧版区别：stock_code 存储纯数字格式，如 '600000'。
    """
    try:
        if not login_baostock():
            return {'error': 'baostock login failed'}
    except BaostockIPBlacklistedError:
        return {'error': 'IP 已被 baostock 加入黑名单'}

    try:
        trade_date = get_latest_trade_date()
        stock_list = query_stock_list(trade_date)

        added = 0
        updated = 0
        total = len(stock_list)

        for code, name, market in stock_list:
            cursor = conn.execute('SELECT 1 FROM stocks WHERE stock_code = ?', (code,))
            exists = cursor.fetchone()

            if exists:
                conn.execute('''
                    UPDATE stocks SET stock_name = ?, market = ?, is_active = 1, last_update = ?
                    WHERE stock_code = ?
                ''', (name, market, trade_date, code))
                updated += 1
            else:
                conn.execute('''
                    INSERT INTO stocks (stock_code, stock_name, market, is_active, last_update)
                    VALUES (?, ?, ?, 1, ?)
                ''', (code, name, market, trade_date))
                added += 1

        conn.commit()
        logger.info(f'股票列表同步完成 — 新增: {added} | 更新: {updated} | 总计: {total}')
        return {'added': added, 'updated': updated, 'total': total}

    finally:
        logout_baostock()


def sync_industry_data(conn: sqlite3.Connection) -> Dict:
    """从 baostock 同步行业分类数据。"""
    try:
        if not login_baostock():
            return {'error': 'baostock login failed'}
    except BaostockIPBlacklistedError:
        return {'error': 'IP 已被 baostock 加入黑名单'}

    try:
        industries = query_stock_industries()
        trade_date = get_latest_trade_date()

        added = 0
        for code, industry in industries:
            conn.execute('''
                INSERT OR REPLACE INTO stock_industry (stock_code, industry_name, update_date)
                VALUES (?, ?, ?)
            ''', (code, industry, trade_date))
            added += 1

        conn.commit()
        logger.info(f'行业数据同步完成 — {added} 条')
        return {'added': added}

    finally:
        logout_baostock()


# ── 入口函数 ──


def daily_update_job(conn: sqlite3.Connection) -> Dict:
    """
    日常增量更新入口：更新股票列表 + 增量拉取 K 线。
    对应: python main.py update
    """
    from core.database import get_last_trade_date

    start_time = datetime.now()
    today = datetime.now().strftime('%Y-%m-%d')

    try:
        if not login_baostock():
            return {'error': 'baostock login failed'}
    except BaostockIPBlacklistedError:
        return {'error': 'IP 已被 baostock 加入黑名单'}

    try:
        latest_trade_date = get_latest_trade_date()
    finally:
        logout_baostock()

    last_date = get_last_trade_date(conn)
    is_new_trading_day = (last_date != latest_trade_date)

    if not is_new_trading_day:
        logger.info(f'今日 ({today}) 已是最新，上次更新: {last_date}')
        return {
            'is_new_trading_day': False,
            'message': f'今日 ({today}) 已是最新，上次更新: {last_date}',
            'stocks_updated': 0,
            'klines_added': 0,
            'duration_seconds': 0,
        }

    logger.info(f'检测到新交易日: {latest_trade_date}，开始增量更新...')

    # 更新股票列表
    logger.info('同步股票列表...')
    stock_result = update_stock_list(conn, force=True)

    # 增量 K 线
    logger.info('增量拉取 K 线数据...')
    kline_result = sync_today_incremental(conn, latest_trade_date)

    # 更新 last_update 标记
    conn.execute(
        'UPDATE stocks SET last_update = ? WHERE is_active = 1 AND last_update != ?',
        (latest_trade_date, latest_trade_date)
    )
    conn.commit()

    duration = (datetime.now() - start_time).total_seconds()
    logger.info(f'日常更新完成，耗时 {duration:.1f} 秒')

    return {
        'is_new_trading_day': True,
        'trade_date': latest_trade_date,
        'message': '更新完成',
        'stocks_updated': stock_result.get('total', 0),
        'klines_added': kline_result.get('success', 0),
        'duration_seconds': round(duration, 1),
    }


def backfill_job(conn: sqlite3.Connection) -> Dict:
    """
    历史回填入口：获取股票列表 + 全量回填历史 K 线。
    对应: python main.py update --backfill
    """
    start_time = datetime.now()

    logger.info('=' * 40)
    logger.info('开始历史回填模式...')
    logger.info('=' * 40)

    # 获取股票列表
    try:
        if not login_baostock():
            return {'error': 'baostock login failed'}
    except BaostockIPBlacklistedError:
        return {'error': 'IP 已被 baostock 加入黑名单'}

    try:
        trade_date = get_latest_trade_date()
        logger.info(f'最新交易日: {trade_date}')

        stock_list = query_stock_list(trade_date)
        symbols = [s[0] for s in stock_list]
        logger.info(f'获取股票列表: {len(symbols)} 只')
    finally:
        logout_baostock()

    # 持久化股票列表
    update_stock_list(conn, force=True)

    # 开始日期：365 个交易日 ≈ 1.5 年（老鸭头需要至少 65 个交易日）
    start_date = (datetime.now() - timedelta(days=550)).strftime('%Y-%m-%d')
    end_date = datetime.now().strftime('%Y-%m-%d')
    logger.info(f'回填区间: {start_date} ~ {end_date}')

    result = backfill_all_stocks(conn, symbols, start_date, end_date)

    duration = (datetime.now() - start_time).total_seconds()
    result['duration_seconds'] = round(duration, 1)

    logger.info(f'历史回填结束，耗时 {duration:.1f} 秒')
    return result
