"""检查 old_duck.db 数据分布"""
import sqlite3

conn = sqlite3.connect(r'D:\Desktop\lyt-cc\old_duck.db')

# 数据充足的股票数
stats = conn.execute("""
    SELECT
        COUNT(*) as total_stocks,
        SUM(CASE WHEN kcnt >= 65 THEN 1 ELSE 0 END) as enough,
        SUM(CASE WHEN kcnt > 0 AND kcnt < 65 THEN 1 ELSE 0 END) as partial,
        SUM(CASE WHEN kcnt = 0 THEN 1 ELSE 0 END) as empty
    FROM (
        SELECT s.stock_code, COUNT(d.trade_date) as kcnt
        FROM stocks s
        LEFT JOIN daily_kline d ON s.stock_code = d.stock_code
        GROUP BY s.stock_code
    )
""").fetchone()
print(f'总股票: {stats[0]}')
print(f'数据充足 (>=65天): {stats[1]}')
print(f'数据不足 (<65天): {stats[2]}')
print(f'无数据: {stats[3]}')

# 日期范围
dr = conn.execute("SELECT MIN(trade_date), MAX(trade_date) FROM daily_kline").fetchone()
print(f'\nK线日期范围: {dr[0]} ~ {dr[1]}')

# 看几只达标股票
print('\n数据充足的股票示例（前10只）:')
samples = conn.execute("""
    SELECT s.stock_code, s.stock_name, s.market, COUNT(*) as kcnt
    FROM stocks s
    JOIN daily_kline d ON s.stock_code = d.stock_code
    GROUP BY s.stock_code
    HAVING kcnt >= 65
    ORDER BY kcnt DESC
    LIMIT 10
""").fetchall()
for s in samples:
    print(f'  {s[0]} {s[1]} ({s[2]}): {s[3]}天')

conn.close()
