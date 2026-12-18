"""兼容旧入口，实际实现位于 render.waveform。"""
import sys
from render import waveform as implementation

sys.modules[__name__] = implementation
