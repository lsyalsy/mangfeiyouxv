from setuptools import setup

package_name = "mango_injector"

setup(
    name=package_name,
    version="0.1.0",
    packages=[package_name],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/config", ["config/params.yaml"]),
        ("share/" + package_name + "/launch", ["launch/injector.launch.py"]),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="罗舜游",
    maintainer_email="maintainer@example.com",
    description="事件库注入器（时间/位姿/手动三种模式）",
    license="MIT",
    entry_points={
        "console_scripts": [
            "injector_node = mango_injector.injector_node:main",
        ],
    },
)
