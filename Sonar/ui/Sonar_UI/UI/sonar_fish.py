"""兼容旧入口，实际实现位于 algorithm.fish。"""
import sys
from algorithm import fish as implementation

sys.modules[__name__] = implementation
