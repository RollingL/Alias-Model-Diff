# Alias Model Diff

离线运行的 Alias `.wire` 文件差异检测工具：比较同一个模型的两个版本，找出哪些曲面被新增、删除、移动或修改，
并把有变化的部分导出成新的 `.wire` 文件供 VRED 使用。

- 运行环境：离线的 Windows 11 部署机，Alias AutoStudio 2027.1（官方默认路径安装）。
- 读写 `.wire` 用 Alias 自带的 OpenModel Python 模块 `alias_api_om`。
- **软件运行时没有任何网络访问，也没有任何 AI 功能。**
- 完整设计见 [docs/开发方案.md](docs/开发方案.md)。

## 当前进度：里程碑 M0（探针）

开发机上没有 Alias，所以第一步是做两个“探针”拿到部署机上运行，把方案里的未知项（Python 版本、许可证、
数据约定、性能等）一次查清楚：

| 文件 | 作用 |
|---|---|
| [probes/probe_00_env.bat](probes/probe_00_env.bat) | 不需要 Python。查出 Alias 用的 Python 版本和相关文件位置，输出通常只有二三十行 |
| [probes/amd_probe.py](probes/amd_probe.py) | 探针本体（P01–P15），只用标准库和 `alias_api_om`；由 GitHub Actions 打包成 `amd_probe.exe` |
| [probes/run_probe.bat](probes/run_probe.bat) | 部署机上的启动入口：把 .wire 文件拖上去即可 |
| [docs/部署机操作说明.md](docs/部署机操作说明.md) | 在部署机上一步一步怎么做、贴回什么 |
| [docs/api_notes.md](docs/api_notes.md) | 用到的每个 Alias API：签名、文档来源、是否已被探针确认 |

`src/amd/` 里已经实现的是不依赖 Alias 未知行为的几块，其余模块还是空壳，等探针结果回来后再按里程碑实现：

| 模块 | 作用 |
|---|---|
| `src/amd/textreport.py` | 回传文本报告：每段不超过 100 KB，按优先级排序、自动分段 |
| `src/amd/model/snapshot.py` | 快照数据结构（节点、曲面、裁剪曲线、细分曲面）和统一约定 |
| `src/amd/model/store.py` | 快照的 SQLite 读写 |
| `src/amd/geom/fingerprint.py` | 精确指纹（世界 / 局部）和包围盒 |
| `src/amd/geom/nurbs_ref.py` | 纯 Python 的 NURBS 参考求值（用来验证，不追求速度） |
| `src/amd/geom/bound.py` | 结构相同时的控制点位移上界（保守判断“变化不超过阈值”） |
| `src/amd/config.py` | 配置的默认值、校验和哈希 |
| `src/amd/cache/cache.py` | 缓存键和缓存目录 |
| `src/amd/diff/result.py` | 差异结果的数据结构和 JSON 存取 |
| `src/amd/diff/classify.py` | 已配对对象的快速分类（需要采样比较的部分留待后续） |
| `src/amd/parts/parts.py` | 零件定义和新旧版本间的零件迁移 |
| `src/amd/export/plan.py` | 导出计划（选哪些对象、导出后如何核对），不含真正写文件 |
| `src/amd/alias_io/bootstrap.py` | 找到并加载 Alias 的接口库、设置许可证；中文路径自动复制到英文临时路径 |
| `src/amd/alias_io/extract.py` | 把 .wire 提取成快照：曲面、细分曲面、裁剪的可见区域图和网格面积 |
| `src/amd/alias_io/worker.py` | 提取用的独立进程入口（界面和计算进程不直接加载 Alias） |
| `tools/synth_snapshot.py` | 不需要 Alias 就能生成 S01–S23 的合成快照和标准答案 |

## 开发往返流程

1. 在开发机写代码，推送到 GitHub；`ci.yml` 在 macOS 和 Windows 上跑单元测试。
2. 手动触发 `build-windows.yml`（参数是 Python 版本），得到一个 zip 构建产物。
3. 下载 zip，用 U 盘拷到部署机运行。
4. 把部署机输出的**纯文本报告**（每段不超过 100 KB）贴回开发会话。

## 本地开发

```bash
python -m pip install pytest
python -m pytest                              # 全部单元测试，不需要 Alias
python tools/sync_probe_symbols.py            # 改了 docs/api_notes.md 之后必须运行
python tools/synth_snapshot.py --out synth_out   # 生成全部合成测试场景（旧快照、新快照、标准答案）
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
src/amd/     正式程序（按开发方案第 5 节划分模块，目前是空壳）
tests/       单元测试；tests/fakes 里是假的 alias_api_om
tools/       开发辅助脚本
.github/     CI 和 Windows 构建流程
```
