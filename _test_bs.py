"""Test multiprocessing with baostock"""
from multiprocessing import Pool
import sys
sys.path.insert(0, '.')

def test_worker(tasks):
    import baostock as bs
    lg = bs.login()
    if lg.error_code != '0':
        raise RuntimeError(f"login failed: {lg.error_msg}")
    results = []
    for task in tasks:
        code = task
        bs_code = f"{'sh' if code.startswith(('6','9')) else 'sz'}.{code}"
        rs = bs.query_history_k_data_plus(
            bs_code,
            "date,code,open,high,low,close,volume,amount",
            start_date="2026-06-01", end_date="2026-06-12",
            frequency='d', adjustflag='3',
        )
        if rs.error_code == '0':
            count = 0
            while rs.next():
                count += 1
            results.append((code, count))
        else:
            results.append((code, 0))
    bs.logout()
    return results

if __name__ == '__main__':
    stocks = ['600000', '000001', '600004', '600005', '600006', '600007', '600008', '600009']
    # Single process first
    print("Single process test:")
    result = test_worker(stocks)
    for code, count in result:
        print(f"  {code}: {count} rows")

    print("\nMulti process test (4 workers):")
    chunks = [stocks[i::4] for i in range(4)]
    with Pool(4) as p:
        results = p.map(test_worker, chunks)
    for r in results:
        for code, count in r:
            print(f"  {code}: {count} rows")
    print("Done!")
