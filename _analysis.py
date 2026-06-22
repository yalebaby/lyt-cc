"""全面对比分析各回测结果"""
import os
import pandas as pd
import glob

all_files = sorted(glob.glob('old_duck_backtest_*.csv'))
files = [(f, os.path.basename(f)) for f in all_files]

labels = {
    '124528': '持有10天/无止损',
    '133624': '持有5天/无止损',
    '133648': '持有20天/无止损',
    '143528': '持有20天/止损5%',
    '143640': '持有20天/止损7%',
}

print(f'{"策略":<24} {"交易数":>8} {"胜率":>8} {"平均收益":>10} {"中位数":>10} {"最大收益":>10} {"最大亏损":>10} {"盈亏比":>8}')
print('-' * 88)
for path, name in files:
    df = pd.read_csv(path)
    ret = df['收益率%']
    total = len(df)
    wins = (ret > 0).sum()
    win_rate = wins/total*100
    avg = ret.mean()
    med = ret.median()
    max_r = ret.max()
    min_r = ret.min()
    pos_sum = ret[ret>0].sum()
    neg_sum = ret[ret<=0].sum()
    profit_factor = pos_sum / abs(neg_sum) if neg_sum != 0 else float('inf')

    key = name.split('_')[3].split('.')[0]
    label = labels.get(key, key)

    print(f'{label:<24} {total:>8} {win_rate:>7.1f}% {avg:>+9.2f}% {med:>+9.2f}% {max_r:>+9.2f}% {min_r:>+9.2f}% {profit_factor:>7.2f}')

# 主升概率详细分析（20天无止损）
print('\n\n=== 主升概率分析（持有20天/无止损）===')
df = pd.read_csv(files[2][0])
total = len(df)
ret = df['收益率%']
ret1 = df[df['买点']==1]['收益率%']
ret2 = df[df['买点']==2]['收益率%']

print('\n抓住主升的概率（全部交易）:')
for t in [3, 5, 8, 10, 15, 20, 30, 50]:
    n = (ret >= t).sum()
    p = n/total*100
    freq = total//max(n,1)
    print(f'  涨幅 >= +{t}%: {p:.1f}%  (约每{freq}笔中1笔)')

print('\n按买点分类:')
for name, r in [('买点1 鸭鼻孔', ret1), ('买点2 鸭嘴张开', ret2)]:
    m = len(r)
    print(f'\n  {name} ({m}次):')
    for t in [5, 10, 15, 20, 30]:
        n = (r >= t).sum()
        print(f'    >= +{t}%: {n/m*100:.1f}%')
    pct = (r>0).sum()/m*100
    print(f'    正收益: {pct:.1f}%')
    print(f'    平均收益: {r.mean():+.2f}%')
    avg_win = r[r>0].mean() if (r>0).any() else 0
    avg_loss = r[r<=0].mean() if (r<=0).any() else 0
    print(f'    平均盈利: {avg_win:+.2f}% | 平均亏损: {avg_loss:+.2f}%')
    if avg_loss != 0:
        print(f'    盈亏比: {abs(avg_win/avg_loss):.2f}')

print('\n分布分位数:')
print(f'  5%:  {ret.quantile(0.05):+.2f}%')
print(f'  25%: {ret.quantile(0.25):+.2f}%')
print(f'  50%: {ret.quantile(0.50):+.2f}%')
print(f'  75%: {ret.quantile(0.75):+.2f}%')
print(f'  90%: {ret.quantile(0.90):+.2f}%')
print(f'  95%: {ret.quantile(0.95):+.2f}%')
print(f'  99%: {ret.quantile(0.99):+.2f}%')
