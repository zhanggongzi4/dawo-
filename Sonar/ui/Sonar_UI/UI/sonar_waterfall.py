"""兼容旧入口，实际实现位于 render.waterfall。"""
import sys
from render import waterfall as implementation

sys.modules[__name__] = implementation
