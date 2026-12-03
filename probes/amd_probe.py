#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""amd_probe —— Alias Model Diff 的 M0 探针（开发方案第 13.2 节，P01–P15）。

单文件，只依赖标准库和部署机上的 alias_api_om，兼容 Python 3.9 及以上。

用法（部署机）:
    amd_probe.exe --real-wire D:\\data\\some.wire --out probe_out
    amd_probe.exe --part 2 --out probe_out      # 只重新输出第 2 段，不重新运行

工作方式: 主进程本身不加载 Alias。每一组检查都在独立的子进程里运行（同一个
程序加 --child 参数），所以某一项崩溃（包括 Alias 库内部崩溃）不会影响后面的
检查，而且每个子进程都有一个干净的 Alias 场景。子进程把结果写成 JSON 放在
输出目录里，主进程汇总成纯文本报告，每段不超过 100 KB（不限行数），超出时自动分段。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import json
import math
import os
import platform
import random
import re
import shutil
import struct
import subprocess
import sys
import time
import traceback

PROBE_VERSION = "0.2.0"
DEFAULT_MAX_LINES = 0                 # 0 = 不限行数（2026-12-02 用户决定：只限制大小）
DEFAULT_MAX_BYTES = 100 * 1024
MAX_LINE_BYTES = 230
DEFAULT_ROOT = r"C:\Program Files\Autodesk"
CHECK_IDS = ["P%02d" % i for i in range(1, 16)]
CHECK_TITLES = {
    "P01": "环境与接口", "P02": "许可证", "P03": "约定判定", "P04": "真实文件结构",
    "P05": "真实曲面复验", "P06": "性能与内存", "P07": "遍历稳定性", "P08": "噪声底",
    "P09": "剪枝另存", "P10": "构建历史", "P11": "路径", "P12": "VRED导入",
    "P13": "细分曲面", "P14": "对称图层", "P15": "差异着色",
}
GEOM_KINDS = ("surface", "shell", "face", "subdiv", "curve", "mesh")

# >>> API_SYMBOLS (由 tools/sync_probe_symbols.py 根据 docs/api_notes.md 生成，不要手改)
API_SYMBOLS = [
    ('set_license_information', '必需', [('product_key', 'product_version')]),
    ('initialize_universe', '必需', [()]),
    ('retrieve', '必需', [('file_name',)]),
    ('store', '必需', [('file_name', 'dag_node'), ('file_name', 'dag_node', 'embed_image_references', 'include_installed_images', 'file_type'), ('filename', 'active', 'file_type')]),
    ('store_options', '可选', [()]),
    ('delete_all', '可选', [('objs',)]),
    ('al_is_valid', '可选', [('al_object',)]),
    ('al_are_equal', '可选', [('al_object1', 'al_object2')]),
    ('linear_units', '必需', [('type',)]),
    ('linear_scale', '必需', [('type',)]),
    ('first_dag_node', '必需', [()]),
    ('get_top_dag_nodes', '可选', [()]),
    ('get_children', '可选', [('arg0',)]),
    ('iter_dag', '可选', [('start', 'node_types', 'node_types_inclusive', 'node_names', 'node_names_inclusive', 'layers', 'layers_inclusive', 'down_cond', 'where')]),
    ('has_history', '必需', [('node',)]),
    ('delete_history', '必需', [('node',), ('nodes',)]),
    ('zero_transform', '可选', [(), ('node_name', 'clear_pick_list'), ('node',), ('nodes',)]),
    ('expand_instances', '可选', [('node',)]),
    ('get_layers', '必需', [('ignore_names', 'ignore_numbers', 'include_folders', 'include_non_folders'), ('nodes',)]),
    ('first_layer', '可选', [()]),
    ('get_layer_by_name', '可选', [('layer_name',)]),
    ('create_layer', '必需', [('layer_name',)]),
    ('create_shader', '必需', [()]),
    ('get_shaders', '可选', [()]),
    ('node_first_shader', '可选', [('node',)]),
    ('surface_eval_point', '可选', [('arg0', 'arg1')]),
    ('surface_eval_normal', '可选', [('arg0', 'arg1')]),
    ('surface_eval_closest_point', '可选', [('arg0', 'arg1')]),
    ('AlStatusCode', '必需', None),
    ('AlObjectType', '必需', None),
    ('AlCurveFormType', '必需', None),
    ('LinearUnit', '必需', None),
    ('Type', '必需', None),
    ('AlDisplayModeType', '可选', None),
    ('Vec3', '必需', None),
    ('Point3', '必需', None),
    ('UV', '可选', None),
    ('ControlPoint', '必需', None),
    ('CurveOnSurfaceControlPoint', '必需', None),
    ('Matrix4', '必需', None),
    ('Matrix4.to_list', '必需', [()]),
    ('AlTM', '可选', None),
    ('AliasOpenModelException', '可选', None),
    ('AlDagNode.name', '必需', None),
    ('AlDagNode.type', '必需', [()]),
    ('AlDagNode.next_node', '必需', [()]),
    ('AlDagNode.prev_node', '可选', [()]),
    ('AlDagNode.parent_node', '必需', [()]),
    ('AlDagNode.layer', '必需', [()]),
    ('AlDagNode.set_layer', '必需', [('layer',), ('layer_number',)]),
    ('AlDagNode.is_instanced', '必需', [()]),
    ('AlDagNode.delete_object', '必需', [()]),
    ('AlDagNode.local_transformation_matrix', '必需', [('matrix',), ()]),
    ('AlDagNode.global_transformation_matrix', '必需', [('matrix',), ()]),
    ('AlDagNode.bounding_box', '可选', [()]),
    ('AlDagNode.diag_color', '必需', None),
    ('AlDagNode.reset_diag_color', '可选', [()]),
    ('AlDagNode.set_translation', '必需', [('t',)]),
    ('AlDagNode.translation', '可选', [()]),
    ('AlDagNode.get_surface_orientation', '可选', [()]),
    ('AlDagNode.is_display_mode_set', '可选', [('mode',)]),
    ('AlDagNode.copy_object', '可选', [('options',), ('options', 'num_of_blind_data_ids_to_copy', 'blind_data_ids_to_copy')]),
    ('AlDagNode.create_symmetric_geometry', '可选', [()]),
    ('AlDagNode.version', '可选', [()]),
    ('AlDagNode.as_group_node_ptr', '必需', [()]),
    ('AlDagNode.as_surface_node_ptr', '必需', [()]),
    ('AlDagNode.as_shell_node_ptr', '必需', [()]),
    ('AlDagNode.as_face_node_ptr', '必需', [()]),
    ('AlDagNode.as_subdiv_ptr', '必需', [()]),
    ('AlDagNode.has_history', '探测', [()]),
    ('AlDagNode.persistent_id', '探测', None),
    ('AlGroupNode.child_node', '必需', [(), ('arg0',)]),
    ('AlGroupNode.create', '必需', [()]),
    ('AlGroupNode.add_child_node', '必需', [('child_node',)]),
    ('AlGroupNode.is_instance_node', '可选', [()]),
    ('AlSurfaceNode.surface', '必需', [(), ('arg0',)]),
    ('AlSurfaceNode.create', '必需', [('surface',)]),
    ('AlSurfaceNode.has_history', '可选', [()]),
    ('AlShellNode.shell', '必需', [(), ('arg0',)]),
    ('AlFaceNode.first_face', '必需', [(), ('tm',)]),
    ('AlFaceNode.convert_to_trimmed_surface', '可选', [('world_space',)]),
    ('AlSubdivNode.subdiv', '必需', [()]),
    ('AlCurveNode.curve', '可选', [(), ('tm',)]),
    ('AlDagNode.as_mesh_node_ptr', '可选', [()]),
    ('AlMeshNode.mesh', '可选', [()]),
    ('AlSurface.u_degree', '必需', [()]),
    ('AlSurface.v_degree', '必需', [()]),
    ('AlSurface.u_form', '必需', [()]),
    ('AlSurface.v_form', '必需', [()]),
    ('AlSurface.u_number_of_cvs', '必需', [()]),
    ('AlSurface.v_number_of_cvs', '必需', [()]),
    ('AlSurface.u_number_of_spans', '可选', [()]),
    ('AlSurface.v_number_of_spans', '可选', [()]),
    ('AlSurface.real_u_knot_vector', '必需', [()]),
    ('AlSurface.real_v_knot_vector', '必需', [()]),
    ('AlSurface.real_u_number_of_knots', '可选', [()]),
    ('AlSurface.real_v_number_of_knots', '可选', [()]),
    ('AlSurface.u_knot_vector', '可选', [()]),
    ('AlSurface.v_knot_vector', '可选', [()]),
    ('AlSurface.get_cv_pos', '必需', [('arg0', 'arg1')]),
    ('AlSurface.first_cv', '可选', [()]),
    ('AlSurface.iter_cvs_u', '必需', [()]),
    ('AlSurface.iter_cvs_v', '可选', [()]),
    ('AlSurface.is_point_active', '必需', [('u', 'v')]),
    ('AlSurface.trimmed', '必需', [()]),
    ('AlSurface.untrim', '可选', [('all_stages',)]),
    ('AlSurface.get_curves_on_surface', '必需', [()]),
    ('AlSurface.get_shaders', '必需', [()]),
    ('AlSurface.first_shader', '可选', [()]),
    ('AlSurface.assign_shader', '必需', [('shader',)]),
    ('AlSurface.surface_node', '可选', [()]),
    ('AlSurface.is_construction_history_resulting_surface', '可选', [()]),
    ('AlSurface.create', '必需', [('u_deg', 'v_deg', 'u_form', 'v_form', 'u_knot_vector', 'v_knot_vector', 'u_num_control_pts', 'v_num_control_pts', 'control_points'), ('u_deg', 'v_deg', 'u_form', 'v_form', 'u_num_knots', 'v_num_knots', 'u_knot_vector', 'v_knot_vector', 'u_num_control_pts', 'v_num_control_pts', 'control_points', 'u_multiplicity', 'v_multiplicity')]),
    ('AlSurface.create_sphere', '必需', [('center', 'radius')]),
    ('AlSurface.create_cylinder', '必需', [('bottom', 'top', 'radius')]),
    ('AlSurface.delete_object', '可选', [()]),
    ('AlSurface.cvs_unaffected_position', '探测', None),
    ('AlSurface.cvs_world_position', '探测', None),
    ('AlSurface.first_trim_region', '探测', None),
    ('AlSurface.eval', '探测', None),
    ('AlSurface.area', '探测', None),
    ('AlSurfaceCV.unaffected_position', '必需', [()]),
    ('AlSurfaceCV.world_position', '必需', [()]),
    ('AlSurfaceCV.u_index', '必需', [()]),
    ('AlSurfaceCV.v_index', '必需', [()]),
    ('AlSurfaceCV.multiplicity_in_u', '可选', [()]),
    ('AlSurfaceCV.multiplicity_in_v', '可选', [()]),
    ('AlSurfaceCV.next_in_u', '可选', [()]),
    ('AlSurfaceCV.next_in_v', '可选', [()]),
    ('AlCurveOnSurface.in_trim', '必需', [()]),
    ('AlCurveOnSurface.degree', '必需', [()]),
    ('AlCurveOnSurface.form', '必需', [()]),
    ('AlCurveOnSurface.number_of_control_points', '必需', [()]),
    ('AlCurveOnSurface.control_point', '必需', [('index',)]),
    ('AlCurveOnSurface.number_of_knots', '必需', [()]),
    ('AlCurveOnSurface.real_number_of_knots', '必需', [()]),
    ('AlCurveOnSurface.number_of_spans', '可选', [()]),
    ('AlCurveOnSurface.knot_value', '必需', [('index',)]),
    ('AlCurveOnSurface.visible', '可选', [()]),
    ('AlShell.shell_node', '可选', [()]),
    ('AlShell.first_shader', '必需', [()]),
    ('AlShell.first_trim_region', '探测', None),
    ('AlFace.next_face', '可选', [()]),
    ('AlFace.first_shader', '可选', [()]),
    ('AlSubdiv.number_of_vertices', '必需', [()]),
    ('AlSubdiv.number_of_faces', '必需', [()]),
    ('AlSubdiv.number_of_creased_edges', '必需', [()]),
    ('AlSubdiv.read_vertices', '必需', [()]),
    ('AlSubdiv.read_face_vertex_counts', '必需', [()]),
    ('AlSubdiv.read_face_vertex_indices', '必需', [()]),
    ('AlSubdiv.read_creased_edges', '必需', [()]),
    ('AlSubdiv.first_vertex', '必需', [()]),
    ('AlSubdiv.first_face', '必需', [()]),
    ('AlSubdiv.world_position', '必需', [('vertex',)]),
    ('AlSubdiv.limit_surface_count', '必需', [('face',)]),
    ('AlSubdiv.limit_surfaces', '必需', [('face',)]),
    ('AlSubdiv.limit_surface', '可选', [('face', 'quadrant')]),
    ('AlSubdiv.bounding_box', '可选', [()]),
    ('AlSubdiv.subdiv_node', '必需', [()]),
    ('AlSubdiv.create_from_face_topology', '必需', [('verts', 'face_vertex_counts', 'face_vertex_indices', 'creases', 'vertex_creases')]),
    ('AlSubdiv.set_position', '可选', [('vertex', 'x', 'y', 'z'), ('vertex', 'position')]),
    ('AlSubdiv.is_edge_creased', '可选', [('edge',)]),
    ('AlSubdiv.delete_object', '可选', [()]),
    ('AlSubdivVertex.position', '必需', [()]),
    ('AlSubdivVertex.next', '可选', [()]),
    ('AlSubdivVertex.is_null', '可选', [()]),
    ('AlSubdivFace.num_vertices', '可选', [()]),
    ('AlSubdivFace.next_in_mesh', '可选', [()]),
    ('AlSubdivFace.is_null', '必需', [()]),
    ('AlCreasedInfo.face_id', '必需', None),
    ('AlCreasedInfo.element_id', '必需', None),
    ('AlCreasedInfo.crease_weight', '必需', None),
    ('AlToolSubdivMoveVertices.set_moves', '可选', [('moves',)]),
    ('AlToolSubdivCrease.set_weight', '可选', [('weight',)]),
    ('AlLayer.name', '必需', None),
    ('AlLayer.number', '必需', None),
    ('AlLayer.symmetric', '必需', None),
    ('AlLayer.invisible', '可选', None),
    ('AlLayer.is_folder', '可选', [()]),
    ('AlLayer.get_assigned_nodes', '必需', [()]),
    ('AlLayer.symmetric_origin', '可选', [()]),
    ('AlLayer.symmetric_normal', '可选', [()]),
    ('AlLayer.next_layer', '可选', [()]),
    ('AlShader.name', '必需', None),
    ('AlShader.get_assigned_nodes', '可选', [()]),
    ('AlMesh.number_of_triangles', '可选', [()]),
    ('tessellate_chord_height_deviation', '可选', [('node', 'tolerance')]),
    ('tessellate_chord_height_deviation_fast', '可选', [('node', 'tolerance')]),
    ('tessellate_chord_height_deviation_accurate', '可选', [('node', 'tolerance')]),
    ('AlMesh.vertices', '可选', [()]),
    ('AlMesh.triangles', '可选', [()]),
    ('AlMesh.uvs', '可选', [()]),
    ('AlMesh.number_of_vertices', '可选', [()]),
    ('AlSubdiv.edges', '可选', [('unique',)]),
    ('AlSubdivEdge.v1', '可选', [()]),
    ('AlSubdivEdge.v2', '可选', [()]),
]
DOC_MODULE_FUNCTIONS = ['add_async_task', 'add_message_handler', 'add_task', 'adjust_window', 'al_are_equal', 'al_is_valid',
 'apply_iterator_to_dag_nodes', 'apply_iterator_to_shaders', 'assign_children_to_parent_layer',
 'assign_nodes_to_layer', 'categories', 'cleanup_geometry_model', 'clear_queued_events',
 'continuity_find_max_boundary', 'continuity_find_max_deviation', 'continuity_g2_deviation_set_method',
 'convert_face_node_to_trimmed_surface_node', 'convert_to_trimmed_surface_node', 'copy_object',
 'copy_object_cleanup', 'create_alternative', 'create_category', 'create_construction_plane',
 'create_group_for_layer', 'create_layer', 'create_layer_folder', 'create_layered_shader',
 'create_orthographic_camera', 'create_perspective_camera', 'create_reference',
 'create_reference_alternative', 'create_set', 'create_shader', 'create_switch_shader', 'create_texture_node',
 'current_window', 'curve_eval_closest_point', 'delete_all', 'delete_all_construction_entities',
 'delete_all_construction_history', 'delete_all_locators', 'delete_construction_history',
 'delete_dag_nodes_by_name', 'delete_history', 'delete_layers_by_name', 'delete_null_nodes',
 'delete_sets_by_name', 'do_updates', 'expand_instances', 'export_by_layer', 'export_by_layer_sequentially',
 'find_dag_node_by_name', 'find_top_level_dag_node_by_name', 'first_canvas', 'first_construction_entity',
 'first_dag_node', 'first_environment', 'first_layer', 'first_layered_shader', 'first_locator', 'first_set',
 'first_shader', 'first_switch_shader', 'first_variant', 'flatten_group_nodes', 'get_alternative_by_name',
 'get_alternatives', 'get_annotation_locator_strings', 'get_annotation_locators', 'get_children',
 'get_construction_layer', 'get_construction_plane_by_name', 'get_dag_nodes_by_name', 'get_empty_layers',
 'get_empty_sets', 'get_layer_by_name', 'get_layer_by_number', 'get_layered_shader_by_name',
 'get_layered_shader_by_node', 'get_layered_shaders', 'get_layers', 'get_layers_by_name',
 'get_layers_using_multiple_shaders', 'get_locator_by_name', 'get_locators', 'get_locators_by_name',
 'get_main_window_id', 'get_nesting_groups', 'get_perspective_camera_by_name', 'get_perspective_cameras',
 'get_reference_by_name', 'get_reference_by_path', 'get_reference_by_uuid', 'get_references',
 'get_references_by_name', 'get_sets_by_name', 'get_shader_by_name', 'get_shaders', 'get_shaders_by_name',
 'get_shaders_by_node', 'get_switch_shader_by_name', 'get_switch_shader_by_node', 'get_switch_shaders',
 'get_top_dag_nodes', 'get_variant_groups', 'get_variants', 'has_annotation_locator',
 'has_construction_history', 'has_history', 'has_queued_events', 'has_reference', 'has_variants',
 'import_reference', 'import_subdiv', 'import_subdivision', 'initialize_universe', 'is_construction_layer',
 'is_copy_of_vred_shader', 'is_queuing_events', 'iter_dag', 'linear_scale', 'linear_units', 'log_message',
 'log_to_errlog', 'log_to_prompt', 'log_to_prompt_no_history', 'log_to_stderr', 'log_to_stdout',
 'next_canvas', 'next_construction_entity', 'next_layer', 'next_locator', 'next_shader', 'next_switch_shader',
 'next_variant', 'node_first_shader', 'node_switch_shader', 'pick_all_layers', 'pick_all_locators',
 'pick_layers', 'pick_locators', 'pick_nodes_assigned_to_layers', 'pick_nodes_assigned_to_shaders',
 'queue_events', 'redraw_screen', 'remove_message_handler', 'remove_message_handlers', 'remove_reference',
 'remove_references', 'reset', 'reset_pivots', 'reset_stages', 'retrieve', 'retrieve_options', 'save_layers',
 'search_dag', 'search_node_has_history', 'search_node_has_non_origin_pivot',
 'search_node_has_non_zero_transform', 'search_node_is_instance', 'search_node_is_template',
 'search_node_layer_does_not_match_parent_layer', 'search_node_unused_curves_on_surface',
 'search_node_unused_curves_on_surface_with_history', 'set_construction_layer', 'set_layer_symmetry',
 'set_parent_window', 'set_retrieve_options', 'set_store_options', 'store', 'store_active',
 'store_current_window', 'store_options', 'surface_eval_closest_point', 'surface_eval_normal',
 'surface_eval_point', 'tessellate_adaptive', 'tessellate_chord_height_deviation',
 'tessellate_chord_height_deviation_accurate', 'tessellate_chord_height_deviation_fast', 'tessellate_number',
 'tessellate_render_settings', 'tessellate_uniform', 'traverse_dag', 'ungroup', 'unpick_all_layers',
 'unpick_all_locators', 'update_reference', 'zero_transform', 'zero_transform_top_level']
DOC_CLASSES = ['AlAction', 'AlActionExtrapType', 'AlAngleLocator', 'AlAnimatable', 'AlAnnotationLocator', 'AlArcAttributes',
 'AlAttributes', 'AlBevelOffsetType', 'AlCamera', 'AlCameraNode', 'AlCanvas', 'AlCategory',
 'AlCategoryIterator', 'AlChannel', 'AlChannelDataType', 'AlCloud', 'AlCluster', 'AlClusterMember',
 'AlClusterNode', 'AlClusterable', 'AlConicAttributes', 'AlConicType', 'AlConstructionEntity',
 'AlConstructionPlane', 'AlContact', 'AlContactType', 'AlContinuityCheckerBoundary',
 'AlContinuityCheckerPoint', 'AlContinuityCheckerSurface', 'AlCoordinateType', 'AlCopyOptions',
 'AlCreasedInfo', 'AlCurve', 'AlCurveAttributes', 'AlCurveCV', 'AlCurveFormType', 'AlCurveNode',
 'AlCurveNodeJoinErrors', 'AlCurveOnSurface', 'AlCurveOnSurfacePoint', 'AlCurvePoint', 'AlDagNode',
 'AlDeviationLocator', 'AlDisplayModeType', 'AlDistanceLocator', 'AlEditor', 'AlEditorSymbolUnits',
 'AlEnvironment', 'AlFace', 'AlFaceNode', 'AlFileType', 'AlGroupNode', 'AlHashable', 'AlIKHandle',
 'AlIKHandleNode', 'AlIterator', 'AlKeyframe', 'AlLayer', 'AlLayerMetaData', 'AlLayerMetadataItem',
 'AlLayeredShader', 'AlLight', 'AlLightNode', 'AlLineAttributes', 'AlLinkItem', 'AlList', 'AlLocator',
 'AlMesh', 'AlMeshNode', 'AlMessageType', 'AlMinmaxLocator', 'AlMirrorOptions', 'AlModelTool', 'AlObject',
 'AlObjectType', 'AlOrthographicCamera', 'AlOutputType', 'AlParamAction', 'AlPerspectiveCamera',
 'AlPlaneAttributes', 'AlPoint', 'AlPointType', 'AlPolysetVertex', 'AlProduct', 'AlProjectFitType',
 'AlProjectOutputType', 'AlProjectParams', 'AlRadialLocator', 'AlReferenceFile', 'AlReferenceFileSet',
 'AlReferenceLayer', 'AlRetrieveOptions', 'AlRetrieveOptionsAi', 'AlRetrieveOptionsAutocad',
 'AlRetrieveOptionsC4', 'AlRetrieveOptionsCatiav4Atf', 'AlRetrieveOptionsCatiav5Atf', 'AlRetrieveOptionsEdf',
 'AlRetrieveOptionsFbx', 'AlRetrieveOptionsGraniteAtf', 'AlRetrieveOptionsIges', 'AlRetrieveOptionsIgesAtf',
 'AlRetrieveOptionsInventorAtf', 'AlRetrieveOptionsJamais', 'AlRetrieveOptionsJtAtf',
 'AlRetrieveOptionsLevelMap', 'AlRetrieveOptionsNxAtf', 'AlRetrieveOptionsParasolidAtf',
 'AlRetrieveOptionsSat', 'AlRetrieveOptionsSolidworksAtf', 'AlRetrieveOptionsStepAtf',
 'AlRetrieveOptionsStlAtf', 'AlRetrieveOptionsTrimmingMap', 'AlRetrieveOptionsVdafs',
 'AlRetrieveOptionsVdais', 'AlRetrieveOptionsWire', 'AlRevSurfAttributes', 'AlSet', 'AlSetMember',
 'AlSettable', 'AlShader', 'AlShadingFields', 'AlShell', 'AlShellNode', 'AlSpacePoint', 'AlStatusCode',
 'AlStoreOptions', 'AlStoreOptionsAi', 'AlStoreOptionsAutocad', 'AlStoreOptionsCatiav5Atf',
 'AlStoreOptionsEdf', 'AlStoreOptionsFbx', 'AlStoreOptionsGraniteAtf', 'AlStoreOptionsIges',
 'AlStoreOptionsIgesAtf', 'AlStoreOptionsJtAtf', 'AlStoreOptionsLevelMap', 'AlStoreOptionsNxAtf',
 'AlStoreOptionsParasolidAtf', 'AlStoreOptionsSat', 'AlStoreOptionsTrimmingMap', 'AlStoreOptionsUsdAtf',
 'AlStoreOptionsWire', 'AlSubdiv', 'AlSubdivCreaseOperation', 'AlSubdivEdge', 'AlSubdivFace', 'AlSubdivNode',
 'AlSubdivTopo', 'AlSubdivVertex', 'AlSubdivVertexInfo', 'AlSurface', 'AlSurfaceCV', 'AlSurfaceCVIteratorU',
 'AlSurfaceCVIteratorV', 'AlSurfaceFilletChordalMode', 'AlSurfaceFilletConstructionType',
 'AlSurfaceFilletCrownMode', 'AlSurfaceFilletFlowOption', 'AlSurfaceFilletParameterType',
 'AlSurfaceFilletParams', 'AlSurfaceFilletSectionType', 'AlSurfaceFilletStatus', 'AlSurfaceFilletSurfaceType',
 'AlSurfaceFilletTrimType', 'AlSurfaceFilletUniformSpans', 'AlSurfaceNode', 'AlSurfacePoint', 'AlSurfaceSet',
 'AlSurfaceTessellator', 'AlSwitchShader', 'AlTM', 'AlTangentType', 'AlTessParams', 'AlTessType',
 'AlTessellateTypes', 'AlTessellation', 'AlTexture', 'AlTextureNode', 'AlToolMeshFromNurbs',
 'AlToolMeshMerge', 'AlToolMirror', 'AlToolNormalShader', 'AlToolProject', 'AlToolShader', 'AlToolStitch',
 'AlToolSubdivBevel', 'AlToolSubdivCrease', 'AlToolSubdivMoveVertices', 'AlToolSurfaceFillet',
 'AlToolSurfaceSets', 'AlToolTubularOffset', 'AlToolUngroup', 'AlToolUnifyNormals', 'AlTripleComponent',
 'AlTubularOffsetParams', 'AlTubularOffsetStatus', 'AlTubularOffsetSurfaceKind', 'AlTubularOffsetSurfaceType',
 'AlTubularOffsetTrimType', 'AlUngroupParams', 'AlUnifyNormalsGeometricOp', 'AlUnifyNormalsMethod',
 'AlUnifyNormalsParams', 'AlWindow', 'AliasCompatibilityException', 'AliasOpenModelException',
 'AliasPythonException', 'Color', 'ControlPoint', 'CurveOnSurfaceControlPoint', 'DagIterator', 'LinearUnit',
 'Matrix4', 'MessageResult', 'MirrorPlane', 'Normal3', 'Point2', 'Point3', 'Point4', 'Range',
 'ReferenceFileStatus', 'ReverseNormals', 'Size', 'SymmetryState', 'TraverseDagInputData',
 'TraverseDagOutputData', 'Type', 'UV', 'UngroupMethod', 'UngroupOption', 'Variant', 'Vec3',
 'VectorAlTangentType']
DOC_MEMBERS = {'AlCurveOnSurface': ['control_point', 'degree', 'delete_object', 'form', 'in_trim', 'insert', 'knot_value',
                      'next_curve_on_surface', 'number_of_control_points', 'number_of_knots',
                      'number_of_spans', 'prev_curve_on_surface', 'real_number_of_knots', 'reverse',
                      'set_control_point', 'set_knot_value', 'set_visible', 'surface', 'type', 'visible'],
 'AlDagNode': ['add_joint', 'add_sibling_node', 'affected_transformation_matrix', 'bounding_box', 'comment',
               'copy_object', 'copy_transform', 'create_symmetric_geometry', 'delete_object', 'diag_color',
               'do_updates', 'get_surface_orientation', 'global_transformation_matrix',
               'inverse_global_transformation_matrix', 'is_a_construction_plane', 'is_ancestor_an_instance',
               'is_display_mode_set', 'is_instanceable', 'is_instanced', 'layer', 'local_rotate_by',
               'local_rotation_angles', 'local_rotation_axes', 'local_transformation_matrix',
               'local_translate_by', 'name', 'next_node', 'parent_node', 'prev_node', 'remove_blind_data',
               'remove_comment', 'remove_joint', 'reset_diag_color', 'rotate_pivot', 'rotation', 'scale',
               'scale_pivot', 'search_across', 'search_below', 'send_geometry_modified_message',
               'set_blind_data', 'set_comment', 'set_display_mode', 'set_layer', 'set_local_rotation_angles',
               'set_local_rotation_axes', 'set_rotate_pivot', 'set_rotation', 'set_scale', 'set_scale_pivot',
               'set_surface_orientation', 'set_translation', 'set_world_translation', 'translation', 'type',
               'update_draw_info', 'version'],
 'AlFace': ['delete_object', 'face_node', 'first_shader', 'get_layered_shader', 'get_switch_shader',
            'next_face', 'next_shader', 'prev_face', 'type'],
 'AlFaceNode': ['add_face', 'add_joint', 'add_sibling_node', 'affected_transformation_matrix', 'bounding_box',
                'comment', 'convert_to_trimmed_surface', 'copy_object', 'copy_transform', 'create',
                'create_symmetric_geometry', 'curve', 'delete_object', 'diag_color', 'do_updates',
                'first_face', 'get_surface_orientation', 'global_transformation_matrix',
                'inverse_global_transformation_matrix', 'is_a_construction_plane', 'is_ancestor_an_instance',
                'is_display_mode_set', 'is_instanceable', 'is_instanced', 'join', 'layer', 'local_rotate_by',
                'local_rotation_angles', 'local_rotation_axes', 'local_transformation_matrix',
                'local_translate_by', 'name', 'next_node', 'normal', 'parent_node', 'prev_node',
                'remove_blind_data', 'remove_comment', 'remove_face', 'remove_joint', 'reset_diag_color',
                'rotate_pivot', 'rotation', 'scale', 'scale_pivot', 'search_across', 'search_below',
                'send_geometry_modified_message', 'set_blind_data', 'set_comment', 'set_display_mode',
                'set_layer', 'set_local_rotation_angles', 'set_local_rotation_axes', 'set_rotate_pivot',
                'set_rotation', 'set_scale', 'set_scale_pivot', 'set_surface_orientation', 'set_translation',
                'set_world_translation', 'translation', 'type', 'update_draw_info', 'version'],
 'AlGroupNode': ['add_child_node', 'add_children', 'add_joint', 'add_sibling_node',
                 'affected_transformation_matrix', 'apply_iterator_to_children', 'bounding_box', 'child_node',
                 'comment', 'copy_object', 'copy_transform', 'create', 'create_symmetric_geometry',
                 'delete_object', 'diag_color', 'do_updates', 'get_surface_orientation',
                 'global_transformation_matrix', 'inverse_global_transformation_matrix',
                 'is_a_construction_plane', 'is_ancestor_an_instance', 'is_display_mode_set',
                 'is_instance_node', 'is_instanceable', 'is_instanced', 'layer', 'local_rotate_by',
                 'local_rotation_angles', 'local_rotation_axes', 'local_transformation_matrix',
                 'local_translate_by', 'name', 'next_instance', 'next_node', 'parent_node', 'prev_instance',
                 'prev_node', 'remove_blind_data', 'remove_comment', 'remove_joint', 'reset_diag_color',
                 'rotate_pivot', 'rotation', 'scale', 'scale_pivot', 'search_across', 'search_below',
                 'send_geometry_modified_message', 'set_blind_data', 'set_comment', 'set_display_mode',
                 'set_layer', 'set_local_rotation_angles', 'set_local_rotation_axes', 'set_rotate_pivot',
                 'set_rotation', 'set_scale', 'set_scale_pivot', 'set_surface_orientation', 'set_translation',
                 'set_world_translation', 'translation', 'type', 'update_draw_info', 'version'],
 'AlLayer': ['assign_child', 'assign_parent', 'assign_selection', 'assign_sibling_on_left',
             'assign_sibling_on_right', 'child_layer', 'color_attribute', 'create', 'create_folder',
             'create_layer_meta_data', 'custom_color', 'delete_object', 'draw_instances',
             'export_content_to_file', 'get_assigned_nodes', 'get_layer_meta_data', 'invisible',
             'is_assigned', 'is_empty', 'is_folder', 'is_picked', 'name', 'next_layer', 'number',
             'parent_layer', 'pick', 'pick_nodes', 'prev_layer', 'reset_custom_color', 'set_symmetric_normal',
             'set_symmetric_origin', 'symmetric', 'symmetric_normal', 'symmetric_origin', 'type', 'unpick'],
 'AlMesh': ['assign_layered_shader', 'assign_shader', 'assign_switch_shader', 'create', 'delete_object',
            'first_shader', 'get_layered_shader', 'get_switch_shader', 'layer_shader', 'mesh_node', 'name',
            'next_shader', 'normals', 'number_of_triangles', 'number_of_vertices', 'triangles', 'type', 'uvs',
            'vertices'],
 'AlShader': ['add_texture', 'apply_iterator_to_textures', 'color', 'convert_from_vred_material',
              'copy_object', 'create', 'delete_object', 'diffuse_intensity', 'eccentricity', 'fields',
              'first_texture', 'get_assigned_nodes', 'incandescence_color', 'is_assigned', 'is_used',
              'mapped_fields', 'name', 'next_texture', 'parameter', 'reflectivity', 'remove_texture',
              'set_parameter', 'shading_model', 'shininess', 'specular_color', 'specular_intensity',
              'specular_rolloff', 'transparency_color', 'type'],
 'AlShell': ['assign_shader', 'first_shader', 'get_layered_shader', 'get_switch_shader', 'layer_shader',
             'next_shader', 'reverse_uv', 'shell_node', 'type'],
 'AlShellNode': ['add_joint', 'add_sibling_node', 'affected_transformation_matrix', 'bounding_box', 'comment',
                 'copy_object', 'copy_transform', 'create_symmetric_geometry', 'delete_object', 'diag_color',
                 'do_updates', 'get_surface_orientation', 'global_transformation_matrix',
                 'inverse_global_transformation_matrix', 'is_a_construction_plane', 'is_ancestor_an_instance',
                 'is_display_mode_set', 'is_instanceable', 'is_instanced', 'layer', 'local_rotate_by',
                 'local_rotation_angles', 'local_rotation_axes', 'local_transformation_matrix',
                 'local_translate_by', 'name', 'next_node', 'parent_node', 'prev_node', 'remove_blind_data',
                 'remove_comment', 'remove_joint', 'reset_diag_color', 'rotate_pivot', 'rotation', 'scale',
                 'scale_pivot', 'search_across', 'search_below', 'send_geometry_modified_message',
                 'set_blind_data', 'set_comment', 'set_display_mode', 'set_layer',
                 'set_local_rotation_angles', 'set_local_rotation_axes', 'set_rotate_pivot', 'set_rotation',
                 'set_scale', 'set_scale_pivot', 'set_surface_orientation', 'set_translation',
                 'set_world_translation', 'shell', 'translation', 'type', 'update_draw_info', 'version'],
 'AlSubdiv': ['assign_layered_shader', 'assign_shader', 'assign_shader_to_face', 'assign_switch_shader',
              'bounding_box', 'create', 'create_from_face_topology', 'create_subdiv_per_component',
              'delete_object', 'edges', 'faces', 'first_edge', 'first_face', 'first_vertex',
              'is_display_mode_set', 'is_edge_creased', 'layer_shader', 'layer_shader_on_face',
              'limit_surface', 'limit_surface_count', 'limit_surfaces', 'number_of_creased_edges',
              'number_of_edges', 'number_of_face_vertex_indices', 'number_of_faces', 'number_of_vertices',
              'read_creased_edges', 'read_face_vertex_counts', 'read_face_vertex_indices', 'read_faces',
              'read_vertices', 'set_display_mode', 'set_position', 'subdiv_node', 'transform', 'type',
              'vertices', 'world_position'],
 'AlSubdivNode': ['add_child_node', 'add_children', 'add_joint', 'add_sibling_node',
                  'affected_transformation_matrix', 'apply_iterator_to_children', 'bounding_box',
                  'child_node', 'comment', 'copy_object', 'copy_transform', 'create',
                  'create_symmetric_geometry', 'delete_object', 'diag_color', 'do_updates',
                  'get_surface_orientation', 'global_transformation_matrix',
                  'inverse_global_transformation_matrix', 'is_a_construction_plane',
                  'is_ancestor_an_instance', 'is_display_mode_set', 'is_instance_node', 'is_instanceable',
                  'is_instanced', 'layer', 'local_rotate_by', 'local_rotation_angles', 'local_rotation_axes',
                  'local_transformation_matrix', 'local_translate_by', 'name', 'next_instance', 'next_node',
                  'parent_node', 'prev_instance', 'prev_node', 'remove_blind_data', 'remove_comment',
                  'remove_joint', 'reset_diag_color', 'rotate_pivot', 'rotation', 'scale', 'scale_pivot',
                  'search_across', 'search_below', 'send_geometry_modified_message', 'set_blind_data',
                  'set_comment', 'set_display_mode', 'set_layer', 'set_local_rotation_angles',
                  'set_local_rotation_axes', 'set_rotate_pivot', 'set_rotation', 'set_scale',
                  'set_scale_pivot', 'set_surface_orientation', 'set_translation', 'set_world_translation',
                  'subdiv', 'translation', 'type', 'update_draw_info', 'version'],
 'AlSurface': ['assign_shader', 'assign_switch_shader', 'create', 'create_cone', 'create_cylinder',
               'create_linear_extrusion_surface', 'create_revolved_surface', 'create_sphere', 'create_torus',
               'delete_object', 'first_cv', 'first_shader', 'get_curves_on_surface', 'get_cv_pos',
               'get_layered_shader', 'get_shaders', 'get_switch_shader',
               'is_construction_history_resulting_surface', 'is_display_mode_set', 'is_point_active',
               'is_target_surface', 'iter_cvs_u', 'iter_cvs_v', 'layer_shader', 'name', 'next_shader',
               'real_u_knot_vector', 'real_u_number_of_knots', 'real_v_knot_vector', 'real_v_number_of_knots',
               'set_cv_pos', 'set_display_mode', 'set_real_u_knot_vector', 'set_real_v_knot_vector',
               'set_u_knot_vector', 'set_v_knot_vector', 'surface_node', 'trimmed', 'type', 'u_degree',
               'u_form', 'u_knot_vector', 'u_number_of_cvs', 'u_number_of_knots', 'u_number_of_spans',
               'unpile_end_knots', 'untrim', 'v_degree', 'v_form', 'v_knot_vector', 'v_number_of_cvs',
               'v_number_of_knots', 'v_number_of_spans'],
 'AlSurfaceCV': ['delete_object', 'do_updates', 'multiplicity_in_u', 'multiplicity_in_v', 'name', 'next_in_u',
                 'next_in_v', 'prev_in_u', 'prev_in_v', 'set_multiplicity', 'set_unaffected_position',
                 'set_world_position', 'surface', 'type', 'u_index', 'unaffected_position', 'v_index',
                 'world_position'],
 'AlSurfaceNode': ['add_joint', 'add_sibling_node', 'affected_transformation_matrix', 'bounding_box',
                   'comment', 'copy_object', 'copy_transform', 'create', 'create_symmetric_geometry',
                   'delete_object', 'diag_color', 'do_updates', 'get_surface_orientation',
                   'global_transformation_matrix', 'has_history', 'inverse_global_transformation_matrix',
                   'is_a_construction_plane', 'is_ancestor_an_instance', 'is_display_mode_set',
                   'is_instanceable', 'is_instanced', 'is_isoparm_u_visible', 'is_isoparm_v_visible', 'layer',
                   'local_rotate_by', 'local_rotation_angles', 'local_rotation_axes',
                   'local_transformation_matrix', 'local_translate_by', 'name', 'next_node', 'parent_node',
                   'patch_precision', 'prev_node', 'remove_blind_data', 'remove_comment', 'remove_joint',
                   'reset_diag_color', 'rotate_pivot', 'rotation', 'scale', 'scale_pivot', 'search_across',
                   'search_below', 'send_geometry_modified_message', 'set_blind_data', 'set_comment',
                   'set_display_mode', 'set_isoparm_u_visible', 'set_isoparm_v_visible', 'set_layer',
                   'set_local_rotation_angles', 'set_local_rotation_axes', 'set_patch_precision',
                   'set_rotate_pivot', 'set_rotation', 'set_scale', 'set_scale_pivot',
                   'set_surface_orientation', 'set_translation', 'set_world_translation', 'surface',
                   'translation', 'type', 'update_draw_info', 'version']}
# <<< API_SYMBOLS


# ======================================================================
# 1. 报告：行数/字节预算、按优先级排序、分段
# ======================================================================
def clip_line(text, max_bytes=MAX_LINE_BYTES):
    """把一行截到不超过 max_bytes 个 UTF-8 字节（不切坏多字节字符）。"""
    text = str(text).replace("\r", " ").replace("\n", " ")
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[: max_bytes - 3]
    while cut and (cut[-1] & 0xC0) == 0x80:
        cut = cut[:-1]
    if cut and cut[-1] >= 0xC0:
        cut = cut[:-1]
    return cut.decode("utf-8", "ignore") + "…"


def wrap_line(text, max_bytes=MAX_LINE_BYTES - 6, max_parts=40):
    """把很长的一行在逗号或空格处拆成几行（后续行前面加 "  ~"），不丢内容。"""
    text = str(text).replace("\r", " ").replace("\n", " ")
    out = []
    while len(text.encode("utf-8")) > max_bytes and len(out) < max_parts - 1:
        n = len(clip_line(text, max_bytes)) - 1
        cut = max(text.rfind(",", 0, n), text.rfind(" ", 0, n), text.rfind(";", 0, n))
        if cut < n // 2:
            cut = n - 1
        out.append(text[: cut + 1])
        text = "  ~" + text[cut + 1:]
    out.append(text)
    return out


def _nbytes(line):
    return len(line.encode("utf-8")) + 2          # 报告文件用 CRLF 换行


def paginate(header, body, max_lines=DEFAULT_MAX_LINES, max_bytes=DEFAULT_MAX_BYTES):
    """把报告分成若干段，每段都不超过 max_bytes 字节；max_lines 大于 0 时还限制行数。

    header: 抬头行列表（每段都重复，第一行里的 {part} 会被替换成 "1/3"）。
    body:   [(优先级, 标签, 文本行)]，优先级数字小的排在前面，同级保持原顺序。
    返回:   每段是一个行列表。所有正文行恰好出现一次。
    """
    header = [clip_line(h) for h in header][:8]
    items = sorted(enumerate(body), key=lambda t: (t[1][0], t[0]))
    lines = [(tag, clip_line(text)) for _, (_, tag, text) in items]
    reserve_lines = len(header) + 2
    reserve_bytes = sum(_nbytes(h) for h in header) + 24 + 2 * (MAX_LINE_BYTES + 1)
    room_lines = max_lines - reserve_lines if max_lines and max_lines > 0 else float("inf")
    room_bytes = max_bytes - reserve_bytes
    if room_lines < 1 or room_bytes < MAX_LINE_BYTES:
        raise ValueError("报告预算太小，放不下抬头")
    pages, cur, used = [], [], 0
    for tag, text in lines:
        nb = _nbytes(text)
        if cur and (len(cur) + 1 > room_lines or used + nb > room_bytes):
            pages.append(cur)
            cur, used = [], 0
        cur.append((tag, text))
        used += nb
    pages.append(cur)
    total = len(pages)
    out = []
    for i, page in enumerate(pages):
        part = [h.replace("{part}", "%d/%d" % (i + 1, total)) for h in header]
        part.extend(text for _, text in page)
        if i + 1 < total:
            rest = {}
            for later in pages[i + 1:]:
                for tag, _ in later:
                    rest[tag] = rest.get(tag, 0) + 1
            what = " ".join("%s:%d行" % (k, v) for k, v in rest.items())
            part.append(clip_line("-- 第 %d/%d 段到此为止。未显示: %s" % (i + 1, total, what)))
            part.append(clip_line("-- 需要更多内容时把 probe_report_part%d.txt 贴回（或运行 --part %d）" % (i + 2, i + 2)))
        else:
            part.append("-- 第 %d/%d 段，报告结束 --" % (i + 1, total))
        out.append(part)
    return out


def short_tb(exc, limit=5):
    """异常堆栈只保留最内层 limit 帧，压缩成几行。"""
    frames = traceback.extract_tb(exc.__traceback__)[-limit:]
    lines = ["%s:%d %s" % (os.path.basename(f.filename), f.lineno, f.name) for f in frames]
    msg = "%s: %s" % (type(exc).__name__, exc)
    return [msg[:300]] + ["  @ " + " < ".join(reversed(lines))]


class Check(object):
    """一项检查的结论。status: PASS / WARN / FAIL / SKIP。"""

    def __init__(self, cid):
        self.cid = cid
        self.status = "SKIP"
        self.summary = "未运行"
        self.facts = []      # 结论数据（探针的主要产出）
        self.details = []    # FAIL / WARN 的细节

    def set(self, status, summary):
        self.status, self.summary = status, summary
        return self

    def worse(self, status):
        order = ["SKIP", "PASS", "WARN", "FAIL"]
        if order.index(status) > order.index(self.status):
            self.status = status

    def fact(self, text):
        self.facts.append(str(text))

    def detail(self, text):
        if isinstance(text, (list, tuple)):
            self.details.extend(str(t) for t in text)
        else:
            self.details.append(str(text))


def build_body(checks, vred_lines, facts_cap=40, detail_cap=30):
    """把各项检查排成 [(优先级, 标签, 行)]。"""
    body = []
    body.append((0, "汇总", "[汇总] PASS=通过 WARN=有疑点 FAIL=失败 SKIP=未运行"))
    for c in checks:
        body.append((0, "汇总", "%s %-4s %s | %s" % (c.cid, c.status, CHECK_TITLES[c.cid], c.summary)))
    for line in vred_lines:
        body.append((1, "P12清单", line))
    for c in checks:
        if c.status in ("FAIL", "WARN") and c.details:
            body.append((2, c.cid + "细节", "[%s %s 细节]" % (c.cid, c.status)))
            for d in c.details[:detail_cap]:
                for w in wrap_line("  " + d):
                    body.append((2, c.cid + "细节", w))
            for d in c.details[detail_cap:]:
                body.append((9, c.cid + "补充", "  %s+ %s" % (c.cid, d)))
    for c in checks:
        if c.facts:
            body.append((3, c.cid + "数据", "[%s %s]" % (c.cid, CHECK_TITLES[c.cid])))
            for f in c.facts[:facts_cap]:
                for w in wrap_line("  " + f):
                    body.append((3, c.cid + "数据", w))
            for f in c.facts[facts_cap:]:
                for w in wrap_line("  %s+ %s" % (c.cid, f)):
                    body.append((9, c.cid + "补充", w))
    return body


def fmt(x, sig=6):
    """数值保留 6 位有效数字。"""
    if isinstance(x, bool) or x is None:
        return str(x)
    if isinstance(x, int):
        return str(x)
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return str(x)
        return "%.*g" % (sig, x)
    return str(x)


# ======================================================================
# 2. 纯 Python NURBS（de Boor），不依赖任何第三方库
# ======================================================================
def find_span(n, p, u, U):
    """n = 控制点数 - 1。返回 u 所在的节点区间下标。"""
    if u >= U[n + 1]:
        return n
    if u <= U[p]:
        return p
    lo, hi = p, n + 1
    mid = (lo + hi) // 2
    while u < U[mid] or u >= U[mid + 1]:
        if u < U[mid]:
            hi = mid
        else:
            lo = mid
        mid = (lo + hi) // 2
    return mid


def basis_funs(i, u, p, U):
    N = [0.0] * (p + 1)
    left = [0.0] * (p + 1)
    right = [0.0] * (p + 1)
    N[0] = 1.0
    for j in range(1, p + 1):
        left[j] = u - U[i + 1 - j]
        right[j] = U[i + j] - u
        saved = 0.0
        for r in range(j):
            den = right[r + 1] + left[j - r]
            t = N[r] / den if den != 0.0 else 0.0
            N[r] = saved + right[r + 1] * t
            saved = left[j - r] * t
        N[j] = saved
    return N


def surf_point(pu, pv, U, V, P, u, v, premult):
    """有理 B 样条曲面求值。P[iu][iv] = (x, y, z, w)。
    premult=True 表示 x/y/z 已经乘过 w（齐次坐标）。"""
    nu, nv = len(P) - 1, len(P[0]) - 1
    su = find_span(nu, pu, u, U)
    sv = find_span(nv, pv, v, V)
    Nu = basis_funs(su, u, pu, U)
    Nv = basis_funs(sv, v, pv, V)
    x = y = z = w = 0.0
    for a in range(pu + 1):
        row = P[su - pu + a]
        for b in range(pv + 1):
            c = row[sv - pv + b]
            f = Nu[a] * Nv[b]
            if premult:
                x += f * c[0]; y += f * c[1]; z += f * c[2]
            else:
                x += f * c[0] * c[3]; y += f * c[1] * c[3]; z += f * c[2] * c[3]
            w += f * c[3]
    if w == 0.0:
        raise ZeroDivisionError("权重和为 0")
    return (x / w, y / w, z / w)


def curve_point2(p, U, P, t, premult=False):
    """有理 B 样条曲线求值（UV 平面）。P[i] = (u, v, w)。"""
    n = len(P) - 1
    s = find_span(n, p, t, U)
    N = basis_funs(s, t, p, U)
    x = y = w = 0.0
    for a in range(p + 1):
        c = P[s - p + a]
        f = N[a]
        if premult:
            x += f * c[0]; y += f * c[1]
        else:
            x += f * c[0] * c[2]; y += f * c[1] * c[2]
        w += f * c[2]
    return (x / w, y / w)


def fit_knots(K, need, mode):
    """把 Alias 返回的节点向量补成标准长度 need。
    mode: 'clamp' 两端各重复端点值；'periodic' 按周期间距向外延伸。
    长度已经相等时原样返回；补不成（差值不是非负偶数）时返回 None。"""
    m = need - len(K)
    if m == 0:
        return list(K)
    if m < 0 or m % 2 or len(K) < 2:
        return None
    h = m // 2
    if mode == "clamp":
        return [K[0]] * h + list(K) + [K[-1]] * h
    left, right = [], []
    a, b = K[0], K[-1]
    for i in range(h):
        a -= K[-1 - i] - K[-2 - i]
        b += K[i + 1] - K[i]
        left.append(a)
        right.append(b)
    return list(reversed(left)) + list(K) + right


def conv_candidates(nu, nv, pu, pv, Ku, Kv):
    """列出所有长度上说得通的约定组合。cv 模式 wrap = 末尾补上开头的 p 个控制点。"""
    out = []
    for cu in ("asis", "wrap"):
        for cv in ("asis", "wrap"):
            for ku in ("clamp", "periodic"):
                for kv in ("clamp", "periodic"):
                    n_u = nu + (pu if cu == "wrap" else 0)
                    n_v = nv + (pv if cv == "wrap" else 0)
                    U = fit_knots(Ku, n_u + pu + 1, ku)
                    V = fit_knots(Kv, n_v + pv + 1, kv)
                    if U is None or V is None:
                        continue
                    # 只补 1 个端点节点时补什么值都不影响定义域内的求值，两种补法等价，只留一种
                    if n_u + pu + 1 - len(Ku) <= 2 and ku == "periodic":
                        continue
                    if n_v + pv + 1 - len(Kv) <= 2 and kv == "periodic":
                        continue
                    for pm in (False, True):
                        out.append({"cu": cu, "cv": cv, "ku": ku, "kv": kv, "pm": pm, "U": U, "V": V})
    return out


def conv_grid(grid, cand, pu, pv):
    P = [list(r) for r in grid]
    if cand["cu"] == "wrap":
        P = P + P[:pu]
    if cand["cv"] == "wrap":
        P = [r + r[:pv] for r in P]
    return P


def conv_name(c):
    return "U(cv=%s,k=%s%+d) V(cv=%s,k=%s%+d) %s" % (
        c["cu"], c["ku"], c.get("du", 0), c["cv"], c["kv"], c.get("dv", 0),
        "xyz已乘w" if c["pm"] else "xyz未乘w")


def domain(U, p):
    return U[p], U[len(U) - p - 1]


def sample_params(lo, hi, n):
    return [lo + (hi - lo) * (i + 0.5) / n for i in range(n)]


def judge_convention(sd, measure, samples=6):
    """对一张读回来的曲面尝试各种约定。measure(point)->float 是解析形状的
    “应为常数”的量（例如到球心的距离）。返回按离散度从小到大排序的结果列表。"""
    res = []
    for c in conv_candidates(sd["nu"], sd["nv"], sd["pu"], sd["pv"], sd["ku"], sd["kv"]):
        c["du"] = len(sd["ku"]) - (sd["nu"] + sd["pu"] + 1)
        c["dv"] = len(sd["kv"]) - (sd["nv"] + sd["pv"] + 1)
        try:
            P = conv_grid(sd["grid"], c, sd["pu"], sd["pv"])
            u0, u1 = domain(c["U"], sd["pu"])
            v0, v1 = domain(c["V"], sd["pv"])
            vals = [measure(surf_point(sd["pu"], sd["pv"], c["U"], c["V"], P, u, v, c["pm"]))
                    for u in sample_params(u0, u1, samples) for v in sample_params(v0, v1, samples)]
            mean = sum(vals) / len(vals)
            spread = (max(vals) - min(vals)) / abs(mean) if mean else float("inf")
            res.append({"name": conv_name(c), "spread": spread, "mean": mean, "cand": c})
        except Exception as e:  # 某个组合算不了不影响其它组合
            res.append({"name": conv_name(c), "spread": float("inf"), "mean": 0.0, "err": str(e)[:80], "cand": c})
    res.sort(key=lambda r: r["spread"])
    return res


def even_odd_inside(u, v, segs):
    """射线法：点 (u, v) 是否在线段集合围成的区域内（奇偶规则，孔自动扣除）。"""
    inside = False
    for (x1, y1, x2, y2) in segs:
        if (y1 > v) != (y2 > v):
            xi = x1 + (v - y1) * (x2 - x1) / (y2 - y1)
            if xi > u:
                inside = not inside
    return inside


def seg_min_dist(u, v, segs):
    best = float("inf")
    for (x1, y1, x2, y2) in segs:
        dx, dy = x2 - x1, y2 - y1
        L = dx * dx + dy * dy
        t = 0.0 if L == 0 else max(0.0, min(1.0, ((u - x1) * dx + (v - y1) * dy) / L))
        d = math.hypot(u - (x1 + t * dx), v - (y1 + t * dy))
        if d < best:
            best = d
    return best


# ======================================================================
# 3. 系统信息、查找并加载 alias_api_om
# ======================================================================
def build_info():
    try:
        import amd_probe_buildinfo as bi  # 由 build-windows.yml 在打包前生成
        return {"commit": bi.GIT_COMMIT, "built": bi.BUILD_TIME}
    except ImportError:
        return {"commit": "dev(未打包)", "built": "-"}


def total_ram_gb():
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = MS()
            ms.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            return ms.ullTotalPhys / 2.0 ** 30
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2.0 ** 30
    except Exception:
        return 0.0


def peak_mem_mb():
    """本进程的峰值内存（MB）。"""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return max(pmc.PeakWorkingSetSize, pmc.PeakPagefileUsage) / 2.0 ** 20
            return 0.0
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / 2.0 ** 20 if sys.platform == "darwin" else r / 1024.0
    except Exception:
        return 0.0


def find_alias(root):
    """在 Autodesk 安装目录下找 alias_api_om*.pyd 和相关目录。"""
    info = {"root": root, "pyds": [], "open_model": [], "stubs": [], "bin_dirs": []}
    if not os.path.isdir(root):
        return info
    base_depth = root.rstrip("\\/").count(os.sep)
    for dp, dn, fn in os.walk(root):
        if dp.count(os.sep) - base_depth > 9:
            dn[:] = []
            continue
        low = [f.lower() for f in fn]
        for f, lf in zip(fn, low):
            if lf.startswith("alias_api_om") and lf.endswith(".pyd"):
                info["pyds"].append(os.path.join(dp, f))
            elif lf == "open_model.py":
                info["open_model"].append(os.path.join(dp, f))
            elif lf == "alias.exe":
                info["bin_dirs"].append(dp)
        if os.path.basename(dp).lower() == "alias_api_om" and "__init__.pyi" in low:
            info["stubs"].append(dp)
    return info


def choose_pyd(pyds):
    tag = "cp%d%d" % sys.version_info[:2]
    for p in pyds:
        if tag in os.path.basename(p).lower():
            return p
    return pyds[0] if pyds else None


def load_alias(args, data):
    """把 .pyd 目录加入 sys.path，调用 os.add_dll_directory，然后导入模块。"""
    if args.fake_module:
        spec = importlib.util.spec_from_file_location("alias_api_om", args.fake_module)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["alias_api_om"] = mod
        spec.loader.exec_module(mod)
        data["pyd"] = "FAKE:" + os.path.basename(args.fake_module)
        data["dll_dirs"] = []
        return mod
    info = find_alias(args.alias_dir or DEFAULT_ROOT)
    data["found"] = {"pyds": info["pyds"][:4], "open_model": info["open_model"][:2],
                     "stubs": info["stubs"][:2], "bin_dirs": info["bin_dirs"][:3]}
    pyd = choose_pyd(info["pyds"])
    if not pyd:
        raise RuntimeError("在 %s 下没有找到 alias_api_om*.pyd（可用 --alias-dir 指定 Alias 安装目录）" % info["root"])
    pyd_dir = os.path.dirname(pyd)
    dll_dirs = [pyd_dir] + [d for d in info["bin_dirs"] if d != pyd_dir]
    added = []
    for d in dll_dirs:
        if os.path.isdir(d):
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(d)
            added.append(d)
    os.environ["PATH"] = os.pathsep.join(added + [os.environ.get("PATH", "")])
    sys.path.insert(0, pyd_dir)
    data["pyd"] = pyd
    data["dll_dirs"] = added
    return importlib.import_module("alias_api_om")


# ======================================================================
# 4. 子进程里用到的 Alias 辅助函数
# ======================================================================
class SkipStep(Exception):
    pass


class Steps(object):
    """每一步独立捕获异常：前一步失败不影响后面的步骤。"""

    def __init__(self, data, args=None):
        self.data = data
        data.setdefault("err", {})
        self.name = None
        self.skip = set(x for x in (getattr(args, "skip_steps", "") or "").split(",") if x)
        self.base = os.path.join(args.out, "child_%s" % args.tag) if args is not None else None

    def gate(self):
        """主进程在某一步崩溃后重跑时，用 --skip-steps 跳过那一步。"""
        if self.name in self.skip:
            raise SkipStep()

    def __call__(self, name):
        self.name = name
        return self

    def __enter__(self):
        if self.base:       # 记下正在执行哪一步：万一 Alias 库内部崩溃，主进程能知道崩在哪
            try:
                with open(self.base + ".step", "w", encoding="utf-8") as f:
                    f.write(self.name)
            except OSError:
                pass
        return self

    def __exit__(self, et, ev, tb):
        if isinstance(ev, SkipStep):
            self.data["err"][self.name] = ["已跳过（上一次运行在这一步崩溃）"]
            return True
        if ev is not None and isinstance(ev, Exception):
            self.data["err"][self.name] = short_tb(ev)
        if self.base:
            try:
                with open(self.base + ".partial", "w", encoding="utf-8") as f:
                    json.dump({k: v for k, v in self.data.items() if not k.startswith("_")}, f, ensure_ascii=False)
            except (OSError, TypeError, ValueError):
                pass
        return ev is None or isinstance(ev, Exception)


def ename(x):
    """枚举值转成名字；不是枚举就原样转字符串。"""
    n = getattr(x, "name", None)
    return n if isinstance(n, str) else str(x)


def sname(A, st):
    try:
        return A.AlStatusCode(st).name
    except Exception:
        return str(st)


def ok(A, st):
    return st == A.AlStatusCode.Success


def mk(A, cls_name, vals, fields, log):
    """构造数值对象。文档没写构造参数，所以两种写法都试，并记录哪种可行。"""
    cls = getattr(A, cls_name)
    try:
        obj = cls(*vals)
        log[cls_name] = "%s(%s)" % (cls_name, ",".join(fields))
        return obj
    except TypeError:
        obj = cls()
        for f, v in zip(fields, vals):
            setattr(obj, f, v)
        log[cls_name] = "%s()+逐个属性赋值" % cls_name
        return obj


def mat_rows(A, node, which="global"):
    fn = node.global_transformation_matrix if which == "global" else node.local_transformation_matrix
    st, m = fn()
    rows = m.to_list() if hasattr(m, "to_list") else [list(r) for r in m]
    return [[float(v) for v in r] for r in rows]


def xform_row(p, M):
    """行向量约定: p_world = p_local * M。"""
    return tuple(p[0] * M[0][i] + p[1] * M[1][i] + p[2] * M[2][i] + M[3][i] for i in range(3))


def xform_col(p, M):
    return tuple(M[i][0] * p[0] + M[i][1] * p[1] + M[i][2] * p[2] + M[i][3] for i in range(3))


def dist3(a, b):
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3)))


def read_surface(A, surf, by_index=True):
    """读出一张曲面的全部数据。by_index=True 用 u_index/v_index 定位控制点
    （稳妥），False 按遍历顺序定位（快，用于大批量）。"""
    d = {"pu": surf.u_degree(), "pv": surf.v_degree(),
         "fu": ename(surf.u_form()), "fv": ename(surf.v_form()),
         "nu": surf.u_number_of_cvs(), "nv": surf.v_number_of_cvs(),
         "ku": [float(k) for k in surf.real_u_knot_vector()],
         "kv": [float(k) for k in surf.real_v_knot_vector()]}
    cells, count = {}, 0
    for cv in surf.iter_cvs_u():          # 文档: v 外层、u 内层
        st, cp = cv.unaffected_position()
        if by_index:
            key = (cv.u_index(), cv.v_index())
        else:
            key = (count % d["nu"], count // d["nu"]) if d["nu"] else (count, 0)
        cells[key] = (float(cp.x), float(cp.y), float(cp.z), float(cp.w))
        count += 1
    d["n_iter"] = count
    gu = 1 + max(k[0] for k in cells) if cells else 0
    gv = 1 + max(k[1] for k in cells) if cells else 0
    d["gu"], d["gv"] = gu, gv
    d["complete"] = (len(cells) == gu * gv and count == gu * gv)
    d["grid"] = [[cells.get((i, j), (0.0, 0.0, 0.0, 1.0)) for j in range(gv)] for i in range(gu)]
    if gu and gv:      # 实际遍历到的网格尺寸才是后面求值要用的控制点数
        d["nu_api"], d["nv_api"] = d["nu"], d["nv"]
        d["nu"], d["nv"] = gu, gv
    return d


def surf_floats(d):
    xs = list(d["ku"]) + list(d["kv"])
    for row in d["grid"]:
        for c in row:
            xs.extend(c)
    return xs


def digest_surface(d):
    h = hashlib.sha1()
    h.update(("%d,%d,%s,%s,%d,%d|" % (d["pu"], d["pv"], d["fu"], d["fv"], d["gu"], d["gv"])).encode())
    xs = surf_floats(d)
    h.update(struct.pack("<%dd" % len(xs), *xs))
    return h.hexdigest()[:16], xs


def read_trim_curves(A, surf, stats):
    """读出参与裁剪的面上线（UV 空间 NURBS）。"""
    curves = []
    for cos in surf.get_curves_on_surface():
        stats["cos_total"] = stats.get("cos_total", 0) + 1
        if not cos.in_trim():
            continue
        stats["cos_trim"] = stats.get("cos_trim", 0) + 1
        p = cos.degree()
        n = cos.number_of_control_points()
        cps = []
        for i in range(n):
            st, cp = cos.control_point(i)
            cps.append((float(cp.u), float(cp.v), float(cp.w)))
        nk_real, nk = cos.real_number_of_knots(), cos.number_of_knots()
        try:
            knots = [float(cos.knot_value(i)) for i in range(nk_real)]
            how = "real"
        except Exception:
            knots = [float(cos.knot_value(i)) for i in range(nk)]
            how = "short"
        key = "cos_knots_%s_d%+d" % (how, len(knots) - (n + p + 1))
        stats[key] = stats.get(key, 0) + 1
        curves.append({"p": p, "cps": cps, "knots": knots, "form": ename(cos.form())})
    return curves


def trim_segments(curves, mode="clamp", premult=False, per_span=8):
    """把裁剪曲线离散成 UV 线段。任何一条曲线处理不了就抛异常。"""
    segs = []
    for c in curves:
        p, cps = c["p"], c["cps"]
        U = fit_knots(c["knots"], len(cps) + p + 1, mode)
        if U is None:
            cps = cps + cps[:p]
            U = fit_knots(c["knots"], len(cps) + p + 1, mode)
        if U is None:
            raise ValueError("节点数 %d 与控制点数 %d、阶数 %d 对不上" % (len(c["knots"]), len(c["cps"]), p))
        t0, t1 = domain(U, p)
        spans = max(1, len(set(U)) - 1)
        n = spans * per_span
        pts = [curve_point2(p, U, cps, t0 + (t1 - t0) * i / n, premult) for i in range(n + 1)]
        for a, b in zip(pts[:-1], pts[1:]):
            segs.append((a[0], a[1], b[0], b[1]))
    return segs


def classify(A, node):
    """判断节点种类，并返回可以取几何的对象。用 type() 判断类型，as_*_ptr 只做向下转换。"""
    T = A.AlObjectType
    t = node.type()
    tn = ename(t)
    if t == T.SurfaceNodeType:
        sn = node if hasattr(node, "surface") else node.as_surface_node_ptr()
        return "surface", tn, sn
    if t == T.ShellNodeType:
        sn = node if hasattr(node, "shell") else node.as_shell_node_ptr()
        return "shell", tn, sn
    if t == T.FaceNodeType:
        return "face", tn, node
    if t == T.CurveNodeType:
        return "curve", tn, node
    if t == T.MeshNodeType:
        return "mesh", tn, node
    try:                      # 文档里没有细分节点类型，所以对其余节点都尝试转换成细分曲面
        sd = node.as_subdiv_ptr()
    except Exception:
        sd = None
    if sd is not None:
        return "subdiv", tn, sd
    if t == T.GroupNodeType:
        g = node if hasattr(node, "child_node") else node.as_group_node_ptr()
        return "group", tn, g
    return "other", tn, node


def walk_scene(A):
    """深度优先遍历。产出 (node, key, names, kind, type_name, geom)。
    key 是从根开始的兄弟序号路径（NodeKey）。细分节点当作叶子，不向下展开。"""
    frames = [[A.first_dag_node(), 0, (), ()]]
    while frames:
        fr = frames[-1]
        node = fr[0]
        if node is None:
            frames.pop()
            continue
        key = fr[2] + (fr[1],)
        names = fr[3] + (str(node.name),)
        kind, tn, geom = classify(A, node)
        nxt = node.next_node()
        fr[0] = nxt
        fr[1] += 1
        if kind == "group":
            child = geom.child_node()
            if child is not None:
                frames.append([child, 0, key, names])
        yield node, key, names, kind, tn, geom


def read_subdiv(A, sd):
    d = {"nv": sd.number_of_vertices(), "nf": sd.number_of_faces(), "nc": sd.number_of_creased_edges()}
    d["verts"] = [float(x) for x in sd.read_vertices()]
    d["counts"] = [int(x) for x in sd.read_face_vertex_counts()]
    d["idx"] = [int(x) for x in sd.read_face_vertex_indices()]
    d["creases"] = [(int(c.face_id), int(c.element_id), float(c.crease_weight)) for c in sd.read_creased_edges()]
    return d


def digest_subdiv(d):
    h = hashlib.sha1()
    h.update(struct.pack("<%dd" % len(d["verts"]), *d["verts"]))
    h.update(struct.pack("<%di" % len(d["counts"]), *d["counts"]))
    h.update(struct.pack("<%di" % len(d["idx"]), *d["idx"]))
    xs = list(d["verts"])
    for f, e, w in d["creases"]:
        h.update(struct.pack("<iid", f, e, w))
        xs.append(w)
    return h.hexdigest()[:16], xs


def node_digest(A, kind, geom):
    """叶子几何的摘要。壳、平面、曲线、网格目前没有文档化的取数方法，返回 None。"""
    if kind == "surface":
        return digest_surface(read_surface(A, geom.surface(), by_index=False))
    if kind == "subdiv":
        return digest_subdiv(read_subdiv(A, geom))
    return None, None


def percentile(xs, q):
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]


# ======================================================================
# 5. 子进程任务
# ======================================================================
def parse_doc_sigs(doc, name):
    """从 pybind11 的 docstring 里解析出各个重载的参数名列表。"""
    sigs = []
    for line in (doc or "").splitlines():
        m = re.match(r"^\s*(?:\d+\.\s*)?%s\((.*)\)\s*(?:->.*)?$" % re.escape(name), line)
        if not m:
            continue
        inner = m.group(1)
        if inner.strip() == "*args, **kwargs":
            continue
        parts, depth, cur = [], 0, ""
        for ch in inner:
            if ch in "[(":
                depth += 1
            elif ch in "])":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        if cur.strip():
            parts.append(cur)
        names = [p.split(":")[0].split("=")[0].strip() for p in parts]
        sigs.append(tuple(n for n in names if n and n != "self"))
    return sigs


def task_env(args, data):
    """P01：环境与接口。不需要许可证。"""
    S = Steps(data, args)
    data["python"] = "%s %s %s" % (platform.python_implementation(), platform.python_version(), platform.architecture()[0])
    data["frozen"] = bool(getattr(sys, "frozen", False))
    A = load_alias(args, data)
    data["import_ok"] = True
    data["module_file"] = str(getattr(A, "__file__", "?"))
    with S("version"):
        S.gate()
        data["mod_attrs"] = {n: str(getattr(A, n))[:60] for n in dir(A)
                             if "version" in n.lower() and not callable(getattr(A, n))}
    with S("symbols"):
        S.gate()
        miss = {"必需": [], "可选": [], "探测": []}
        present_probe, sig_diff, name_diff = [], [], 0
        for sym, level, variants in API_SYMBOLS:
            owner, _, member = sym.rpartition(".")
            if owner and not hasattr(A, owner):
                miss[level].append(sym + "(类缺失)")
                continue
            target = getattr(A, owner) if owner else A
            if not hasattr(target, member):
                miss[level].append(sym)
                continue
            if level == "探测":
                present_probe.append(sym)
            obj = getattr(target, member)
            want = [tuple(v) for v in (variants or [])]
            if not want or not callable(obj) or isinstance(obj, type):
                continue
            live = parse_doc_sigs(getattr(obj, "__doc__", ""), member)
            if not live:
                continue
            live_n = set(len(s) for s in live)
            if not any(len(w) in live_n for w in want):
                sig_diff.append("%s 文档%s 实际%s" % (sym, "/".join("(%s)" % ",".join(w) for w in want),
                                                  "/".join("(%s)" % ",".join(s) for s in live)))
            elif not any(w in live for w in want):
                name_diff += 1
        data["miss"] = miss
        data["present_probe"] = present_probe
        data["sig_diff"] = sig_diff
        data["name_diff"] = name_diff
        data["n_symbols"] = len(API_SYMBOLS)
    with S("discover"):
        S.gate()
        pub = [n for n in dir(A) if not n.startswith("_")]
        funcs = [n for n in pub if callable(getattr(A, n)) and not isinstance(getattr(A, n), type)]
        classes = [n for n in pub if isinstance(getattr(A, n), type)]
        data["n_funcs"], data["n_classes"] = len(funcs), len(classes)
        data["extra_funcs"] = sorted(set(funcs) - set(DOC_MODULE_FUNCTIONS))
        data["extra_classes"] = sorted(set(classes) - set(DOC_CLASSES))
        data["absent_funcs"] = sorted(set(DOC_MODULE_FUNCTIONS) - set(pub))
        data["absent_classes"] = sorted(set(DOC_CLASSES) - set(pub))
        extra_members = {}
        for cname, doc_members in DOC_MEMBERS.items():
            if not hasattr(A, cname):
                continue
            live = [n for n in dir(getattr(A, cname)) if not n.startswith("_")]
            ex = sorted(n for n in set(live) - set(doc_members)
                        if not (n.startswith("as_") and n.endswith("_ptr")))
            extra_members[cname] = ex
        data["extra_members"] = extra_members
        pat = re.compile(r"trim|region|boundar|persist|stitch|eval|area|licen|histor|symmetr|mirror|world_pos|cvs_", re.I)
        hits = []
        for cname in classes:
            if cname in DOC_MEMBERS:
                continue
            for n in dir(getattr(A, cname)):
                if not n.startswith("_") and pat.search(n) and len(hits) < 400:
                    hits.append("%s.%s" % (cname, n))
        data["keyword_hits"] = hits
        data["keyword_classes"] = [c for c in classes if re.search(r"trim|persist|region|boundar", c, re.I)]
    with S("enums"):
        S.gate()
        en = {}
        for ename_ in ("Type", "AlDisplayModeType", "AlCurveFormType", "LinearUnit", "AlFileType"):
            if hasattr(A, ename_):
                en[ename_] = [n for n in dir(getattr(A, ename_)) if not n.startswith("_") and n[:1].isupper()][:40]
        data["enums"] = en
        data["node_types"] = [n for n in dir(A.AlObjectType) if "Node" in n or "Subdiv" in n or "Trim" in n]
    with S("license_doc"):
        S.gate()
        data["lic_doc"] = (getattr(A.set_license_information, "__doc__", "") or "").strip().splitlines()[:3]
    with S("open_model"):
        S.gate()
        cands, shown = [], []
        for path in data.get("found", {}).get("open_model", []):
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            for ln in text.splitlines():
                if "set_license_information" in ln or re.search(r"product_?(key|version)\s*=", ln, re.I):
                    shown.append(ln.strip()[:150])
            keys = re.findall(r"[\"']([0-9A-Z]{3}[A-Z]\d)[\"']", text)
            vers = re.findall(r"[\"'](\d{4}\.\d[\w.]*)[\"']", text)
            for k in keys[:2]:
                for v in vers[:2]:
                    cands.append([k, v])
        data["open_model_lines"] = shown[:4]
        data["lic_candidates"] = cands


def init_alias(args, data):
    A = load_alias(args, data)
    extra = [x for x in (args.lic_extra or "").split(",") if x]
    r = A.set_license_information(args.product_key, args.product_version, *extra)
    data["set_license_ret"] = str(r)
    st = A.initialize_universe()
    data["init_status"] = sname(A, st)
    data["init_ok"] = bool(ok(A, st))
    if not data["init_ok"]:
        raise RuntimeError("initialize_universe 返回 %s" % data["init_status"])
    return A


def task_lic(args, data):
    """P02：用一组许可证参数初始化。"""
    t0 = time.time()
    init_alias(args, data)
    data["sec"] = time.time() - t0


def make_sphere(A, log, R, center=(0.0, 0.0, 0.0)):
    surf = A.AlSurface()
    st = surf.create_sphere(mk(A, "Vec3", center, ("x", "y", "z"), log), R)
    if not ok(A, st):
        raise RuntimeError("create_sphere 返回 %s" % sname(A, st))
    node = A.AlSurfaceNode()
    st = node.create(surf)
    if not ok(A, st):
        raise RuntimeError("AlSurfaceNode.create 返回 %s" % sname(A, st))
    return node, node.surface()


def best_line(tag, res, R):
    if not res:
        return "%s: 没有长度上说得通的约定组合" % tag
    b = res[0]
    second = res[1]["spread"] if len(res) > 1 else float("inf")
    return "%s: 最优约定=%s 离散=%s 实测/给定=%s 次优离散=%s" % (
        tag, b["name"], fmt(b["spread"], 3), fmt(b["mean"] / R), fmt(second, 3))


def task_synth(args, data):
    """P03 P13 P14 P15 以及 P08/P09/P11 的合成数据部分。"""
    S = Steps(data, args)
    A = init_alias(args, data)
    log = data.setdefault("ctor", {})
    out = args.out
    made = {}
    with S("units"):
        S.gate()
        units = {}
        for n in dir(A.Type):
            if n.startswith("_") or not n[:1].isupper():
                continue
            m = getattr(A.Type, n)
            try:
                units[n] = "%s x%s" % (ename(A.linear_units(m)), fmt(A.linear_scale(m)))
            except Exception as e:
                units[n] = "ERR " + str(e)[:40]
        data["units"] = units
    R = 50.0
    with S("sphere"):
        S.gate()
        node, surf = make_sphere(A, log, R)
        node.name = "amd_sphere"
        made["sphere"] = node
        sd = read_surface(A, surf)
        data["sphere_shape"] = "阶数%d/%d form=%s/%s cvs_api=%dx%d 遍历=%d(%dx%d) knots=%d/%d w范围=%s..%s" % (
            sd["pu"], sd["pv"], sd["fu"], sd["fv"], sd.get("nu_api", 0), sd.get("nv_api", 0), sd["n_iter"],
            sd["gu"], sd["gv"], len(sd["ku"]), len(sd["kv"]),
            fmt(min(c[3] for r in sd["grid"] for c in r)), fmt(max(c[3] for r in sd["grid"] for c in r)))
        res = judge_convention(sd, lambda p: math.sqrt(p[0] ** 2 + p[1] ** 2 + p[2] ** 2))
        data["sphere_best"] = best_line("球面R=50", res, R)
        data["sphere_spread"] = res[0]["spread"] if res else None
        data["sphere_ratio"] = res[0]["mean"] / R if res else None
        data["sphere_conv"] = {k: res[0]["cand"][k] for k in ("cu", "cv", "ku", "kv", "pm")} if res else None
        data["_sphere_sd"] = sd
        data["_sphere_cand"] = res[0]["cand"] if res else None
    with S("eval"):
        S.gate()
        sd, c = data.pop("_sphere_sd"), data.pop("_sphere_cand")
        P = conv_grid(sd["grid"], c, sd["pu"], sd["pv"])
        u0, u1 = domain(c["U"], sd["pu"])
        v0, v1 = domain(c["V"], sd["pv"])
        worst = 0.0
        for u in sample_params(u0, u1, 4):
            for v in sample_params(v0, v1, 4):
                mine = surf_point(sd["pu"], sd["pv"], c["U"], c["V"], P, u, v, c["pm"])
                pt = A.surface_eval_point(made["sphere"].surface(), mk(A, "UV", (u, v), ("u", "v"), log))
                worst = max(worst, dist3(mine, (pt.x, pt.y, pt.z)))
        data["eval_diff"] = worst
    data.pop("_sphere_sd", None)
    data.pop("_sphere_cand", None)
    with S("cylinder"):
        S.gate()
        surf = A.AlSurface()
        st = surf.create_cylinder(mk(A, "Vec3", (0.0, 0.0, 0.0), ("x", "y", "z"), log),
                                  mk(A, "Vec3", (0.0, 0.0, 80.0), ("x", "y", "z"), log), 20.0)
        if not ok(A, st):
            raise RuntimeError("create_cylinder 返回 %s" % sname(A, st))
        node = A.AlSurfaceNode()
        node.create(surf)
        node.name = "amd_cylinder"
        made["cylinder"] = node
        sd = read_surface(A, node.surface())
        res = judge_convention(sd, lambda p: math.hypot(p[0], p[1]))
        data["cyl_best"] = best_line("圆柱r=20", res, 20.0)
        data["cyl_spread"] = res[0]["spread"] if res else None
    with S("plain"):
        S.gate()
        # 3x2 阶、4x3 个控制点的有理曲面；标准节点向量；一个权重为 2
        U = [0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0]
        V = [0.0, 0.0, 0.0, 1.0, 1.0, 1.0]
        pts = [[(10.0 * i, 12.0 * j, 3.0 * math.sin(i + 2 * j), 2.0 if (i, j) == (1, 1) else 1.0)
                for j in range(3)] for i in range(4)]
        cps = [[mk(A, "ControlPoint", p, ("x", "y", "z", "w"), log) for p in row] for row in pts]
        surf = A.AlSurface()
        st = surf.create(3, 2, A.AlCurveFormType.Open, A.AlCurveFormType.Open, U, V, 4, 3, cps)
        if not ok(A, st):
            raise RuntimeError("AlSurface.create 返回 %s" % sname(A, st))
        node = A.AlSurfaceNode()
        node.create(surf)
        node.name = "amd_plain"
        made["plain"] = node
        sd = read_surface(A, node.surface())
        got = sd["grid"]
        same = max(abs(got[i][j][k] - pts[i][j][k]) for i in range(4) for j in range(3) for k in range(4)) \
            if sd["gu"] == 4 and sd["gv"] == 3 else None
        c11 = got[1][1] if sd["gu"] > 1 and sd["gv"] > 1 else None
        p3 = node.surface().get_cv_pos(1, 1)
        data["plain"] = "写入w=2的点(10,12,%s) 读回=%s get_cv_pos=%s 整体最大差=%s knots写入%d/%d读回%d/%d %s" % (
            fmt(pts[1][1][2]), "(%s)" % ",".join(fmt(x) for x in c11) if c11 else "?",
            "(%s,%s,%s)" % (fmt(p3.x), fmt(p3.y), fmt(p3.z)), fmt(same), len(U), len(V),
            len(sd["ku"]), len(sd["kv"]), "读回ku=" + ",".join(fmt(k) for k in sd["ku"][:10]))
        data["plain_same"] = same
    with S("transform"):
        S.gate()
        node = made["plain"]
        st = node.set_translation(mk(A, "Vec3", (100.0, 200.0, 300.0), ("x", "y", "z"), log))
        M = mat_rows(A, node, "global")
        cv = None
        for cv in node.surface().iter_cvs_u():
            break
        st1, un = cv.unaffected_position()
        st2, wd = cv.world_position()
        u3, w3 = (un.x, un.y, un.z), (wd.x, wd.y, wd.z)
        data["xform"] = "set_translation(100,200,300)->%s 矩阵第4行=%s 第4列=%s 世界-局部=(%s) 行向量误差=%s 列向量误差=%s" % (
            sname(A, st), ",".join(fmt(x) for x in M[3][:3]), ",".join(fmt(M[i][3]) for i in range(3)),
            ",".join(fmt(w3[i] - u3[i]) for i in range(3)), fmt(dist3(xform_row(u3, M), w3), 3),
            fmt(dist3(xform_col(u3, M), w3), 3))
        data["xform_row_err"] = dist3(xform_row(u3, M), w3)
    with S("scene"):
        S.gate()
        g = A.AlGroupNode()
        st = g.create()
        g.name = "amd_group"
        made["group"] = g
        sts = [sname(A, g.add_child_node(made[k])) for k in ("sphere", "cylinder") if k in made]
        layer = A.create_layer("AMD_L1")
        st_l = made["sphere"].set_layer(layer)
        sh = A.create_shader()
        sh.name = "amd_shader"
        st_s = made["sphere"].surface().assign_shader(sh)
        data["scene"] = "组create=%s add_child=%s 图层set_layer=%s(编号%s) assign_shader=%s" % (
            sname(A, st), "/".join(sts), sname(A, st_l), layer.number, sname(A, st_s))
    with S("diag_color"):
        S.gate()
        made["sphere"].diag_color = (10, 200, 30, 255)
        data["diag_set"] = [int(x) for x in made["sphere"].diag_color]
    with S("subdiv"):
        S.gate()
        verts = [0, 0, 0, 40, 0, 0, 40, 40, 0, 0, 40, 0, 0, 0, 40, 40, 0, 40, 40, 40, 40, 0, 40, 40]
        counts = [4] * 6
        idx = [0, 3, 2, 1, 4, 5, 6, 7, 0, 1, 5, 4, 1, 2, 6, 5, 2, 3, 7, 6, 3, 0, 4, 7]
        sd = A.AlSubdiv()
        st = sd.create_from_face_topology([float(v) for v in verts], counts, idx, [(0, 0, 0.5), (1, 1, 1.0)])
        if not ok(A, st):
            raise RuntimeError("create_from_face_topology 返回 %s" % sname(A, st))
        sn = sd.subdiv_node()
        sn.name = "amd_subdiv"
        made["subdiv"] = sn
        d = read_subdiv(A, sd)
        face = sd.first_face()
        patches = sd.limit_surfaces(face)
        v0 = sd.first_vertex()
        lp, wp = v0.position(), sd.world_position(v0)
        data["subdiv"] = ("节点type()=%s 包装类=%s 顶点%d(写8) 面%d(写6) 折痕%d(写2) 折痕读回=%s "
                          "首面极限曲面=%d片 类型=%s 阶数=%s 顶点0局部=(%s) 世界=(%s) 前3个数=(%s)") % (
            ename(sn.type()), type(sn).__name__, d["nv"], d["nf"], d["nc"], str(d["creases"][:3]),
            len(patches), type(patches[0]).__name__ if patches else "-",
            "%d/%d" % (patches[0].u_degree(), patches[0].v_degree()) if patches else "-",
            ",".join(fmt(x) for x in (lp.x, lp.y, lp.z)), ",".join(fmt(x) for x in (wp.x, wp.y, wp.z)),
            ",".join(fmt(x) for x in d["verts"][:3]))
        data["subdiv_ok"] = (d["nv"] == 8 and d["nf"] == 6 and d["counts"] == counts and d["idx"] == idx)
        data["subdiv_limit"] = len(patches)
    with S("symmetry"):
        S.gate()
        lay = A.create_layer("AMD_SYM")
        node, surf = make_sphere(A, log, 10.0, (200.0, 100.0, 0.0))
        node.name = "amd_sym_sphere"
        made["sym"] = node
        node.set_layer(lay)
        lay.symmetric = True
        n_walk = sum(1 for n, k, names, kind, tn, g in walk_scene(A) if kind in GEOM_KINDS and n.layer().number == lay.number)
        assigned = lay.get_assigned_nodes()
        data["symmetry"] = "对称图层: 遍历到该层几何节点=%d get_assigned_nodes=%d 名称=%s" % (
            n_walk, len(assigned), ",".join(str(n.name) for n in assigned[:4]))
        data["sym_walk"], data["sym_assigned"] = n_walk, len(assigned)
    with S("store"):
        S.gate()
        recs = scan_records(A, data, full_geom=True)
        data["expect_full"] = recs
        f_a = os.path.join(out, "synth_a.wire")
        t0 = time.time()
        st = A.store(f_a)
        data["store_a"] = sname(A, st)
        udir = os.path.join(out, "中文 路径 测试")
        os.makedirs(udir, exist_ok=True)
        f_u = os.path.join(udir, "合成 文件.wire")
        data["store_unicode"] = sname(A, A.store(f_u))
        data["unicode_exists"] = os.path.isfile(f_u)
        data["files"] = {"a": f_a, "unicode": f_u}
    with S("store_sub"):
        S.gate()
        f_s = os.path.join(out, "synth_sub.wire")
        data["store_sub"] = sname(A, A.store(f_s, made["sphere"]))
        data["files"]["sub"] = f_s
    with S("prune"):
        S.gate()
        st1 = made["cylinder"].delete_object()
        st2 = made["plain"].delete_object()
        data["prune_del"] = "%s/%s" % (sname(A, st1), sname(A, st2))
        data["expect_pruned"] = scan_records(A, data, full_geom=True)
        f_p = os.path.join(out, "synth_pruned.wire")
        data["store_pruned"] = sname(A, A.store(f_p))
        data["files"]["pruned"] = f_p


def scan_records(A, data, full_geom=False):
    """把当前场景的几何叶子记成 {名称路径: 记录}，用于另存前后的对比。"""
    recs = {}
    for node, key, names, kind, tn, geom in walk_scene(A):
        if kind not in GEOM_KINDS:
            continue
        r = {"t": kind}
        try:
            r["l"] = int(node.layer().number)
        except Exception as e:
            r["l"] = "ERR"
        try:
            sh = A.node_first_shader(node)
            r["s"] = str(sh.name) if sh is not None else None
        except Exception:
            r["s"] = "ERR"
        try:
            r["c"] = [int(x) for x in node.diag_color]
        except Exception:
            r["c"] = "ERR"
        if full_geom:
            try:
                r["d"], r["x"] = node_digest(A, kind, geom)
            except Exception as e:
                r["d"], r["x"] = "ERR:" + str(e)[:60], None
        recs["/".join(names)] = r
    return recs


def task_scan(args, data):
    """打开一个文件并扫描。小文件模式（合成文件）和真实文件模式共用。"""
    S = Steps(data, args)
    A = init_alias(args, data)
    path = args.file
    data["file_mb"] = os.path.getsize(path) / 2.0 ** 20 if os.path.isfile(path) else -1
    t0 = time.time()
    st = A.retrieve(path)
    data["retrieve_sec"] = time.time() - t0
    data["retrieve"] = sname(A, st)
    data["mem_after_open"] = peak_mem_mb()
    if not ok(A, st):
        raise RuntimeError("retrieve 返回 %s" % data["retrieve"])
    if args.mode == "small":
        with S("records"):
            S.gate()
            data["records"] = scan_records(A, data, full_geom=True)
        return
    rng = random.Random(20261202)
    nodes = []          # (node, key, names, kind, geom)
    with S("walk"):
        S.gate()
        t0 = time.time()
        counts, wrappers, depth = {}, {}, 0
        h = hashlib.sha1()
        for node, key, names, kind, tn, geom in walk_scene(A):
            counts[tn] = counts.get(tn, 0) + 1
            if kind == "subdiv":
                counts["(细分曲面)"] = counts.get("(细分曲面)", 0) + 1
            wn = type(node).__name__
            wrappers[wn] = wrappers.get(wn, 0) + 1
            depth = max(depth, len(key))
            h.update(("%s|%s|%s\n" % (".".join(map(str, key)), names[-1], tn)).encode("utf-8", "replace"))
            nodes.append((node, key, names, kind, geom))
        data["walk_sec"] = time.time() - t0
        data["counts"], data["wrappers"], data["depth"] = counts, wrappers, depth
        data["n_nodes"] = len(nodes)
        data["struct_hash"] = h.hexdigest()[:16]
        kinds = {}
        for n in nodes:
            kinds[n[3]] = kinds.get(n[3], 0) + 1
        data["kinds"] = kinds
    leaves = [n for n in nodes if n[3] in GEOM_KINDS]
    surfaces = [n for n in nodes if n[3] == "surface"]
    with S("attrs"):
        S.gate()
        t0 = time.time()
        hist, inst, lay = [], 0, {}
        for n in leaves:
            if A.has_history(n[0]):
                hist.append(n)
            if n[0].is_instanced():
                inst += 1
            ln = int(n[0].layer().number)
            lay[ln] = lay.get(ln, 0) + 1
        data["attr_sec"] = time.time() - t0
        data["n_history"], data["n_instanced"], data["n_layers_used"] = len(hist), inst, len(lay)
        data["_hist"] = [n[1] for n in hist]
    hist_keys = set(data.pop("_hist", []))
    if args.mode == "real_first":
        with S("p05"):
            S.gate()
            task_p05(A, data, rng, surfaces)
        with S("cv_speed"):
            S.gate()
            task_cv_speed(A, data, surfaces)
        with S("p13"):
            S.gate()
            task_p13(A, data, [n for n in nodes if n[3] == "subdiv"])
        with S("p14"):
            S.gate()
            task_p14(A, data, leaves)
    # 几何摘要抽样：按固定步长在全部曲面/细分叶子里抽，最多 geom_count 个，受时间预算限制
    geo = [n for n in leaves if n[3] in ("surface", "subdiv")]
    stride = max(1, len(geo) // max(1, args.geom_count))
    sample = geo[::stride][: args.geom_count]
    if args.geom_take >= 0:
        sample = sample[: args.geom_take]
    digests = {}
    with S("digest"):
        S.gate()
        t0 = time.time()
        times = []
        side = open(os.path.join(args.out, "geom_%s.jsonl" % args.tag), "w", encoding="utf-8")
        for n in sample:
            t1 = time.time()
            if args.mode == "real_first" and t1 - t0 > args.geom_budget:
                break
            d, xs = node_digest(A, n[3], n[4])
            times.append(time.time() - t1)
            kk = ".".join(map(str, n[1]))
            digests[kk] = d
            side.write(json.dumps({"k": kk, "p": "/".join(n[2]), "d": d, "x": xs}) + "\n")
        side.close()
        data["geom_done"] = len(digests)
        data["geom_stride"] = stride
        data["geom_sec"] = time.time() - t0
        if times:
            data["per_surf_ms"] = [1000 * sum(times) / len(times), 1000 * percentile(times, 0.99), 1000 * max(times)]
            data["est_full_sec"] = sum(times) / len(times) * len(geo)
        data["n_geo"] = len(geo)
    data["digests"] = digests
    data["mem_after_scan"] = peak_mem_mb()
    with S("leafpaths"):
        S.gate()
        paths = {}
        for n in leaves:
            p = "/".join(n[2])
            paths[p] = paths.get(p, 0) + 1
        with open(os.path.join(args.out, "leaves_%s.json" % args.tag), "w", encoding="utf-8") as f:
            json.dump(paths, f)
        data["n_leaves"] = len(leaves)
        data["n_dup_paths"] = sum(v - 1 for v in paths.values() if v > 1)
    if args.mode == "real_first":
        with S("resave"):
            S.gate()
            f = os.path.join(args.out, "real_resave.wire")
            t0 = time.time()
            data["resave"] = sname(A, A.store(f))
            data["resave_sec"] = time.time() - t0
            data["resave_mb"] = os.path.getsize(f) / 2.0 ** 20 if os.path.isfile(f) else -1
        with S("prune"):
            S.gate()
            task_prune(A, data, args, nodes, leaves, set(digests), hist_keys)
    if args.mode == "real_second":
        with S("history"):
            S.gate()
            task_history(A, data, [n for n in leaves if n[1] in hist_keys and n[3] == "surface"][:5])
    data["mem_peak"] = peak_mem_mb()


def task_p05(A, data, rng, surfaces):
    """P05：随机抽 200 张真实曲面复验。只输出统计。"""
    pick = surfaces if len(surfaces) <= 200 else rng.sample(surfaces, 200)
    st = {"n": len(pick), "stable": 0, "complete": 0, "rational": 0, "trimmed": 0, "getcv_same": 0,
          "getcv_divw": 0, "getcv_other": 0, "world_row": 0, "world_col": 0, "world_bad": 0}
    shape, conv_win, eval_err, read_err = {}, {}, [], 0
    trim = {"surf": 0, "pts": 0, "agree": 0, "near": 0, "fail": 0, "low": 0, "mode": {}}
    cos_stats = {}
    log = data.setdefault("ctor", {})
    can_eval = hasattr(A, "surface_eval_point")
    for node, key, names, kind, sn in pick:
        try:
            surf = sn.surface()
            d = read_surface(A, surf)
            d2 = read_surface(A, surf)
        except Exception as e:
            read_err += 1
            data.setdefault("p05_first_err", short_tb(e))
            continue
        st["stable"] += digest_surface(d)[0] == digest_surface(d2)[0]
        st["complete"] += bool(d["complete"])
        g = d["grid"]
        rational = any(abs(c[3] - 1.0) > 1e-12 for r in g for c in r)
        st["rational"] += rational
        for tag, nn, kk, pp, ff in (("u", d.get("nu_api", d["nu"]), d["ku"], d["pu"], d["fu"]),
                                    ("v", d.get("nv_api", d["nv"]), d["kv"], d["pv"], d["fv"])):
            key2 = "%s:knots-(cvs+阶+1)=%+d,遍历-cvs=%+d" % (ff, len(kk) - (nn + pp + 1),
                                                         (d["gu"] if tag == "u" else d["gv"]) - nn)
            shape[key2] = shape.get(key2, 0) + 1
        try:
            p3 = surf.get_cv_pos(d["gu"] - 1, d["gv"] - 1)
            c = g[-1][-1]
            a = (p3.x, p3.y, p3.z)
            if dist3(a, c[:3]) <= 1e-9 * (1 + abs(c[0]) + abs(c[1]) + abs(c[2])):
                st["getcv_same"] += 1
            elif c[3] and dist3(a, tuple(x / c[3] for x in c[:3])) <= 1e-9 * (1 + abs(c[0])):
                st["getcv_divw"] += 1
            else:
                st["getcv_other"] += 1
            M = mat_rows(A, node, "global")
            cv = None
            for cv in surf.iter_cvs_u():
                break
            s1, un = cv.unaffected_position()
            s2, wd = cv.world_position()
            u3, w3 = (un.x, un.y, un.z), (wd.x, wd.y, wd.z)
            tol = 1e-7 * (1 + abs(w3[0]) + abs(w3[1]) + abs(w3[2]))
            if dist3(xform_row(u3, M), w3) <= tol:
                st["world_row"] += 1
            elif dist3(xform_col(u3, M), w3) <= tol:
                st["world_col"] += 1
            else:
                st["world_bad"] += 1
        except Exception as e:
            data.setdefault("p05_cv_err", short_tb(e))
        if can_eval and d["complete"] and len(eval_err) < 60:
            try:
                best, bname = None, "-"
                for c in conv_candidates(d["nu"], d["nv"], d["pu"], d["pv"], d["ku"], d["kv"]):
                    P = conv_grid(g, c, d["pu"], d["pv"])
                    u0, u1 = domain(c["U"], d["pu"])
                    v0, v1 = domain(c["V"], d["pv"])
                    err = 0.0
                    for fu, fv in ((0.31, 0.47), (0.73, 0.12)):
                        u, v = u0 + (u1 - u0) * fu, v0 + (v1 - v0) * fv
                        pt = A.surface_eval_point(surf, mk(A, "UV", (u, v), ("u", "v"), log))
                        err = max(err, dist3(surf_point(d["pu"], d["pv"], c["U"], c["V"], P, u, v, c["pm"]),
                                             (pt.x, pt.y, pt.z)))
                    if best is None or err < best:
                        best = err
                        bname = "%s/%s:cv=%s/%s,k=%s/%s,%s" % (d["fu"], d["fv"], c["cu"], c["cv"], c["ku"], c["kv"],
                                                             "乘w" if c["pm"] else "未乘w")
                    if not rational:
                        pass
                if best is not None:
                    eval_err.append(best)
                    if rational or d["fu"] != "Open" or d["fv"] != "Open":
                        conv_win[bname] = conv_win.get(bname, 0) + 1
            except Exception as e:
                data.setdefault("p05_eval_err", short_tb(e))
        try:
            if surf.trimmed():
                st["trimmed"] += 1
                if trim["surf"] + trim["fail"] < 60:
                    one_trim(A, surf, d, rng, trim, cos_stats)
        except Exception as e:
            trim["fail"] += 1
            data.setdefault("p05_trim_err", short_tb(e))
    data["p05"] = st
    data["p05_read_err"] = read_err
    data["p05_shape"] = shape
    data["p05_conv_win"] = conv_win
    data["p05_eval"] = [len(eval_err), max(eval_err) if eval_err else None, percentile(eval_err, 0.5)]
    data["p05_trim"] = trim
    data["p05_cos"] = cos_stats


def one_trim(A, surf, d, rng, trim, cos_stats):
    curves = read_trim_curves(A, surf, cos_stats)
    if not curves:
        trim["fail"] += 1
        cos_stats["trimmed_but_no_trim_curves"] = cos_stats.get("trimmed_but_no_trim_curves", 0) + 1
        return
    u0, u1 = d["ku"][0], d["ku"][-1]
    v0, v1 = d["kv"][0], d["kv"][-1]
    pts = [(u0 + (u1 - u0) * rng.random(), v0 + (v1 - v0) * rng.random()) for _ in range(40)]
    truth = [bool(surf.is_point_active(u, v)) for u, v in pts]
    eps = 0.01 * math.hypot(u1 - u0, v1 - v0)
    best = None
    for mode in ("clamp", "periodic"):
        for pm in (False, True):
            try:
                segs = trim_segments(curves, mode, pm)
            except Exception:
                continue
            agree = near = 0
            for (u, v), t in zip(pts, truth):
                if even_odd_inside(u, v, segs) == t:
                    agree += 1
                elif seg_min_dist(u, v, segs) < eps:
                    near += 1
            if best is None or agree + near > best[0] + best[1]:
                best = (agree, near, "%s,%s" % (mode, "乘w" if pm else "未乘w"))
            if agree + near == len(pts):
                break
        if best and best[0] + best[1] == len(pts):
            break
    if best is None:
        trim["fail"] += 1
        return
    trim["surf"] += 1
    trim["pts"] += len(pts)
    trim["agree"] += best[0]
    trim["near"] += best[1]
    trim["mode"][best[2]] = trim["mode"].get(best[2], 0) + 1
    if best[0] + best[1] < 0.95 * len(pts):
        trim["low"] += 1


def task_cv_speed(A, data, surfaces):
    """比较几种读控制点方法的速度（每个控制点的微秒数）。"""
    pick = surfaces[:: max(1, len(surfaces) // 30)][:30]
    acc = {"get_cv_pos": [0.0, 0], "iter+unaffected": [0.0, 0], "iter+unaffected+index": [0.0, 0],
           "iter+world": [0.0, 0]}
    batch = None
    for node, key, names, kind, sn in pick:
        surf = sn.surface()
        nu, nv = surf.u_number_of_cvs(), surf.v_number_of_cvs()
        t = time.perf_counter()
        for i in range(nu):
            for j in range(nv):
                surf.get_cv_pos(i, j)
        acc["get_cv_pos"][0] += time.perf_counter() - t
        acc["get_cv_pos"][1] += nu * nv
        for name in ("iter+unaffected", "iter+unaffected+index", "iter+world"):
            t = time.perf_counter()
            n = 0
            for cv in surf.iter_cvs_u():
                if name == "iter+world":
                    cv.world_position()
                else:
                    cv.unaffected_position()
                    if name.endswith("index"):
                        cv.u_index()
                        cv.v_index()
                n += 1
            acc[name][0] += time.perf_counter() - t
            acc[name][1] += n
        if batch is None:
            batch = [m for m in ("cvs_unaffected_position", "cvs_world_position",
                                 "cvs_unaffected_position_incl_multiples") if hasattr(surf, m)]
    data["cv_speed"] = {k: (1e6 * v[0] / v[1] if v[1] else None) for k, v in acc.items()}
    data["cv_batch_methods"] = batch or []


def task_p13(A, data, subdivs):
    out = {"n": len(subdivs), "read_ok": 0, "limit_ok": 0, "verts": 0, "faces": 0, "creases": 0,
           "wmin": None, "wmax": None, "limit_type": {}, "pos": {}}
    t0 = time.time()
    for node, key, names, kind, sd in subdivs[:20]:
        try:
            d = read_subdiv(A, sd)
            out["read_ok"] += 1
            out["verts"] += d["nv"]
            out["faces"] += d["nf"]
            out["creases"] += len(d["creases"])
            for f, e, w in d["creases"]:
                out["wmin"] = w if out["wmin"] is None else min(out["wmin"], w)
                out["wmax"] = w if out["wmax"] is None else max(out["wmax"], w)
            v0 = sd.first_vertex()
            lp, wp = v0.position(), sd.world_position(v0)
            rv = tuple(d["verts"][:3])
            which = "world" if dist3(rv, (wp.x, wp.y, wp.z)) < 1e-9 else \
                ("local" if dist3(rv, (lp.x, lp.y, lp.z)) < 1e-9 else "neither")
            if dist3((lp.x, lp.y, lp.z), (wp.x, wp.y, wp.z)) < 1e-9:
                which = "world=local"
            out["pos"][which] = out["pos"].get(which, 0) + 1
        except Exception as e:
            data.setdefault("p13_read_err", short_tb(e))
            continue
        try:
            patches = sd.limit_surfaces(sd.first_face())
            if patches:
                out["limit_ok"] += 1
                tn = "%s 阶数%d/%d" % (type(patches[0]).__name__, patches[0].u_degree(), patches[0].v_degree())
                out["limit_type"][tn] = out["limit_type"].get(tn, 0) + 1
        except Exception as e:
            data.setdefault("p13_limit_err", short_tb(e))
    out["sec"] = time.time() - t0
    data["p13"] = out


def task_p14(A, data, leaves):
    layers = A.get_layers()
    sym = [l for l in layers if l.symmetric]
    out = {"n_layers": len(layers), "n_sym": len(sym), "rows": []}
    by_layer = {}
    for n in leaves:
        by_layer.setdefault(int(n[0].layer().number), []).append(str(n[0].name))
    extra_total = 0
    for l in sym[:10]:
        num = int(l.number)
        assigned = l.get_assigned_nodes()
        walked = by_layer.get(num, [])
        pool = list(walked)
        extra = []
        for a in assigned:
            nm = str(a.name)
            if nm in pool:
                pool.remove(nm)
            else:
                extra.append(nm)
        extra_total += len(extra)
        out["rows"].append("图层%d 遍历=%d assigned=%d 多出=%d 例=%s" % (num, len(walked), len(assigned),
                                                                len(extra), ",".join(extra[:2])))
    out["extra_total"] = extra_total
    data["p14"] = out


def task_prune(A, data, args, nodes, leaves, digest_keys, hist_keys):
    """P09：删除大部分节点后另存。保留: 每 10 个几何叶子留 1 个 + 抽样过摘要的 + 最多 50 个带历史的。"""
    keep = set()
    for i, n in enumerate(leaves):
        kk = ".".join(map(str, n[1]))
        if i % 10 == 0 or kk in digest_keys:
            keep.add(n[1])
    for k in list(hist_keys)[:50]:
        keep.add(k)
    prefixes = set()
    for k in keep:
        for i in range(1, len(k) + 1):
            prefixes.add(k[:i])
    victims = [n for n in nodes if n[1] not in prefixes and (len(n[1]) == 1 or n[1][:-1] in prefixes)
               and n[3] in GEOM_KINDS + ("group",)]
    fails = {}
    t0 = time.time()
    for n in reversed(victims):
        try:
            st = n[0].delete_object()
            if not ok(A, st):
                fails[sname(A, st)] = fails.get(sname(A, st), 0) + 1
        except Exception as e:
            fails[type(e).__name__] = fails.get(type(e).__name__, 0) + 1
    data["prune_sec"] = time.time() - t0
    expect = {}
    for n in leaves:
        if n[1] in keep:
            p = "/".join(n[2])
            expect[p] = expect.get(p, 0) + 1
    with open(os.path.join(args.out, "prune_expect.json"), "w", encoding="utf-8") as f:
        json.dump({"paths": expect, "digests": {"/".join(n[2]): data["digests"].get(".".join(map(str, n[1])))
                                                 for n in leaves if n[1] in keep},
                   "hist": ["/".join(n[2]) for n in leaves if n[1] in keep and n[1] in hist_keys]}, f)
    data["prune_keep"], data["prune_deleted_top"], data["prune_fail"] = len(keep), len(victims), fails
    f = os.path.join(args.out, "real_pruned.wire")
    t0 = time.time()
    data["prune_store"] = sname(A, A.store(f))
    data["prune_store_sec"] = time.time() - t0
    data["prune_mb"] = os.path.getsize(f) / 2.0 ** 20 if os.path.isfile(f) else -1


def task_history(A, data, picks):
    """P10：对最多 5 个带历史的曲面调用 delete_history，看几何是否变化。"""
    out = {"tried": 0, "still_history": 0, "geom_same": 0, "err": 0}
    for node, key, names, kind, sn in picks:
        try:
            before = node_digest(A, kind, sn)[0]
            A.delete_history(node)
            out["tried"] += 1
            out["still_history"] += bool(A.has_history(node))
            out["geom_same"] += node_digest(A, kind, sn)[0] == before
        except Exception as e:
            out["err"] += 1
            data.setdefault("history_err", short_tb(e))
    data["history"] = out


# ======================================================================
# 5b. 第二轮探针（R2）：裁剪的替代取数办法、细分曲面折痕的换算
# ======================================================================
def _spread(xs, n):
    return xs[:: max(1, len(xs) // n)][:n] if xs else []


def _bump(d, key, n=1):
    d[key] = d.get(key, 0) + n


def _err(d, key, e):
    """同类错误只记第一条的文字，另外计数。"""
    d.setdefault("first_" + key, "%s: %s" % (type(e).__name__, str(e)[:150]))
    _bump(d, "n_" + key)


def _xyz(p):
    return tuple(float(c) for c in p)[:3]


def _uv_range(surf):
    ku = [float(k) for k in surf.real_u_knot_vector()]
    kv = [float(k) for k in surf.real_v_knot_vector()]
    return ku[0], ku[-1], kv[0], kv[-1]


def _tri_area(verts, tris):
    s = 0.0
    for i in range(0, len(tris) - 2, 3):
        a, b, c = (verts[3 * tris[i + k]:3 * tris[i + k] + 3] for k in range(3))
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        s += 0.5 * math.sqrt((uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + (ux * vy - uy * vx) ** 2)
    return s


def _grid_area(A, surf, n=10):
    """用 surface_eval_point 在 n×n 网格上估算未裁剪曲面的面积。"""
    u0, u1, v0, v1 = _uv_range(surf)
    P = [[_xyz(A.surface_eval_point(surf, A.UV(u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n)))
          for j in range(n + 1)] for i in range(n + 1)]
    verts, tris = [], []
    for row in P:
        for p in row:
            verts.extend(p)
    for i in range(n):
        for j in range(n):
            a = i * (n + 1) + j
            tris += [a, a + 1, a + n + 1, a + 1, a + n + 2, a + n + 1]
    return _tri_area(verts, tris)


def r2_ipa(A, out, trimmed, plain, G=24):
    """is_point_active：返回值是什么、多快、重复调用是否一致、裁剪面上有多少点被裁掉。"""
    hist = {"=0": 0, "0-50%": 0, "50-95%": 0, "95-100%": 0, "=100%": 0}
    for node, sn in _spread(trimmed, 150):
        try:
            surf = sn.surface()
            u0, u1, v0, v1 = _uv_range(surf)
            pts = [(u0 + (u1 - u0) * (i + 0.5) / G, v0 + (v1 - v0) * (j + 0.5) / G) for i in range(G) for j in range(G)]
            t = time.perf_counter()
            a = [surf.is_point_active(u, v) for u, v in pts]
            out["sec"] = out.get("sec", 0.0) + time.perf_counter() - t
            b = [surf.is_point_active(u, v) for u, v in pts]
            _bump(out, "calls", len(pts))
            _bump(out, "surf")
            _bump(out, "repeat_diff", sum(1 for x, y in zip(a, b) if x != y))
            for x in a:
                _bump(out.setdefault("values", {}), "%s:%r" % (type(x).__name__, x))
            f = sum(1 for x in a if x) / float(len(a))
            key = "=0" if f == 0 else "=100%" if f == 1 else "0-50%" if f < 0.5 else "50-95%" if f < 0.95 else "95-100%"
            hist[key] += 1
            if out.get("outside_n", 0) < 5:
                _bump(out, "outside_n")
                for tag, (u, v) in (("外侧", (u0 - (u1 - u0), v0 - (v1 - v0))), ("角点", (u0, v0)), ("末端", (u1, v1))):
                    try:
                        _bump(out.setdefault("outside", {}), "%s=%r" % (tag, surf.is_point_active(u, v)))
                    except Exception as e:
                        _bump(out.setdefault("outside", {}), "%s=异常%s" % (tag, type(e).__name__))
        except Exception as e:
            _err(out, "err", e)
    out["hist"] = hist
    for node, sn in _spread(plain, 60):
        try:
            surf = sn.surface()
            u0, u1, v0, v1 = _uv_range(surf)
            for i in range(6):
                for j in range(6):
                    x = surf.is_point_active(u0 + (u1 - u0) * (i + 0.5) / 6, v0 + (v1 - v0) * (j + 0.5) / 6)
                    _bump(out.setdefault("plain_values", {}), "%s:%r" % (type(x).__name__, x))
        except Exception as e:
            _err(out, "plain_err", e)


def r2_cos(A, out, trimmed, rng):
    """面上线：裁剪面上到底有什么线、上一轮为什么还原不出边界。"""
    for node, sn in _spread(trimmed, 300):
        try:
            surf = sn.surface()
            stats = {}
            n_all = len(surf.get_curves_on_surface())
            curves = read_trim_curves(A, surf, stats)
            if n_all == 0:
                _bump(out, "surf_no_cos")
                continue
            if not curves:
                _bump(out, "surf_only_nontrim_cos")
                continue
            _bump(out, "surf_with_trim_cos")
            _bump(out.setdefault("curves_per_surf", {}), str(min(len(curves), 9)))
            ends = []
            for c in curves:
                n, p = len(c["cps"]), c["p"]
                _bump(out.setdefault("shape", {}), "阶%d %s 节点差%+d" % (p, c["form"], len(c["knots"]) - (n + p + 1)))
                ws = [q[2] for q in c["cps"]]
                out["w_min"] = min(out.get("w_min", 1e300), min(ws))
                out["w_max"] = max(out.get("w_max", -1e300), max(ws))
                ends += [c["cps"][0][:2], c["cps"][-1][:2]]
                if len(out.setdefault("dump", [])) < 3:
                    out["dump"].append("p=%d n=%d form=%s knots=%s cps=%s" % (
                        p, n, c["form"], [round(k, 5) for k in c["knots"][:10]],
                        [tuple(round(x, 5) for x in q) for q in c["cps"][:4]]))
            u0, u1, v0, v1 = _uv_range(surf)
            eps = 1e-4 * math.hypot(u1 - u0, v1 - v0)
            loose = 0
            for i, e in enumerate(ends):
                if not any(j != i and math.hypot(e[0] - f[0], e[1] - f[1]) < eps for j, f in enumerate(ends)):
                    loose += 1
            _bump(out.setdefault("loose_ends", {}), "0" if loose == 0 else "1-2" if loose <= 2 else "3+")
            on_edge = sum(1 for e in ends if min(abs(e[0] - u0), abs(e[0] - u1), abs(e[1] - v0), abs(e[1] - v1)) < eps)
            _bump(out, "ends_total", len(ends))
            _bump(out, "ends_on_surface_edge", on_edge)
            segs = None
            for mode in ("clamp", "periodic"):
                for pm in (False, True):
                    try:
                        s2 = trim_segments(curves, mode, pm)
                        _bump(out.setdefault("seg_ok", {}), "%s/%s" % (mode, "乘w" if pm else "未乘w"))
                        if segs is None:
                            segs = s2
                    except Exception as e:
                        _bump(out.setdefault("seg_err", {}), "%s/%s %s: %s" % (
                            mode, "乘w" if pm else "未乘w", type(e).__name__, str(e)[:70]))
            if segs:
                pts = [(u0 + (u1 - u0) * rng.random(), v0 + (v1 - v0) * rng.random()) for _ in range(60)]
                for u, v in pts:
                    t = bool(surf.is_point_active(u, v))
                    ins = even_odd_inside(u, v, segs)
                    _bump(out, "eo_pts")
                    _bump(out, "eo_same" if ins == t else "eo_inverted")
                _bump(out, "eo_surf")
        except Exception as e:
            _err(out, "err", e)


R2_TESS = ("tessellate_chord_height_deviation", "tessellate_chord_height_deviation_fast",
           "tessellate_chord_height_deviation_accurate")


def r2_tess(A, o, trimmed, plain, fn_name):
    """网格化：tessellate_* 在 OpenModel 里能不能用、是否按裁剪后的形状出网格、多快。"""
    picks = [(n, s, True) for n, s in _spread(trimmed, 30)] + [(n, s, False) for n, s in _spread(plain, 10)]
    if True:
        if fn_name == "tessellate_chord_height_deviation":
            fn = A.tessellate_chord_height_deviation
        elif fn_name == "tessellate_chord_height_deviation_fast":
            fn = A.tessellate_chord_height_deviation_fast
        else:
            fn = A.tessellate_chord_height_deviation_accurate
        ratios_t, ratios_p, dist_l, dist_w, uv_d = [], [], [], [], []
        for node, sn, is_trim in picks:
            try:
                surf = sn.surface()
                t = time.perf_counter()
                st, mnode = fn(node, 0.01)
                o["sec"] = o.get("sec", 0.0) + time.perf_counter() - t
                _bump(o, "calls")
                _bump(o.setdefault("status", {}), sname(A, st))
                if mnode is None:
                    _bump(o, "no_mesh")
                    continue
                _bump(o.setdefault("ret_type", {}), "%s/%s" % (type(mnode).__name__, ename(mnode.type())))
                mn = mnode if hasattr(mnode, "mesh") else mnode.as_mesh_node_ptr()
                mesh = mn.mesh()
                verts = [float(x) for x in mesh.vertices()]
                tris = [int(x) for x in mesh.triangles()]
                uvs = [float(x) for x in mesh.uvs()]
                nv = len(verts) // 3
                _bump(o, "verts", nv)
                _bump(o, "tris", len(tris) // 3)
                _bump(o.setdefault("counts_ok", {}), "nv=%s nt=%s uv=%s" % (
                    nv == mesh.number_of_vertices(), len(tris) // 3 == mesh.number_of_triangles(),
                    "2/顶点" if len(uvs) == 2 * nv else "%d个" % len(uvs)))
                full = _grid_area(A, surf)
                if full > 0:
                    (ratios_t if is_trim else ratios_p).append(_tri_area(verts, tris) / full)
                M = mat_rows(A, node)
                for k in range(0, nv, max(1, nv // 12)):
                    p = tuple(verts[3 * k:3 * k + 3])
                    uv = A.surface_eval_closest_point(surf, A.Point3(*p))
                    q = _xyz(A.surface_eval_point(surf, uv))
                    dist_l.append(dist3(p, q))
                    dist_w.append(dist3(p, xform_row(q, M)))
                    if len(uvs) == 2 * nv:
                        q2 = _xyz(A.surface_eval_point(surf, A.UV(uvs[2 * k], uvs[2 * k + 1])))
                        uv_d.append(min(dist3(p, q2), dist3(p, xform_row(q2, M))))
                        _bump(o, "uv_pts")
                        if surf.is_point_active(uvs[2 * k], uvs[2 * k + 1]):
                            _bump(o, "uv_active")
                _bump(o.setdefault("orig_after", {}), "%s 裁剪=%s" % (ename(node.type()), bool(surf.trimmed())))
                _bump(o.setdefault("delete", {}), sname(A, mnode.delete_object()))
            except Exception as e:
                _err(o, "err", e)
        o["area_ratio_trimmed"] = [percentile(ratios_t, 0.1), percentile(ratios_t, 0.5), percentile(ratios_t, 0.9)] if ratios_t else None
        o["area_ratio_plain"] = [percentile(ratios_p, 0.1), percentile(ratios_p, 0.5), percentile(ratios_p, 0.9)] if ratios_p else None
        o["dist_local"] = [percentile(dist_l, 0.5), max(dist_l)] if dist_l else None
        o["dist_world"] = [percentile(dist_w, 0.5), max(dist_w)] if dist_w else None
        o["uv_dist"] = [percentile(uv_d, 0.5), max(uv_d)] if uv_d else None


def r2_crease(A, out, subdivs):
    """细分曲面折痕：read_creased_edges 的 (face_id, element_id) 怎么换算成顶点对。"""
    for node, sd in _spread(subdivs, 12):
        try:
            d = read_subdiv(A, sd)
            vs = d["verts"]
            pos = {}
            for i in range(len(vs) // 3):
                pos.setdefault(tuple(round(x, 6) for x in vs[3 * i:3 * i + 3]), i)
            offs, o = [], 0
            for c in d["counts"]:
                offs.append(o)
                o += c
            _bump(out, "subdivs")
            _bump(out, "info", len(d["creases"]))
            _bump(out, "num_api", d["nc"])
            hyp = {"e,e+1": set(), "e-1,e": set()}
            for f, e, w in d["creases"]:
                if not 0 <= f < len(offs):
                    _bump(out, "face_out_of_range")
                    continue
                n = d["counts"][f]
                if not 0 <= e < n:
                    _bump(out, "elem_out_of_range")
                    continue
                idx = d["idx"][offs[f]:offs[f] + n]
                hyp["e,e+1"].add(frozenset((idx[e], idx[(e + 1) % n])))
                hyp["e-1,e"].add(frozenset((idx[e - 1], idx[e])))
            edges = sd.edges(True)
            _bump(out, "edges", len(edges))
            truth = set()
            for ed in edges:
                if sd.is_edge_creased(ed):
                    a = pos.get(tuple(round(x, 6) for x in _xyz(ed.v1().position())))
                    b = pos.get(tuple(round(x, 6) for x in _xyz(ed.v2().position())))
                    if a is None or b is None:
                        _bump(out, "vertex_not_found")
                    else:
                        truth.add(frozenset((a, b)))
            _bump(out, "true_creased", len(truth))
            for k, s in hyp.items():
                _bump(out, "uniq[%s]" % k, len(s))
                _bump(out, "exact[%s]" % k, 1 if s == truth else 0)
                _bump(out, "common[%s]" % k, len(s & truth))
        except Exception as e:
            _err(out, "err", e)


def task_r2(args, data):
    S = Steps(data, args)
    A = init_alias(args, data)
    t0 = time.time()
    st = A.retrieve(args.file)
    data["retrieve"], data["retrieve_sec"] = sname(A, st), time.time() - t0
    if not ok(A, st):
        raise RuntimeError("retrieve 返回 %s" % data["retrieve"])
    rng = random.Random(20261203)
    surfs, subdivs, trimmed, plain = [], [], [], []
    with S("walk"):
        for node, key, names, kind, tn, geom in walk_scene(A):
            if kind == "surface":
                surfs.append((node, geom))
            elif kind == "subdiv":
                subdivs.append((node, geom))
        for node, sn in surfs:
            (trimmed if sn.surface().trimmed() else plain).append((node, sn))
        data["n"] = {"surf": len(surfs), "trimmed": len(trimmed), "plain": len(plain), "subdiv": len(subdivs)}
    jobs = [("ipa", r2_ipa, (trimmed, plain)), ("cos", r2_cos, (trimmed, rng)), ("crease", r2_crease, (subdivs,))]
    jobs += [("tess:" + f, r2_tess, (trimmed, plain, f)) for f in R2_TESS]
    for name, fn, a in jobs:
        with S(name):
            S.gate()
            out = data.setdefault(name, {})
            t0 = time.time()
            fn(A, out, *a)
            out["wall"] = time.time() - t0
    with S("recount"):
        S.gate()
        data["n_after"] = sum(1 for _ in walk_scene(A))


def round2(args):
    """主进程：跑第二轮探针，写 probe2_report_part*.txt。"""
    out = args.out
    path = args.real_wire
    if any(ord(ch) > 127 or ch == " " for ch in path):
        dst = os.path.join(out, "real_input_copy.wire")
        shutil.copyfile(path, dst)
        path = dst
    if args.product_version == "auto":
        args.product_version = "2027.0.0.F"
    say("第二轮探针：裁剪取数办法和细分曲面折痕（只读，不会修改或保存文件）")
    d = run_child_retry(args, "r2", "r2", ["--file", path, "--mode", "real"], retries=4)
    bi = build_info()
    header = ["=== AMD-PROBE2 报告 R2-%s 段 {part} ===" % time.strftime("%Y%m%d-%H%M%S"),
              "程序 amd_probe %s 提交 %s 构建 %s | 文件 %sMB | 许可证 %s | 子进程 %s 秒 峰值内存 %sMB" % (
                  PROBE_VERSION, bi["commit"], bi["built"], fmt(os.path.getsize(path) / 2.0 ** 20, 4),
                  d.get("init_status"), fmt(d.get("wall_sec"), 4), fmt(d.get("mem_peak"), 5))]
    body = []

    def sec(prio, title, obj):
        body.append((prio, title, "[%s]" % title))
        if isinstance(obj, dict):
            for k in sorted(obj):
                for w in wrap_line("  %s = %s" % (k, json.dumps(obj[k], ensure_ascii=False, sort_keys=True)
                                                  if isinstance(obj[k], (dict, list)) else fmt(obj[k])
                                                  if isinstance(obj[k], float) else obj[k])):
                    body.append((prio, title, w))
        else:
            for line in obj or ["(无)"]:
                for w in wrap_line("  %s" % line):
                    body.append((prio, title, w))

    problems = list(d.get("fatal") or [])
    for k, v in sorted((d.get("err") or {}).items()):
        problems.append("步骤 %s: %s" % (k, " < ".join(v) if isinstance(v, list) else v))
    sec(0, "运行情况", problems + ["retrieve=%s %s秒 数量=%s 结束时节点数=%s 崩溃后跳过的步骤=%s" % (
        d.get("retrieve"), fmt(d.get("retrieve_sec"), 4), json.dumps(d.get("n"), ensure_ascii=False),
        d.get("n_after"), d.get("crashed_steps") or "无")])
    ipa = d.get("ipa") or {}
    if ipa.get("calls"):
        ipa["微秒每次"] = 1e6 * ipa.get("sec", 0.0) / ipa["calls"]
    sec(1, "A is_point_active 采样", ipa)
    sec(2, "B 面上线诊断", d.get("cos") or {})
    sec(3, "C 细分曲面折痕换算", d.get("crease") or {})
    for name in R2_TESS:
        o = d.get("tess:" + name)
        if isinstance(o, dict):
            if o.get("calls"):
                o["毫秒每张"] = 1e3 * o.get("sec", 0.0) / o["calls"]
            sec(4, "D 网格化 " + name, o)
    with open(os.path.join(out, "results_r2.json"), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    parts, paths = write_reports(args, header, body, prefix="probe2_report")
    say("")
    say("\n".join(parts[0]))
    say("")
    say("完成。报告共 %d 段：" % len(parts))
    for p in paths:
        say("  " + p)
    say("请用记事本打开 probe2_report_part1.txt，全选复制，贴回开发会话。")
    return 0


TASKS = {"env": task_env, "lic": task_lic, "synth": task_synth, "scan": task_scan, "r2": task_r2}


def child_main(args):
    data = {"task": args.child}
    res_path = os.path.join(args.out, "child_%s.json" % args.tag)
    try:
        import faulthandler
        faulthandler.enable()           # 库内部崩溃时把 Python 调用栈写进 child_*.log
        if os.name == "nt":             # 崩溃时不弹系统对话框，直接退出，主进程才能继续
            import ctypes
            ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    except Exception:
        pass
    try:
        TASKS[args.child](args, data)
        data["ok"] = True
    except Exception as e:
        data["ok"] = False
        data["fatal"] = short_tb(e)
    data.setdefault("mem_peak", peak_mem_mb())
    for k in [k for k in data if k.startswith("_")]:
        data.pop(k)
    tmp = res_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, res_path)
    return 0


# ======================================================================
# 6. 主进程：依次启动子进程，汇总成各项检查
# ======================================================================
def run_child(args, task, tag, extra=(), timeout=None):
    res_path = os.path.join(args.out, "child_%s.json" % tag)
    for stale in (res_path, res_path[:-5] + ".partial", res_path[:-5] + ".step"):
        if os.path.exists(stale):
            os.remove(stale)
    exe = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]
    cmd = exe + ["--child", task, "--tag", tag, "--out", args.out,
                 "--product-key", args.product_key, "--product-version", args.product_version,
                 "--lic-extra", args.lic_extra or "", "--geom-count", str(args.geom_count),
                 "--geom-budget", str(args.geom_budget)]
    if args.alias_dir:
        cmd += ["--alias-dir", args.alias_dir]
    if args.fake_module:
        cmd += ["--fake-module", args.fake_module]
    cmd += list(extra)
    say("  -> 子进程 %s ..." % tag)
    t0 = time.time()
    log = os.path.join(args.out, "child_%s.log" % tag)
    try:
        with open(log, "wb") as lf:
            rc = subprocess.call(cmd, stdout=lf, stderr=subprocess.STDOUT, timeout=timeout or args.timeout)
    except subprocess.TimeoutExpired:
        d = load_json(res_path[:-5] + ".partial", {}) or {}
        d.update({"ok": False, "crash_step": read_text(res_path[:-5] + ".step")})
        d["fatal"] = ["超时（%d 秒），子进程已终止，当时在步骤 %s" % (timeout or args.timeout, d["crash_step"] or "?")]
        d["crash_step"] = ""            # 超时不自动重跑
        d.setdefault("err", {})
        return d
    dt = time.time() - t0
    if os.path.exists(res_path):
        with open(res_path, "r", encoding="utf-8") as f:
            d = json.load(f)
        d["wall_sec"] = dt
        d.setdefault("err", {})
        return d
    tail = []
    try:
        with open(log, "rb") as lf:
            tail = lf.read()[-600:].decode("utf-8", "replace").splitlines()[-4:]
    except OSError:
        pass
    d = load_json(res_path[:-5] + ".partial", {}) or {}
    d.update({"ok": False, "wall_sec": dt, "crash_step": read_text(res_path[:-5] + ".step")})
    d["fatal"] = ["子进程异常退出，退出码 %s（可能是 Alias 库内部崩溃），当时在步骤 %s" % (rc, d["crash_step"] or "初始化")] + tail
    d.setdefault("err", {})
    return d


def run_child_retry(args, task, tag, extra=(), timeout=None, retries=2):
    """子进程在某一步崩溃时，跳过那一步重跑，最多重跑 retries 次。"""
    skipped = []
    d = run_child(args, task, tag, extra, timeout)
    while not d.get("ok") and d.get("crash_step") and d["crash_step"] not in skipped and len(skipped) < retries:
        skipped.append(d["crash_step"])
        say("  !! 在步骤 %s 崩溃，跳过这一步重跑" % d["crash_step"])
        d = run_child(args, task, tag, list(extra) + ["--skip-steps", ",".join(skipped)], timeout)
    if skipped:
        d["crashed_steps"] = skipped
        for st in skipped:
            d.setdefault("err", {})[st] = ["这一步导致进程崩溃（Alias 库内部错误），已跳过后重跑"]
    return d


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def say(msg):
    try:
        print(msg, flush=True)
    except Exception:
        pass


def errs(c, d, steps, level="FAIL"):
    """把子进程里某些步骤的异常挂到检查上。返回是否有异常。"""
    bad = False
    if d is None:
        return False
    if d.get("fatal") and not d.get("ok"):
        c.worse(level)
        c.detail(["整组失败: " + d["fatal"][0]] + d["fatal"][1:])
        bad = True
    for s in steps:
        if s in d.get("err", {}):
            c.worse(level)
            c.detail(["步骤 %s: %s" % (s, d["err"][s][0])] + d["err"][s][1:])
            bad = True
    return bad


def cmp_records(exp, got):
    """比较另存前后的记录。返回 (缺失, 多出, 几何不同, 图层不同, 材质不同, 颜色不同, 数值最大差)。"""
    miss = [p for p in exp if p not in got]
    extra = [p for p in got if p not in exp]
    dg = dl = ds = dc = 0
    maxdiff = 0.0
    for p, r in exp.items():
        g = got.get(p)
        if g is None:
            continue
        if r.get("d") != g.get("d"):
            dg += 1
            xa, xb = r.get("x") or [], g.get("x") or []
            if len(xa) == len(xb) and xa:
                maxdiff = max(maxdiff, max(abs(a - b) for a, b in zip(xa, xb)))
            else:
                maxdiff = float("inf")
        dl += r.get("l") != g.get("l")
        ds += r.get("s") != g.get("s")
        dc += r.get("c") != g.get("c")
    return miss, extra, dg, dl, ds, dc, maxdiff


def load_jsonl(path):
    out = {}
    if not os.path.isfile(path):
        return out
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                out[r["k"]] = r
    return out


def load_json(path, default=None):
    if not os.path.isfile(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def join_names(names, limit=14):
    names = list(names)
    limit *= 6          # 报告上限放宽到 100 KB 之后，名单尽量列全
    s = ",".join(names[:limit])
    return s + (" …共%d个" % len(names) if len(names) > limit else "")


def orchestrate(args):
    R = {}
    out = args.out
    C = {cid: Check(cid) for cid in CHECK_IDS}
    only = set(x.strip().upper() for x in args.only.split(",") if x.strip()) if args.only else None

    def want(*cids):
        return only is None or any(c in only for c in cids)

    # ---- P01 ----
    say("[1/7] P01 环境与接口")
    env = R["env"] = run_child(args, "env", "env", timeout=300)
    c = C["P01"]
    if not env.get("import_ok"):
        c.set("FAIL", "无法导入 alias_api_om")
        errs(c, env, [])
        c.detail("Python=%s pyd候选=%s" % (env.get("python"), env.get("found", {}).get("pyds")))
        c.detail("如果是 Python 版本不匹配: 把这份报告贴回，由开发会话按正确版本重新打包")
    try:
        R["stub_paths"] = write_stub_parts(args, env.get("found", {}))
    except Exception as e:
        R["stub_paths"] = []
        c.fact("存根精简版写出失败: %s" % short_tb(e))
    if R["stub_paths"]:
        c.fact("接口存根精简版: 共 %d 段 (stubs_part1.txt …)，请和报告一起贴回" % len(R["stub_paths"]))
    else:
        c.fact("接口存根: 没有找到 alias_api_om 的 .pyi 文件")
    if env.get("import_ok"):
        m = env.get("miss", {})
        n_req = len(m.get("必需", []))
        c.set("PASS" if not n_req and not env.get("sig_diff") else "WARN",
              "导入成功; 登记符号%s个: 必需缺%d 可选缺%d 参数个数不符%d 仅参数名不同%d" % (
                  env.get("n_symbols"), n_req, len(m.get("可选", [])), len(env.get("sig_diff", [])),
                  env.get("name_diff", 0)))
        errs(c, env, ["symbols", "discover", "enums", "version", "license_doc", "open_model"], "WARN")
        c.fact("python=%s frozen=%s pyd=%s" % (env.get("python"), env.get("frozen"), env.get("pyd")))
        c.fact("dll目录=%s 模块函数%s个 类%s个 版本属性=%s" % (
            ";".join(env.get("dll_dirs", [])), env.get("n_funcs"), env.get("n_classes"), env.get("mod_attrs")))
        if m.get("必需"):
            c.fact("必需缺失: " + join_names(m["必需"], 30))
        if m.get("可选"):
            c.fact("可选缺失: " + join_names(m["可选"], 30))
        c.fact("探测项中存在的: %s | 不存在的: %s" % (join_names(env.get("present_probe", [])) or "无",
                                              join_names(m.get("探测", []))))
        for s in env.get("sig_diff", [])[:6]:
            c.fact("参数不符: " + s)
        c.fact("om有而文档没有的函数: " + (join_names(env.get("extra_funcs", []), 25) or "无"))
        c.fact("om有而文档没有的类: " + (join_names(env.get("extra_classes", []), 20) or "无"))
        c.fact("文档有而om没有: 函数%d个 类%d个 | 类: %s" % (
            len(env.get("absent_funcs", [])), len(env.get("absent_classes", [])),
            join_names(env.get("absent_classes", []), 12)))
        em = env.get("extra_members", {})
        for cname in ("AlShell", "AlSurface", "AlDagNode", "AlSubdiv", "AlCurveOnSurface", "AlLayer"):
            if em.get(cname):
                c.fact("%s 文档外成员: %s" % (cname, join_names(em[cname], 30)))
        c.fact("裁剪/持久ID相关类: %s" % (join_names(env.get("keyword_classes", [])) or "无"))
        c.fact("关键字命中(其它类): " + (join_names(env.get("keyword_hits", []), 30) or "无"))
        c.fact("节点类型枚举: " + join_names(env.get("node_types", []), 40))
        for k, v in env.get("enums", {}).items():
            if k in ("Type", "AlDisplayModeType"):
                c.fact("枚举 %s: %s" % (k, join_names(v, 40)))
        c.fact("文档有而om没有的函数: " + join_names(env.get("absent_funcs", []), 40))
        for cname, ex in em.items():
            if ex and cname not in ("AlShell", "AlSurface", "AlDagNode", "AlSubdiv", "AlCurveOnSurface", "AlLayer"):
                c.fact("%s 文档外成员: %s" % (cname, join_names(ex, 30)))

    # ---- P02 ----
    say("[2/7] P02 许可证")
    c = C["P02"]
    lic_ok = False
    if env.get("import_ok"):
        cands = []
        if args.product_version != "auto":
            cands.append([args.product_key, args.product_version])
        if os.environ.get("ALIAS_PRODUCT_KEY") and os.environ.get("ALIAS_PRODUCT_VERSION"):
            cands.append([os.environ["ALIAS_PRODUCT_KEY"], os.environ["ALIAS_PRODUCT_VERSION"]])
        for kv in env.get("lic_candidates", []) + [[args.product_key, "2027.0.0.F"], [args.product_key, "2027.1.0.F"],
                                                    [args.product_key, "2027.0.0.0.F"]]:
            if kv not in cands:
                cands.append(kv)
        tried = []
        for i, (k, v) in enumerate(cands[:6]):
            args.product_key, args.product_version = k, v
            d = run_child(args, "lic", "lic%d" % i, timeout=600)
            tried.append("%s/%s->%s" % (k, v, d.get("init_status") or (d.get("fatal") or ["?"])[0][:70]))
            if d.get("init_ok"):
                lic_ok = True
                R["lic"] = {"key": k, "ver": v, "sec": d.get("sec")}
                break
        c.set("PASS" if lic_ok else "FAIL", "; ".join(tried)[:160])
        c.fact("尝试: " + "; ".join(tried))
        c.fact("set_license_information 签名: %s" % " ".join(env.get("lic_doc", []))[:200])
        c.fact("open_model.py 相关行: %s" % " | ".join(env.get("open_model_lines", []) or ["(没找到 open_model.py)"]))
        if lic_ok:
            c.fact("初始化耗时 %s 秒（离线状态）" % fmt(R["lic"].get("sec"), 3))
        else:
            c.detail("所有参数组合都失败。请确认 Alias 本身能正常启动；也可用 --product-key/--product-version/--lic-extra 指定")
    else:
        c.set("SKIP", "P01 未通过，无法测试")

    synth = scan_a = scan_u = scan_p = scan_s = None
    if lic_ok and want("P03", "P08", "P09", "P11", "P12", "P13", "P14", "P15"):
        say("[3/7] 合成数据（P03 P13 P14 P15）")
        synth = R["synth"] = run_child_retry(args, "synth", "synth", timeout=900)
        files = synth.get("files", {})
        say("[4/7] 重新打开合成文件（P08 P09 P11 P15）")
        if files.get("a"):
            scan_a = R["scan_a"] = run_child(args, "scan", "scan_a", ["--file", files["a"], "--mode", "small"], 600)
        if files.get("unicode"):
            scan_u = R["scan_u"] = run_child(args, "scan", "scan_u", ["--file", files["unicode"], "--mode", "small"], 600)
        if files.get("pruned"):
            scan_p = R["scan_p"] = run_child(args, "scan", "scan_p", ["--file", files["pruned"], "--mode", "small"], 600)
        if files.get("sub"):
            scan_s = R["scan_s"] = run_child(args, "scan", "scan_s", ["--file", files["sub"], "--mode", "small"], 600)

    real1 = real2 = real_rs = real_pr = None
    real_path = args.real_wire
    if real_path and lic_ok and any(ord(ch) > 127 or ch == " " for ch in real_path):
        # 路径里有中文或空格：先复制到输出目录（纯英文文件名）再打开，避免路径问题让整组检查白跑
        try:
            dst = os.path.join(out, "real_input_copy.wire")
            shutil.copyfile(real_path, dst)
            real_path, R["real_copied"] = dst, True
        except OSError as e:
            R["real_copied"] = "复制失败: %s" % e
    if lic_ok and args.real_wire and want("P04", "P05", "P06", "P07", "P08", "P09", "P10", "P12", "P13", "P14"):
        say("[5/7] 真实文件第一遍（P04 P05 P06 P13 P14，随后另存和剪枝）——大文件可能要几分钟到几十分钟")
        real1 = R["real1"] = run_child_retry(args, "scan", "real1", ["--file", real_path, "--mode", "real_first"])
        take = str(real1.get("geom_done", 0))
        if not args.quick:
            say("[6/7] 真实文件第二遍（P07 P10）")
            real2 = R["real2"] = run_child(args, "scan", "real2", ["--file", real_path, "--mode", "real_second",
                                                                    "--geom-take", take])
            say("[7/7] 重新打开另存文件和剪枝文件（P08 P09）")
            f = os.path.join(out, "real_resave.wire")
            if os.path.isfile(f):
                real_rs = R["real_rs"] = run_child(args, "scan", "real_rs", ["--file", f, "--mode", "real_reopen",
                                                                               "--geom-take", take])
            f = os.path.join(out, "real_pruned.wire")
            if os.path.isfile(f):
                real_pr = R["real_pr"] = run_child(args, "scan", "real_pr", ["--file", f, "--mode", "real_reopen",
                                                                               "--geom-count", "1000000"])

    assemble(args, C, R, synth, scan_a, scan_u, scan_p, scan_s, real1, real2, real_rs, real_pr, lic_ok)
    return C, R


def assemble(args, C, R, synth, scan_a, scan_u, scan_p, scan_s, real1, real2, real_rs, real_pr, lic_ok):
    out = args.out
    no_lic = "许可证未通过，无法测试"
    no_real = "没有提供 --real-wire" if not args.real_wire else "真实文件扫描没有运行"
    # ---- P03 ----
    c = C["P03"]
    if synth is None:
        c.set("SKIP", no_lic if not lic_ok else "未运行")
    else:
        sp, cy = synth.get("sphere_spread"), synth.get("cyl_spread")
        good = sp is not None and sp < 1e-9 and cy is not None and cy < 1e-9
        c.set("PASS" if good else "WARN", "球面离散=%s 圆柱离散=%s 单位比=%s eval差=%s" % (
            fmt(sp, 3), fmt(cy, 3), fmt(synth.get("sphere_ratio")), fmt(synth.get("eval_diff"), 3)))
        errs(c, synth, ["units", "sphere", "eval", "cylinder", "plain", "transform"], "WARN")
        if not good:
            c.detail("没有任何约定组合让解析误差小于 1e-9，见下面的数据")
        c.fact("单位: %s" % synth.get("units"))
        for k in ("sphere_shape", "sphere_best", "cyl_best", "plain", "xform"):
            if synth.get(k):
                c.fact(synth[k])
        c.fact("与 surface_eval_point 的最大差=%s | 构造写法: %s" % (fmt(synth.get("eval_diff"), 3), synth.get("ctor")))
    # ---- P04 ----
    c = C["P04"]
    if real1 is None:
        c.set("SKIP", no_lic if not lic_ok else no_real)
    elif not real1.get("n_nodes"):
        c.set("FAIL", "真实文件打开或遍历失败: retrieve=%s" % real1.get("retrieve"))
        errs(c, real1, ["walk", "attrs"])
    else:
        k = real1.get("kinds", {})
        c.set("PASS", "节点%d 深度%d 曲面%d 壳%d 平面%d 细分%d 曲线%d 网格%d 组%d 其它%d" % (
            real1["n_nodes"], real1.get("depth", 0), k.get("surface", 0), k.get("shell", 0), k.get("face", 0),
            k.get("subdiv", 0), k.get("curve", 0), k.get("mesh", 0), k.get("group", 0), k.get("other", 0)))
        errs(c, real1, ["walk", "attrs", "leafpaths"], "WARN")
        c.fact("文件 %s MB; type()分布: %s" % (fmt(real1.get("file_mb"), 4), real1.get("counts")))
        c.fact("包装类分布: %s" % real1.get("wrappers"))
        c.fact("带历史的几何叶子=%s 实例节点=%s 用到的图层=%s 重名路径=%s/%s" % (
            real1.get("n_history"), real1.get("n_instanced"), real1.get("n_layers_used"),
            real1.get("n_dup_paths"), real1.get("n_leaves")))
        c.fact("持久ID: 文档无接口，见 P01 的探测结果")
        if k.get("shell", 0):
            c.worse("WARN")
            c.detail("文件里有 %d 个壳；文档里没有读取壳内曲面的接口（见 P01 的 AlShell 成员）" % k["shell"])
    # ---- P05 ----
    c = C["P05"]
    p5 = real1.get("p05") if real1 else None
    if p5 is None:
        c.set("SKIP", no_lic if not lic_ok else no_real)
        if real1:
            errs(c, real1, ["p05"])
    else:
        tr = real1.get("p05_trim", {})
        rate = (100.0 * (tr.get("agree", 0) + tr.get("near", 0)) / tr["pts"]) if tr.get("pts") else None
        strict = (100.0 * tr.get("agree", 0) / tr["pts"]) if tr.get("pts") else None
        bad = (p5["stable"] < p5["n"] - real1.get("p05_read_err", 0)) or p5.get("world_bad", 0) or \
              (rate is not None and rate < 99.0) or real1.get("p05_read_err", 0) or tr.get("fail", 0)
        c.set("WARN" if bad else "PASS", "抽样%d: 读取稳定%d 完整%d 有理%d 裁剪%d; 裁剪判断一致率=%s%%(含边界附近)" % (
            p5["n"], p5["stable"], p5["complete"], p5["rational"], p5["trimmed"], fmt(rate, 5)))
        errs(c, real1, ["p05"], "WARN")
        for k in ("p05_first_err", "p05_cv_err", "p05_eval_err", "p05_trim_err"):
            if real1.get(k):
                c.detail(["%s: %s" % (k, real1[k][0])] + real1[k][1:])
        c.fact("get_cv_pos对比unaffected: 相同%d 等于除以w%d 其它%d | 世界坐标=局部×全局矩阵: 行向量%d 列向量%d 都不符%d" % (
            p5["getcv_same"], p5["getcv_divw"], p5["getcv_other"], p5["world_row"], p5["world_col"], p5["world_bad"]))
        c.fact("节点/控制点数量关系: %s" % real1.get("p05_shape"))
        ev = real1.get("p05_eval", [0, None, None])
        c.fact("与surface_eval_point对比%s张: 最大差=%s 中位=%s | 有理或非Open曲面的最优约定: %s" % (
            ev[0], fmt(ev[1], 3), fmt(ev[2], 3), real1.get("p05_conv_win")))
        c.fact("裁剪: 测%s张 %s点 严格一致=%s%% 边界附近不一致=%s 低于95%%的曲面=%s 处理失败=%s 曲线约定=%s" % (
            tr.get("surf"), tr.get("pts"), fmt(strict, 5), tr.get("near"), tr.get("low"), tr.get("fail"), tr.get("mode")))
        c.fact("面上线统计: %s" % real1.get("p05_cos"))
    # ---- P06 ----
    c = C["P06"]
    if real1 is None or real1.get("retrieve_sec") is None:
        c.set("SKIP", no_lic if not lic_ok else no_real)
    else:
        ps = real1.get("per_surf_ms") or [None, None, None]
        c.set("PASS", "打开%s秒 遍历%s秒 单张曲面均值%s毫秒/P99 %s毫秒 峰值内存%sMB" % (
            fmt(real1.get("retrieve_sec"), 4), fmt(real1.get("walk_sec"), 4), fmt(ps[0], 4), fmt(ps[1], 4),
            fmt(real1.get("mem_peak"), 5)))
        errs(c, real1, ["digest", "cv_speed"], "WARN")
        c.fact("文件%sMB 打开后内存%sMB 扫描后%sMB 全程峰值%sMB 属性查询%s秒" % (
            fmt(real1.get("file_mb"), 4), fmt(real1.get("mem_after_open"), 5), fmt(real1.get("mem_after_scan"), 5),
            fmt(real1.get("mem_peak"), 5), fmt(real1.get("attr_sec"), 4)))
        c.fact("几何提取: 抽%s/%s个(步长%s) 用时%s秒 最慢单张%s毫秒 估算全量提取=%s秒" % (
            real1.get("geom_done"), real1.get("n_geo"), real1.get("geom_stride"), fmt(real1.get("geom_sec"), 4),
            fmt(ps[2], 4), fmt(real1.get("est_full_sec"), 4)))
        c.fact("读控制点速度(微秒/点): %s | 批量接口: %s" % (
            {k: fmt(v, 3) for k, v in (real1.get("cv_speed") or {}).items()}, real1.get("cv_batch_methods")))
        c.fact("另存%s秒(%sMB) 剪枝删除%s秒 剪枝后保存%s秒(%sMB)" % (
            fmt(real1.get("resave_sec"), 4), fmt(real1.get("resave_mb"), 4), fmt(real1.get("prune_sec"), 4),
            fmt(real1.get("prune_store_sec"), 4), fmt(real1.get("prune_mb"), 4)))
    # ---- P07 ----
    c = C["P07"]
    if real1 is None or real2 is None:
        c.set("SKIP", "需要真实文件且不能带 --quick" if lic_ok else no_lic)
    else:
        same = real1.get("struct_hash") and real1.get("struct_hash") == real2.get("struct_hash")
        d1, d2 = real1.get("digests", {}), real2.get("digests", {})
        common = [k for k in d1 if k in d2]
        gd = sum(1 for k in common if d1[k] != d2[k])
        c.set("PASS" if same and not gd else "FAIL", "两次加载: 结构哈希%s(%s/%s) 节点数%s/%s 几何摘要不同%d/%d" % (
            "相同" if same else "不同", real1.get("struct_hash"), real2.get("struct_hash"), real1.get("n_nodes"),
            real2.get("n_nodes"), gd, len(common)))
        errs(c, real2, ["walk", "digest"])
        if not same:
            c.detail("NodeKey 序列不稳定：导出时不能只靠序号路径定位，要用名称路径加指纹二次定位")
    # ---- P08 ----
    c = C["P08"]
    parts = []
    status = "SKIP"
    if synth is not None and scan_a is not None and synth.get("expect_full") and scan_a.get("records") is not None:
        miss, extra, dg, dl, ds, dc, md = cmp_records(synth["expect_full"], scan_a["records"])
        parts.append("合成: 缺%d 多%d 几何不同%d(最大差%s) 图层不同%d 材质不同%d" % (len(miss), len(extra), dg, fmt(md, 3), dl, ds))
        status = "PASS" if not (miss or extra or dg) else "WARN"
        c.fact("合成文件另存后重新打开: %s; store=%s; 缺=%s 多=%s" % (parts[-1], synth.get("store_a"),
                                                         join_names(miss, 4), join_names(extra, 4)))
    if real1 is not None and real_rs is not None:
        a = load_jsonl(os.path.join(out, "geom_real1.jsonl"))
        b = load_jsonl(os.path.join(out, "geom_real_rs.jsonl"))
        common = [k for k in a if k in b]
        diff = [k for k in common if a[k]["d"] != b[k]["d"]]
        md = 0.0
        for k in diff:
            xa, xb = a[k].get("x") or [], b[k].get("x") or []
            md = max(md, max(abs(p - q) for p, q in zip(xa, xb))) if len(xa) == len(xb) and xa else float("inf")
        sh = real1.get("struct_hash") == real_rs.get("struct_hash")
        parts.append("真实: 结构%s 几何不同%d/%d 最大差%s" % ("相同" if sh else "不同", len(diff), len(common), fmt(md, 3)))
        status = "PASS" if (sh and not diff and status != "WARN") else "WARN"
        c.fact("真实文件另存(%s)后重新打开: 节点%s->%s %s; 可比%d/%d" % (
            real1.get("resave"), real1.get("n_nodes"), real_rs.get("n_nodes"), parts[-1], len(common), len(a)))
        errs(c, real_rs, ["walk", "digest"], "WARN")
    if parts:
        c.set(status, "; ".join(parts))
        if status == "WARN":
            c.detail("另存后提取数据不完全一致：指纹的取整精度或噪声底需要据此调整")
    else:
        c.set("SKIP", no_lic if not lic_ok else "没有可比较的数据")
    if synth:
        errs(c, synth, ["store"], "WARN")
    # ---- P09 ----
    c = C["P09"]
    parts, status = [], "SKIP"
    if synth is not None and scan_p is not None and synth.get("expect_pruned") is not None and scan_p.get("records") is not None:
        miss, extra, dg, dl, ds, dc, md = cmp_records(synth["expect_pruned"], scan_p["records"])
        good = not (miss or extra or dg or dl or ds)
        parts.append("合成剪枝: 缺%d 多%d 几何不同%d 图层不同%d 材质不同%d" % (len(miss), len(extra), dg, dl, ds))
        status = "PASS" if good else "FAIL"
        c.fact("合成: 删除=%s store=%s 剩余=%s" % (synth.get("prune_del"), synth.get("store_pruned"),
                                              join_names(sorted(scan_p["records"]), 6)))
    if synth is not None and scan_s is not None and scan_s.get("records") is not None:
        c.fact("store(file, 节点) 子树保存=%s 重新打开得到: %s" % (synth.get("store_sub"),
                                                      join_names(sorted(scan_s["records"]), 6)))
    if real1 is not None and real_pr is not None:
        exp = load_json(os.path.join(out, "prune_expect.json"), {"paths": {}, "digests": {}, "hist": []})
        got = load_json(os.path.join(out, "leaves_real_pr.json"), {})
        miss = sum(max(0, n - got.get(p, 0)) for p, n in exp["paths"].items())
        extra = sum(max(0, n - exp["paths"].get(p, 0)) for p, n in got.items())
        gp = {r["p"]: r["d"] for r in load_jsonl(os.path.join(out, "geom_real_pr.jsonl")).values()}
        cmpd = [(p, d) for p, d in exp["digests"].items() if d and p in gp and exp["paths"].get(p) == 1]
        dg = sum(1 for p, d in cmpd if gp[p] != d)
        hist = [p for p in exp.get("hist", []) if p in gp and exp["digests"].get(p)]
        hd = sum(1 for p in hist if gp[p] != exp["digests"][p])
        good = not (miss or extra or dg) and real1.get("prune_store") == "Success"
        parts.append("真实剪枝: 保留%s 缺%d 多%d 几何不同%d/%d" % (real1.get("prune_keep"), miss, extra, dg, len(cmpd)))
        status = "FAIL" if (status == "FAIL" or not good) else "PASS"
        c.fact("真实: 顶层删除%s个 删除失败=%s store=%s 重新打开节点%s 几何叶子%s" % (
            real1.get("prune_deleted_top"), real1.get("prune_fail"), real1.get("prune_store"),
            real_pr.get("n_nodes"), real_pr.get("n_leaves")))
        R["p10_prune"] = "剪枝后带历史的保留曲面: 几何不同%d/%d" % (hd, len(hist))
        errs(c, real_pr, ["walk", "digest"], "WARN")
    if real1:
        errs(c, real1, ["prune", "resave"])
    if synth:
        errs(c, synth, ["prune", "store_sub"])
    if parts:
        c.set(status, "; ".join(parts))
    else:
        c.set("SKIP", no_lic if not lic_ok else "没有可比较的数据")
    # ---- P10 ----
    c = C["P10"]
    h = real2.get("history") if real2 else None
    if h is None and "p10_prune" not in R:
        c.set("SKIP", "需要真实文件（且不带 --quick）" if lic_ok else no_lic)
        if real2:
            errs(c, real2, ["history"])
    else:
        h = h or {"tried": 0, "still_history": 0, "geom_same": 0, "err": 0}
        nh = real1.get("n_history") if real1 else None
        c.set("PASS" if not h["err"] and h["geom_same"] == h["tried"] else "WARN",
              "带历史叶子%s个; delete_history试%d个: 仍有历史%d 几何不变%d 出错%d; %s" % (
                  nh, h["tried"], h["still_history"], h["geom_same"], h["err"], R.get("p10_prune", "")))
        if real2 and real2.get("history_err"):
            c.detail(real2["history_err"])
        if not nh:
            c.fact("这个真实文件里没有带构建历史的几何叶子，U8 的历史部分没有测到")
    # ---- P11 ----
    c = C["P11"]
    if synth is None:
        c.set("SKIP", no_lic if not lic_ok else "未运行")
    else:
        opened = scan_u is not None and scan_u.get("retrieve") == "Success" and scan_u.get("records")
        same = opened and synth.get("expect_full") and \
            cmp_records(synth["expect_full"], scan_u["records"])[:3] == ([], [], 0)
        c.set("PASS" if same else "FAIL", "含中文和空格的路径: store=%s 文件存在=%s retrieve=%s 内容一致=%s" % (
            synth.get("store_unicode"), synth.get("unicode_exists"), scan_u.get("retrieve") if scan_u else "未运行",
            bool(same)))
        if scan_u:
            errs(c, scan_u, ["records"])
        if not same:
            c.detail("结论: 正式程序统一先复制到纯英文临时路径再处理")
        if args.real_wire and any(ord(ch) > 127 or ch == " " for ch in args.real_wire):
            c.fact("真实文件路径含非英文字符或空格: 已先复制到输出目录再打开=%s retrieve=%s" % (
                R.get("real_copied"), real1.get("retrieve") if real1 else "?"))
    # ---- P12 ----
    c = C["P12"]
    vred_files = [f for f in ("synth_pruned.wire", "real_pruned.wire") if os.path.isfile(os.path.join(out, f))]
    c.set("WARN" if vred_files else "SKIP", "需要人工: 把 %s 导入 VRED 2027.1 并填写清单" % ",".join(vred_files)
          if vred_files else "没有生成可导入的文件")
    # ---- P13 ----
    c = C["P13"]
    if synth is None:
        c.set("SKIP", no_lic if not lic_ok else "未运行")
    else:
        p13 = real1.get("p13") if real1 else None
        okk = synth.get("subdiv_ok")
        c.set("PASS" if okk and synth.get("subdiv_limit") else "WARN", "合成: 读回%s 极限曲面%s片; 真实: %s" % (
            "一致" if okk else "不一致", synth.get("subdiv_limit"),
            "细分%d个 可读%d 可取极限曲面%d" % (p13["n"], p13["read_ok"], p13["limit_ok"]) if p13 else "未测"))
        errs(c, synth, ["subdiv"], "WARN")
        if synth.get("subdiv"):
            c.fact(synth["subdiv"])
        if p13:
            c.fact("真实(最多20个): 顶点%s 面%s 折痕%s 权重范围%s..%s 极限曲面类型=%s read_vertices坐标系=%s 用时%s秒" % (
                p13["verts"], p13["faces"], p13["creases"], fmt(p13["wmin"]), fmt(p13["wmax"]), p13["limit_type"],
                p13["pos"], fmt(p13["sec"], 3)))
            if p13["n"] == 0:
                c.fact("这个真实文件里没有细分曲面；如有条件请换一个含细分曲面的文件再跑一次")
            for k in ("p13_read_err", "p13_limit_err"):
                if real1.get(k):
                    c.worse("WARN")
                    c.detail(["%s: %s" % (k, real1[k][0])] + real1[k][1:])
        if real1:
            errs(c, real1, ["p13"], "WARN")
    # ---- P14 ----
    c = C["P14"]
    if synth is None:
        c.set("SKIP", no_lic if not lic_ok else "未运行")
    else:
        p14 = real1.get("p14") if real1 else None
        sw, sa = synth.get("sym_walk"), synth.get("sym_assigned")
        verdict = "未知" if sw is None else ("镜像几何不是独立节点（只出现在 get_assigned_nodes 里）" if sa > sw else
                                          "遍历和 get_assigned_nodes 数量相同（镜像几何要么是独立节点，要么 OpenModel 不生成）")
        c.set("PASS" if sw is not None else "WARN", "合成: 遍历%s assigned%s -> %s; 真实: %s" % (
            sw, sa, verdict, "对称图层%d个 assigned多出%d" % (p14["n_sym"], p14["extra_total"]) if p14 else "未测"))
        errs(c, synth, ["symmetry"], "WARN")
        if synth.get("symmetry"):
            c.fact(synth["symmetry"])
        if p14:
            c.fact("真实: 图层%d个 其中对称%d个" % (p14["n_layers"], p14["n_sym"]))
            for r in p14["rows"][:5]:
                c.fact(r)
            if p14["n_sym"] == 0:
                c.fact("这个真实文件里没有对称图层；如有条件请换一个含对称图层的文件再跑一次")
        if real1:
            errs(c, real1, ["p14"], "WARN")
    # ---- P15 ----
    c = C["P15"]
    if synth is None or scan_a is None:
        c.set("SKIP", no_lic if not lic_ok else "未运行")
    else:
        setc = synth.get("diag_set")
        got = None
        for p, r in (scan_a.get("records") or {}).items():
            if p.endswith("amd_sphere"):
                got = r.get("c")
        kept = setc is not None and got == [10, 200, 30, 255]
        c.set("PASS" if kept else "WARN", "diag_color 设置后读回=%s; 保存并重新打开后=%s -> %s" % (
            setc, got, "随文件保存" if kept else "没有随文件保存或读取失败"))
        errs(c, synth, ["diag_color"], "WARN")
        c.fact("VRED 导入是否受影响见 P12 清单第 3 项")


def make_header(args, R, checks):
    env = R.get("env", {})
    lic = R.get("lic")
    bi = build_info()
    cfg = hashlib.sha1(json.dumps([args.geom_count, args.geom_budget, args.product_key, args.quick,
                                   args.max_lines, args.max_kb], sort_keys=True).encode()).hexdigest()[:8]
    rid = R.setdefault("report_id", "R-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), cfg[:4]))
    n = {s: sum(1 for c in checks if c.status == s) for s in ("PASS", "WARN", "FAIL", "SKIP")}
    real = "无"
    if args.real_wire:
        mb = os.path.getsize(args.real_wire) / 2.0 ** 20 if os.path.isfile(args.real_wire) else -1
        real = "%s %sMB" % (os.path.basename(args.real_wire), fmt(mb, 4))
    return [
        "=== AMD-PROBE 报告 %s 段 {part} ===" % rid,
        "程序 amd_probe %s 提交 %s 构建 %s 配置 %s" % (PROBE_VERSION, bi["commit"], bi["built"], cfg),
        "Python %s | %s | 内存 %sGB CPU %s" % (env.get("python", platform.python_version()), platform.platform()[:60],
                                            fmt(total_ram_gb(), 3), os.cpu_count()),
        "Alias pyd: %s" % env.get("pyd", "未找到"),
        "许可证: %s | 真实文件: %s" % ("key=%s ver=%s" % (lic["key"], lic["ver"]) if lic else "未通过", real),
        "结果: PASS %d  WARN %d  FAIL %d  SKIP %d  (共 15 项，生成于 %s)" % (
            n["PASS"], n["WARN"], n["FAIL"], n["SKIP"], time.strftime("%Y-%m-%d %H:%M")),
    ]


def compact_stubs(text):
    """把 .pyi 存根压缩成只剩类名和函数签名的文本（去掉文档字符串、空行和占位语句）。"""
    out, in_doc = [], False
    for ln in text.splitlines():
        st = ln.strip()
        if in_doc:
            if '"""' in st:
                in_doc = False
            continue
        if st.startswith('"""') or st.startswith('r"""'):
            if '"""' not in st[st.index('"""') + 3:]:
                in_doc = True
            continue
        if not st or st in ("...", "pass") or st.startswith("#"):
            continue
        st = st.replace("@typing.overload", "@overload")
        if st.endswith(": ..."):
            st = st[:-5]
        out.append(" " * ((len(ln) - len(ln.lstrip())) // 4) + st)
    return out


def write_stub_parts(args, found):
    """把 Alias 自带的接口存根（精简后）和 open_model.py 示例写成若干段文本，返回文件路径列表。"""
    lines = []
    for path in found.get("open_model", [])[:1]:
        lines.append("##### example: %s" % path)
        lines += [ln.rstrip() for ln in read_text(path).splitlines() if ln.strip()]
    for d in found.get("stubs", [])[:1]:
        for fn in sorted(os.listdir(d)):
            if fn.lower().endswith(".pyi"):
                lines.append("##### stubs: %s" % os.path.join(d, fn))
                lines += compact_stubs(read_text(os.path.join(d, fn)))
    for old in os.listdir(args.out):
        if old.startswith("stubs_part") and old.endswith(".txt"):
            os.remove(os.path.join(args.out, old))
    if not lines:
        return []
    budget = (args.max_kb * 1024 if args.max_kb else 100 * 1024) - 400
    chunks, cur, size = [], [], 0
    for ln in lines:
        nb = len(ln.encode("utf-8")) + 2
        if cur and size + nb > budget:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(ln)
        size += nb
    chunks.append(cur)
    paths = []
    for i, ch in enumerate(chunks):
        fp = os.path.join(args.out, "stubs_part%d.txt" % (i + 1))
        with open(fp, "w", encoding="utf-8", newline="\r\n") as f:
            f.write("=== AMD stubs %s part %d/%d ===\n" % (PROBE_VERSION, i + 1, len(chunks)))
            f.write("\n".join(ch) + "\n")
            f.write("=== end of stubs part %d/%d, %d lines ===\n" % (i + 1, len(chunks), len(ch)))
        paths.append(fp)
    return paths


def write_reports(args, header, body, prefix="probe_report"):
    parts = paginate(header, body, args.max_lines, args.max_kb * 1024)
    paths = []
    for i, lines in enumerate(parts):
        p = os.path.join(args.out, "%s_part%d.txt" % (prefix, i + 1))
        with open(p, "w", encoding="utf-8", newline="\r\n") as f:
            f.write("\n".join(lines) + "\n")
        paths.append(p)
    for extra in range(len(parts) + 1, 30):
        p = os.path.join(args.out, "%s_part%d.txt" % (prefix, extra))
        if os.path.exists(p):
            os.remove(p)
    with open(os.path.join(args.out, "%s.txt" % prefix), "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(parts[0]) + "\n")
    return parts, paths


def main(argv=None):
    ap = argparse.ArgumentParser(description="Alias Model Diff M0 探针")
    ap.add_argument("--real-wire", default="", help="一个有代表性的真实 .wire 文件（只读，不会被修改）")
    ap.add_argument("--out", default="probe_out", help="输出目录（建议纯英文路径）")
    ap.add_argument("--part", type=int, default=0, help="只重新输出第 N 段报告，不重新运行检查")
    ap.add_argument("--round2", action="store_true", help="第二轮探针：裁剪取数办法和细分曲面折痕（需要 --real-wire）")
    ap.add_argument("--only", default="", help="只运行指定检查，例如 P01,P02,P03")
    ap.add_argument("--quick", action="store_true", help="真实文件只加载一遍（跳过 P07、P10 和真实文件的 P08/P09 复核）")
    ap.add_argument("--alias-dir", default="", help="Alias 安装目录（默认在 %s 下搜索）" % DEFAULT_ROOT)
    ap.add_argument("--product-key", default="966S1")
    ap.add_argument("--product-version", default="auto")
    ap.add_argument("--lic-extra", default="", help="set_license_information 的额外参数，逗号分隔（例如 NW,路径）")
    ap.add_argument("--max-lines", type=int, default=DEFAULT_MAX_LINES, help="每段最多多少行，0 表示不限")
    ap.add_argument("--max-kb", type=int, default=DEFAULT_MAX_BYTES // 1024)
    ap.add_argument("--geom-count", type=int, default=2000, help="几何摘要最多抽多少个对象")
    ap.add_argument("--geom-budget", type=float, default=600.0, help="几何摘要的时间预算（秒）")
    ap.add_argument("--timeout", type=int, default=7200, help="单个真实文件子进程的超时（秒）")
    ap.add_argument("--fake-module", default="", help=argparse.SUPPRESS)   # 仅开发机自测用
    ap.add_argument("--child", default="", help=argparse.SUPPRESS)
    ap.add_argument("--tag", default="", help=argparse.SUPPRESS)
    ap.add_argument("--file", default="", help=argparse.SUPPRESS)
    ap.add_argument("--mode", default="small", help=argparse.SUPPRESS)
    ap.add_argument("--skip-steps", default="", help=argparse.SUPPRESS)
    ap.add_argument("--geom-take", type=int, default=-1, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    args.out = os.path.abspath(args.out)
    os.makedirs(args.out, exist_ok=True)
    utf8_console = False
    if os.name == "nt" and not args.child:      # 让非中文版 Windows 的控制台也能显示中文
        try:
            import ctypes
            utf8_console = bool(ctypes.windll.kernel32.SetConsoleOutputCP(65001))
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                if utf8_console and stream.isatty():
                    stream.reconfigure(encoding="utf-8", errors="replace")
                else:
                    stream.reconfigure(errors="replace")
            except Exception:
                pass
    if args.child:
        return child_main(args)
    saved = os.path.join(args.out, "report_lines.json")
    if args.part:
        if not os.path.isfile(saved):
            say("没有找到上一次运行的结果（%s）。请先不带 --part 运行一次。" % saved)
            return 2
        with open(saved, "r", encoding="utf-8") as f:
            s = json.load(f)
        parts, paths = write_reports(args, s["header"], [tuple(b) for b in s["body"]])
        if not 1 <= args.part <= len(parts):
            say("报告一共只有 %d 段。" % len(parts))
            return 2
        say("\n".join(parts[args.part - 1]))
        say("\n[已写入 %s]" % paths[args.part - 1])
        return 0
    if args.real_wire and not os.path.isfile(args.real_wire):
        say("找不到真实文件: %s" % args.real_wire)
        return 2
    if args.round2:
        if not args.real_wire:
            say("第二轮探针需要一个真实 .wire 文件：请把文件拖到 run_probe2.bat 上。")
            return 2
        return round2(args)
    t0 = time.time()
    say("amd_probe %s 开始运行，输出目录: %s" % (PROBE_VERSION, args.out))
    C, R = orchestrate(args)
    checks = [C[cid] for cid in CHECK_IDS]
    vred = []
    assemble_vred = [c for c in checks if c.cid == "P12"][0]
    if assemble_vred.status != "SKIP":
        vred = vred_lines(args)
    header = make_header(args, R, checks)
    body = build_body(checks, vred)
    with open(saved, "w", encoding="utf-8") as f:
        json.dump({"header": header, "body": body}, f, ensure_ascii=False)
    with open(os.path.join(args.out, "results.json"), "w", encoding="utf-8") as f:
        json.dump(R, f, ensure_ascii=False)
    parts, paths = write_reports(args, header, body)
    say("")
    say("\n".join(parts[0]))
    say("")
    say("完成，用时 %d 秒。报告共 %d 段：" % (time.time() - t0, len(parts)))
    for p in paths:
        say("  " + p)
    for p in R.get("stub_paths", []):
        say("  " + p)
    say("请用记事本依次打开上面每个 txt 文件，全选复制，贴回开发会话（一个文件发一条消息）。")
    return 0


def vred_lines(args):
    out = args.out
    files = [f for f in ("synth_pruned.wire", "real_pruned.wire") if os.path.isfile(os.path.join(out, f))]
    if not files:
        return []
    return [
        "[P12 VRED 人工检查清单] 文件在输出目录 %s 下。请在 [ ] 里填 Y 或 N，连同报告一起贴回" % os.path.basename(out),
        "  [ ] 1. synth_pruned.wire 能导入 VRED 2027.1，无报错",
        "  [ ] 2. 结构树里有 amd_group(含 amd_sphere)、amd_subdiv、amd_sym_sphere，层级正确",
        "  [ ] 3. amd_sphere 显示正常（它设置过诊断色 10,200,30，看颜色/材质有没有被影响）",
        "  [ ] 4. real_pruned.wire 能导入，无报错（没有这个文件就填 -）",
        "  [ ] 5. real_pruned.wire 的结构树层级、名称、材质与原文件的对应部分一致",
        "  [ ] 6. 在 Alias 里打开 synth_pruned.wire 正常；开启 Diagnostic Shade > Multi Color 后 amd_sphere 是绿色",
        "  备注（可空）:",
    ]


if __name__ == "__main__":
    sys.exit(main())
