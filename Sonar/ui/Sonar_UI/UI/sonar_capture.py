"""兼容旧入口，实际实现位于 application.capture。"""
import sys
from application import capture as implementation

sys.modules[__name__] = implementation
