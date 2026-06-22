"""
数据模型定义
"""

from dataclasses import dataclass


@dataclass
class PatternResult:
    """老鸭头形态识别结果"""
    is_valid: bool = False
    stage: str = 'unknown'
    buy_point: int = 0    # 0=无, 1=金叉/鸭鼻孔, 2=突破/鸭嘴张开
    ma5: float = 0
    ma10: float = 0
    ma60: float = 0
    duck_head_high: float = 0
    deviation_rate: float = 0
    volume_ratio: float = 0
    details: str = ''
    stock_code: str = ''
    stock_name: str = ''

    def to_dict(self) -> dict:
        return {
            '股票代码': self.stock_code,
            '股票名称': self.stock_name,
            '阶段': self.stage,
            '买点': self.buy_point,
            'MA5': self.ma5,
            'MA10': self.ma10,
            'MA60': self.ma60,
            '鸭头顶高点': self.duck_head_high,
            '偏离度%': round(self.deviation_rate * 100, 2) if self.deviation_rate else 0,
            '量比': round(self.volume_ratio, 2) if self.volume_ratio else 0,
            '详情': self.details
        }