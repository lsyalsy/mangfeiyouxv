"""启动 PX4 offboard/位姿桥接；默认不解锁。

示例（Ubuntu，构建并 source 后）::

    ros2 launch mango_bridge bridge.launch.py namespace:=px4_1 \
      target_system:=2 waypoints_file:=/abs/path/waypoints.json \
      enable_mission:=false use_sim_time:=true

``namespace`` 会同时作用于节点和相对 PX4 话题；应与 PX4_UXRCE_DDS_NS、
ROS_NAMESPACE 保持一致。launch 不启动 PX4、Agent 或 Gazebo。
"""

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    package_share = Path(get_package_share_directory("mango_bridge"))
    default_params = str(package_share / "config" / "bridge.yaml")
    default_odom_params = str(package_share / "config" / "odom_bridge.yaml")
    default_waypoints = str(package_share / "waypoints" / "example_square_ned.json")

    namespace = LaunchConfiguration("namespace")
    target_system = LaunchConfiguration("target_system")
    waypoints_file = LaunchConfiguration("waypoints_file")
    enable_mission = LaunchConfiguration("enable_mission")
    use_sim_time = LaunchConfiguration("use_sim_time")
    publish_pose = LaunchConfiguration("publish_pose")
    start_odom_bridge = LaunchConfiguration("start_odom_bridge")
    params_file = LaunchConfiguration("params_file")
    odom_params_file = LaunchConfiguration("odom_params_file")

    return LaunchDescription([
        DeclareLaunchArgument(
            "namespace", default_value="",
            description="ROS/PX4 命名空间，例如 px4_1；空前缀仅适合单机"
        ),
        DeclareLaunchArgument(
            "target_system", default_value="1",
            description="PX4 MAV_SYS_ID；实例 i 通常为 i+1"
        ),
        DeclareLaunchArgument(
            "waypoints_file", default_value=default_waypoints,
            description="本地 NED 航点 JSON；示例是 SYNTHETIC_TEST，不是果园航线"
        ),
        DeclareLaunchArgument(
            "enable_mission", default_value="false",
            description="危险：true 才允许请求 Offboard/Arm；默认只监听"
        ),
        DeclareLaunchArgument(
            "use_sim_time", default_value="true",
            description="SITL 使用 /clock 时为 true；真机通常为 false"
        ),
        DeclareLaunchArgument(
            "publish_pose", default_value="true",
            description="offboard 节点是否同时发布 inspection/uav_pose"
        ),
        DeclareLaunchArgument(
            "start_odom_bridge", default_value="false",
            description="需要独立 odom_bridge 时为 true；与 offboard 同时发布同一姿态话题会重复"
        ),
        DeclareLaunchArgument(
            "params_file", default_value=default_params,
            description="offboard 参数 YAML；其中 auto_start 会被 enable_mission 覆盖"
        ),
        DeclareLaunchArgument(
            "odom_params_file", default_value=default_odom_params,
            description="独立 odom_bridge 的参数 YAML"
        ),
        Node(
            package="mango_bridge",
            executable="px4_offboard_node",
            name="px4_offboard",
            namespace=namespace,
            output="screen",
            parameters=[
                params_file,
                {
                    "waypoints_file": waypoints_file,
                    "auto_start": ParameterValue(enable_mission, value_type=bool),
                    "target_system": ParameterValue(target_system, value_type=int),
                    "use_sim_time": ParameterValue(use_sim_time, value_type=bool),
                    "publish_pose": ParameterValue(publish_pose, value_type=bool),
                },
            ],
        ),
        Node(
            package="mango_bridge",
            executable="odom_bridge_node",
            name="odom_bridge",
            namespace=namespace,
            output="screen",
            condition=IfCondition(start_odom_bridge),
            parameters=[
                odom_params_file,
                {"use_sim_time": ParameterValue(use_sim_time, value_type=bool)},
            ],
        ),
    ])
