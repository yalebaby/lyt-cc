"""
baostock API 封装模块

股票代码规则：内部统一使用纯数字格式（如 '600000'），
仅在调用 baostock API 时拼接为 'sh.xxxxx' / 'sz.xxxxx'。
"""

import baostock as bs
from typing import List, Tuple
from datetime import datetime, timedelta

from core.logger import get_logger

# 后复权标记（baostock: '3' = 后复权）
_ADJUST_FLAG = '3'
_IP_BLACKLISTED_CODE = '10001011'

_logger = get_logger(__name__)


class BaostockIPBlacklistedError(RuntimeError):
    """IP 已被 baostock 加入黑名单。"""
    def __init__(self):
        super().__init__('IP 已被 baostock 加入黑名单 (10001011)，需要去 QQ 群求助')


def to_bs_code(symbol: str) -> str:
    """将纯数字代码转为 baostock 格式。

    >>> to_bs_code('600000')
    'sh.600000'
    >>> to_bs_code('000001')
    'sz.000001'
    """
    prefix = 'sh' if symbol.startswith(('6', '9')) else 'sz'
    return f'{prefix}.{symbol}'


def from_bs_code(bs_code: str) -> str:
    """从 baostock 格式中提取纯数字代码。

    >>> from_bs_code('sh.600000')
    '600000'
    """
    return bs_code.split('.')[1]


def login_baostock() -> bool:
    """登录 baostock 系统。"""
    result = bs.login()
    if result.error_code == _IP_BLACKLISTED_CODE:
        _logger.error(f'baostock 登录失败: {result.error_msg}')
        raise BaostockIPBlacklistedError()
    if result.error_code != '0':
        _logger.warning(f'baostock 登录异常: error_code={result.error_code}, msg={result.error_msg}')
    return result.error_code == '0'


def logout_baostock():
    """登出 baostock 系统。"""
    bs.logout()


def query_stock_list(date: str = None) -> List[Tuple[str, str, str]]:
    """
    获取 A 股活跃股票列表。

    Args:
        date: 日期 'YYYY-MM-DD'，默认最新交易日

    Returns:
        [(纯数字代码, 股票名称, 市场), ...]
        如 [('600000', '浦发银行', 'SH'), ('000001', '平安银行', 'SZ'), ...]
    """
    if date is None:
        date = get_latest_trade_date()

    stock_list = []
    rs = bs.query_all_stock(day=date)

    while rs.next():
        row = rs.get_row_data()
        bs_code = row[0]  # 'sh.600000' / 'sz.000001'
        name = row[2] if len(row) > 2 else row[1]
        status = row[1]

        # 只保留活跃 A 股：沪 6xx / 深 0xx / 创业板 3xx
        is_a_share = (
            bs_code.startswith('sh.6') or
            bs_code.startswith('sz.0') or
            bs_code.startswith('sz.3')
        )
        is_active = (status == '1')

        if is_a_share and is_active:
            pure_code = from_bs_code(bs_code)
            market = bs_code[:2].upper()
            stock_list.append((pure_code, name, market))

    return stock_list


def get_latest_trade_date() -> str:
    """获取 baostock 最近交易日（使用 query_all_stock 确保是有效交易日）。"""
    today = datetime.now().strftime('%Y-%m-%d')
    for days_back in range(10):
        d = (datetime.now() - timedelta(days=days_back)).strftime('%Y-%m-%d')
        rs = bs.query_all_stock(day=d)
        if rs.next():  # 该日有股票数据
            return d
    return today  # 保底


def query_stock_industries() -> List[Tuple[str, str]]:
    """获取所有股票的行业分类。

    Returns:
        [(纯数字代码, 行业名称), ...]
    """
    results = []
    rs = bs.query_stock_industry()
    if rs.error_code != '0':
        _logger.warning(f'行业查询失败: {rs.error_msg}')
        return results

    while rs.next():
        row = rs.get_row_data()
        bs_code = row[1]
        industry = row[2]
        if not industry:
            continue
        results.append((from_bs_code(bs_code), industry))

    return results
