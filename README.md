# Alias Model Diff

离线运行的 Alias `.wire` 文件差异检测工具：比较同一个模型的两个版本，找出哪些曲面被新增、删除、移动或修改，
并把有变化的部分导出成新的 `.wire` 文件供 VRED 使用。

- 运行环境：离线的 Windows 11 部署机，Alias AutoStudio 2027.1（官方默认路径安装）。
- 读写 `.wire` 用 Alias 自带的 OpenModel Python 模块 `alias_api_om`。
- **软件运行时没有任何网络访问，也没有任何 AI 功能。**
- 完整设计见 [docs/开发方案.md](docs/开发方案.md)。

## 当前进度

M0–M4 已在部署机验收；M5（网页报告、缓存、提速）和 M6（图形界面）开发机完成，等部署机验证。每一步的实测结论见
[docs/probe_report.md](docs/probe_report.md)，接手须知见 [docs/交接记录.md](docs/交接记录.md)。

| 入口 | 作用 |
|---|---|
| `start_gui.bat` → `AliasModelDiff.exe` | 图形界面：选文件、检测、看结果树、标记零件、导出 |
| `run_diff.bat` → `amd diff` | 命令行比较并导出，生成文本报告、网页报告和表格 |
| `run_diag.bat` → `amd diag` | 单个对象的诊断文本 |
| `run_extract_check.bat` → `amd extract-check` | 读取模块的验收（同一文件读两遍并自检） |
| `amd export --run-dir …` | 按上一次比较的结果再导出（界面的“导出”按钮用它） |

主要模块（`src/amd/`）：`alias_io`（读写 .wire，唯一依赖 Alias 的部分）、`model`（快照）、`geom`（NURBS 求值、投影、偏差）、
`match`（配对）、`diff`（判定、结果、报告）、`export`（导出计划和自检）、`parts`（零件）、`cache`、`app/cli.py`（命令行）、
`app/gui/`（界面，PySide6）。`probes/` 是 M0 的探针和部署机上的启动脚本。

## 开发往返流程

1. 在开发机写代码，推送到 GitHub；`ci.yml` 在 macOS 和 Windows 上跑单元测试。
2. 手动触发 `build-windows.yml`（参数是 Python 版本），得到一个 zip 构建产物。
3. 下载 zip，用 U 盘拷到部署机运行。
4. 把部署机输出的**纯文本报告**（每段不超过 100 KB）贴回开发会话。

## 本地开发

```bash
python -m pip install pytest numpy scipy PySide6-Essentials
python -m pytest                              # 全部单元测试，不需要 Alias
python tools/sync_probe_symbols.py            # 改了 docs/api_notes.md 之后必须运行
python tools/synth_snapshot.py --out synth_out   # 生成全部合成测试场景（旧快照、新快照、标准答案）
python -m amd.app.gui.main                    # 打开界面（需要先 pip install -e . 或设置 PYTHONPATH=src）
```

没有 Alias 时，可以用假的 `alias_api_om` 把探针流程完整跑一遍（只验证流程和报告格式，不代表真实接口的行为）：

```bash
python tests/fakes/fake_alias_api_om.py /tmp/demo.wire 40
python probes/amd_probe.py --fake-module tests/fakes/fake_alias_api_om.py --real-wire /tmp/demo.wire --out /tmp/probe_out
```

## 仓库规则

- **不提交任何 `.wire` 文件或真实模型数据**（`.gitignore` 和单元测试都会拦截）。
- **不提交部署机报告的原文**（里面有节点名称和坐标）；文档里只记录结论。
- 查 Alias API 以 Autodesk 官方文档为准，用到的每个接口都先登记到 `docs/api_notes.md`，不凭名字猜接口。
- 探针和提取、导出部分只用标准库加 `alias_api_om`，兼容 Python 3.9 及以上。

## 目录

```
docs/        开发方案、API 笔记、部署机操作说明
probes/      M0 探针
src/amd/     正式程序（按开发方案第 5 节划分模块）
tests/       单元测试；tests/fakes 里是假的 alias_api_om
tools/       开发辅助脚本
.github/     CI 和 Windows 构建流程
```
