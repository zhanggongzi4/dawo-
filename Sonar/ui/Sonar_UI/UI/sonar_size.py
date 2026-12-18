"""兼容旧入口，实际实现位于 algorithm.size。"""
import sys
from algorithm import size as implementation

sys.modules[__name__] = implementation
