"""
数据库模块
负责数据库初始化、连接管理、基础查询
"""

import sqlite3
from typing import Optional, List, Tuple
from pathlib import Path


DB_PATH = 'old_duck.db'


def init_db(db_path: str = DB_PATH) -> sqlite3.Connection:
    """
    初始化数据库，创建表结构

    Returns:
        sqlite3.Connection: 数据库连接
    """
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")  # 启用 WAL 模式提升并发性能

    conn.executescript('''
        CREATE TABLE IF NOT EXISTS stocks (
            stock_code TEXT PRIMARY KEY,
            stock_name TEXT,
            market TEXT NOT NULL CHECK(market IN ('SH', 'SZ')),
            list_date TEXT,
            is_active INTEGER DEFAULT 1,
            last_update TEXT,
            created_at TEXT DEFAULT (datetime('now', 'localtime'))
        );

        CREATE TABLE IF NOT EXISTS daily_kline (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            open REAL NOT NULL,
            high REAL NOT NULL,
            low REAL NOT NULL,
            close REAL NOT NULL,
            volume REAL NOT NULL,
            amount REAL,
            created_at TEXT DEFAULT (datetime('now', 'localtime')),
            UNIQUE(stock_code, trade_date),
            FOREIGN KEY (stock_code) REFERENCES stocks(stock_code)
        );

        CREATE TABLE IF NOT EXISTS trade_calendar (
            trade_date TEXT PRIMARY KEY,
            is_weekend INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now', 'localtime'))
        );

        CREATE TABLE IF NOT EXISTS stock_industry (
            stock_code TEXT PRIMARY KEY,
            industry_name TEXT NOT NULL,
            update_date TEXT,
            FOREIGN KEY (stock_code) REFERENCES stocks(stock_code)
        );

        CREATE INDEX IF NOT EXISTS idx_kline_stock_date ON daily_kline(stock_code, trade_date);
        CREATE INDEX IF NOT EXISTS idx_kline_date ON daily_kline(trade_date DESC);
        CREATE INDEX IF NOT EXISTS idx_calendar_date ON trade_calendar(trade_date DESC);
        CREATE INDEX IF NOT EXISTS idx_stocks_market ON stocks(market);
        CREATE INDEX IF NOT EXISTS idx_stocks_active ON stocks(is_active);
        CREATE INDEX IF NOT EXISTS idx_stock_industry ON stock_industry(industry_name);
    ''')

    conn.commit()
    return conn


def get_connection(db_path: str = DB_PATH) -> sqlite3.Connection:
    """获取数据库连接"""
    return sqlite3.connect(db_path)


def close_connection(conn: sqlite3.Connection):
    """关闭数据库连接"""
    if conn:
        conn.close()


def get_last_trade_date(conn: sqlite3.Connection, stock_code: str = None) -> Optional[str]:
    """
    获取数据库中最近的交易日期

    Args:
        conn: 数据库连接
        stock_code: 可选，指定股票代码

    Returns:
        最近交易日期 'YYYY-MM-DD' 或 None
    """
    if stock_code:
        cursor = conn.execute(
            'SELECT MAX(trade_date) FROM daily_kline WHERE stock_code = ?',
            (stock_code,)
        )
    else:
        cursor = conn.execute('SELECT MAX(trade_date) FROM daily_kline')

    result = cursor.fetchone()[0]
    return result


def get_stock_count(conn: sqlite3.Connection) -> Tuple[int, int]:
    """
    获取股票数量统计

    Returns:
        (总数, 活跃数)
    """
    cursor = conn.execute('SELECT COUNT(*), SUM(is_active) FROM stocks')
    row = cursor.fetchone()
    total = row[0] or 0
    active = row[1] or 0
    return total, active


def get_kline_count(conn: sqlite3.Connection) -> int:
    """获取 K 线数据总条数"""
    cursor = conn.execute('SELECT COUNT(*) FROM daily_kline')
    return cursor.fetchone()[0] or 0


def get_last_dates_batch(conn: sqlite3.Connection) -> dict:
    """批量获取所有股票的最新交易日期，用于增量更新决策。

    Returns:
        {stock_code: last_trade_date or None}
    """
    cursor = conn.execute(
        'SELECT stock_code, MAX(trade_date) FROM daily_kline GROUP BY stock_code'
    )
    return {row[0]: row[1] for row in cursor.fetchall()}  # None 表示无历史数据


def get_db_status(conn: sqlite3.Connection) -> dict:
    """获取数据库状态信息"""
    total, active = get_stock_count(conn)
    kline_count = get_kline_count(conn)
    last_date = get_last_trade_date(conn)

    return {
        'stock_total': total,
        'stock_active': active,
        'kline_count': kline_count,
        'last_trade_date': last_date
    }