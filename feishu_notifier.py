"""
飞书机器人推送模块 — 福星高照量化选股系统
通过自定义机器人 webhook 推送扫描结果到飞书群
"""

import json
import csv
import os
from datetime import datetime
from typing import List, Dict, Optional
from urllib.request import Request, urlopen
from urllib.error import URLError


def load_csv_results(csv_path: str) -> List[Dict]:
    """从CSV文件加载扫描结果"""
    results = []
    with open(csv_path, 'r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        for row in reader:
            results.append(row)
    return results


def build_card_message(results: List[Dict], date_str: str) -> Dict:
    """构建飞书交互卡片消息"""
    total = len(results)
    elements = []

    # 摘要行
    elements.append({
        "tag": "markdown",
        "content": f"**扫描日期**: {date_str}  |  **命中数量**: {total} 只"
    })

    # 分隔线
    elements.append({"tag": "hr"})

    if total == 0:
        elements.append({
            "tag": "markdown",
            "content": "今日未扫描到符合条件的股票。"
        })
    else:
        # 构建表格格式的消息
        lines = ["| 序号 | 股票名称 | 代码 | 防守点(止损价) |",
                 "|:---:|:--------:|:----:|:--------------:|"]
        for i, r in enumerate(results, start=1):
            defense = float(r.get('防守点（止损价）', 0))
            lines.append(f"| {i} | {r['股票名称']} | {r['代码']} | {defense:.2f} |")

        elements.append({
            "tag": "markdown",
            "content": "\n".join(lines)
        })

    # 底部提示
    elements.append({"tag": "hr"})
    elements.append({
        "tag": "note",
        "elements": [{
            "tag": "plain_text",
            "content": "福星高照量化选股系统 · 策略：涨停+十字星 · 仅供参考，不构成投资建议"
        }]
    })

    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {
                "tag": "plain_text",
                "content": f"🌟 福星高照选股结果 ({date_str})"
            },
            "template": "blue" if total > 0 else "grey"
        },
        "elements": elements
    }

    return {"msg_type": "interactive", "card": card}


def _normalize_results(results: List[Dict]) -> List[Dict]:
    """统一结果格式：兼容 main.py 的 {code, name, defense_point} 和 CSV 格式"""
    if not results:
        return results
    # 检测格式：如果包含 'name' 和 'code' 键，说明是 internal 格式
    if 'name' in results[0] and 'code' in results[0]:
        return [{
            '股票名称': r['name'],
            '代码': r['code'],
            '防守点（止损价）': str(r.get('defense_point', '')),
        } for r in results]
    return results  # 已经是 CSV 标准格式


def push_to_feishu(webhook_url: str, results: List[Dict], date_str: str = None) -> bool:
    """推送结果到飞书群机器人"""
    if date_str is None:
        date_str = datetime.now().strftime("%Y-%m-%d")

    results = _normalize_results(results)
    payload = build_card_message(results, date_str)
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')

    req = Request(
        webhook_url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urlopen(req, timeout=15) as resp:
            body = resp.read().decode('utf-8')
            result = json.loads(body)
            if result.get("code") == 0:
                print(f"[OK] 飞书推送成功: {result.get('msg', 'ok')}")
                return True
            else:
                print(f"[FAIL] 飞书推送失败: {result}")
                return False
    except URLError as e:
        print(f"[FAIL] 飞书推送网络错误: {e}")
        return False
    except Exception as e:
        print(f"[FAIL] 飞书推送异常: {e}")
        return False


def push_csv_to_feishu(webhook_url: str, csv_path: str) -> bool:
    """从CSV文件读取结果并推送到飞书"""
    if not os.path.exists(csv_path):
        print(f"[✗] CSV文件不存在: {csv_path}")
        return False

    results = load_csv_results(csv_path)
    date_str = datetime.now().strftime("%Y-%m-%d")
    return push_to_feishu(webhook_url, results, date_str)


if __name__ == "__main__":
    import sys
    webhook = os.environ.get("FEISHU_WEBHOOK")
    if not webhook and len(sys.argv) > 1:
        webhook = sys.argv[1]

    if not webhook:
        print("请设置 FEISHU_WEBHOOK 环境变量或通过命令行参数传入 webhook URL")
        sys.exit(1)

    csv_file = sys.argv[2] if len(sys.argv) > 2 else None
    if csv_file:
        push_csv_to_feishu(webhook, csv_file)
    else:
        print("请指定CSV文件路径")
        sys.exit(1)
