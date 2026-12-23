# Build the desktop app from the repository root:  pyinstaller --noconfirm desktop/blockwarden.spec
# Output: dist/Blockwarden/ (keep the whole folder together; the app runs from it).
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent  # SPECPATH is provided by PyInstaller

a = Analysis(
    [str(ROOT / "desktop" / "blockwarden_desktop.py")],
    pathex=[str(ROOT), str(ROOT / "helper"), str(ROOT / "portal")],
    # The panel finds its files next to its code, so they must sit at the same relative place in the bundle.
    datas=[(str(ROOT / "portal" / "static"), "static")],
    # uvicorn and the panel's modules are imported by name at run time, so PyInstaller cannot see them.
    hiddenimports=["psutil", *collect_submodules("uvicorn"), *collect_submodules("app")],
    excludes=["pytest", "tests"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Blockwarden", console=True)
COLLECT(exe, a.binaries, a.datas, name="Blockwarden")
