"""将 fuxing.db 数据导入 old_duck.db"""
import sqlite3
from datetime import datetime

fuxing = sqlite3.connect(r'D:\Desktop\cc-fxgz01\data\fuxing.db')
target = sqlite3.connect(r'D:\Desktop\lyt-cc\old_duck.db')

total = fuxing.execute("SELECT COUNT(*) FROM stock_daily").fetchone()[0]
print(f'fuxing.db 共 {total} 条记录')

batch_size = 5000
inserted = 0
skipped = 0

for offset in range(0, total, batch_size):
    rows = fuxing.execute(
        "SELECT symbol, date, open, high, low, close, volume FROM stock_daily LIMIT ? OFFSET ?",
        (batch_size, offset)
    ).fetchall()

    values = []
    for symbol, date, open_, high, low, close, volume in rows:
        pure_code = symbol.split('.')[1]
        # old_duck.db 需要 amount 字段，fuxing 没有，设为 None
        values.append((pure_code, date, open_, high, low, close, volume, None))

    target.executemany("""
        INSERT OR IGNORE INTO daily_kline
        (stock_code, trade_date, open, high, low, close, volume, amount)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, values)
    target.commit()
    inserted += len(values)
    pct = inserted / total * 100
    print(f'  导入中... {inserted}/{total} ({pct:.1f}%)')

target.close()
fuxing.close()
print(f'导入完成！共 {inserted} 条')
