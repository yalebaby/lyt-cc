"""日志模块：基于 rich 提供彩色结构化日志。"""

import os
import logging
from rich.logging import RichHandler

_FORMAT = "%(name)s - %(message)s"
_DEFAULT_LEVEL = getattr(logging, os.environ.get('LOG_LEVEL', 'DEBUG').upper(), logging.DEBUG)


def get_logger(name: str) -> logging.Logger:
    """工厂函数，返回配置 RichHandler 的 Logger 实例（幂等）。"""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    handler = RichHandler(
        rich_tracebacks=True,
        show_path=False,
        log_time_format="[%Y-%m-%d %H:%M:%S]",
    )
    handler.setFormatter(logging.Formatter(_FORMAT))

    logger.addHandler(handler)
    logger.setLevel(_DEFAULT_LEVEL)
    logger.propagate = False

    return logger
