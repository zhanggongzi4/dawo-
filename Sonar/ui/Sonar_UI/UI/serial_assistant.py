"""兼容旧入口，实际实现位于 application.main。"""
import sys
from application import main as implementation

if __name__ == "__main__":
    implementation.main()
else:
    sys.modules[__name__] = implementation
