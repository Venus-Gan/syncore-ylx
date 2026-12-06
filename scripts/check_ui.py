from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "apps" / "web" / "src"
EMOJI = re.compile(
    "["
    "\U0001F000-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001FC00-\U0001FFFF"
    "]"
)


def main() -> None:
    violations = []
    for path in SOURCE.rglob("*"):
        if path.suffix not in {".ts", ".tsx", ".css"}:
            continue
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), 1):
            if EMOJI.search(line):
                violations.append(f"{path.relative_to(ROOT)}:{number}: 含表情符号")
    if violations:
        raise SystemExit("\n".join(violations))
    print("Web 图标与表情符号约束检查通过")


if __name__ == "__main__":
    main()
