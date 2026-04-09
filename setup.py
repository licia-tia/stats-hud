from setuptools import find_packages, setup


setup(
    name="stats-hud",
    version="0.1.0",
    description="Terminal HUD and CLI monitor for Stats.app sensors",
    long_description=open("README.md", encoding="utf-8").read(),
    long_description_content_type="text/markdown",
    author="licia",
    license="MIT",
    python_requires=">=3.9",
    install_requires=[
        "prompt_toolkit>=3.0.52",
    ],
    package_dir={"": "src"},
    packages=find_packages(where="src"),
    entry_points={
        "console_scripts": [
            "stats-hud=stats_hud.cli:main",
        ]
    },
)
