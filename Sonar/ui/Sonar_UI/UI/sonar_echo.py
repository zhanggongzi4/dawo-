"""兼容旧入口，实际实现位于 algorithm.echo。"""
import sys
from algorithm import echo as implementation

sys.modules[__name__] = implementation
