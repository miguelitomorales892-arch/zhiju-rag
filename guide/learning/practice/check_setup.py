"""在 PyCharm 里核对本次运行的解释器、源码位置和公开样例，不加载私有配置。"""

import sys
from importlib.util import find_spec
from pathlib import Path

# 首次练习只改这一个值。换成 "401" 再运行，观察命中的是手册哪一行。
status_code = "503"
keyword = f"HTTP {status_code}"
root = Path(__file__).resolve().parents[3]
app = root / "app"
expected = app / "backend/src/zhiju/__init__.py"
manual = app / "docs/examples/星桥网关运维手册.md"

print("解释器", sys.executable)
print("Python 版本", sys.version.split()[0])
print("本次工作目录", Path.cwd())
print("练习所在工作区", root)
if not manual.is_file():
    raise FileNotFoundError(f"找不到 {manual}，请核对 app 和 guide 的相对位置。")

lines = manual.read_text(encoding="utf-8-sig").splitlines()
matches = [(n, line) for n, line in enumerate(lines, 1) if keyword in line]
print(status_code, "所在行", [n for n, _ in matches])
if not matches:
    raise ValueError(f"公开手册中未找到 {keyword}，请检查输入和样例版本。")

package = find_spec("zhiju")
if package is None or not package.origin:
    raise ModuleNotFoundError(
        "找不到 zhiju。请检查 backend/src 是否为源文件夹。若有两个模块，"
        "在设置 → 项目依赖项中左选 app、右勾 zhiju-rag。详见 PyCharm 准备课第 2 步。"
    )
actual = Path(package.origin).resolve()
print("实际找到的 zhiju", actual)
if actual != expected.resolve():
    raise RuntimeError(f"引用了另一份代码。本练习预期 {expected}")

missing = [name for name in ("pytest", "fastapi", "httpx") if find_spec(name) is None]
if missing:
    raise ModuleNotFoundError(f"当前解释器缺少 {', '.join(missing)}，请核对开发环境。")
print("基础检查完成。下一步在 test_health.py 运行 test_health_returns_ok。")
