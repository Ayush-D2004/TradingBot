import sys
import platform
import configparser

# Check if we are compiling with MinGW on Windows
is_mingw = False
if platform.system() == "Windows":
    if any("mingw" in arg.lower() for arg in sys.argv):
        is_mingw = True
    else:
        try:
            config = configparser.ConfigParser()
            config.read("setup.cfg")
            if config.has_option("build", "compiler") and "mingw" in config.get("build", "compiler").lower():
                is_mingw = True
            elif config.has_option("build_ext", "compiler") and "mingw" in config.get("build_ext", "compiler").lower():
                is_mingw = True
        except Exception:
            pass

if is_mingw:
    try:
        import pybind11.setup_helpers
        pybind11.setup_helpers.WIN = False
        pybind11.setup_helpers.STD_TMPL = "-std=c++{}"
    except ImportError:
        pass

from setuptools import setup
from pybind11.setup_helpers import Pybind11Extension, build_ext

__version__ = "0.0.1"

extra_args = ["-O3", "-march=native", "-ffast-math"]

if platform.system() == "Windows":
    extra_args.append("-std=c++17")

ext_modules = [
    Pybind11Extension(
        "quantbot._ccore",
        [
            "cpp/bindings/bindings.cpp",
            "cpp/src/order_book.cpp",
            "cpp/src/feature_engine.cpp",
            "cpp/src/backtest_engine.cpp",
        ],
        define_macros=[("VERSION_INFO", __version__)],
        extra_compile_args=extra_args,
        include_dirs=["cpp/include"],
    ),
]

setup(
    ext_modules=ext_modules,
    cmdclass={"build_ext": build_ext},
    zip_safe=False,
)