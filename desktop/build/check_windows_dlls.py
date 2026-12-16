"""Check that every Windows binary in a staged build can find the DLLs it imports.

    python desktop/build/check_windows_dlls.py dist/upgrade-windows

A DLL counts as found if it is part of Windows itself, sits next to the binary,
sits next to python.exe / node.exe / ollama.exe, or is shipped elsewhere in the
same top-level package (wheels repaired by delvewheel register their *.libs
folder with os.add_dll_directory). Anything else would fail to load on a clean
Windows 10/11 PC, e.g. the Visual C++ runtime (msvcp140.dll) when no package
bundles it. Exit code 1 if something is missing. Needs `pip install pefile`.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

import pefile

# Part of Windows 10/11 (or of the GPU driver, for vulkan-1 / nvcuda).
SYSTEM = {
    "kernel32", "user32", "advapi32", "ws2_32", "ucrtbase", "ntdll", "shell32", "ole32",
    "oleaut32", "gdi32", "gdiplus", "crypt32", "bcrypt", "bcryptprimitives", "secur32",
    "msvcrt", "comdlg32", "shlwapi", "version", "winmm", "iphlpapi", "setupapi", "dbghelp",
    "psapi", "rpcrt4", "userenv", "ncrypt", "dxgi", "d3d11", "d3d12", "d3dcompiler_47",
    "dwmapi", "comctl32", "imm32", "normaliz", "wldap32", "netapi32", "opengl32", "uxtheme",
    "powrprof", "winhttp", "wininet", "mswsock", "dnsapi", "cfgmgr32", "vulkan-1", "nvcuda",
    "dwrite", "d2d1", "windowscodecs", "usp10", "msimg32", "winspool", "propsys", "shcore",
    "wintrust", "credui", "authz", "mpr", "netutils", "srvcli", "wtsapi32", "dbgeng",
    "ntdll", "kernelbase", "advapi32", "mscoree", "msi", "wsock32", "dciman32", "glu32",
    "hid", "dinput8", "xinput1_4", "avrt", "mfplat", "mfreadwrite", "mf", "ksuser", "ole32",
    "comsvcs", "oleacc", "msvfw32", "avicap32", "winusb", "esent", "pdh", "wevtapi",
    "dxcore", "directml", "api-ms-win-core-path-l1-1-0", "ext-ms-win-oobe-query-l1-1-0",
    "dbgcore", "rstrtmgr", "sspicli", "wer", "cabinet", "tdh", "virtdisk", "fltlib",
    "aclui", "activeds", "dsound", "lz32", "ntdsapi", "odbc32", "rasapi32", "combase",
    "ktmw32", "loadperf", "query", "sfc", "urlmon", "winspool.drv",
    "python3", "python312",  # provided by the bundled Python
}

# Only needed by parts of these packages that Upgrade never loads.
OPTIONAL = {
    "mfc140u",           # pywin32's Pythonwin GUI
    "tbb12",             # numba's optional TBB threading layer
    "pywintypes312", "pythoncom312",  # pywin32, located at runtime by pywin32_bootstrap
}


def is_system(name: str) -> bool:
    n = name.lower().removesuffix(".dll")
    return n in SYSTEM or n in OPTIONAL or n.startswith(("api-ms-win-", "ext-ms-win-"))


def main(stage: Path) -> int:
    binaries = [p for p in stage.rglob("*") if p.suffix.lower() in (".dll", ".pyd", ".exe") and p.is_file()]
    by_name: dict[str, list[Path]] = defaultdict(list)
    for p in binaries:
        by_name[p.name.lower()].append(p)
    app_dirs = [stage / "python", stage / "node", stage / "ollama"]

    def top_package(p: Path) -> Path:
        rel = p.relative_to(stage).parts
        if len(rel) > 4 and rel[:3] == ("python", "Lib", "site-packages"):
            return stage.joinpath(*rel[:4])
        return stage / rel[0]

    missing: dict[str, set[str]] = defaultdict(set)
    for p in binaries:
        try:
            pe = pefile.PE(str(p), fast_load=True)
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        except pefile.PEFormatError:
            continue
        for entry in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
            dll = entry.dll.decode(errors="replace")
            if is_system(dll):
                continue
            here = by_name.get(dll.lower(), [])
            pkg = top_package(p)
            libs = pkg.with_name(pkg.name.split("-")[0] + ".libs")  # delvewheel's folder
            if any(h.parent == p.parent or h.parent in app_dirs or pkg in h.parents
                   or h.parent == libs or h.parent.name.endswith(".libs") and h.parent.parent == pkg.parent
                   for h in here):
                continue
            missing[dll].add(str(p.relative_to(stage)))
        pe.close()

    print(f"checked {len(binaries)} binaries")
    for dll, users in sorted(missing.items()):
        print(f"MISSING {dll} <- {len(users)} file(s), e.g. {sorted(users)[0]}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
