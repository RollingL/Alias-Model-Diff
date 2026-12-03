# API 笔记（docs/api_notes.md）

> 本项目用到的每一个 Alias Python API 都登记在这里。探针 P01 检查的符号清单**直接由本文件生成**
> （`python tools/sync_probe_symbols.py` 把下面各表和附录写进 `probes/amd_probe.py`，单元测试会检查两边是否一致）。
> 改这个文件之后必须重新运行同步脚本。

- 资料来源：Autodesk Product Help 插件（`search_help_content`，产品 Alias AutoStudio，`en_US`），Alias 2027 的 Python API 参考。查询日期 2026-12-02。
- **重要前提**：这份参考是按 `alias_api`（OpenAlias）生成的，我们用的是 `alias_api_om`（OpenModel），两者不完全相同。所以下表每一行的“状态”默认都是 **待探针确认**，等 P01 在部署机上逐个确认后再改。
- “级别”的含义：**必需** = 探针或正式程序离不开，缺了要找替代；**可选** = 有更好，没有也有别的办法；**探测** = 文档里**没有**列出，名字只是按 C++ 版或方案里的叫法写的，只用来探测是否存在，写正式代码前不能使用。
- 签名一栏写的是文档里的 Python 签名（参数类型省略，只保留参数名）；多个重载用 ` / ` 分开；`属性` 表示它是属性而不是方法；`？` 表示文档里查不到。

> **2026-12-03 探针结果**（amd_probe 0.1.1，Alias 2027.1）：下表登记的必需、可选符号在 `alias_api_om` 里**全部存在，参数个数也都对得上**，状态已改为“已确认”（指“存在且签名相符”，行为上的结论见 `docs/probe_report.md`）；8 个“探测”符号全部不存在。

## 0. 查资料时发现的缺口和意外（都需要探针确认）

| 编号 | 发现 | 对方案的影响 | 探针怎么确认 |
|---|---|---|---|
| 缺口 1 | Python 类清单里**没有** `AlTrimRegion` / `AlTrimBoundary` / `AlTrimCurve`；`AlSurface` 的成员列表里也没有 `first_trim_region` | 方案 6.1、6.4 要的“裁剪边界 UV 数据”不能按 C++ 的方式取。可用的替代是 `get_curves_on_surface()` + `AlCurveOnSurface.in_trim()` 取出参与裁剪的面上线（UV 空间 NURBS），再用 `is_point_active` 校验 | P01 探测有无裁剪相关接口；P05 用面上线自算可见区域，与 `is_point_active` 对比一致率 |
| 缺口 2 | Python 的 `AlShell` 只有材质相关方法，**没有取出壳内各个曲面的接口** | 方案 6.6 “壳内每个面按曲面处理”可能做不了，这是目前最大的风险 | P01 列出 `alias_api_om.AlShell` 的全部成员和所有名字里带 trim / region / shell / stitch 的接口；P04 统计真实文件里壳的数量（壳少的话影响就小） |
| 缺口 3 | 文档里**没有**任何持久 ID（`AlPersistentID`）接口 | 方案 6.2 的 L0 配对层可能不存在；L1–L3 不受影响 | P01 搜索名字里带 persist 的接口 |
| 缺口 4 | `set_license_information` 没有参考页，只有指南里的两参数示例；C++ 版是四个参数 | 许可证参数怎么传不确定 | probe_00 和 P01 直接读部署机上 `open_model.py` 里的那一行；P02 逐组尝试 |
| 缺口 5 | `AlObjectType` 的 DAG 节点类型里没有细分节点类型；`Vec3` / `Point3` / `ControlPoint` / `UV` 的构造参数、`Type` 和 `AlDisplayModeType` 的成员都没查到 | 细分节点怎么识别、数值对象怎么构造不确定 | P01 列出枚举成员；P03、P13 尝试构造并记录哪种写法可行 |
| 更正 | `has_history`、`delete_history`、`zero_transform` 在 Python 里是**模块级函数**，不是 `AlDagNode` 的方法（方案 2.2 按 C++ 写成了方法） | 只影响写法 | P01 |
| 好消息 1 | Python 里有 `surface_eval_point` / `surface_eval_normal` / `surface_eval_closest_point` | 可以用来交叉验证我们自己的求值和投影；核心算法仍然不依赖它们 | P03 |
| 好消息 2 | 细分曲面的读取接口很全：`read_vertices` / `read_face_vertex_counts` / `read_face_vertex_indices` / `read_creased_edges` / `limit_surfaces`（返回 `AlSurface`） | 方案 6.8 的提取和极限曲面比较大概率可行 | P13 |
| 好消息 3 | 部署机的 Alias 安装目录里自带 `ODS/Common/python_api/stubs/alias_api_om/`（OpenModel 的类型存根）和 `examples/open_model.py` | 探针可以在部署机本地读它们来核对，不需要把文档拷出来 | probe_00、P01 |
| 约定 | 矩阵是行向量约定：`p_world = p_local * M`，`Matrix4` 行主序，平移在 `m[3][0:3]`；`AlDagNode.bounding_box()` 返回节点自身空间的 8 个角点 | 提取时按此换算 | P03 用带平移的节点验证 |
| 约定 | `AlCurveOnSurface.real_number_of_knots()` = 跨度数 + 2×阶数 − 1，比标准长度（控制点数 + 阶数 + 1）少 2 个；而 `AlSurface.create` 的说明要求节点向量长度 = 控制点数 + 阶数 + 1 | U5 的答案可能是“曲线少 2 个、曲面完整”，也可能都少 2 个 | P03 两种都试 |

## 1. 启动、文件读写（模块级函数）

| 符号 | 签名（文档） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `set_license_information` | `(product_key, product_version)` | 必需 | 设置许可证；必须在初始化之前调用。**没有参考页**，签名只在入门指南的示例里出现，参数个数待探针确认 | [入门指南](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=guides-introduction) | 已确认 |
| `initialize_universe` | `() -> int` | 必需 | 初始化；许可证失败时返回 InvalidLicense；场景固定 Z 轴向上 | [initialize_universe](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.initialize_universe) | 已确认 |
| `retrieve` | `(file_name) -> int` | 必需 | 打开 .wire；对象是**追加**进当前场景 | [retrieve](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.retrieve) | 已确认 |
| `store` | `(file_name, dag_node=None) -> int / (file_name, dag_node, embed_image_references, include_installed_images, file_type) -> int / (filename, active, file_type) -> int` | 必需 | 保存全部或某个节点的子树（会连带保存上级节点） | [store](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.store) | 已确认 |
| `store_options` | `() -> tuple[int, AlStoreOptions]` | 可选 | 读取保存选项 | [store_options](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.store_options) | 已确认 |
| `delete_all` | `(objs) -> int` | 可选 | 批量删除对象列表 | [delete_all](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.delete_all) | 已确认 |
| `al_is_valid` | `(al_object) -> bool` | 可选 | 对象是否有效 | [al_is_valid](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.al_is_valid) | 已确认 |
| `al_are_equal` | `(al_object1, al_object2) -> bool` | 可选 | 同一对象判断（与 == 等价） | [al_are_equal](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.al_are_equal) | 已确认 |
| `linear_units` | `(type) -> LinearUnit` | 必需 | 当前长度单位（U3） | [linear_units](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.linear_units) | 已确认 |
| `linear_scale` | `(type) -> float` | 必需 | 当前长度比例（U3） | [linear_scale](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.linear_scale) | 已确认 |

## 2. 结构树遍历与节点（模块级函数）

| 符号 | 签名（文档） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `first_dag_node` | `() -> AlDagNode` | 必需 | 结构树的第一个顶层节点 | [first_dag_node](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.first_dag_node) | 已确认 |
| `get_top_dag_nodes` | `() -> list[AlDagNode]` | 可选 | 全部顶层节点 | [get_top_dag_nodes](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.get_top_dag_nodes) | 已确认 |
| `get_children` | `(arg0) -> list[AlDagNode]` | 可选 | 组节点的全部子节点 | [get_children](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.get_children) | 已确认 |
| `iter_dag` | `(start=None, node_types=set(), node_types_inclusive=True, node_names=set(), node_names_inclusive=True, layers=[], layers_inclusive=True, down_cond=None, where=None) -> DagIterator` | 可选 | 带过滤的惰性遍历（在 C++ 里过滤，可能更快） | [iter_dag](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.iter_dag) | 已确认 |
| `has_history` | `(node) -> bool` | 必需 | 节点是否带构建历史（文档里是模块级函数，不是 AlDagNode 的方法） | [has_history](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.has_history) | 已确认 |
| `delete_history` | `(node) -> None / (nodes) -> None` | 必需 | 断开构建历史（模块级函数） | [delete_history](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.delete_history) | 已确认 |
| `zero_transform` | `() -> int / (node_name, clear_pick_list=False) -> int / (node) -> int / (nodes) -> int` | 可选 | 变换归零（模块级函数） | [zero_transform](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.zero_transform) | 已确认 |
| `expand_instances` | `(node) -> int` | 可选 | 把实例展开成独立几何 | [expand_instances](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.expand_instances) | 已确认 |
| `get_layers` | `(ignore_names=set(), ignore_numbers=set(), include_folders=True, include_non_folders=True) -> list[AlLayer] / (nodes) -> list[AlLayer]` | 必需 | 全部图层 | [get_layers](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.get_layers) | 已确认 |
| `first_layer` | `() -> AlLayer` | 可选 | 默认图层 | [first_layer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.first_layer) | 已确认 |
| `get_layer_by_name` | `(layer_name) -> AlLayer` | 可选 | 按名称取图层 | [get_layer_by_name](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.get_layer_by_name) | 已确认 |
| `create_layer` | `(layer_name) -> AlLayer` | 必需 | 新建图层（探针造合成数据用） | [create_layer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.create_layer) | 已确认 |
| `create_shader` | `() -> AlShader` | 必需 | 新建材质（探针造合成数据用） | [create_shader](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.create_shader) | 已确认 |
| `get_shaders` | `() -> list[AlShader]` | 可选 | 全部材质（参数取自模块总览页） | [模块总览](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api) | 已确认 |
| `node_first_shader` | `(node) -> AlShader` | 可选 | 节点使用的第一个材质 | [node_first_shader](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.node_first_shader) | 已确认 |
| `surface_eval_point` | `(arg0, arg1) -> Point3` | 可选 | 曲面求值（参数：AlSurface, UV）。只用于交叉验证，核心算法不依赖 | [surface_eval_point](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.surface_eval_point) | 已确认 |
| `surface_eval_normal` | `(arg0, arg1) -> Normal3` | 可选 | 曲面法线（AlSurface, UV） | [surface_eval_normal](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.surface_eval_normal) | 已确认 |
| `surface_eval_closest_point` | `(arg0, arg1) -> UV` | 可选 | 最近点的 UV（AlSurface, Point3）。方案里以为没有这个功能，Python 文档里有 | [surface_eval_closest_point](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.surface_eval_closest_point) | 已确认 |

## 3. 枚举与数值类型

| 符号 | 签名（文档） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `AlStatusCode` | `IntEnum：Success=0, Failure=1, InsufficientMemory=2, InvalidArgument=3, InvalidObject=9, InvalidLicense=10, InvalidWireFile=17 …` | 必需 | 状态码，直接与枚举比较 | [AlStatusCode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlStatusCode) | 已确认 |
| `AlObjectType` | `IntEnum：GroupNodeType, SurfaceNodeType, ShellNodeType, FaceNodeType, CurveNodeType, MeshNodeType, SubdivType …（**DAG 节点类型里没有列出 Subdiv 节点类型**）` | 必需 | AlDagNode.type() 的返回值 | [AlObjectType](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlObjectType) | 已确认 |
| `AlCurveFormType` | `IntEnum：Closed=0, Open=1, Periodic=2, InvalidCurve=3` | 必需 | 曲线/曲面 form | [AlCurveFormType](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveFormType) | 已确认 |
| `LinearUnit` | `IntEnum：Miles=0, Yards=1, Feet=2, Inches=3, Kilometers=4, Meters=5, Centimeters=6, Millimeters=7` | 必需 | 长度单位 | [LinearUnit](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.LinearUnit) | 已确认 |
| `Type` | `枚举，成员未查到` | 必需 | linear_units / linear_scale 的参数；成员由探针列出 | [模块总览](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api) | 已确认 |
| `AlDisplayModeType` | `枚举，成员未查到` | 可选 | 显示模式（可见性判断用）；成员由探针列出 | [模块总览](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api) | 已确认 |
| `Vec3` | `类：x, y, z 属性（可写）, to_list()；**构造参数文档未写**` | 必需 | 向量（create_sphere 等的参数） | [Vec3](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.Vec3) | 已确认 |
| `Point3` | `类：x, y, z 属性, to_list()；构造参数文档未写` | 必需 | 点 | [Point3](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.Point3) | 已确认 |
| `UV` | `类：u, v 属性, to_list()；构造参数文档未写` | 可选 | 曲面参数 | [UV](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.UV) | 已确认 |
| `ControlPoint` | `类：x, y, z, w 属性, to_list()；构造参数文档未写` | 必需 | 齐次控制点；x/y/z 是否已乘 w 待探针确认（U4） | [ControlPoint](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.ControlPoint) | 已确认 |
| `CurveOnSurfaceControlPoint` | `类：u, v, w 属性, to_list()` | 必需 | 面上线的控制点（UV 空间） | [CurveOnSurfaceControlPoint](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.CurveOnSurfaceControlPoint) | 已确认 |
| `Matrix4` | `类：m[row][col]、at(row, col)、to_list()；行主序，平移在 m[3][0:3]` | 必需 | 4x4 矩阵；行向量约定 p_world = p_local * M | [Matrix4](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.Matrix4) | 已确认 |
| `Matrix4.to_list` | `() -> list[list[float]]` | 必需 | 取 4x4 数值 | [Matrix4](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.Matrix4) | 已确认 |
| `AlTM` | `类：identity(), translate(x,y,z), get_tm(), inverse(), trans_point(p) …` | 可选 | 变换矩阵对象 | [AlTM](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlTM) | 已确认 |
| `AliasOpenModelException` | `异常类` | 可选 | OpenModel 异常 | [AliasOpenModelException](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AliasOpenModelException) | 已确认 |

## 4. AlDagNode（所有节点的基类）

| 符号 | 签名（文档） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `AlDagNode.name` | `属性 -> str` | 必需 | 节点名称（可读写） | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.type` | `() -> AlObjectType` | 必需 | 节点类型 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.next_node` | `() -> AlDagNode` | 必需 | 下一个兄弟节点，没有则 None | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.prev_node` | `() -> AlDagNode` | 可选 | 上一个兄弟节点 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.parent_node` | `() -> AlGroupNode` | 必需 | 父组 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.layer` | `() -> AlLayer` | 必需 | 所在图层 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.set_layer` | `(layer) -> int / (layer_number) -> int` | 必需 | 设置图层 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.is_instanced` | `() -> int` | 必需 | 是否实例节点 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.delete_object` | `() -> int` | 必需 | 删除节点（剪枝用） | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.local_transformation_matrix` | `(matrix) -> int / () -> tuple[int, Matrix4]` | 必需 | 局部矩阵 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.global_transformation_matrix` | `(matrix) -> int / () -> tuple[int, Matrix4]` | 必需 | 全局矩阵 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.bounding_box` | `() -> tuple[int, list[list[float]]]` | 可选 | 8 个角点 [x,y,z,w]，**节点自身空间**，不含自身和上级变换 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.diag_color` | `属性 -> tuple[int, int, int, int]` | 必需 | 诊断色 (r,g,b,a) 0–255（U16） | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.reset_diag_color` | `() -> None` | 可选 | 诊断色恢复为白色 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.set_translation` | `(t) -> int` | 必需 | 设置局部平移（探针造合成数据用） | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.translation` | `() -> tuple[int, Vec3]` | 可选 | 局部平移 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.get_surface_orientation` | `() -> tuple[int, int]` | 可选 | 曲面/网格的“反向”标志（法线方向） | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.is_display_mode_set` | `(mode) -> int` | 可选 | 显示模式是否开启 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.copy_object` | `(options=None) -> AlDagNode / (options, num_of_blind_data_ids_to_copy, blind_data_ids_to_copy) -> AlDagNode` | 可选 | 复制节点 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.create_symmetric_geometry` | `() -> tuple[int, AlDagNode]` | 可选 | 为对称图层上的节点生成镜像几何 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.version` | `() -> int` | 可选 | 节点版本号 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.as_group_node_ptr` | `() -> AlGroupNode` | 必需 | 向下转换为组节点（AlObject 的方法） | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.as_surface_node_ptr` | `() -> AlSurfaceNode` | 必需 | 向下转换为曲面节点 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.as_shell_node_ptr` | `() -> AlShellNode` | 必需 | 向下转换为壳节点 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.as_face_node_ptr` | `() -> AlFaceNode` | 必需 | 向下转换为平面节点 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.as_subdiv_ptr` | `() -> AlSubdiv` | 必需 | 取细分曲面几何；不是细分节点时返回 None | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 已确认 |
| `AlDagNode.has_history` | `() -> bool` | 探测 | 文档只在 AlSurfaceNode 上列出；探测基类上是否也有 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 不存在 |
| `AlDagNode.persistent_id` | `？` | 探测 | **文档未列出**任何持久 ID 接口（方案 6.2 的 L0 层要用）；仅探测是否存在 | [AlDagNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlDagNode) | 不存在 |

## 5. 各类节点

| 符号 | 签名（文档） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `AlGroupNode.child_node` | `() -> AlDagNode / (arg0) -> AlDagNode` | 必需 | 第一个子节点 | [AlGroupNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlGroupNode) | 已确认 |
| `AlGroupNode.create` | `() -> int` | 必需 | 新建组（探针用） | [AlGroupNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlGroupNode) | 已确认 |
| `AlGroupNode.add_child_node` | `(child_node) -> int` | 必需 | 把节点挂到组下（探针用） | [AlGroupNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlGroupNode) | 已确认 |
| `AlGroupNode.is_instance_node` | `() -> int` | 可选 | 是否与兄弟组共享子节点（实例） | [AlGroupNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlGroupNode) | 已确认 |
| `AlSurfaceNode.surface` | `() -> AlSurface / (arg0) -> AlSurface` | 必需 | 取曲面几何 | [AlSurfaceNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceNode) | 已确认 |
| `AlSurfaceNode.create` | `(surface) -> int` | 必需 | 由几何建节点（探针用） | [AlSurfaceNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceNode) | 已确认 |
| `AlSurfaceNode.has_history` | `() -> bool` | 可选 | 该曲面是否带构建历史 | [AlSurfaceNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceNode) | 已确认 |
| `AlShellNode.shell` | `() -> AlShell / (arg0) -> AlShell` | 必需 | 取壳几何 | [AlShellNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlShellNode) | 已确认 |
| `AlFaceNode.first_face` | `() -> AlFace / (tm) -> AlFace` | 必需 | 第一个平面 | [AlFaceNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlFaceNode) | 已确认 |
| `AlFaceNode.convert_to_trimmed_surface` | `(world_space=False) -> AlSurface` | 可选 | 把平面转换成裁剪曲面（平面按曲面处理时可用） | [AlFaceNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlFaceNode) | 已确认 |
| `AlSubdivNode.subdiv` | `() -> AlSubdiv` | 必需 | 取细分曲面几何（AlSubdivNode 继承自 AlGroupNode） | [AlSubdivNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdivNode) | 已确认 |
| `AlCurveNode.curve` | `() -> AlCurve / (tm) -> AlCurve` | 可选 | 取曲线几何（v1 只计数） | [AlCurveNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveNode) | 已确认 |
| `AlDagNode.as_mesh_node_ptr` | `() -> AlMeshNode` | 可选 | 把网格化返回的节点向下转换成网格节点（返回的已经是 AlMeshNode 时不需要） | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `AlMeshNode.mesh` | `() -> AlMesh` | 可选 | 取网格几何（v1 只计数） | [AlMeshNode](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlMeshNode) | 已确认 |

## 6. AlSurface 与控制点

| 符号 | 签名（文档） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `AlSurface.u_degree` | `() -> int` | 必需 | U 向阶数 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.v_degree` | `() -> int` | 必需 | V 向阶数 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.u_form` | `() -> AlCurveFormType` | 必需 | U 向 form | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.v_form` | `() -> AlCurveFormType` | 必需 | V 向 form | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.u_number_of_cvs` | `() -> int` | 必需 | U 向控制点数（周期曲面不含重复点，U6） | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.v_number_of_cvs` | `() -> int` | 必需 | V 向控制点数 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.u_number_of_spans` | `() -> int` | 可选 | U 向跨度数 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.v_number_of_spans` | `() -> int` | 可选 | V 向跨度数 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.real_u_knot_vector` | `() -> list[float]` | 必需 | U 向完整节点向量（含端点重复节点），长度约定见 U5 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.real_v_knot_vector` | `() -> list[float]` | 必需 | V 向完整节点向量 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.real_u_number_of_knots` | `() -> int` | 可选 | 完整节点数 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.real_v_number_of_knots` | `() -> int` | 可选 | 完整节点数 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.u_knot_vector` | `() -> list[float]` | 可选 | U 向（压缩形式）节点向量 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.v_knot_vector` | `() -> list[float]` | 可选 | V 向（压缩形式）节点向量 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.get_cv_pos` | `(arg0, arg1) -> Point3` | 必需 | 按 [u, v] 索引取控制点，未受变换影响的位置；**不含权重** | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.first_cv` | `() -> AlSurfaceCV` | 可选 | 第一个控制点 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.iter_cvs_u` | `() -> AlSurfaceCVIteratorU` | 必需 | 遍历控制点：v 外层、u 内层 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.iter_cvs_v` | `() -> AlSurfaceCVIteratorV` | 可选 | 遍历控制点：u 外层、v 内层 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.is_point_active` | `(u, v) -> int` | 必需 | (u, v) 是否在可见（未被裁掉）区域 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.trimmed` | `() -> int` | 必需 | 是否裁剪曲面 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.untrim` | `(all_stages=True) -> int` | 可选 | 去掉裁剪（合成测试 S07） | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.get_curves_on_surface` | `() -> list[AlCurveOnSurface]` | 必需 | 面上线列表；裁剪边界只能从这里取（见第 0 节缺口 1） | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.get_shaders` | `() -> list[AlShader]` | 必需 | 曲面的材质列表 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.first_shader` | `() -> AlShader` | 可选 | 第一个材质 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.assign_shader` | `(shader) -> int` | 必需 | 指定材质（探针造合成数据用） | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.surface_node` | `() -> AlSurfaceNode` | 可选 | 反查节点 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.is_construction_history_resulting_surface` | `() -> int` | 可选 | 是否构建历史的结果曲面 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.create` | `(u_deg, v_deg, u_form, v_form, u_knot_vector, v_knot_vector, u_num_control_pts, v_num_control_pts, control_points) -> int / (u_deg, v_deg, u_form, v_form, u_num_knots, v_num_knots, u_knot_vector, v_knot_vector, u_num_control_pts, v_num_control_pts, control_points, u_multiplicity, v_multiplicity) -> int` | 必需 | 由数据建曲面；control_points 为 [u][v] 的 ControlPoint；第一种重载的节点向量长度 = 控制点数 + 阶数 + 1 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.create_sphere` | `(center, radius) -> int` | 必需 | 球面（探针约定判定用） | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.create_cylinder` | `(bottom, top, radius) -> int` | 必需 | 圆柱面（探针约定判定用） | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.delete_object` | `() -> int` | 可选 | 删除曲面（连同节点） | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 已确认 |
| `AlSurface.cvs_unaffected_position` | `？` | 探测 | 批量取控制点。类说明文字里提到，但成员列表里没有；仅探测是否存在 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 不存在 |
| `AlSurface.cvs_world_position` | `？` | 探测 | 批量取世界坐标控制点。同上 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 不存在 |
| `AlSurface.first_trim_region` | `？` | 探测 | 裁剪区域。类说明文字里提到，但成员列表里没有，Python 类清单里也没有 AlTrimRegion | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 不存在 |
| `AlSurface.eval` | `？` | 探测 | C++ 版有，Python 成员列表里没有（Python 用模块级 surface_eval_point） | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 不存在 |
| `AlSurface.area` | `？` | 探测 | C++ 版有，Python 成员列表里没有 | [AlSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurface) | 不存在 |
| `AlSurfaceCV.unaffected_position` | `() -> tuple[int, ControlPoint]` | 必需 | 变换前的位置，带 w（权重来源，U4） | [AlSurfaceCV](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceCV) | 已确认 |
| `AlSurfaceCV.world_position` | `() -> tuple[int, ControlPoint]` | 必需 | 世界坐标位置（含全部上级变换） | [AlSurfaceCV](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceCV) | 已确认 |
| `AlSurfaceCV.u_index` | `() -> int` | 必需 | U 向索引 | [AlSurfaceCV](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceCV) | 已确认 |
| `AlSurfaceCV.v_index` | `() -> int` | 必需 | V 向索引 | [AlSurfaceCV](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceCV) | 已确认 |
| `AlSurfaceCV.multiplicity_in_u` | `() -> int` | 可选 | U 向重数（1–3） | [AlSurfaceCV](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceCV) | 已确认 |
| `AlSurfaceCV.multiplicity_in_v` | `() -> int` | 可选 | V 向重数 | [AlSurfaceCV](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceCV) | 已确认 |
| `AlSurfaceCV.next_in_u` | `() -> AlSurfaceCV` | 可选 | U 向下一个控制点 | [AlSurfaceCV](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceCV) | 已确认 |
| `AlSurfaceCV.next_in_v` | `() -> AlSurfaceCV` | 可选 | V 向下一个控制点 | [AlSurfaceCV](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSurfaceCV) | 已确认 |

## 7. 裁剪（面上线）、壳、平面

| 符号 | 签名（文档） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `AlCurveOnSurface.in_trim` | `() -> int` | 必需 | 这条面上线是否参与裁剪 | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlCurveOnSurface.degree` | `() -> int` | 必需 | 阶数 | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlCurveOnSurface.form` | `() -> AlCurveFormType` | 必需 | form | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlCurveOnSurface.number_of_control_points` | `() -> int` | 必需 | 控制点数 | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlCurveOnSurface.control_point` | `(index) -> tuple[int, CurveOnSurfaceControlPoint]` | 必需 | 第 index 个控制点 (u, v, w) | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlCurveOnSurface.number_of_knots` | `() -> int` | 必需 | 节点数 = 跨度数 + 1 | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlCurveOnSurface.real_number_of_knots` | `() -> int` | 必需 | 实际节点数 = 跨度数 + 2×阶数 − 1（比标准长度少 2 个，U5） | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlCurveOnSurface.number_of_spans` | `() -> int` | 可选 | 跨度数 | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlCurveOnSurface.knot_value` | `(index) -> float` | 必需 | 第 index 个节点值；index 的有效范围待探针确认 | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlCurveOnSurface.visible` | `() -> int` | 可选 | 是否可见 | [AlCurveOnSurface](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCurveOnSurface) | 已确认 |
| `AlShell.shell_node` | `() -> AlShellNode` | 可选 | 反查节点 | [AlShell](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlShell) | 已确认 |
| `AlShell.first_shader` | `() -> AlShader` | 必需 | 壳的第一个材质 | [AlShell](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlShell) | 已确认 |
| `AlShell.first_trim_region` | `？` | 探测 | C++ 版用它取壳里的每个面；**Python 文档的 AlShell 只有材质相关方法**（见第 0 节缺口 2） | [AlShell](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlShell) | 不存在 |
| `AlFace.next_face` | `() -> AlFace` | 可选 | 下一个平面 | [AlFace](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlFace) | 已确认 |
| `AlFace.first_shader` | `() -> AlShader` | 可选 | 平面的第一个材质 | [AlFace](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlFace) | 已确认 |

## 8. 细分曲面

| 符号 | 签名（文档） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `AlSubdiv.number_of_vertices` | `() -> int` | 必需 | 控制笼顶点数 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.number_of_faces` | `() -> int` | 必需 | 面数 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.number_of_creased_edges` | `() -> int` | 必需 | 折痕边数 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.read_vertices` | `() -> list[float]` | 必需 | 顶点坐标平铺 [x0,y0,z0,…]；文档写“world space as implemented by Alias”，待探针确认 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.read_face_vertex_counts` | `() -> list[int]` | 必需 | 每个面的顶点数 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.read_face_vertex_indices` | `() -> list[int]` | 必需 | 逐面拼接的顶点索引 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.read_creased_edges` | `() -> list[AlCreasedInfo]` | 必需 | 折痕 (face_id, 面内边序号, 权重) | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.first_vertex` | `() -> AlSubdivVertex` | 必需 | 第一个顶点句柄 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.first_face` | `() -> AlSubdivFace` | 必需 | 第一个面句柄 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.world_position` | `(vertex) -> Point3` | 必需 | 顶点的世界坐标 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.limit_surface_count` | `(face) -> int` | 必需 | 某个面对应的极限曲面片数 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.limit_surfaces` | `(face) -> list[AlSurface]` | 必需 | 某个面的全部极限曲面片（AlSurface，即 NURBS） | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.limit_surface` | `(face, quadrant=0) -> AlSurface` | 可选 | 某个面的一片极限曲面 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.bounding_box` | `() -> tuple` | 可选 | 控制笼包围盒 (min, max)，局部空间 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.subdiv_node` | `() -> AlSubdivNode` | 必需 | 反查节点（组节点） | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.create_from_face_topology` | `(verts, face_vertex_counts, face_vertex_indices, creases=[], vertex_creases=[]) -> int` | 必需 | 由网格数据建细分曲面（探针造合成数据用） | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.set_position` | `(vertex, x, y, z) -> int / (vertex, position) -> int` | 可选 | 移动顶点（合成测试 S20） | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.is_edge_creased` | `(edge) -> bool` | 可选 | 边是否有折痕 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdiv.delete_object` | `() -> int` | 可选 | 删除细分曲面 | [AlSubdiv](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdiv) | 已确认 |
| `AlSubdivVertex.position` | `() -> Point3` | 必需 | 顶点位置（控制笼局部空间） | [AlSubdivVertex](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdivVertex) | 已确认 |
| `AlSubdivVertex.next` | `() -> AlSubdivVertex` | 可选 | 下一个顶点 | [AlSubdivVertex](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdivVertex) | 已确认 |
| `AlSubdivVertex.is_null` | `() -> bool` | 可选 | 句柄是否为空 | [AlSubdivVertex](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdivVertex) | 已确认 |
| `AlSubdivFace.num_vertices` | `() -> int` | 可选 | 面的顶点数 | [AlSubdivFace](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdivFace) | 已确认 |
| `AlSubdivFace.next_in_mesh` | `() -> AlSubdivFace` | 可选 | 下一个面 | [AlSubdivFace](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdivFace) | 已确认 |
| `AlSubdivFace.is_null` | `() -> bool` | 必需 | 句柄是否为空 | [AlSubdivFace](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlSubdivFace) | 已确认 |
| `AlCreasedInfo.face_id` | `属性 -> int` | 必需 | 折痕所在面 | [AlCreasedInfo](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCreasedInfo) | 已确认 |
| `AlCreasedInfo.element_id` | `属性 -> int` | 必需 | 面内边序号 | [AlCreasedInfo](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCreasedInfo) | 已确认 |
| `AlCreasedInfo.crease_weight` | `属性 -> float` | 必需 | 折痕权重 0.0–1.0 | [AlCreasedInfo](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlCreasedInfo) | 已确认 |
| `AlToolSubdivMoveVertices.set_moves` | `(moves) -> int` | 可选 | 移动顶点工具（合成测试） | [AlToolSubdivMoveVertices](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlToolSubdivMoveVertices) | 已确认 |
| `AlToolSubdivCrease.set_weight` | `(weight) -> int` | 可选 | 折痕工具（合成测试 S21） | [AlToolSubdivCrease](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlToolSubdivCrease) | 已确认 |

## 9. 图层与材质

| 符号 | 签名（文档） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `AlLayer.name` | `属性 -> str` | 必需 | 图层名 | [AlLayer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlLayer) | 已确认 |
| `AlLayer.number` | `属性 -> int` | 必需 | 图层编号 | [AlLayer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlLayer) | 已确认 |
| `AlLayer.symmetric` | `属性 -> int` | 必需 | 是否对称图层（可读写） | [AlLayer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlLayer) | 已确认 |
| `AlLayer.invisible` | `属性 -> int` | 可选 | 图层是否隐藏 | [AlLayer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlLayer) | 已确认 |
| `AlLayer.is_folder` | `() -> int` | 可选 | 是否图层文件夹 | [AlLayer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlLayer) | 已确认 |
| `AlLayer.get_assigned_nodes` | `() -> list[AlDagNode]` | 必需 | 图层上的几何叶子节点；不含组节点，**包含对称图层的镜像几何**（U15） | [AlLayer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlLayer) | 已确认 |
| `AlLayer.symmetric_origin` | `() -> tuple[int, Point3]` | 可选 | 对称面原点 | [AlLayer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlLayer) | 已确认 |
| `AlLayer.symmetric_normal` | `() -> tuple[int, Normal3]` | 可选 | 对称面法向 | [AlLayer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlLayer) | 已确认 |
| `AlLayer.next_layer` | `() -> AlLayer` | 可选 | 下一个图层 | [AlLayer](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlLayer) | 已确认 |
| `AlShader.name` | `属性 -> str` | 必需 | 材质名 | [AlShader](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlShader) | 已确认 |
| `AlShader.get_assigned_nodes` | `() -> list[AlDagNode]` | 可选 | 使用该材质的节点 | [AlShader](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlShader) | 已确认 |
| `AlMesh.number_of_triangles` | `() -> int` | 可选 | 网格三角形数（v1 只计数） | [AlMesh](https://help.autodesk.com/view/ALIAS/2027/ENU/?guid=alias_api.AlMesh) | 已确认 |

## 10. 第二轮探针用到的接口（来自部署机上的接口存根）

> 这些接口是 2026-12-03 从 Alias 2027.1 安装目录自带的 `alias_api_om` 存根里查到的，存在性和签名以存根为准；实际行为由第二轮探针确认。

| 符号 | 签名（存根） | 级别 | 用途和备注 | 来源 | 状态 |
|---|---|---|---|---|---|
| `tessellate_chord_height_deviation` | `(node, tolerance) -> tuple[int, AlDagNode]` | 可选 | 把一个节点网格化成三角网格，返回新的网格节点；用来取得**裁剪后**的真实形状 | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `tessellate_chord_height_deviation_fast` | `(node, tolerance) -> tuple[int, AlDagNode]` | 可选 | 同上，快速版 | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `tessellate_chord_height_deviation_accurate` | `(node, tolerance) -> tuple[int, AlDagNode]` | 可选 | 同上，精确版 | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `AlMesh.vertices` | `() -> list[float]` | 可选 | 顶点坐标（xyz 连续排列） | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `AlMesh.triangles` | `() -> list[int]` | 可选 | 三角形的顶点序号 | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `AlMesh.uvs` | `() -> list[float]` | 可选 | 每个顶点的 UV | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `AlMesh.number_of_vertices` | `() -> int` | 可选 | 顶点数 | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `AlSubdiv.edges` | `(unique) -> list[AlSubdivEdge]` | 可选 | 细分曲面控制笼的边 | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `AlSubdivEdge.v1` | `() -> AlSubdivVertex` | 可选 | 边的起点 | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |
| `AlSubdivEdge.v2` | `() -> AlSubdivVertex` | 可选 | 边的终点 | 安装目录存根 `stubs/alias_api_om`（文档无单独核对） | 已确认 |

## 附录 A. 文档列出的全部模块级函数名（190 个）

P01 用它和 `alias_api_om` 的实际内容对比：文档有而模块没有的、模块有而文档没有的，都会列出来。

```text doc-module-functions
add_async_task add_message_handler add_task adjust_window al_are_equal al_is_valid apply_iterator_to_dag_nodes
apply_iterator_to_shaders assign_children_to_parent_layer assign_nodes_to_layer categories
cleanup_geometry_model clear_queued_events continuity_find_max_boundary continuity_find_max_deviation
continuity_g2_deviation_set_method convert_face_node_to_trimmed_surface_node convert_to_trimmed_surface_node
copy_object copy_object_cleanup create_alternative create_category create_construction_plane
create_group_for_layer create_layer create_layer_folder create_layered_shader create_orthographic_camera
create_perspective_camera create_reference create_reference_alternative create_set create_shader
create_switch_shader create_texture_node current_window curve_eval_closest_point delete_all
delete_all_construction_entities delete_all_construction_history delete_all_locators
delete_construction_history delete_dag_nodes_by_name delete_history delete_layers_by_name delete_null_nodes
delete_sets_by_name do_updates expand_instances export_by_layer export_by_layer_sequentially
find_dag_node_by_name find_top_level_dag_node_by_name first_canvas first_construction_entity first_dag_node
first_environment first_layer first_layered_shader first_locator first_set first_shader first_switch_shader
first_variant flatten_group_nodes get_alternative_by_name get_alternatives get_annotation_locator_strings
get_annotation_locators get_children get_construction_layer get_construction_plane_by_name
get_dag_nodes_by_name get_empty_layers get_empty_sets get_layer_by_name get_layer_by_number
get_layered_shader_by_name get_layered_shader_by_node get_layered_shaders get_layers get_layers_by_name
get_layers_using_multiple_shaders get_locator_by_name get_locators get_locators_by_name get_main_window_id
get_nesting_groups get_perspective_camera_by_name get_perspective_cameras get_reference_by_name
get_reference_by_path get_reference_by_uuid get_references get_references_by_name get_sets_by_name
get_shader_by_name get_shaders get_shaders_by_name get_shaders_by_node get_switch_shader_by_name
get_switch_shader_by_node get_switch_shaders get_top_dag_nodes get_variant_groups get_variants
has_annotation_locator has_construction_history has_history has_queued_events has_reference has_variants
import_reference import_subdiv import_subdivision initialize_universe is_construction_layer
is_copy_of_vred_shader is_queuing_events iter_dag linear_scale linear_units log_message log_to_errlog
log_to_prompt log_to_prompt_no_history log_to_stderr log_to_stdout next_canvas next_construction_entity
next_layer next_locator next_shader next_switch_shader next_variant node_first_shader node_switch_shader
pick_all_layers pick_all_locators pick_layers pick_locators pick_nodes_assigned_to_layers
pick_nodes_assigned_to_shaders queue_events redraw_screen remove_message_handler remove_message_handlers
remove_reference remove_references reset reset_pivots reset_stages retrieve retrieve_options save_layers
search_dag search_node_has_history search_node_has_non_origin_pivot search_node_has_non_zero_transform
search_node_is_instance search_node_is_template search_node_layer_does_not_match_parent_layer
search_node_unused_curves_on_surface search_node_unused_curves_on_surface_with_history set_construction_layer
set_layer_symmetry set_parent_window set_retrieve_options set_store_options store store_active
store_current_window store_options surface_eval_closest_point surface_eval_normal surface_eval_point
tessellate_adaptive tessellate_chord_height_deviation tessellate_chord_height_deviation_accurate
tessellate_chord_height_deviation_fast tessellate_number tessellate_render_settings tessellate_uniform
traverse_dag ungroup unpick_all_layers unpick_all_locators update_reference zero_transform
zero_transform_top_level
```

## 附录 B. 文档列出的全部类名（234 个）

```text doc-classes
AlAction AlActionExtrapType AlAngleLocator AlAnimatable AlAnnotationLocator AlArcAttributes AlAttributes
AlBevelOffsetType AlCamera AlCameraNode AlCanvas AlCategory AlCategoryIterator AlChannel AlChannelDataType
AlCloud AlCluster AlClusterMember AlClusterNode AlClusterable AlConicAttributes AlConicType
AlConstructionEntity AlConstructionPlane AlContact AlContactType AlContinuityCheckerBoundary
AlContinuityCheckerPoint AlContinuityCheckerSurface AlCoordinateType AlCopyOptions AlCreasedInfo AlCurve
AlCurveAttributes AlCurveCV AlCurveFormType AlCurveNode AlCurveNodeJoinErrors AlCurveOnSurface
AlCurveOnSurfacePoint AlCurvePoint AlDagNode AlDeviationLocator AlDisplayModeType AlDistanceLocator AlEditor
AlEditorSymbolUnits AlEnvironment AlFace AlFaceNode AlFileType AlGroupNode AlHashable AlIKHandle
AlIKHandleNode AlIterator AlKeyframe AlLayer AlLayerMetaData AlLayerMetadataItem AlLayeredShader AlLight
AlLightNode AlLineAttributes AlLinkItem AlList AlLocator AlMesh AlMeshNode AlMessageType AlMinmaxLocator
AlMirrorOptions AlModelTool AlObject AlObjectType AlOrthographicCamera AlOutputType AlParamAction
AlPerspectiveCamera AlPlaneAttributes AlPoint AlPointType AlPolysetVertex AlProduct AlProjectFitType
AlProjectOutputType AlProjectParams AlRadialLocator AlReferenceFile AlReferenceFileSet AlReferenceLayer
AlRetrieveOptions AlRetrieveOptionsAi AlRetrieveOptionsAutocad AlRetrieveOptionsC4 AlRetrieveOptionsCatiav4Atf
AlRetrieveOptionsCatiav5Atf AlRetrieveOptionsEdf AlRetrieveOptionsFbx AlRetrieveOptionsGraniteAtf
AlRetrieveOptionsIges AlRetrieveOptionsIgesAtf AlRetrieveOptionsInventorAtf AlRetrieveOptionsJamais
AlRetrieveOptionsJtAtf AlRetrieveOptionsLevelMap AlRetrieveOptionsNxAtf AlRetrieveOptionsParasolidAtf
AlRetrieveOptionsSat AlRetrieveOptionsSolidworksAtf AlRetrieveOptionsStepAtf AlRetrieveOptionsStlAtf
AlRetrieveOptionsTrimmingMap AlRetrieveOptionsVdafs AlRetrieveOptionsVdais AlRetrieveOptionsWire
AlRevSurfAttributes AlSet AlSetMember AlSettable AlShader AlShadingFields AlShell AlShellNode AlSpacePoint
AlStatusCode AlStoreOptions AlStoreOptionsAi AlStoreOptionsAutocad AlStoreOptionsCatiav5Atf AlStoreOptionsEdf
AlStoreOptionsFbx AlStoreOptionsGraniteAtf AlStoreOptionsIges AlStoreOptionsIgesAtf AlStoreOptionsJtAtf
AlStoreOptionsLevelMap AlStoreOptionsNxAtf AlStoreOptionsParasolidAtf AlStoreOptionsSat
AlStoreOptionsTrimmingMap AlStoreOptionsUsdAtf AlStoreOptionsWire AlSubdiv AlSubdivCreaseOperation
AlSubdivEdge AlSubdivFace AlSubdivNode AlSubdivTopo AlSubdivVertex AlSubdivVertexInfo AlSurface AlSurfaceCV
AlSurfaceCVIteratorU AlSurfaceCVIteratorV AlSurfaceFilletChordalMode AlSurfaceFilletConstructionType
AlSurfaceFilletCrownMode AlSurfaceFilletFlowOption AlSurfaceFilletParameterType AlSurfaceFilletParams
AlSurfaceFilletSectionType AlSurfaceFilletStatus AlSurfaceFilletSurfaceType AlSurfaceFilletTrimType
AlSurfaceFilletUniformSpans AlSurfaceNode AlSurfacePoint AlSurfaceSet AlSurfaceTessellator AlSwitchShader AlTM
AlTangentType AlTessParams AlTessType AlTessellateTypes AlTessellation AlTexture AlTextureNode
AlToolMeshFromNurbs AlToolMeshMerge AlToolMirror AlToolNormalShader AlToolProject AlToolShader AlToolStitch
AlToolSubdivBevel AlToolSubdivCrease AlToolSubdivMoveVertices AlToolSurfaceFillet AlToolSurfaceSets
AlToolTubularOffset AlToolUngroup AlToolUnifyNormals AlTripleComponent AlTubularOffsetParams
AlTubularOffsetStatus AlTubularOffsetSurfaceKind AlTubularOffsetSurfaceType AlTubularOffsetTrimType
AlUngroupParams AlUnifyNormalsGeometricOp AlUnifyNormalsMethod AlUnifyNormalsParams AlWindow
AliasCompatibilityException AliasOpenModelException AliasPythonException Color ControlPoint
CurveOnSurfaceControlPoint DagIterator LinearUnit Matrix4 MessageResult MirrorPlane Normal3 Point2 Point3
Point4 Range ReferenceFileStatus ReverseNormals Size SymmetryState TraverseDagInputData TraverseDagOutputData
Type UV UngroupMethod UngroupOption Variant Vec3 VectorAlTangentType
```

## 附录 C. 重点类在文档里的成员名

P01 用它找出 `alias_api_om` 里**文档没写的额外成员**（例如可能存在的裁剪、持久 ID 接口）。不含各类共同继承的 `as_*_ptr`、动画、集合、簇、拾取相关成员。

```text doc-members AlDagNode
add_joint add_sibling_node affected_transformation_matrix bounding_box comment copy_object copy_transform
create_symmetric_geometry delete_object diag_color do_updates get_surface_orientation
global_transformation_matrix inverse_global_transformation_matrix is_a_construction_plane
is_ancestor_an_instance is_display_mode_set is_instanceable is_instanced layer local_rotate_by
local_rotation_angles local_rotation_axes local_transformation_matrix local_translate_by name next_node
parent_node prev_node remove_blind_data remove_comment remove_joint reset_diag_color rotate_pivot rotation
scale scale_pivot search_across search_below send_geometry_modified_message set_blind_data set_comment
set_display_mode set_layer set_local_rotation_angles set_local_rotation_axes set_rotate_pivot set_rotation
set_scale set_scale_pivot set_surface_orientation set_translation set_world_translation translation type
update_draw_info version
```

```text doc-members AlGroupNode
add_child_node add_children add_joint add_sibling_node affected_transformation_matrix
apply_iterator_to_children bounding_box child_node comment copy_object copy_transform create
create_symmetric_geometry delete_object diag_color do_updates get_surface_orientation
global_transformation_matrix inverse_global_transformation_matrix is_a_construction_plane
is_ancestor_an_instance is_display_mode_set is_instance_node is_instanceable is_instanced layer
local_rotate_by local_rotation_angles local_rotation_axes local_transformation_matrix local_translate_by name
next_instance next_node parent_node prev_instance prev_node remove_blind_data remove_comment remove_joint
reset_diag_color rotate_pivot rotation scale scale_pivot search_across search_below
send_geometry_modified_message set_blind_data set_comment set_display_mode set_layer set_local_rotation_angles
set_local_rotation_axes set_rotate_pivot set_rotation set_scale set_scale_pivot set_surface_orientation
set_translation set_world_translation translation type update_draw_info version
```

```text doc-members AlSurfaceNode
add_joint add_sibling_node affected_transformation_matrix bounding_box comment copy_object copy_transform
create create_symmetric_geometry delete_object diag_color do_updates get_surface_orientation
global_transformation_matrix has_history inverse_global_transformation_matrix is_a_construction_plane
is_ancestor_an_instance is_display_mode_set is_instanceable is_instanced is_isoparm_u_visible
is_isoparm_v_visible layer local_rotate_by local_rotation_angles local_rotation_axes
local_transformation_matrix local_translate_by name next_node parent_node patch_precision prev_node
remove_blind_data remove_comment remove_joint reset_diag_color rotate_pivot rotation scale scale_pivot
search_across search_below send_geometry_modified_message set_blind_data set_comment set_display_mode
set_isoparm_u_visible set_isoparm_v_visible set_layer set_local_rotation_angles set_local_rotation_axes
set_patch_precision set_rotate_pivot set_rotation set_scale set_scale_pivot set_surface_orientation
set_translation set_world_translation surface translation type update_draw_info version
```

```text doc-members AlShellNode
add_joint add_sibling_node affected_transformation_matrix bounding_box comment copy_object copy_transform
create_symmetric_geometry delete_object diag_color do_updates get_surface_orientation
global_transformation_matrix inverse_global_transformation_matrix is_a_construction_plane
is_ancestor_an_instance is_display_mode_set is_instanceable is_instanced layer local_rotate_by
local_rotation_angles local_rotation_axes local_transformation_matrix local_translate_by name next_node
parent_node prev_node remove_blind_data remove_comment remove_joint reset_diag_color rotate_pivot rotation
scale scale_pivot search_across search_below send_geometry_modified_message set_blind_data set_comment
set_display_mode set_layer set_local_rotation_angles set_local_rotation_axes set_rotate_pivot set_rotation
set_scale set_scale_pivot set_surface_orientation set_translation set_world_translation shell translation type
update_draw_info version
```

```text doc-members AlFaceNode
add_face add_joint add_sibling_node affected_transformation_matrix bounding_box comment
convert_to_trimmed_surface copy_object copy_transform create create_symmetric_geometry curve delete_object
diag_color do_updates first_face get_surface_orientation global_transformation_matrix
inverse_global_transformation_matrix is_a_construction_plane is_ancestor_an_instance is_display_mode_set
is_instanceable is_instanced join layer local_rotate_by local_rotation_angles local_rotation_axes
local_transformation_matrix local_translate_by name next_node normal parent_node prev_node remove_blind_data
remove_comment remove_face remove_joint reset_diag_color rotate_pivot rotation scale scale_pivot search_across
search_below send_geometry_modified_message set_blind_data set_comment set_display_mode set_layer
set_local_rotation_angles set_local_rotation_axes set_rotate_pivot set_rotation set_scale set_scale_pivot
set_surface_orientation set_translation set_world_translation translation type update_draw_info version
```

```text doc-members AlSubdivNode
add_child_node add_children add_joint add_sibling_node affected_transformation_matrix
apply_iterator_to_children bounding_box child_node comment copy_object copy_transform create
create_symmetric_geometry delete_object diag_color do_updates get_surface_orientation
global_transformation_matrix inverse_global_transformation_matrix is_a_construction_plane
is_ancestor_an_instance is_display_mode_set is_instance_node is_instanceable is_instanced layer
local_rotate_by local_rotation_angles local_rotation_axes local_transformation_matrix local_translate_by name
next_instance next_node parent_node prev_instance prev_node remove_blind_data remove_comment remove_joint
reset_diag_color rotate_pivot rotation scale scale_pivot search_across search_below
send_geometry_modified_message set_blind_data set_comment set_display_mode set_layer set_local_rotation_angles
set_local_rotation_axes set_rotate_pivot set_rotation set_scale set_scale_pivot set_surface_orientation
set_translation set_world_translation subdiv translation type update_draw_info version
```

```text doc-members AlSurface
assign_shader assign_switch_shader create create_cone create_cylinder create_linear_extrusion_surface
create_revolved_surface create_sphere create_torus delete_object first_cv first_shader get_curves_on_surface
get_cv_pos get_layered_shader get_shaders get_switch_shader is_construction_history_resulting_surface
is_display_mode_set is_point_active is_target_surface iter_cvs_u iter_cvs_v layer_shader name next_shader
real_u_knot_vector real_u_number_of_knots real_v_knot_vector real_v_number_of_knots set_cv_pos
set_display_mode set_real_u_knot_vector set_real_v_knot_vector set_u_knot_vector set_v_knot_vector
surface_node trimmed type u_degree u_form u_knot_vector u_number_of_cvs u_number_of_knots u_number_of_spans
unpile_end_knots untrim v_degree v_form v_knot_vector v_number_of_cvs v_number_of_knots v_number_of_spans
```

```text doc-members AlSurfaceCV
delete_object do_updates multiplicity_in_u multiplicity_in_v name next_in_u next_in_v prev_in_u prev_in_v
set_multiplicity set_unaffected_position set_world_position surface type u_index unaffected_position v_index
world_position
```

```text doc-members AlCurveOnSurface
control_point degree delete_object form in_trim insert knot_value next_curve_on_surface
number_of_control_points number_of_knots number_of_spans prev_curve_on_surface real_number_of_knots reverse
set_control_point set_knot_value set_visible surface type visible
```

```text doc-members AlShell
assign_shader first_shader get_layered_shader get_switch_shader layer_shader next_shader reverse_uv shell_node
type
```

```text doc-members AlFace
delete_object face_node first_shader get_layered_shader get_switch_shader next_face next_shader prev_face type
```

```text doc-members AlSubdiv
assign_layered_shader assign_shader assign_shader_to_face assign_switch_shader bounding_box create
create_from_face_topology create_subdiv_per_component delete_object edges faces first_edge first_face
first_vertex is_display_mode_set is_edge_creased layer_shader layer_shader_on_face limit_surface
limit_surface_count limit_surfaces number_of_creased_edges number_of_edges number_of_face_vertex_indices
number_of_faces number_of_vertices read_creased_edges read_face_vertex_counts read_face_vertex_indices
read_faces read_vertices set_display_mode set_position subdiv_node transform type vertices world_position
```

```text doc-members AlLayer
assign_child assign_parent assign_selection assign_sibling_on_left assign_sibling_on_right child_layer
color_attribute create create_folder create_layer_meta_data custom_color delete_object draw_instances
export_content_to_file get_assigned_nodes get_layer_meta_data invisible is_assigned is_empty is_folder
is_picked name next_layer number parent_layer pick pick_nodes prev_layer reset_custom_color
set_symmetric_normal set_symmetric_origin symmetric symmetric_normal symmetric_origin type unpick
```

```text doc-members AlShader
add_texture apply_iterator_to_textures color convert_from_vred_material copy_object create delete_object
diffuse_intensity eccentricity fields first_texture get_assigned_nodes incandescence_color is_assigned is_used
mapped_fields name next_texture parameter reflectivity remove_texture set_parameter shading_model shininess
specular_color specular_intensity specular_rolloff transparency_color type
```

```text doc-members AlMesh
assign_layered_shader assign_shader assign_switch_shader create delete_object first_shader get_layered_shader
get_switch_shader layer_shader mesh_node name next_shader normals number_of_triangles number_of_vertices
triangles type uvs vertices
```
