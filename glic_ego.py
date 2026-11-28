#!/usr/bin/env python3
"""
glic-ego — 在 ego lite 浏览器里启用 Gemini 侧边栏（Glic）

ego lite（Citro Labs）基于 Chromium 定制，内核里完整保留了 Glic 的代码：
  GlicButtonController / GlicContextualCueing / is_glic_eligible /
  glic.profile_enablement / chrome://glic/* 全都在。

但发布版把开关关掉了，而且每个 profile 都留着「已拒绝」记忆缓存。
本脚本把 16 个 profile 一次性全部打开，让所有账号都能用。

与 Chrome 版的差别（重要）：
  ego 的 variations_country 本来就是 US，不会像 Chrome 那样被覆写回 cn。
  所以**不需要锁文件**，只需改配置 + 带 --enable-features 启动。

用法
----
  python glic_ego.py            # 体检（只读）
  python glic_ego.py apply      # 一键开启（所有 profile）
  python glic_ego.py launch     # 带开关启动
  python glic_ego.py unlock     # 撤销（还原本地偏好）
  python glic_ego.py shortcut   # 桌面快捷方式
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

TS = time.strftime("%Y%m%d-%H%M%S")

COUNTRY_ID_CN = 17230
COUNTRY_ID_US = 21843

# ego 特有的启动参数
LAUNCH_ARGS = [
    "--enable-features=Glic",
    "--variations-override-country=us",
]

EXE_CANDIDATES = [
    r"C:\Program Files\Citro Labs\ego lite\Application\ego.exe",
    r"C:\Program Files (x86)\Citro Labs\ego lite\Application\ego.exe",
]
USER_DATA_CANDIDATES = [
    os.path.expandvars(r"%LOCALAPPDATA%\Citro Labs\ego lite\User Data"),
]

PROC_NAME = "ego.exe"


# ---------- 定位 ----------

def find_exe():
    for p in EXE_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def find_user_data():
    for p in USER_DATA_CANDIDATES:
        if os.path.exists(os.path.join(p, "Local State")):
            return p
    return None


def version_string():
    """ego 的版本号被改写成了 0.6.4.22，用它当 permanent_consistency 的版本位。"""
    exe = find_exe()
    if not exe:
        return "0.6.4.22"
    try:
        return subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-Item '" + exe + "').VersionInfo.ProductVersion"],
            capture_output=True, text=True, timeout=20,
        ).stdout.strip() or "0.6.4.22"
    except Exception:
        return "0.6.4.22"


# ---------- 进程 ----------

def proc_pids(name=PROC_NAME):
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Process -Name '" + name[:-4] + "' -ErrorAction SilentlyContinue | "
             "Select-Object -ExpandProperty Id"],
            capture_output=True, text=True, timeout=25,
        ).stdout
        return [int(x) for x in out.split() if x.strip().isdigit()]
    except Exception:
        return []


def running():
    return bool(proc_pids())


def quit_app(timeout=45):
    if not running():
        return True
    subprocess.run(["taskkill", "/IM", PROC_NAME, "/T"],
                   capture_output=True, timeout=30)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not running():
            return True
        time.sleep(0.7)
    subprocess.run(["taskkill", "/F", "/IM", PROC_NAME, "/T"],
                   capture_output=True, timeout=30)
    t0 = time.time()
    while time.time() - t0 < 15:
        if not running():
            return True
        time.sleep(0.5)
    return not running()


def features_active():
    """确认启动参数里带了 --enable-features=Glic"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='" + PROC_NAME + "'\" | "
             "Where-Object { $_.CommandLine -like '*enable-features*Glic*' } | "
             "Select-Object -First 1 -ExpandProperty ProcessId"],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        return bool(out)
    except Exception:
        return False


# ---------- 读写 ----------

def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, data):
    tmp = path + ".tmp-fix"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)


def profile_dirs(ud):
    out = []
    for n in sorted(os.listdir(ud)):
        if n == "Default" or re.fullmatch(r"Profile \d+", n):
            if os.path.isdir(os.path.join(ud, n)):
                out.append(n)
    return out


def read_pref(ud, name):
    p = os.path.join(ud, name, "Preferences")
    if not os.path.exists(p):
        return None
    try:
        return load(p)
    except Exception:
        return None


# ---------- 体检 ----------

def cmd_doctor():
    ud = find_user_data()
    exe = find_exe()
    ok = True

    print("=" * 62)
    print(" ego lite — Gemini 侧边栏（Glic）体检")
    print("=" * 62)

    if not exe:
        print("[FAIL] 找不到 ego.exe"); return 1
    if not ud:
        print("[FAIL] 找不到 User Data"); return 1
    print("[ OK ] ego.exe      ", exe)
    print("[ OK ] User Data    ", ud)
    print("[ OK ] 版本         ", version_string())

    d = load(os.path.join(ud, "Local State"))

    # 进程 / 启动参数
    r = running()
    fa = features_active()
    if r:
        if fa:
            print("[ OK ] 启动参数      运行中，--enable-features=Glic 已生效")
        else:
            print("[FAIL] 启动参数      运行中但没带 --enable-features=Glic")
            ok = False
    else:
        print("[WARN] 启动参数      ego 未运行")

    # 国家
    vc = (d.get("variations_country") or "").lower()
    if vc == "us":
        print("[ OK ] variations_country        us")
    else:
        print("[FAIL] variations_country        %r（应为 us）" % d.get("variations_country"))
        ok = False

    # enabled_labs_experiments：ego 不认 glic 条目（运行时会丢弃），
    # 功能由启动参数提供，这里仅作信息展示，不作为失败项
    labs = (d.get("browser") or {}).get("enabled_labs_experiments")
    print("[info] enabled_labs_experiments  %r  (ego 不收 glic 条目，靠启动参数)" % (labs,))

    # 每个 profile
    print()
    print("各 profile：")
    ic = (d.get("profile") or {}).get("info_cache", {}) or {}
    for name in profile_dirs(ud):
        elig = (ic.get(name) or {}).get("is_glic_eligible")
        pd = read_pref(ud, name)
        na = cid = rs = None
        label = ""
        if pd is not None:
            g = pd.get("glic") or {}
            na = g.get("previously_not_allowed")
            cid = pd.get("countryid_at_install")
            rs = (g.get("profile_enablement") or {}).get("last_ready_state")
            label = (ic.get(name) or {}).get("name") or ""
        # 区分两种「不合格」：
        #   - 配置没改好（cid/prev_na/elig 应为 true）→ 真问题
        #   - 没登录 Google 账号 → Glic 按设计不给资格，本地改不了，属正常
        signed_in = bool((ic.get(name) or {}).get("user_name"))
        cfg_bad = (na is True) or (cid == COUNTRY_ID_CN)
        if cfg_bad or (elig is not True and signed_in):
            ok = False
            status = "问题"
        elif elig is not True:
            status = "跳过"   # 未登录账号
        else:
            status = "OK "
        print("  [%s] %-11s %-10s eligible=%-5s prev_na=%-5s cid=%s ready=%s%s"
              % (status, name, label[:10], elig, na, cid, rs,
                 "" if signed_in else "  (未登录)"))

    # 统计
    blocked = [n for n in profile_dirs(ud)
               if (ic.get(n) or {}).get("is_glic_eligible") is not True
               and not (ic.get(n) or {}).get("user_name")]

    print()
    print("-" * 62)
    if ok:
        print("结论：配置已全部就绪，登录账号的 profile 都可用。")
        if blocked:
            print("      注：%s 未登录 Google 账号，Glic 按设计不给资格，" % ", ".join(blocked))
            print("          在该 profile 里登录后即可使用。")
    else:
        print("结论：还有配置没改好的项 —— 跑  python glic_ego.py apply")
    return 0 if ok else 1


# ---------- 开启 ----------

def cmd_apply(relaunch=True):
    ud = find_user_data()
    if not ud:
        sys.exit("找不到 ego User Data")
    ls = os.path.join(ud, "Local State")
    ver = version_string()

    if running():
        print("正在退出 ego ...")
        if not quit_app():
            sys.exit("ego 没能退出，请手动结束进程后再跑。")
        print("已退出。")

    # 备份
    shutil.copy2(ls, ls + ".bak." + TS)
    print("已备份:", ls + ".bak." + TS)

    d = load(ls)

    # 1) 国家码固定 US（ego 本来就是，稳妥起见再写一次）
    d["variations_country"] = "us"
    d["variations_permanent_consistency_country"] = [ver, "us"]

    # 2) 不写 enabled_labs_experiments：实测 ego 运行时会丢弃不认识的条目
    #    （chrome://flags 里也没有 glic 项），功能靠启动参数 --enable-features 提供

    # 3) 所有 profile 资格置真
    ic = (d.setdefault("profile", {}).setdefault("info_cache", {}))
    for name in profile_dirs(ud):
        ic.setdefault(name, {})["is_glic_eligible"] = True

    # 4) 顶层 glic 启动器
    d.setdefault("glic", {})["launcher_enabled"] = True

    save(ls, d)
    print("Local State: variations_country=us, is_glic_eligible 全部 true")

    # 5) 逐个 profile 清负面缓存
    changed_count = 0
    for name in profile_dirs(ud):
        pref = os.path.join(ud, name, "Preferences")
        pd = read_pref(ud, name)
        if pd is None:
            continue
        changed = []
        if pd.get("countryid_at_install") == COUNTRY_ID_CN:
            pd["countryid_at_install"] = COUNTRY_ID_US
            changed.append("cid CN->US")
        g = pd.get("glic")
        if isinstance(g, dict):
            if g.pop("previously_not_allowed", None) is not None:
                changed.append("清 negative cache")
            en = g.get("profile_enablement")
            if isinstance(en, dict) and en.get("last_ready_state") == 5:
                en["last_ready_state"] = 3
                changed.append("ready 5->3")
        if changed:
            shutil.copy2(pref, pref + ".bak." + TS)
            save(pref, pd)
            changed_count += 1
            print("  [%-11s] %s" % (name, ", ".join(changed)))

    print("共处理 %d 个 profile。" % changed_count)

    if relaunch:
        cmd_launch()


def cmd_launch():
    if running():
        print("ego 已经在运行 —— 启动参数传不进去。")
        print("请先完全退出 ego，或直接跑 apply。")
        return False
    exe = find_exe()
    if not exe:
        print("找不到 ego.exe")
        return False

    cmd = [exe] + LAUNCH_ARGS
    print("启动:", " ".join(cmd))
    subprocess.Popen(cmd, close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS |
                     subprocess.CREATE_NEW_PROCESS_GROUP)

    for _ in range(20):
        time.sleep(1)
        if features_active():
            print("ego 已启动，--enable-features=Glic 生效。")
            return True
    print("启动后没检测到 Glic 参数，请手动执行：")
    print('  "' + exe + '" ' + " ".join(LAUNCH_ARGS))
    return False


def cmd_unlock():
    ud = find_user_data()
    if not ud:
        sys.exit("找不到 ego User Data")
    ls = os.path.join(ud, "Local State")

    if running():
        print("正在退出 ego ...")
        quit_app()

    d = load(ls)
    browser = d.setdefault("browser", {})
    labs = browser.get("enabled_labs_experiments") or []
    browser["enabled_labs_experiments"] = [
        x for x in labs if not str(x).lower().startswith("glic")]
    save(ls, d)
    print("已移除 glic lab 开关。下次不带 --enable-features=Glic 启动即恢复原状。")
    print("（各 profile 的偏好改动已留备份 *.bak.%s，需要完全还原可手动覆盖）" % TS)


def cmd_shortcut():
    exe = find_exe()
    if not exe:
        sys.exit("找不到 ego.exe")
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    lnk = os.path.join(desktop, "ego (Gemini).lnk")
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('" + lnk + "'); "
        "$s.TargetPath = '" + exe + "'; "
        "$s.Arguments = '" + " ".join(LAUNCH_ARGS) + "'; "
        "$s.WorkingDirectory = '" + os.path.dirname(exe) + "'; "
        "$s.IconLocation = '" + exe + ",0'; "
        "$s.Description = 'ego lite with Gemini sidebar enabled'; "
        "$s.Save(); Write-Output 'ok'"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True, timeout=40)
    print("已创建快捷方式:", lnk) if "ok" in r.stdout else print("失败:", (r.stderr or r.stdout)[:300])


def main():
    ap = argparse.ArgumentParser(
        prog="glic-ego",
        description="在 ego lite 里启用 Gemini 侧边栏（Glic），一次打开所有 profile。",
    )
    ap.add_argument("action", nargs="?", default="doctor",
                    choices=["doctor", "apply", "launch", "unlock", "shortcut", "on", "off"])
    ap.add_argument("--no-launch", action="store_true")
    a = ap.parse_args()
    act = {"on": "apply", "off": "unlock"}.get(a.action, a.action)

    if act == "doctor":
        sys.exit(cmd_doctor())
    elif act == "apply":
        cmd_apply(relaunch=not a.no_launch)
    elif act == "launch":
        sys.exit(0 if cmd_launch() else 1)
    elif act == "unlock":
        cmd_unlock()
    elif act == "shortcut":
        cmd_shortcut()


if __name__ == "__main__":
    main()
