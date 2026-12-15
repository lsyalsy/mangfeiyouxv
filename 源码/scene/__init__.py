#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线果园场景生成包：地形、布局、GLB、SDF 与 SQLite。

常用入口::

    from scene import TerrainGrid, generate_trees
    from scene.build_orchard import build_scene

命令行::

    python -m scene.build_orchard --help
    python -m scene.init_db --help
"""

from .terrain_grid import (
    DATA_ORIGINS,
    LOCAL_COORDINATE_MODE,
    REAL_DEM,
    SYNTHETIC_TEST,
    TerrainError,
    TerrainGrid,
    TerrainOutOfBounds,
    load_asc,
    load_npz,
    resample,
    resample_to_heightmap,
    save_npz,
    sha256_file,
    synthetic_slope,
)
from .orchard_layout import (
    BLOCK_SIZE,
    DEFAULT_UPDATED_AT,
    TREE_FIELDS,
    LayoutError,
    Tree,
    block_id_for,
    build_layout,
    build_trees,
    generate_layout,
    generate_trees,
    grid_shape,
    group_by_block,
    read_trees_csv,
    select_slots,
    to_tree_rows,
    write_trees_csv,
)
from .glb_writer import (
    GLBError,
    MeshData,
    append_cylinder,
    append_ellipsoid,
    build_block_mesh,
    parse_glb,
    write_block_glbs,
    write_glb,
    write_mesh,
)
from .sdf_writer import (
    SDFError,
    build_sdf,
    iter_uris,
    slope_statistics,
    validate_sdf_assets,
    write_heightmap_png,
    write_sdf,
)
from .db import (
    CORE_TABLES,
    DatabaseError,
    MissingTreeError,
    connect_database,
    extract_schema_sql,
    import_events,
    import_obstacles,
    import_plot,
    import_trees,
    initialize_database,
    verify_database,
)
# 不在包导入时急切加载 build_orchard：`python -m scene.build_orchard` 会先
# 导入 scene，若这里再导入子模块会触发 runpy 的重复执行警告。
_BUILD_EXPORTS = {"BuildError", "build_scene", "build_main", "parse_args"}


def __getattr__(name):
    if name in _BUILD_EXPORTS:
        from . import build_orchard

        if name == "build_main":
            return build_orchard.main
        return getattr(build_orchard, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "DATA_ORIGINS", "LOCAL_COORDINATE_MODE", "REAL_DEM", "SYNTHETIC_TEST",
    "TerrainError", "TerrainGrid", "TerrainOutOfBounds", "load_asc",
    "load_npz", "resample", "resample_to_heightmap", "save_npz",
    "sha256_file", "synthetic_slope",
    "BLOCK_SIZE", "DEFAULT_UPDATED_AT", "TREE_FIELDS", "LayoutError", "Tree",
    "block_id_for", "build_layout", "build_trees", "generate_layout",
    "generate_trees", "grid_shape", "group_by_block", "read_trees_csv",
    "select_slots", "to_tree_rows", "write_trees_csv",
    "GLBError", "MeshData", "append_cylinder", "append_ellipsoid",
    "build_block_mesh", "parse_glb", "write_block_glbs", "write_glb", "write_mesh",
    "SDFError", "build_sdf", "iter_uris", "slope_statistics",
    "validate_sdf_assets", "write_heightmap_png", "write_sdf",
    "CORE_TABLES", "DatabaseError", "MissingTreeError", "connect_database",
    "extract_schema_sql", "import_events", "import_obstacles", "import_plot",
    "import_trees", "initialize_database", "verify_database",
    "BuildError", "build_scene", "build_main", "parse_args",
]

__version__ = "1.0.0"
