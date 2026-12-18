"""兼容旧入口，实际实现位于 communication.control。"""
import sys
from communication import control as implementation

sys.modules[__name__] = implementation
