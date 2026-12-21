---
name: codex-usage-cn
description: "用户说「查看消耗」「看 Codex 用量」「还剩多少额度」或想查看本机 Codex 的 Token、项目、会话、缓存和 API 等价费用时，生成中文用量看板。仅适用于 Codex 本机统计。"
---

# 用量看板 · 适用于 Codex

默认展示近 7 个自然日。使用本技能目录里的 `scripts/usage.py`，按当前用户和本机日期统计。此版本面向 Windows，依赖 Python 3.10+ 标准库。

## 运行

在 PowerShell 中运行以下命令。若安装在其他位置，使用本文件实际所在目录代替默认路径。

```powershell
$script = Join-Path $HOME '.agents/skills/codex-usage-cn/scripts/usage.py'
$runtime = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
if (Test-Path -LiteralPath $runtime) {
    & $runtime -I -B $script --account --open
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    python -I -B $script --account --open
} else {
    py -3 -I -B $script --account --open
}
```

- 需要指定时间时，用 `--days 1`、`--days 30` 或 `--start YYYY-MM-DD --end YYYY-MM-DD`。起止均包含。「本周」为本周一至今天。
- `--account` 调用已登录的 Windows Codex 客户端查询当前额度。接口不可用时使用最近的有效会话记录。只要求本地日志时去掉该参数。不要读取或输出登录凭据。
- `--open` 打开本机实时页。仅在返回的 `url` 非空时提供该链接。固定端口 42501 冲突时展示脚本返回的离线文件和说明，不要终止其他进程。与用户确认的请求一致时，按宿主权限机制打开浏览器或读取账号。
- 只要文件或不需要浏览器时去掉 `--open`。完全离线时同时去掉 `--account` 和 `--open`。默认快照为当前用户目录下的 `.codex-usage-cn/index.html`，可通过 `--output` 指定其他 HTML 文件。每次会更新目标文件。
- 仅在用户明确要求停止看板时，把启动参数换成 `--stop`。服务关闭后，下次请求用量时重新启动。
- 会话排行可点眼睛切换显示名称和时间。原始快照包含所有可读日期的用量、项目简称和会话名称。隐藏后另存无标题 HTML 可移除标题，仍含项目简称、账号额度和会话时间。不得擅自对外发送。

## 回复

依据 JSON 结果说明统计日期、已消耗总 Token、可用的额度来源和重置时间，并返回可点击的看板链接或绝对文件路径。仅有浏览器启动请求时，不声称已确认页面显示。若用户关心费用，标明按标准 API 价格估算的美元金额和未定价部分。套餐实际使用情况以 [官方用量](https://chatgpt.com/settings/usage?tab=overview) 为准。
