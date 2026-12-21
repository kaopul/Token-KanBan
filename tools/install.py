"""Install this release for the current Windows user without replacing other skills."""
from __future__ import annotations

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

NAME = "codex-usage-cn"
SOURCE = Path(__file__).resolve().parents[1] / NAME
FILES = ("SKILL.md", "agents/openai.yaml", "assets/dashboard.html", "assets/usage-icon.svg",
         "scripts/usage.py", "scripts/collector.py", "run.cmd")


def install() -> int:
    if sys.version_info[:2] < (3, 10):
        raise ValueError("需要 Python 3.10 或更高版本。")
    base = Path.home() / ".agents" / "skills"
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    dest = base / NAME
    content = {}
    for name in FILES:
        src = SOURCE / name
        if not src.is_file() or src.is_symlink() or not src.resolve().is_relative_to(SOURCE):
            raise ValueError(f"缺少文件或来源异常，请先完整解压。检查 {name}")
        content[name] = src.read_bytes()
    if content["assets/dashboard.html"].count(b"__REPORT_JSON__") != 1:
        raise ValueError("找不到空白模板，安装已取消。")
    locations = [dest, codex / "skills" / NAME, Path.home() / ".codex" / "skills" / NAME]
    found = []
    for existing in dict.fromkeys(locations):
        if not existing.exists() and not existing.is_symlink():
            continue
        if not existing.is_symlink() and all(
            (existing / n).is_file() and (existing / n).read_bytes() == data
            for n, data in content.items()
        ):
            found.append(existing)
        else:
            raise ValueError(f"已发现不同版本或同名目录，未覆盖任何文件。\n{existing}\n请先按 README.md 中的升级步骤备份旧版。")
    if found:
        print(f"相同版本已安装在 {found[0]}")
    else:
        base.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="usage-setup-", dir=base) as work:
            stage = Path(work) / NAME
            for rel, data in content.items():
                target = stage / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            stage.rename(dest)
        print(f"已安装到 {dest}")
    print("请在 Codex 新对话中输入「查看消耗」。若还没发现技能，请重启 Codex。")
    print("也可以双击技能目录下的 run.cmd，直接打开看板。")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8")
    try:
        raise SystemExit(install())
    except (OSError, ValueError) as exc:
        print(f"安装未完成。{exc}", file=sys.stderr)
        raise SystemExit(1)
