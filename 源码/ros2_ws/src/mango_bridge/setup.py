from setuptools import setup

package_name = "mango_bridge"

# data_files 使用相对路径；colcon 从包目录执行 setup.py。
setup(
    name=package_name,
    version="0.1.0",
    packages=[package_name],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/config", [
            "config/bridge.yaml",
            "config/odom_bridge.yaml",
            "config/ros_gz_bridge.yaml",
        ]),
        ("share/" + package_name + "/waypoints", [
            "waypoints/example_square_ned.json",
        ]),
        ("share/" + package_name + "/launch", [
            "launch/bridge.launch.py",
        ]),
        ("share/" + package_name + "/scripts", [
            "scripts/start_multi_sitl.sh",
        ]),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="罗舜游",
    maintainer_email="maintainer@example.com",
    description="PX4 offboard/RTL 与 NED->ENU 桥接；单机 SITL 已验证，多机飞行/HITL 未验证",
    license="MIT",
    entry_points={
        "console_scripts": [
            "px4_offboard_node = mango_bridge.px4_offboard_node:main",
            "flight_control_node = mango_bridge.flight_control_node:main",
            "vehicle_status_gate = mango_bridge.vehicle_status_gate:main",
            "odom_bridge_node = mango_bridge.odom_bridge:main",
        ],
    },
)
