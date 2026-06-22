"""
老鸭头形态识别模块
"""

import pandas as pd

from core.models import PatternResult
from .indicators import calculate_ma, calculate_volume_ma, detect_death_cross, detect_golden_cross


def recognize_old_duck(df: pd.DataFrame, require_breakout: bool = True) -> PatternResult:
    """
    检查是否符合老鸭头形态（核心算法）

    Args:
        df: 包含 'close', 'high', 'low', 'volume' 的 DataFrame，按日期升序排列
        require_breakout: 是否要求鸭嘴已经突破

    Returns:
        PatternResult
    """
    result = PatternResult()

    if len(df) < 65:
        result.details = f'数据不足（需要65天，当前{len(df)}天）'
        return result

    # 计算均线系统
    df = calculate_ma(df, periods=[5, 10, 60])
    df = calculate_volume_ma(df, period=5)

    current_day = df.iloc[-1]
    prev_day = df.iloc[-2]

    # --- 大前提：60日均线必须向上运行 ---
    ma60_current = current_day['MA60']
    ma60_prev = prev_day['MA60']

    if pd.isna(ma60_current) or pd.isna(ma60_prev):
        result.details = 'MA60 数据不足'
        return result

    if ma60_current <= ma60_prev:
        result.details = '60日均线未向上运行（倒挂老鸭头风险）'
        return result

    # --- 寻找死叉点 ---
    death_cross = detect_death_cross(df, lookback=20)

    if not death_cross:
        result.details = '近期无死叉（无洗盘动作）'
        return result

    duck_head_high = death_cross['duck_head_high']
    death_idx = death_cross['index']

    # --- 寻找金叉点 ---
    golden_cross = detect_golden_cross(df, after_index=death_idx)

    if not golden_cross:
        result.stage = '洗盘期'
        result.details = '死叉后尚未形成金叉（形态未完成）'
        return result

    golden_idx = golden_cross['index']
    deviation_rate = golden_cross['deviation_rate']

    # --- 鸭鼻孔检验：偏离度 0~15% ---
    if deviation_rate > 0.15 or deviation_rate < 0:
        result.details = f'金叉时偏离度过大（{deviation_rate*100:.1f}%）'
        return result

    # --- 当前数据 ---
    current_close = current_day['close']
    current_vol = current_day['volume']
    avg_vol = current_day['VMA5'] if pd.notna(current_day['VMA5']) and current_day['VMA5'] > 0 else 1
    volume_ratio = current_vol / avg_vol

    result.ma5 = round(current_day['MA5'], 2) if pd.notna(current_day['MA5']) else 0
    result.ma10 = round(current_day['MA10'], 2) if pd.notna(current_day['MA10']) else 0
    result.ma60 = round(ma60_current, 2)
    result.duck_head_high = round(duck_head_high, 2)
    result.deviation_rate = deviation_rate
    result.volume_ratio = round(volume_ratio, 2)

    # --- 判断买点 ---
    # 买点1：金叉形成当日
    if current_day.name == golden_idx:
        result.is_valid = True
        result.stage = '鸭鼻孔（买点1）'
        result.buy_point = 1
        result.details = f'金叉形成，均线偏离度{deviation_rate*100:.1f}%，量比{volume_ratio:.2f}'
        return result

    # 买点2：鸭嘴突破
    is_breakout = current_close > duck_head_high
    is_high_volume = current_vol > 1.5 * avg_vol

    if require_breakout and is_breakout and is_high_volume:
        result.is_valid = True
        result.stage = '鸭嘴张开（买点2）'
        result.buy_point = 2
        result.details = f'股价突破鸭头顶（{duck_head_high:.2f}），量比{volume_ratio:.2f}倍'
        return result

    if require_breakout:
        result.stage = '待突破'
        result.details = f'鸭头顶高点{duck_head_high:.2f}，当前收盘{current_close:.2f}'

    return result


