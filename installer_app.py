"""Standalone Windows GUI Installer for VideDown (VideDown-Setup.exe)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import winreg
import zipfile
from pathlib import Path

APP_NAME = "TikTokDown"
DISPLAY_NAME = "TikTok Down"
APP_VERSION = "1.1.0"
PUBLISHER = "TikTok Down"


def resource_path(name: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / name  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent / "build" / name


def default_install_dir() -> Path:
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return local / "Programs" / APP_NAME


def desktop_dir() -> Path:
    # Query actual Windows Shell Desktop folder (works even if OneDrive redirects Desktop)
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "Desktop")
            expanded = os.path.expandvars(val)
            if os.path.isdir(expanded):
                return Path(expanded)
    except OSError:
        pass
    return Path.home() / "Desktop"


def start_menu_dir() -> Path:
    appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def create_shortcut(lnk_path: Path, target_exe: Path, icon_path: Path, desc: str) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
        f"$s.TargetPath = '{str(target_exe).replace(chr(39), chr(39)*2)}'; "
        f"$s.WorkingDirectory = '{str(target_exe.parent).replace(chr(39), chr(39)*2)}'; "
        f"$s.IconLocation = '{str(icon_path).replace(chr(39), chr(39)*2)},0'; "
        f"$s.Description = '{desc.replace(chr(39), chr(39)*2)}'; "
        "$s.Save()"
    )
    cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        check=True,
        creationflags=cf,
    )


def register_uninstaller(install_dir: Path, exe_path: Path, icon_path: Path) -> None:
    uninstall_ps = install_dir / "uninstall.ps1"
    desktop_lnk = desktop_dir() / f"{DISPLAY_NAME}.lnk"
    start_lnk = start_menu_dir() / f"{DISPLAY_NAME}.lnk"
    uninstall_ps.write_text(
        f"""$ErrorActionPreference = 'SilentlyContinue'
Stop-Process -Name '{APP_NAME}' -Force
Start-Sleep -Milliseconds 500
Remove-Item -LiteralPath '{desktop_lnk}' -Force
Remove-Item -LiteralPath '{start_lnk}' -Force
Remove-Item -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{APP_NAME}' -Force
Start-Process cmd.exe -WindowStyle Hidden -ArgumentList '/c timeout /t 2 /nobreak >nul & rmdir /s /q "{install_dir}"'
""",
        encoding="utf-8",
    )
    uninstall_cmd = f'powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{uninstall_ps}"'
    key_path = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_NAME}"
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, f"{DISPLAY_NAME} 全平台视频下载")
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
            winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
            winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(icon_path))
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
            winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, uninstall_cmd)
            winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
    except OSError:
        pass


def perform_install(
    install_dir: Path,
    make_desktop: bool = True,
    make_start_menu: bool = True,
    on_progress=None,
) -> Path:
    payload = resource_path("videdown_app.zip")
    if not payload.is_file():
        raise FileNotFoundError(f"找不到安装包数据文件：{payload}")

    if on_progress:
        on_progress(5, "正在准备安装目录...")

    # Stop any running instance cleanly before overwriting files
    cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    subprocess.run(
        ["taskkill", "/F", "/IM", f"{APP_NAME}.exe"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=cf,
    )

    if install_dir.exists():
        shutil.rmtree(install_dir, ignore_errors=True)
    install_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(payload, "r") as zf:
        members = zf.infolist()
        total = max(1, len(members))
        for i, m in enumerate(members, 1):
            zf.extract(m, install_dir)
            if on_progress and (i % 15 == 0 or i == total):
                pct = 10 + int((i / total) * 78)
                on_progress(pct, f"正在解压程序文件 ({i}/{total})...")

    exe_path = install_dir / f"{APP_NAME}.exe"
    icon_path = install_dir / "_internal" / "assets" / "app_icon.ico"
    if not icon_path.exists():
        icon_path = exe_path

    if on_progress:
        on_progress(92, "正在创建桌面与开始菜单快捷方式...")

    if make_desktop:
        # Remove legacy VideDown desktop shortcut if upgrading
        old_lnk = desktop_dir() / "VideDown.lnk"
        try:
            if old_lnk.exists():
                old_lnk.unlink()
        except OSError:
            pass
        create_shortcut(desktop_dir() / f"{DISPLAY_NAME}.lnk", exe_path, icon_path, "TikTok Down 全平台视频下载")
    if make_start_menu:
        create_shortcut(start_menu_dir() / f"{DISPLAY_NAME}.lnk", exe_path, icon_path, "TikTok Down 全平台视频下载")

    register_uninstaller(install_dir, exe_path, icon_path)
    if on_progress:
        on_progress(100, "安装完成！")
    return exe_path


def run_gui() -> int:
    import ctypes
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    root.title(f"安装 {DISPLAY_NAME} {APP_VERSION}")
    root.resizable(False, False)
    bg = "#E6E8EC"
    card_bg = "#EFF1F4"
    ink = "#1C1E24"
    muted = "#6C717D"
    root.configure(bg=bg)

    ico = resource_path("app_icon.ico")
    if ico.is_file():
        try:
            root.iconbitmap(str(ico))
        except Exception:
            pass

    # Blend Windows 11 titlebar with #E6E8EC
    if sys.platform == "win32":
        try:
            root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            c = ctypes.c_uint(0x00ECE8E6)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(c), ctypes.sizeof(c))
        except Exception:
            pass

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TProgressbar", troughcolor="#DDE0E6", background="#1D1F25", thickness=10, borderwidth=0)

    outer = tk.Frame(root, bg=card_bg, bd=0, highlightthickness=1, highlightbackground="#FFFFFF")
    outer.pack(fill="both", expand=True, padx=18, pady=18)

    tk.Label(outer, text="TIKTOK DOWN", bg=card_bg, fg=ink, font=("Microsoft YaHei UI", 17, "bold")).pack(
        anchor="w", padx=24, pady=(18, 2)
    )
    tk.Label(
        outer,
        text=f"全平台视频与音频桌面下载器 · v{APP_VERSION} 安装向导",
        bg=card_bg,
        fg=muted,
        font=("Microsoft YaHei UI", 10),
    ).pack(anchor="w", padx=24, pady=(0, 14))

    tk.Label(outer, text="安装位置：", bg=card_bg, fg=ink, font=("Microsoft YaHei UI", 10, "bold")).pack(
        anchor="w", padx=24
    )
    path_row = tk.Frame(outer, bg=card_bg)
    path_row.pack(fill="x", padx=24, pady=(6, 12))

    dir_var = tk.StringVar(value=str(default_install_dir()))
    entry = tk.Entry(
        path_row,
        textvariable=dir_var,
        bg="#E1E4E9",
        fg=ink,
        relief="flat",
        font=("Microsoft YaHei UI", 9),
    )
    entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))

    def pick_dir():
        d = filedialog.askdirectory(initialdir=dir_var.get(), title="选择安装目录")
        if d:
            dir_var.set(os.path.normpath(os.path.join(d, APP_NAME)))

    btn_browse = tk.Button(
        path_row, text="更改...", command=pick_dir, bg="#E6E8EC", fg=ink, relief="flat",
        padx=12, pady=4, font=("Microsoft YaHei UI", 9), cursor="hand2"
    )
    btn_browse.pack(side="right")

    desktop_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)
    chk_frame = tk.Frame(outer, bg=card_bg)
    chk_frame.pack(fill="x", padx=24, pady=(0, 12))
    tk.Checkbutton(
        chk_frame, text="创建桌面快捷方式（双击桌面图标直接打开）", variable=desktop_var,
        bg=card_bg, fg=ink, activebackground=card_bg, selectcolor="#FFFFFF",
        font=("Microsoft YaHei UI", 9)
    ).pack(anchor="w")
    tk.Checkbutton(
        chk_frame, text="安装完成后立即启动 TikTok Down", variable=launch_var,
        bg=card_bg, fg=ink, activebackground=card_bg, selectcolor="#FFFFFF",
        font=("Microsoft YaHei UI", 9)
    ).pack(anchor="w", pady=(2, 0))

    status_var = tk.StringVar(value="准备就绪，点击下方按钮即可快速安装（无需管理员权限）")
    tk.Label(outer, textvariable=status_var, bg=card_bg, fg=muted, font=("Microsoft YaHei UI", 9)).pack(
        anchor="w", padx=24, pady=(0, 6)
    )
    pbar = ttk.Progressbar(outer, mode="determinate", maximum=100)
    pbar.pack(fill="x", padx=24, pady=(0, 14))

    btn_row = tk.Frame(outer, bg=card_bg)
    btn_row.pack(fill="x", padx=24, pady=(0, 16))

    installed_exe: list[Path] = []

    def do_install():
        btn_install.config(state="disabled", text="正在安装...")
        btn_browse.config(state="disabled")
        target = Path(dir_var.get().strip() or str(default_install_dir()))

        def worker():
            try:
                exe = perform_install(
                    target,
                    make_desktop=desktop_var.get(),
                    make_start_menu=True,
                    on_progress=lambda pct, msg: root.after(0, lambda p=pct, m=msg: (pbar.configure(value=p), status_var.set(m))),
                )
                installed_exe.append(exe)
                def finish():
                    btn_install.config(state="normal", text="完成并关闭", command=on_finish)
                    status_var.set("安装成功！已创建桌面快捷方式，随时可双击打开。")
                root.after(0, finish)
            except Exception as e:
                def fail():
                    btn_install.config(state="normal", text="重新安装")
                    btn_browse.config(state="normal")
                    messagebox.showerror("安装失败", str(e))
                root.after(0, fail)

        threading.Thread(target=worker, daemon=True).start()

    def on_finish():
        if launch_var.get() and installed_exe and installed_exe[0].is_file():
            subprocess.Popen([str(installed_exe[0])], cwd=str(installed_exe[0].parent))
        root.destroy()

    btn_install = tk.Button(
        btn_row,
        text="一键安装到桌面",
        command=do_install,
        bg="#1D1F25",
        fg="#FFFFFF",
        activebackground="#2C303A",
        activeforeground="#FFFFFF",
        relief="flat",
        padx=22,
        pady=8,
        font=("Microsoft YaHei UI", 10, "bold"),
        cursor="hand2",
    )
    btn_install.pack(side="right")

    tk.Button(
        btn_row, text="取消", command=root.destroy, bg="#E6E8EC", fg=ink, relief="flat",
        padx=16, pady=8, font=("Microsoft YaHei UI", 9), cursor="hand2"
    ).pack(side="right", padx=(0, 10))

    # Auto-fit DPI-aware size and center on screen
    root.update_idletasks()
    w = max(560, root.winfo_reqwidth() + 24)
    h = max(390, root.winfo_reqheight() + 12)
    x = max(0, (root.winfo_screenwidth() - w) // 2)
    y = max(0, (root.winfo_screenheight() - h) // 2)
    root.geometry(f"{w}x{h}+{x}+{y}")

    root.mainloop()
    return 0


def main() -> int:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    if "--silent" in sys.argv:
        exe = perform_install(default_install_dir(), make_desktop=True, make_start_menu=True)
        print("INSTALLED:", exe)
        print("DESKTOP_SHORTCUT:", desktop_dir() / f"{DISPLAY_NAME}.lnk")
        return 0
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
