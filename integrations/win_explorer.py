"""Registrasi menu konteks Windows 11 File Explorer via winreg pada HKEY_CURRENT_USER."""

from __future__ import annotations

import sys
from pathlib import Path


class WindowsExplorerIntegrator:
    """Mengelola entri menu konteks klik kanan Windows 11 tanpa memerlukan hak Administrator."""

    REGISTRY_TARGETS: tuple[str, ...] = (
        r"Software\Classes\*\shell",
        r"Software\Classes\Directory\shell",
        r"Software\Classes\Directory\Background\shell",
    )

    COMPARE_KEY_NAME = "PyMergeStudio.Compare"
    QUEUE_KEY_NAME = "PyMergeStudio.Queue"

    @staticmethod
    def is_windows() -> bool:
        """Memeriksa apakah aplikasi berjalan pada sistem operasi Windows."""
        return sys.platform.startswith("win")

    def register_context_menu(self, python_exe: str | None = None, main_script: str | Path | None = None) -> None:
        """Mendaftarkan 'Compare with PyMerge Studio' dan 'Queue for Comparison' ke HKCU."""
        if not self.is_windows():
            raise RuntimeError("Registrasi menu konteks Explorer hanya didukung pada Windows 10/11.")

        import winreg

        exe = python_exe or sys.executable
        if exe.lower().endswith("python.exe"):
            pythonw_candidate = Path(exe).with_name("pythonw.exe")
            if pythonw_candidate.exists():
                exe = str(pythonw_candidate)

        script = str(Path(main_script or Path(__file__).resolve().parents[1] / "main.py").resolve())

        for base_path in self.REGISTRY_TARGETS:
            arg_token = "%V" if base_path.endswith(r"Background\shell") else "%1"

            # 1. Entri "Compare with PyMerge Studio"
            compare_path = f"{base_path}\\{self.COMPARE_KEY_NAME}"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, compare_path) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "Compare with PyMerge Studio")
                winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, f'"{exe}",0')
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, f"{compare_path}\\command") as cmd_key:
                winreg.SetValueEx(
                    cmd_key,
                    "",
                    0,
                    winreg.REG_SZ,
                    f'"{exe}" "{script}" --open-or-pair "{arg_token}"',
                )

            # 2. Entri "Queue for Comparison"
            queue_path = f"{base_path}\\{self.QUEUE_KEY_NAME}"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, queue_path) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "Queue for Comparison (PyMerge Studio)")
                winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, f'"{exe}",0')
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, f"{queue_path}\\command") as cmd_key:
                winreg.SetValueEx(
                    cmd_key,
                    "",
                    0,
                    winreg.REG_SZ,
                    f'"{exe}" "{script}" --queue "{arg_token}"',
                )

    def unregister_context_menu(self) -> None:
        """Menghapus entri menu konteks PyMerge Studio dari HKEY_CURRENT_USER."""
        if not self.is_windows():
            raise RuntimeError("Penghapusan menu konteks Explorer hanya didukung pada Windows 10/11.")

        import winreg

        for base_path in self.REGISTRY_TARGETS:
            for key_name in (self.COMPARE_KEY_NAME, self.QUEUE_KEY_NAME):
                full_path = f"{base_path}\\{key_name}"
                self._delete_tree(winreg.HKEY_CURRENT_USER, full_path)

    @staticmethod
    def _delete_tree(root_key: int, sub_key: str) -> None:
        import winreg

        try:
            with winreg.OpenKey(root_key, sub_key, 0, winreg.KEY_ALL_ACCESS) as key:
                while True:
                    try:
                        child = winreg.EnumKey(key, 0)
                        WindowsExplorerIntegrator._delete_tree(root_key, f"{sub_key}\\{child}")
                    except OSError:
                        break
            winreg.DeleteKey(root_key, sub_key)
        except FileNotFoundError:
            return