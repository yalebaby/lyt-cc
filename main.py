"""
老鸭头形态选股工具 v2.0
CLI 入口程序

用法:
    python main.py init            - 初始化数据库
    python main.py update          - 增量更新最新数据
    python main.py update --backfill - 全量回填历史 K 线（首次使用）
    python main.py select          - 选出当前买点股票
    python main.py select --buy-point 2   只选买点2（突破）
    python main.py select --market SH    只看沪市
    python main.py status          - 查看数据库状态
"""

import os
import sys
import argparse
from datetime import datetime

sys.path.insert(0, '.')  # 确保 python main.py 能正确导入包

import pandas as pd

from core.database import init_db, get_connection, close_connection, get_db_status
from core.logger import get_logger
from data.data_updater import daily_update_job, backfill_job, update_stock_list
from scanner.stock_selector import select_stocks
from scanner.fuxing_scanner import scan_market, get_all_a_shares
from backtest.engine import run_backtest, print_backtest_result
from backtest.fuxing_backtest import run_backtest_v1 as run_fxgz_backtest

logger = get_logger(__name__)

_HEADER = """
╔══════════════════════════════════════════════════════╗
║           老鸭头形态选股工具 v2.0                    ║
║           数据源: baostock (后复权)                  ║
╚══════════════════════════════════════════════════════╝
"""


def _log_db_status(status: dict) -> bool:
    """打印数据库状态日志，返回数据是否就绪"""
    logger.info(
        f'数据库状态 — 股票: {status["stock_total"]} | '
        f'活跃: {status["stock_active"]} | '
        f'K 线: {status["kline_count"]} 条 | '
        f'最新交易日: {status["last_trade_date"]}'
    )
    if status['kline_count'] == 0:
        logger.warning('数据库无 K 线数据，请先运行 python main.py update --backfill')
        return False
    return True


def cmd_init(args):
    """初始化数据库"""
    logger.info('开始初始化...')
    db_path = args.db or 'old_duck.db'

    conn = init_db(db_path)
    logger.info(f'数据库初始化完成: {db_path}')

    logger.info('同步股票列表...')
    result = update_stock_list(conn, force=True)

    if result.get('error'):
        close_connection(conn)
        logger.error(f'初始化失败: {result["error"]}')
        return

    close_connection(conn)
    logger.info(f'初始化完成 — 新增: {result["added"]} | 更新: {result["updated"]}')
    print("\n下一步:")
    print("  1. python main.py update --backfill   # 回填历史 K 线（首次约 12 分钟）")
    print("  2. python main.py select              # 选股")


def cmd_update(args):
    """更新数据（增量或回填）"""
    conn = get_connection()

    try:
        if args.backfill:
            logger.info('回填模式启动...')
            result = backfill_job(conn)
            if result.get('error'):
                logger.error(f'回填失败: {result["error"]}')
            else:
                logger.info(
                    f'回填完成 — 成功: {result.get("success", 0)} | '
                    f'跳过: {result.get("skipped", 0)} | '
                    f'失败: {result.get("failed", 0)} | '
                    f'耗时: {result.get("duration_seconds", 0)} 秒'
                )
        else:
            logger.info('增量更新模式启动...')
            result = daily_update_job(conn)

            if result.get('error'):
                logger.error(f'更新失败: {result["error"]}')
            elif not result.get('is_new_trading_day'):
                logger.info(result.get('message', '今日已是最新'))
            else:
                logger.info(
                    f'更新完成 — 交易日: {result["trade_date"]} | '
                    f'K 线新增: {result["klines_added"]} 条 | '
                    f'耗时: {result["duration_seconds"]} 秒'
                )
    finally:
        close_connection(conn)


def cmd_select(args):
    """选股"""
    logger.info('开始选股扫描...')

    conn = get_connection()

    try:
        status = get_db_status(conn)

        if not _log_db_status(status):
            return

        buy_point = args.buy_point
        market = args.market
        limit = args.limit

        logger.info(
            f'选股条件 — 买点: {"全部" if not buy_point else ("买点1-金叉" if buy_point == 1 else "买点2-突破")} | '
            f'市场: {"全部" if not market else market} | '
            f'限制: {limit}'
        )

        from core.logger import get_logger as _get_logger
        scan_logger = _get_logger('scanner')

        def progress(current, total):
            if current % 50 == 0 or current == total:
                pct = current / total * 100
                scan_logger.info(f'扫描进度: {current}/{total} ({pct:.1f}%)')

        results = select_stocks(
            conn,
            buy_point=buy_point,
            market=market,
            limit=limit,
            require_breakout=True,
            progress_callback=progress
        )

        if results.empty:
            logger.info('未找到符合老鸭头形态的股票')
        else:
            logger.info(f'共找到 {len(results)} 只符合老鸭头形态的股票\n')

            pd_display = results.copy()
            pd_display.columns = [
                '股票代码', '股票名称', '阶段', '买点', 'MA5', 'MA10', 'MA60',
                '鸭头顶高点', '偏离度%', '量比', '详情', '市场'
            ]

            display_cols = ['股票代码', '股票名称', '市场', '阶段', '买点', 'MA5', 'MA10', 'MA60', '偏离度%', '量比']
            pd_display = pd_display[[c for c in display_cols if c in pd_display.columns]]

            pd.set_option('display.max_columns', None)
            pd.set_option('display.width', 200)
            pd.set_option('display.max_colwidth', 30)
            print(pd_display.to_string(index=False))

            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            filename = f'old_duck_stocks_{timestamp}.csv'
            results.to_csv(filename, index=False, encoding='utf-8-sig')
            logger.info(f'结果已保存至: {filename}')

    finally:
        close_connection(conn)


def cmd_status(args):
    """查看状态"""
    conn = get_connection()

    try:
        status = get_db_status(conn)

        if not _log_db_status(status):
            return

        if status['kline_count'] > 0 and status['stock_total'] > 0:
            avg_klines = status['kline_count'] / status['stock_total']
            logger.info(f'平均每只股票 K 线: {avg_klines:.0f} 条')
            logger.info('数据库已就绪，可以执行选股')

    finally:
        close_connection(conn)


def cmd_backtest(args):
    """回测老鸭头形态胜率"""
    conn = get_connection()

    try:
        status = get_db_status(conn)
        if not _log_db_status(status):
            return

        buy_point = args.buy_point
        holding_days = args.holding_days
        stop_loss = args.stop_loss
        hot_sector_pct = args.hot_sector

        logger.info(
            f'回测参数 — 买点: {"全部" if not buy_point else f"买点{buy_point}"} | '
            f'持有: {holding_days}天 | '
            f'止损: {"无" if not stop_loss else f"-{stop_loss}%"} | '
            f'热点板块: {"无" if not hot_sector_pct else f"前{hot_sector_pct}%"}'
        )

        from core.logger import get_logger as _get_logger
        bt_logger = _get_logger('backtest')

        def progress(current, total):
            if current % 200 == 0 or current == total:
                bt_logger.info(f'回测进度: {current}/{total} ({(current/total*100):.1f}%)')

        result = run_backtest(
            conn,
            buy_point=buy_point,
            holding_days=holding_days,
            stop_loss=stop_loss,
            hot_sector_pct=hot_sector_pct,
            progress_callback=progress,
        )

        print_backtest_result(result, stop_loss=stop_loss)

        # 保存详细结果
        if result.details:
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            df = pd.DataFrame([{
                '股票代码': t.stock_code,
                '股票名称': t.stock_name,
                '买入日期': t.entry_date,
                '卖出日期': t.exit_date,
                '买入价': t.entry_price,
                '卖出价': t.exit_price,
                '收益率%': t.return_pct,
                '买点': t.buy_point,
                '阶段': t.stage,
            } for t in result.details])

            filename = f'old_duck_backtest_{timestamp}.csv'
            df.to_csv(filename, index=False, encoding='utf-8-sig')
            logger.info(f'回测详细结果已保存至: {filename}')

    finally:
        close_connection(conn)


def cmd_fxgz(args):
    """福星高照 — 涨停放量十字星选股"""
    conn = get_connection()

    try:
        status = get_db_status(conn)
        if not _log_db_status(status):
            return

        version = "v1_hot" if args.v1_hot else "v1"
        limit = args.limit
        hot_top_n = args.hot_top_n

        logger.info(f'福星高照选股 — 版本: {version} | 限制: {limit}')
        if version == "v1_hot":
            logger.info(f'热点行业 TOP: {hot_top_n}')

        # 获取股票列表
        shares_df = get_all_a_shares(conn)
        stock_codes = shares_df['code'].tolist()
        logger.info(f'股票列表: {len(stock_codes)} 只')

        # 扫描
        logger.info('开始扫描...')
        results = scan_market(conn, stock_codes, shares_df, version=version)
        logger.info(f'扫描完成')

        # 展示结果
        if not results:
            logger.info('未找到符合福星高照形态的股票')
            return

        # 按防守价排序
        results_sorted = sorted(results, key=lambda x: x['defense_point'])

        import pandas as pd
        pd.set_option('display.max_columns', None)
        pd.set_option('display.width', 200)
        pd.set_option('display.max_colwidth', 30)

        df = pd.DataFrame(results_sorted)
        df_display = pd.DataFrame({
            '股票代码': [r['code'].split('.')[1] for r in results_sorted],
            '股票名称': [r['name'] for r in results_sorted],
            '信号形态': [r.get('signal', '福星高照') for r in results_sorted],
            '防守点(止损价)': [r['defense_point'] for r in results_sorted],
        })

        print(df_display.to_string(index=False))
        logger.info(f'共找到 {len(results)} 只符合福星高照形态的股票')

        # 导出 CSV
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f'fxgz_{timestamp}.csv'

        df_export = pd.DataFrame({
            '股票代码': [r['code'].split('.')[1] for r in results_sorted],
            '股票名称': [r['name'] for r in results_sorted],
            '信号形态': [r.get('signal', '福星高照') for r in results_sorted],
            '防守点(止损价)': [r['defense_point'] for r in results_sorted],
        })
        df_export.to_csv(filename, index=False, encoding='utf-8-sig')
        logger.info(f'结果已保存至: {filename}')

        # 飞书推送
        webhook = os.environ.get("FEISHU_WEBHOOK")
        if webhook:
            try:
                from feishu_notifier import push_to_feishu
                if push_to_feishu(webhook, results_sorted):
                    logger.info('飞书推送成功')
                else:
                    logger.warning('飞书推送失败')
            except Exception as e:
                logger.warning(f'飞书推送异常: {e}')

    finally:
        close_connection(conn)


def cmd_fxgz_backtest(args):
    """福星高照策略回测"""
    version = "v1_hot" if args.v1_hot else "v1"
    hot_top_n = args.hot_top_n or 3

    logger.info(f'福星高照回测 — 版本: {version}')
    if version == "v1_hot":
        logger.info(f'热点行业 TOP: {hot_top_n}')

    result = run_fxgz_backtest(version=version, hot_top_n=hot_top_n)
    if not result:
        logger.warning('回测无结果')


def main():
    import socket
    socket.setdefaulttimeout(10.0)  # baostock 网络超时，防止挂起

    parser = argparse.ArgumentParser(
        description='老鸭头形态选股工具 v2.0',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python main.py init                    初始化数据库
  python main.py update --backfill       回填历史 K 线
  python main.py update                  增量更新今日数据
  python main.py select                  选出买点股票
  python main.py select --buy-point 2    只选买点2（突破）
  python main.py select --market SH      只看沪市
  python main.py status                  查看数据库状态
  python main.py fxgz                    福星高照选股（涨停放量十字星）
  python main.py fxgz --v1-hot           福星高照 v1_hot 版（热点板块过滤）
  python main.py fxgz-backtest           福星高照策略回测
  python main.py fxgz-backtest --v1-hot  福星高照 v1_hot 版回测
        """
    )

    subparsers = parser.add_subparsers(dest='command', help='子命令')

    # init
    init_parser = subparsers.add_parser('init', help='初始化数据库')
    init_parser.add_argument('--db', type=str, help='数据库路径（默认: old_duck.db）')

    # update
    update_parser = subparsers.add_parser('update', help='更新股票数据')
    update_parser.add_argument('--backfill', action='store_true', help='回填模式：全量拉取历史 K 线（首次运行约 12 分钟）')

    # select
    select_parser = subparsers.add_parser('select', help='选股')
    select_parser.add_argument('--buy-point', type=int, choices=[1, 2], help='买点类型 (1=金叉, 2=突破)')
    select_parser.add_argument('--market', type=str, choices=['SH', 'SZ'], help='市场筛选')
    select_parser.add_argument('--limit', type=int, default=100, help='结果数量限制 (默认: 100)')

    # backtest
    backtest_parser = subparsers.add_parser('backtest', help='回测老鸭头形态胜率')
    backtest_parser.add_argument('--buy-point', type=int, choices=[1, 2], help='买点类型 (1=金叉, 2=突破)')
    backtest_parser.add_argument('--holding-days', type=int, default=10, help='持有天数 (默认: 10)')
    backtest_parser.add_argument('--stop-loss', type=float, help='止损百分比，如 5 表示 -5% 止损')
    backtest_parser.add_argument('--hot-sector', type=float, help='热点板块筛选：取涨幅前 N% 的板块，如 20 表示前 20%')

    # status
    subparsers.add_parser('status', help='查看数据库状态')

    # fxgz - 福星高照
    fxgz_parser = subparsers.add_parser('fxgz', help='福星高照选股（涨停放量十字星）')
    fxgz_parser.add_argument('--v1-hot', action='store_true', help='启用热点板块过滤（v1_hot）')
    fxgz_parser.add_argument('--hot-top-n', type=int, default=3, help='热点行业取前几名（默认: 3）')
    fxgz_parser.add_argument('--limit', type=int, default=100, help='结果数量限制（默认: 100）')

    # fxgz-backtest - 福星高照回测
    fxgz_bt_parser = subparsers.add_parser('fxgz-backtest', help='福星高照策略回测')
    fxgz_bt_parser.add_argument('--v1-hot', action='store_true', help='启用热点板块过滤（v1_hot）')
    fxgz_bt_parser.add_argument('--hot-top-n', type=int, default=3, help='热点行业取前几名（默认: 3）')

    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        return

    print(_HEADER)

    if args.command == 'init':
        cmd_init(args)
    elif args.command == 'update':
        cmd_update(args)
    elif args.command == 'select':
        cmd_select(args)
    elif args.command == 'backtest':
        cmd_backtest(args)
    elif args.command == 'status':
        cmd_status(args)
    elif args.command == 'fxgz':
        cmd_fxgz(args)
    elif args.command == 'fxgz-backtest':
        cmd_fxgz_backtest(args)


if __name__ == '__main__':
    main()
