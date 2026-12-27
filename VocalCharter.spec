# Build from the project root with PyInstaller VocalCharter.spec -- --console or --windowed.
import argparse
from importlib.util import find_spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

parser = argparse.ArgumentParser()
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--console", action="store_true", help="Show a debugging console")
mode.add_argument("--windowed", action="store_true", help="Build the desktop release (default)")
options = parser.parse_args()

datas = []
binaries = []
hiddenimports = collect_submodules("vocalcharter")
for package in ("PySide6", "torch", "torchaudio", "demucs", "stable_whisper", "whisper",
                "soxr", "lazy_loader"):
    package_data, package_binaries, modules = collect_all(package)
    datas.extend(package_data)
    binaries.extend(package_binaries)
    hiddenimports.extend(modules)

for package in ("torchcrepe", "pyphen", "librosa"):
    datas.extend(collect_data_files(package))

for package in ("soxr", "numpy", "scipy", "llvmlite"):
    package_dir = Path(find_spec(package).origin).parent
    dll_dir = package_dir.with_name(package + ".libs")
    if dll_dir.is_dir():
        binaries.append((str(dll_dir), dll_dir.name))

a = Analysis(
    ["launch.py"],
    pathex=[SPECPATH],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tensorflow", "torchvision", "cv2", "pytest", "openpyxl"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="VocalCharter",
          console=options.console, strip=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="VocalCharter", strip=False, upx=False)
