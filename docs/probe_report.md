# 探针结论（docs/probe_report.md）

> 这里只记录结论，不保存部署机报告的原文。

## probe_00（环境）— 2026-12-03

| 项目 | 结论 |
|---|---|
| U1 Python 版本 | `alias_api_om.pyd` 依赖 `python313.dll`，所以项目和打包统一用 **CPython 3.13（64 位）**，已写进 `environment.yml` |
| `.pyd` 位置 | Alias 安装目录的 `bin\alias_api_om.pyd`（同目录还有 OpenAlias 的 `alias_api.pyd`，我们不用） |
| Python 运行库位置 | `.pyd` 旁边没有 Python 的 dll；Alias 自带的 Python 3.13 在 `bin\Python\`（`python.exe`、`python313.dll`），可作为备用方案的解释器 |
| Alias 版本 | 2027.1，文件版本 33.1.0.1191 |
| 官方示例 | `ODS\Common\python_api\examples\open_model.py`；许可证参数取自环境变量 `ALIAS_PRODUCT_KEY`、`ALIAS_PRODUCT_VERSION`，示例里没有写死的值（具体取值由 P02 试出来） |
| 接口存根 | 安装目录里有 `ODS\Common\python_api\stubs\alias_api_om\__init__.pyi`（约 1.1 MB）。这是 OpenModel 版接口的权威清单，探针 0.1.1 起会把它精简后一并输出，用来核对 `docs/api_notes.md` |
| 同机其它软件 | VRED Pro 19.1（另带 Python 3.11，与我们无关）、3ds Max 2026 |
| 硬件 | 内存约 127 GB，128 线程（方案里按 64 GB 估算，并行提取的内存上限等 P06 测完再按实际内存校准） |

## amd_probe（P01–P15）

等待部署机报告。
