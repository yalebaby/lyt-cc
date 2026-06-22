"""Test baostock query with timeout"""
import socket
socket.setdefaulttimeout(15)
import baostock as bs
import time

print('Login...')
lg = bs.login()
print(f'Login result: {lg.error_code} {lg.error_msg}')

print('Query sh.600000...')
t0 = time.time()
rs = bs.query_history_k_data_plus(
    'sh.600000', 'date,close',
    start_date='2026-06-01', end_date='2026-06-12',
    frequency='d', adjustflag='3',
)
t1 = time.time()
print(f'Query returned: error_code={rs.error_code}, took {t1-t0:.1f}s')

print('Reading rows...')
cnt = 0
while rs.next():
    cnt += 1
print(f'Rows: {cnt}')

bs.logout()
print('Done')
