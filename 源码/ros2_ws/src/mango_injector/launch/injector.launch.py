from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    library = LaunchConfiguration("library")
    mode = LaunchConfiguration("mode")
    return LaunchDescription([
        DeclareLaunchArgument("library", description="事件库 JSON 绝对路径"),
        DeclareLaunchArgument("mode", default_value="time",
                              description="time / pose / manual"),
        Node(
            package="mango_injector",
            executable="injector_node",
            name="mango_injector",
            output="screen",
            parameters=[{
                "library": library,
                "mode": mode,
            }],
        ),
    ])
