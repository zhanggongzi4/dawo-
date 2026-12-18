"""兼容旧入口，实际实现位于 algorithm.depth。"""
import sys
from algorithm import depth as implementation

sys.modules[__name__] = implementation
