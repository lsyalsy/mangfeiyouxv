"""芒飞有序点云预处理、单木分割与评测（离线核心）。

统一导入示例::

    from pointcloud import (
        read_point_cloud, generate_synthetic_orchard,
        run_pipeline, evaluate_matches, main,
    )

合成数据必须保留 ``SYNTHETIC_TEST`` 标记；真实数据精度仍待外部实测。
"""

from .io import (
    OptionalDependencyError,
    PointCloud,
    PointCloudError,
    file_sha256,
    hash_file,
    hash_points,
    load_point_cloud,
    read_point_cloud,
    read_ply,
    read_xyz,
    sha256_file,
    validate_points,
    write_ply_ascii,
)
from .synthetic import (
    SYNTHETIC_ORIGIN,
    SYNTHETIC_TEST,
    SyntheticCloud,
    generate_synthetic_orchard,
    generate_synthetic_point_cloud,
    make_synthetic_dataset,
)
from .pipeline import (
    GroundModel,
    NoTreesDetectedError,
    PipelineConfig,
    PipelineError,
    detect_tree_peaks,
    detect_trees,
    ground_quantile_grid,
    ground_ransac,
    make_config,
    normalize_ground,
    preprocess_point_cloud,
    process_point_cloud,
    radius_outlier_mask,
    remove_radius_outliers,
    remove_statistical_outliers,
    run_pipeline,
    segment_trees,
    statistical_outlier_mask,
    voxel_downsample,
)
from .evaluate import (
    EvaluationError,
    evaluate as evaluate_trees,
    evaluate_matches,
    evaluation_summary,
    read_truth_json,
)
from . import evaluate as evaluate

_CLI_EXPORTS = {"main", "run_real_evaluation", "run_synthetic_evaluation"}


def __getattr__(name: str):
    """惰性加载 CLI，避免 ``python -m pointcloud.cli`` 的 runpy 重复导入警告。"""

    if name in _CLI_EXPORTS:
        from . import cli as cli_module

        return getattr(cli_module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "SYNTHETIC_ORIGIN",
    "SYNTHETIC_TEST",
    "EvaluationError",
    "GroundModel",
    "NoTreesDetectedError",
    "OptionalDependencyError",
    "PipelineConfig",
    "PipelineError",
    "PointCloud",
    "PointCloudError",
    "SyntheticCloud",
    "detect_tree_peaks",
    "detect_trees",
    "evaluate",
    "evaluate_matches",
    "evaluate_trees",
    "evaluation_summary",
    "file_sha256",
    "generate_synthetic_orchard",
    "generate_synthetic_point_cloud",
    "ground_quantile_grid",
    "ground_ransac",
    "hash_file",
    "hash_points",
    "load_point_cloud",
    "main",
    "make_config",
    "make_synthetic_dataset",
    "normalize_ground",
    "preprocess_point_cloud",
    "process_point_cloud",
    "radius_outlier_mask",
    "read_point_cloud",
    "read_ply",
    "read_truth_json",
    "read_xyz",
    "remove_radius_outliers",
    "remove_statistical_outliers",
    "run_pipeline",
    "run_real_evaluation",
    "run_synthetic_evaluation",
    "segment_trees",
    "sha256_file",
    "statistical_outlier_mask",
    "validate_points",
    "voxel_downsample",
    "write_ply_ascii",
]
