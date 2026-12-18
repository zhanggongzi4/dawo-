"""兼容旧入口，实际实现位于 algorithm.temperature。"""
import sys
from algorithm import temperature as implementation

sys.modules[__name__] = implementation
