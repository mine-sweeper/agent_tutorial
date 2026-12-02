"""第七章实验快捷入口，复用 single 的参数、指令加载和结果显示。"""

import sys

from agent.cli import main


if __name__ == "__main__":
    main(["single", *sys.argv[1:]])
