---
status: 已实现
date: 2026-08-20
---

# ADR-0030：测试资产政策——闸门常驻版本库，只在打包时排除

- 状态：已实现
- 日期：004 修复方案阶段 0 / 4
- 相关：`.github/workflows/ci.yml`、`scripts/package.ps1`、`scripts/verify_clean_env.ps1`、`docs/plan/004-remediation-plan.md`

## 背景

为了"给玩家一个干净的包"，曾经用两个提交把 `tests/`（43 个文件）和 `.github/workflows/ci.yml` 从版本库里删掉（`7f65cce`、`f2d4ace`）。后果是门禁消失：`pytest` 收集不到任何测试，CI 不再运行，此后每一次改动都没有任何自动化约束——而"包很干净"这个目标本来只需要在**打包脚本**里排除测试就能达到。

这是"关卡制"思维（过关即拆）的典型症状。测试与 CI 是常驻约束，不是一次性验收仪式。

## 决定

1. **测试与 CI 常驻版本库**，任何理由都不得从版本库删除测试或 CI 配置；
2. "发给玩家"与"保留开发闸门"的分离点在 `scripts/package.ps1`，通过排除清单实现；
3. 排除必须**递归**生效，并在打包后**校验产物**：staging 树与最终 zip 都不允许出现 `tests/ .git/ .github/ __pycache__/ .mypy_cache/ .ruff_cache/ logs/ config.json/ .venv/`；
4. 可选依赖（burnysc2 属 `[driver]` extra）导致的测试不可运行，用 `pytest.importorskip` 声明，并让 CI 安装该 extra，使检查真的执行而不是被静默跳过；
5. 门禁的权威定义是 `scripts/verify_clean_env.ps1`（ruff check + ruff format --check + mypy + pytest），CI 必须与它一致，不得更弱。

## 边界

- 本 ADR 只约束"资产在哪里"，不约束测试内容。
- 允许在打包时排除任何开发资产；不允许为了打包而从版本库删除它们。
- 环境导致的失败必须定性并记录（例：Python 3.14 在 Windows 上把 `os.mkdir(dir, 0o700)` 翻译成 owner-only ACL，受限令牌下临时目录测试会失败），**不得靠放松断言变绿**。

## 反例

- ❌ `git rm -r tests/` 换取"干净的发行包"。
- ❌ 排除清单只匹配顶层名字：`Copy-Item -Recurse` 会把每个子目录里的 `__pycache__` 一起带走。实测旧 zip 含 `.git` 174 项、`.mypy_cache` 533 项、`__pycache__` 117 项、`tests` 91 项。
- ❌ CI 只跑 `ruff check` 而本地脚本还跑 `ruff format --check`（CI 弱于文档化门禁）。

## 验收标准

1. `tests/` 与 `.github/workflows/ci.yml` 存在于版本库；
2. `scripts/package.ps1` 运行结束打印"verified no excluded entries"，产物中无排除项；
3. `verify_clean_env.ps1` 退出码 0；
4. CI 与该脚本的检查项一一对应。
