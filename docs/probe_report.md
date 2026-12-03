# 探针结论（docs/probe_report.md）

> 这里只记录结论，不保存部署机报告的原文（原文里有节点名称）。

## probe_00（环境）— 2026-12-03

| 项目 | 结论 |
|---|---|
| U1 Python 版本 | `alias_api_om.pyd` 依赖 `python313.dll`，所以项目和打包统一用 **CPython 3.13（64 位）**，已写进 `environment.yml` |
| `.pyd` 位置 | Alias 安装目录的 `bin\alias_api_om.pyd`（同目录还有 OpenAlias 的 `alias_api.pyd`，我们不用） |
| Python 运行库位置 | `.pyd` 旁边没有 Python 的 dll；Alias 自带的 Python 3.13 在 `bin\Python\`，可作为备用方案的解释器 |
| Alias 版本 | 2027.1，文件版本 33.1.0.1191 |
| 官方示例 | `ODS\Common\python_api\examples\open_model.py`；许可证参数取自环境变量 `ALIAS_PRODUCT_KEY`、`ALIAS_PRODUCT_VERSION` |
| 接口存根 | 安装目录里有 `ODS\Common\python_api\stubs\alias_api_om\__init__.pyi`（约 1.1 MB），探针 0.1.1 起会精简输出 |
| 硬件 | 内存约 127 GB，128 线程（方案里按 64 GB 估算） |

## amd_probe 0.1.1（P01–P15）— 2026-12-03

测试文件：一个约 150 MB 的真实文件（约 3.9 万个节点、3.65 万张曲面、38 个细分曲面、25 个对称图层，没有壳和网格）。
结果：PASS 11、WARN 3、FAIL 1。

| 未知项 | 结论 | 对方案的影响 |
|---|---|---|
| U1 导入 | 打包的 exe（Python 3.13）能直接导入 `alias_api_om`，只需把 Alias 的 `bin` 目录加入 DLL 搜索路径 | 按原方案 |
| U2 许可证 | `set_license_information("966S1", "2027.0.0.F")` 成功，只有两个参数；离线可用，初始化约 1.6 秒 | 版本号写 `2027.0.0.F`（不是 2027.1） |
| U3–U6 数据约定 | 长度单位读出来就是 mm；控制点 xyz **没有**乘权重；`get_cv_pos` 与逐点读取一致；节点向量每个方向比标准写法**两端各少一个**（补上首尾重复值即可，闭合曲面也一样）；矩阵是行向量写法，世界坐标 = 局部坐标 × 全局矩阵；用这套约定自己求值与 `surface_eval_point` 相差约 1e-13 mm | 与快照的统一约定一致，提取时只需补节点 |
| U7 接口缺口 | 没有裁剪区域类（`AlTrimRegion` 等）、没有持久 ID 方法、没有 `AlSurface.eval/area`、没有批量读控制点的接口；`alias_api_om` 里多出一个 `AlObjectIdentity` 类，含义待看存根 | L0 配对层大概率做不了（待看 `AlObjectIdentity`）；裁剪见下 |
| **裁剪数据** | 抽到的 60 张裁剪曲面里，40 张**没有任何参与裁剪的面上线**；另外 20 张有面上线，但探针没能把它们还原成边界（原因待查）。所以“用面上线表示裁剪边界”这条路**不可靠** | 需要改用别的办法表示裁剪（候选：用 `is_point_active` 在 UV 网格上采样出“可见区域图”），要再做一轮小探针验证后再定 |
| 壳 | 这个文件里壳的数量是 0 | 缺口 2（读不到壳内曲面）对这类文件没有影响；其它文件是否有壳，正式程序提取时统计并提示 |
| U9 速度 | 打开 150 MB 文件 4.8 秒，遍历 2.1 秒，单张曲面提取平均 0.29 毫秒，估算全量提取约 11 秒；另存 5.5 秒 | 远好于预期，不需要按顶层组拆分多进程 |
| U10 内存 | 峰值约 1.4 GB（文件大小的 9 倍左右）；按比例估 500 MB 文件约 5 GB | 新旧文件可以并行提取 |
| U11 遍历稳定性 | 同一文件加载两次，结构和抽样几何完全一致 | NodeKey（兄弟序号路径）可用；这个文件里重名路径为 0 |
| 噪声底 | 另存后重新打开，几何逐位相同（最大差 0） | 精确指纹可以放心用 |
| 剪枝另存 | 删除节点后 `store` 成功，保留下来的节点几何、图层、材质都不变；`store(file, 节点)` 可以只存一个子树 | 导出方案（剪枝）可行 |
| 构建历史 | `delete_history` 可用，删除后几何不变 | 按原方案 |
| U12 路径 | 含中文和空格的路径：`store` 失败、`retrieve` 报 InvalidWireFile | **统一先复制到纯英文临时路径**，输出也先写到纯英文路径再改名 |
| U13 VRED | 剪枝文件能导入 VRED 2027.1，结构树层级、名称、材质正确。探针只保留了约 1/7 的曲面，所以画面零散，用户确认属于这种情况（曲面本身没有破损） | 导出方案通过 |
| U14 细分曲面 | 能读出控制笼顶点、面、折痕和权重；能取得极限曲面，类型是普通 `AlSurface`（阶数 3 或 7，合成的那个是 9）。折痕是按“面 + 面内边序号”返回的，同一条边会出现多次，需要换算成顶点对再去重；`read_vertices` 返回的坐标在多数节点上世界 = 局部 | 细分曲面可以按方案 6.8 比较；折痕的换算规则待看存根后确定 |
| U15 对称图层 | 镜像出来的几何**不是**独立节点，遍历结构树时不会出现，只出现在 `get_assigned_nodes()` 里 | 只遍历结构树即可，不需要额外排除 |
| U16 诊断色 | `diag_color` 会随文件保存，Alias 里 Multi Color 显示正确；VRED 导入后对象仍是默认颜色，**诊断色不会带进 VRED，也不影响 VRED 的显示** | “差异着色”只在 Alias 里有用；保持默认关闭，界面上注明“仅 Alias 的 Multi Color 可见” |

## 接口存根核对 — 2026-12-03

依据：Alias 2027.1 安装目录自带的 `alias_api_om` 存根（约 6900 行签名）。

| 问题 | 结论 |
|---|---|
| 裁剪区域 | 存根里确实没有 `AlTrimRegion / AlTrimBoundary / AlTrimCurve` 这些类，`AlSurface` 上与裁剪有关的只有 `trimmed()`、`is_point_active(u, v)`、`get_curves_on_surface()`、`untrim()` |
| 裁剪的替代办法 | 模块级有 `tessellate_chord_height_deviation(node, tolerance)` 等网格化函数，返回网格节点，`AlMesh` 能读顶点、三角形和每个顶点的 UV；另有 `surface_eval_closest_point`。第二轮探针验证它们在 OpenModel 里是否可用、是否反映裁剪、速度如何 |
| 壳 | `AlShell` 只有材质方法和 `reverse_uv`、`shell_node`，读不到壳内曲面；壳只能整体网格化后比较（待第二轮探针结果） |
| 持久 ID | 没有读取接口。`AlObjectIdentity.object_id` 是运行时对象标识，不随文件保存；`cleanup_geometry_model(set_persistent_ids=...)` 只能写不能读。**方案 6.2 的 L0 配对层取消**，配对从 L1 开始 |
| 细分曲面 | `AlSubdiv.edges(unique)`、`AlSubdivEdge.v1()/v2()`、`is_edge_creased(edge)` 可以直接得到折痕边的两个端点，用来核对 `read_creased_edges` 的 (face_id, element_id) 换算 |
| 许可证 | `set_license_information(product_key, product_version)` 只有两个参数 |
| 其它 | `AlDagNode` 有 `bounding_box()`、`version()`、`comment()`、blind data；`wire` 子模块有 `open / save_as`（与 `retrieve / store` 并存） |

## amd_probe 0.2.0 第二轮（R2）— 2026-12-03

同一个约 150 MB 的文件：36507 张曲面里 **15606 张是裁剪曲面**（约 43%），38 个细分曲面。整轮用时约 21 秒。

| 问题 | 结论 |
|---|---|
| `is_point_active(u, v)` | 返回整数 0 / 1；**约 1.1 微秒一次**；重复调用结果完全一致；未裁剪曲面内部全部返回 1；参数域之外、以及抽查到的角点和末端返回 0（边界上的点按“不在”处理）。抽查的 150 张裁剪曲面里，有 11 张在 24×24 网格上一个可见点都没有（剩余区域比格子还小），所以采样必须能自动加密 |
| 面上线 | 300 张裁剪曲面里 186 张**没有任何面上线**；有面上线的 114 张里，绝大多数边界不闭合（约 40% 的端点落在曲面自身的边上，需要和曲面边一起才围成区域）。另外 `knot_value(i)` 只对 `number_of_knots()` 范围内的下标有效，超出后返回 0，所以读不到完整的节点向量。**结论：面上线这条路放弃** |
| 网格化 | `tessellate_chord_height_deviation_fast / _accurate(node, tol)` 可用，返回 `AlMeshNode`，约 **1.5–1.8 毫秒一张**；网格**反映裁剪**（裁剪曲面的网格面积与未裁剪面积之比中位数 0.49，未裁剪曲面为 1.00）；顶点是**世界坐标**；`AlMesh.uvs()` 每个顶点给出 UV，用它在曲面上求值与顶点相差中位数 3.5e-6 mm、最大 0.01 mm；用完 `delete_object()` 可删除，原曲面不受影响。不带后缀的 `tessellate_chord_height_deviation` 返回的是 `PolysetNodeType`（不是网格节点），**不要用** |
| 网格的精细程度 | 容差 0.01 时平均每张曲面只有约 16 个三角形，比较粗，适合做面积和整体形状的兜底检查，不适合单独用来量 0.01 mm 级的差异 |
| 细分曲面折痕 | `read_creased_edges()` 的条数与 `number_of_creased_edges()` 一致，但 (face_id, element_id) 按“面内第 e 条边”换算出的顶点对与 `is_edge_creased` 的结果对不上（12 个里只有 1 个完全一致）。**结论：折痕边不用 `read_creased_edges` 的下标，改用 `edges(True)` + `is_edge_creased(edge)` + `v1()/v2()` 直接取顶点对**；权重只取 `read_creased_edges` 里的权重值集合（这个文件里全部是 1.0）。少数顶点按坐标对不上号（局部/世界坐标不一致的节点），实现时改用顶点遍历顺序编号 |
| 壳 | 这个文件没有壳，壳能否网格化仍未验证，留到遇到含壳文件时再测 |

### 由此得出的裁剪比较方法（待用户确认后写入方案 6.4）

1. **撒点为主**：在曲面参数域上按固定网格调用 `is_point_active`，得到“可见区域图”；在可见与不可见相邻的格子之间用二分法把边界位置定准，换算成三维点。新旧两张曲面底面相同时，直接比较两边的边界点，得到裁剪边界移动了多少毫米。
2. **网格兜底**：用 `tessellate_chord_height_deviation_fast` 得到裁剪后网格的面积，用来发现比采样格子还小的孔或缺口；将来遇到壳，也用网格整体比较。
3. 估算耗时：1.56 万张裁剪曲面，每张约 3000 次调用，单个文件约 1 分钟以内。
