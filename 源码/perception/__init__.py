"""实拍图库审计与预测指标工具（Task 5）。

不包含模型权重、合成实拍图片或真实识别结果。
"""

# 保留子模块为属性，但不在包导入时执行它们，避免 python -m 重复执行警告。
__all__ = ["evaluate_predictions", "gallery_audit"]
