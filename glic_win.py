#!/usr/bin/env python3
"""
glic-win — 一键解决 Chrome「Gemini in Chrome isn't available」地区限制

Chrome 把 Gemini 侧边栏内部代号叫 Glic。它的地域门禁读的是本地四个地方：

  Local State
    |- variations_country                       必须是 "us"
    |- variations_permanent_consistency_country [version, "us"]
    |- profile.info_cache.*.is_glic_eligible    必须是 true

  Profile N/Preferences
    |- glic.previously_not_allowed              必须不存在或 false
    |- countryid_at_install                     必须是 21843 (US)

难点不在改值，而在 Chrome 每次启动都会从 Google 的 variations seed
把这些值改回 cn/false。所以两个条件缺一不可：

  1. Local State 锁成不可写（Windows: ACL Deny）
  2. Chrome 带 --variations-override-country=us 启动

只做 1 或只做 2 都会在几十秒到几分钟内失效。

用法
----
  python glic_win.py                # 体检（= doctor），只读不写
  python glic_win.py doctor         # 同上，逐项给出诊断结论
  python glic_win.py apply          # 一键修复：退出 Chrome -> 改字段 -> 清缓存 -> 加锁 -> 启动
  python glic_win.py launch         # 只带开关启动（Chrome 必须已关闭）
  python glic_win.py unlock         # 解锁还原
  python glic_win.py shortcut       # 生成桌面「Chrome (Gemini)」快捷方式
  python glic_win.py restore        # 从最近一次备份还原

退出码：0 = 一切正常；1 = 有问题（可用于脚本/CI 判断）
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

# Windows 控制台默认不是 UTF-8，中文会乱码
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

TS = time.strftime("%Y%m%d-%H%M%S")

# 这些 variations_* 字段要保留（只固定国家），其余整份 seed 丢弃
KEEP_VARIATIONS = {
    "variations_country",
    "variations_permanent_consistency_country",
}

COUNTRY_ID_CN = 17230   # "CN" = (ord('C') << 8) | ord('N')
COUNTRY_ID_US = 21843   # "US" = (ord('U') << 8) | ord('S')

OVERRIDE_ARG = "--variations-override-country=us"
READY_STATE_OK = 2      # glic.profile_enablement.last_ready_state == 2 表示就绪
READY_STATE_NOT_READY = 5

CHROME_EXE_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]

USER_DATA_CANDIDATES = [
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data"),
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome Beta\User Data"),
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome Dev\User Data"),
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome SxS\User Data"),
]

# ---------- 诊断结果收集 ----------

class Report:
    """逐项检查结果。OK / WARN / FAIL 三级。"""

    def __init__(self):
        self.rows = []

    def add(self, level, item, detail=""):
        self.rows.append((level, item, detail))

    def ok(self, item, detail=""):
        self.add("OK", item, detail)

    def warn(self, item, detail=""):
        self.add("WARN", item, detail)

    def fail(self, item, detail=""):
        self.add("FAIL", item, detail)

    def has_fail(self):
        return any(lv == "FAIL" for lv, _, _ in self.rows)

    def has_warn(self):
        return any(lv == "WARN" for lv, _, _ in self.rows)

    def render(self):
        mark = {"OK": "[ OK ]", "WARN": "[WARN]", "FAIL": "[FAIL]"}
        for level, item, detail in self.rows:
            print("%s %s" % (mark[level], item))
            if detail:
                for line in str(detail).split("\n"):
                    print("       " + line)


# ---------- 定位 ----------

def find_chrome_exe():
    for p in CHROME_EXE_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def find_user_data():
    found = [p for p in USER_DATA_CANDIDATES
             if os.path.exists(os.path.join(p, "Local State"))]
    if found:
        return found[0]
    return None


def chrome_version():
    exe = find_chrome_exe()
    if not exe:
        return "?"
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-Item '" + exe + "').VersionInfo.ProductVersion"],
            capture_output=True, text=True, timeout=20,
        ).stdout.strip()
        return out or "?"
    except Exception:
        return "?"


# ---------- 进程 ----------

def chrome_pids():
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Process chrome -ErrorAction SilentlyContinue | "
             "Select-Object -ExpandProperty Id"],
            capture_output=True, text=True, timeout=25,
        ).stdout
        return [int(x) for x in out.split() if x.strip().isdigit()]
    except Exception:
        return []


def chrome_running():
    return bool(chrome_pids())


def quit_chrome(timeout=45):
    """优雅关闭 Chrome：先 taskkill 不带 /F，超时再强杀。"""
    if not chrome_running():
        return True
    subprocess.run(["taskkill", "/IM", "chrome.exe", "/T"],
                   capture_output=True, timeout=30)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not chrome_running():
            return True
        time.sleep(0.7)
    subprocess.run(["taskkill", "/F", "/IM", "chrome.exe", "/T"],
                   capture_output=True, timeout=30)
    t0 = time.time()
    while time.time() - t0 < 15:
        if not chrome_running():
            return True
        time.sleep(0.5)
    return not chrome_running()


def override_active():
    """检查是否有带 override 开关的 chrome.exe 在跑。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
             "Where-Object { $_.CommandLine -like '*variations-override-country*' } | "
             "Select-Object -First 1 -ExpandProperty ProcessId"],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        return bool(out)
    except Exception:
        return False


# ---------- 锁（Windows 用 ACL Deny 替代 macOS 的 chflags uchg） ----------

def is_locked(path):
    """检查是否已设置我们自己的 deny ACL 条目。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "$a = Get-Acl -LiteralPath '" + path + "'; "
             "$a.Access | Where-Object { $_.AccessControlType -eq 'Deny' } | "
             "ForEach-Object { $_.IdentityReference.Value }"],
            capture_output=True, text=True, timeout=25,
        ).stdout
        return bool(out.strip())
    except Exception:
        return False


def set_lock(path, lock):
    """用 ACL Deny 阻止 Chrome 写入 Local State。

    Chrome 保存配置走「写临时文件 -> rename 覆盖」。仅 Deny(Write) 挡不住
    rename，必须同时 Deny Delete（rename 覆盖需要目标文件的 DELETE 权限）。
    Write 已隐含 WriteAttributes/WriteExtendedAttributes，所以写 Write,Delete 就够。
    """
    user = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "[System.Security.Principal.WindowsIdentity]::GetCurrent().Name"],
        capture_output=True, text=True, timeout=20,
    ).stdout.strip()
    if not user:
        print("  [警告] 取不到当前用户名，ACL 可能失败")

    if lock:
        ps = (
            "$p = '" + path + "'; "
            "$u = '" + user + "'; "
            "$a = Get-Acl -LiteralPath $p; "
            "$a.Access | Where-Object { $_.AccessControlType -eq 'Deny' } | "
            "ForEach-Object { $a.RemoveAccessRule($_) | Out-Null }; "
            "$r = New-Object System.Security.AccessControl.FileSystemAccessRule("
            "$u, 'Write,Delete', 'Deny'); "
            "$a.AddAccessRule($r) | Out-Null; "
            "Set-Acl -LiteralPath $p -AclObject $a; "
            "Write-Output 'locked'"
        )
    else:
        ps = (
            "$p = '" + path + "'; "
            "$a = Get-Acl -LiteralPath $p; "
            "$a.Access | Where-Object { $_.AccessControlType -eq 'Deny' } | "
            "ForEach-Object { $a.RemoveAccessRule($_) | Out-Null }; "
            "Set-Acl -LiteralPath $p -AclObject $a; "
            "Write-Output 'unlocked'"
        )

    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True, timeout=40)
    if r.returncode != 0:
        print("  [警告] ACL 设置失败:", (r.stderr or r.stdout).strip()[:300])
    return r.returncode == 0


def writable_probe(path):
    """真的试一下能不能写 —— ACL 是否生效的唯一可信证据。"""
    try:
        with open(path, "a"):
            pass
        return True
    except PermissionError:
        return False
    except Exception:
        return None


# ---------- 读写 ----------

def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, data):
    tmp = path + ".tmp-fix"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)


def profile_dirs(user_data):
    """Chrome 的 profile 目录：Default / Profile 1 / Profile 2 ..."""
    out = []
    for name in sorted(os.listdir(user_data)):
        if name == "Default" or re.fullmatch(r"Profile \d+", name):
            if os.path.isdir(os.path.join(user_data, name)):
                out.append(name)
    return out


def read_pref(user_data, name):
    p = os.path.join(user_data, name, "Preferences")
    if not os.path.exists(p):
        return None
    try:
        return load(p)
    except Exception:
        return None


# ---------- doctor：一键体检 ----------

def cmd_doctor(verbose=True):
    """只读。把「为什么不好使」按层次拆开逐项判，最后给一条结论。"""
    r = Report()

    exe = find_chrome_exe()
    ud = find_user_data()

    if not exe:
        r.fail("找到 chrome.exe", "常见路径都没找到，可能装在自定义目录")
    else:
        r.ok("找到 chrome.exe", exe)
    if not ud:
        r.fail("找到 Chrome User Data", "没有 Local State 文件")
        r.render()
        print("\n结论：环境不全，无法诊断。")
        return 1
    r.ok("找到 User Data", ud)

    ls = os.path.join(ud, "Local State")
    try:
        d = load(ls)
    except Exception as e:
        r.fail("读取 Local State", str(e))
        r.render()
        return 1

    ver = chrome_version()
    r.ok("Chrome 版本", ver)

    # --- 进程 / 启动开关 ---
    running = chrome_running()
    over = override_active()
    if running:
        if over:
            r.ok("Chrome 启动方式", "运行中，override 开关已生效")
        else:
            r.fail("Chrome 启动方式",
                   "运行中但命令行里没有 --variations-override-country=us\n"
                   "说明是用原版图标启动的，一定会失效\n"
                   "→ 关闭 Chrome，用桌面「Chrome (Gemini)」或 apply 启动")
    else:
        r.warn("Chrome 启动方式", "当前未运行，无法确认下次会不会带开关")

    # --- 第一层：国家码 ---
    vc = (d.get("variations_country") or "").lower()
    if vc == "us":
        r.ok("① variations_country = us", vc)
    else:
        r.fail("① variations_country = us", "当前 = %r，Chrome 认为你在非美区" % d.get("variations_country"))

    pcc = d.get("variations_permanent_consistency_country") or []
    pcc_country = pcc[1] if len(pcc) > 1 else None
    if (pcc_country or "").lower() == "us":
        ver_ok = (len(pcc) > 0 and str(pcc[0]) == ver)
        r.ok("① permanent_consistency_country", "%s%s" % (
            pcc, "" if ver_ok else "  （版本号不是当前版本 %s，建议重跑 apply）" % ver))
    else:
        r.fail("① permanent_consistency_country", "国家 = %r，需为 us" % pcc_country)

    # --- 第二层：资格缓存 ---
    info_cache = (d.get("profile", {}).get("info_cache", {}) or {})
    bad_elig = [n for n in profile_dirs(ud)
                if (info_cache.get(n) or {}).get("is_glic_eligible") is not True]
    if not bad_elig:
        r.ok("② is_glic_eligible 全部 true", "%d 个 profile" % len(profile_dirs(ud)))
    else:
        r.fail("② is_glic_eligible 全部 true", "这些还是 false/缺失: " + ", ".join(bad_elig))

    # --- 第三层：各 profile 的负面缓存 ---
    bad_na, bad_cid, not_ready = [], [], []
    detail_na, detail_cid = [], []
    for name in profile_dirs(ud):
        pd = read_pref(ud, name)
        if pd is None:
            continue
        g = pd.get("glic") or {}
        na = g.get("previously_not_allowed")
        cid = pd.get("countryid_at_install")
        rs = (g.get("profile_enablement") or {}).get("last_ready_state")
        if na is True:
            bad_na.append(name)
            detail_na.append("%s: previously_not_allowed=true" % name)
        if cid == COUNTRY_ID_CN:
            bad_cid.append(name)
            detail_cid.append("%s: countryid_at_install=17230 (CN)" % name)
        if running and rs not in (None, READY_STATE_OK):
            not_ready.append((name, rs))

    if not bad_na:
        r.ok("③ previously_not_allowed", "没有 profile 被标记为拒绝")
    else:
        r.fail("③ previously_not_allowed",
               "以下 profile 被 Chrome 贴了「已拒绝」标签，光改国家码无效:\n" +
               "\n".join(detail_na))

    if not bad_cid:
        r.ok("④ countryid_at_install = US", "全部已是 21843")
    else:
        r.fail("④ countryid_at_install = US",
               "以下 profile 记着「装机时在 CN」:\n" + "\n".join(detail_cid))

    # --- 第五层：文件锁 ---
    locked = is_locked(ls)
    if locked:
        r.ok("⑤ Local State 已锁定", "ACL Deny 存在")
    else:
        r.fail("⑤ Local State 已锁定",
               "未锁定 → Chrome 会从 variations seed 把国家码改回 cn")

    wp = writable_probe(ls)
    if wp is False:
        r.ok("⑤ 锁实测有效", "写入被拒（Permission denied）")
    elif wp is True:
        if locked:
            r.warn("⑤ 锁实测有效", "有 Deny 条目但仍能写入，ACL 可能被更高优先级规则覆盖")
        else:
            r.fail("⑤ 锁实测有效", "文件可写 → 一定会被 Chrome 覆写回去")
    else:
        r.warn("⑤ 锁实测有效", "写入测试异常，无法判定")

    # --- 第六层：就绪状态（只看当前在用的 profile）---
    # 关键：非活动 profile 从没被加载过，last_ready_state 停在 3 是正常的，
    # 拿它报警只会误导。只检查 last_used 指向的那个 profile。
    if running:
        last_used = (d.get("profile") or {}).get("last_used") or "Default"
        pd_active = read_pref(ud, last_used)
        rs_active = None
        if pd_active is not None:
            rs_active = ((pd_active.get("glic") or {})
                         .get("profile_enablement") or {}).get("last_ready_state")
        if rs_active == READY_STATE_OK:
            r.ok("⑥ glic 就绪状态",
                 "当前 profile [%s] 已就绪（last_ready_state=2）" % last_used)
        elif rs_active is None:
            r.warn("⑥ glic 就绪状态",
                   "当前 profile [%s] 读不到 last_ready_state\n"
                   "→ 打开该 profile 的侧边栏确认一下，正常值应为 2" % last_used)
        else:
            r.warn("⑥ glic 就绪状态",
                   "当前 profile [%s] last_ready_state=%s（就绪应为 2）\n"
                   "→ Chrome 启动后约 60 秒才会变 2；若一直不变，重跑 apply"
                   % (last_used, rs_active))

    if verbose:
        print("=" * 60)
        print("Chrome Gemini (Glic) 体检")
        print("=" * 60)
        r.render()
        print()
        print("-" * 60)
        if r.has_fail():
            print("结论：有 %d 项不通过 —— 侧边栏大概率不可用。"
                  % sum(1 for lv, _, _ in r.rows if lv == "FAIL"))
            print("      执行  python glic_win.py apply  一键修复")
        elif r.has_warn():
            print("结论：核心项都通过了，但存在 %d 个提醒。"
                  % sum(1 for lv, _, _ in r.rows if lv == "WARN"))
            if not running:
                print("      Chrome 没在跑，用「Chrome (Gemini)」或 launch 启动它。")
        else:
            print("结论：状态正常 —— 国家已固定 + override 生效，侧边栏可用。")

    return 1 if r.has_fail() else 0


# ---------- 其他命令 ----------

def cmd_launch():
    if chrome_running():
        print("Chrome 已经在运行 —— 开关传不进去（对已运行实例无效）。")
        print("请先完全退出 Chrome，或直接跑 apply（会自动处理）。")
        return False

    exe = find_chrome_exe()
    if not exe:
        print("找不到 chrome.exe。")
        return False

    print("启动: " + exe + " " + OVERRIDE_ARG)
    subprocess.Popen([exe, OVERRIDE_ARG], close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS |
                     subprocess.CREATE_NEW_PROCESS_GROUP)

    for _ in range(15):
        time.sleep(1)
        if override_active():
            print("Chrome 已启动，override 开关生效。")
            return True
    print("启动失败：没检测到 override 开关在命令行里。")
    print("请手动在 CMD 执行：")
    print('  "' + exe + '" ' + OVERRIDE_ARG)
    return False


def cmd_apply(relaunch=True):
    ud = find_user_data()
    if not ud:
        sys.exit("找不到 Chrome User Data 目录。")
    ls = os.path.join(ud, "Local State")
    version = chrome_version()
    print("Chrome 版本:", version)

    if chrome_running():
        print("正在退出 Chrome ...")
        if not quit_chrome():
            sys.exit("Chrome 没能退出，请手动结束进程后再跑。")
        print("Chrome 已退出。")

    if is_locked(ls):
        set_lock(ls, False)
        print("已临时解锁 Local State。")

    bak = ls + ".bak." + TS
    shutil.copy2(ls, bak)
    print("已备份:", bak)

    d = load(ls)

    dropped = [k for k in list(d)
               if k.startswith("variations_") and k not in KEEP_VARIATIONS]
    for k in dropped:
        del d[k]

    d["variations_country"] = "us"
    d["variations_permanent_consistency_country"] = [version, "us"]

    for info in (d.get("profile", {}).get("info_cache", {}) or {}).values():
        if isinstance(info, dict):
            info["is_glic_eligible"] = True

    d.setdefault("glic", {})["launcher_enabled"] = True

    save(ls, d)
    print("已写入: variations_country=us, 丢弃 seed 字段 %d 个, is_glic_eligible 全部 true"
          % len(dropped))

    for name in profile_dirs(ud):
        pref = os.path.join(ud, name, "Preferences")
        pd = read_pref(ud, name)
        if pd is None:
            continue
        changed = []
        if pd.get("countryid_at_install") == COUNTRY_ID_CN:
            pd["countryid_at_install"] = COUNTRY_ID_US
            changed.append("countryid_at_install CN->US")
        g = pd.get("glic")
        if isinstance(g, dict):
            if g.pop("previously_not_allowed", None) is not None:
                changed.append("移除 previously_not_allowed")
            en = g.get("profile_enablement")
            if isinstance(en, dict) and en.get("last_ready_state") == READY_STATE_NOT_READY:
                en["last_ready_state"] = 3
                changed.append("last_ready_state 5->3")
        if changed:
            try:
                shutil.copy2(pref, pref + ".bak." + TS)
                save(pref, pd)
                print("  [%s] %s" % (name, ", ".join(changed)))
            except Exception as e:
                print("  [%s] 写入失败: %s" % (name, e))

    set_lock(ls, True)
    print("已锁定 Local State（ACL Deny）—— Chrome 改不动这些字段了")

    if writable_probe(ls) is not False:
        print("  [警告] 锁似乎没生效，请检查 ACL 权限")

    if relaunch:
        cmd_launch()


def cmd_unlock():
    ud = find_user_data()
    if not ud:
        sys.exit("找不到 Chrome User Data 目录。")
    ls = os.path.join(ud, "Local State")

    if chrome_running():
        print("正在退出 Chrome ...")
        if not quit_chrome():
            sys.exit("Chrome 没能退出，请手动处理。")

    set_lock(ls, False)
    print("已解锁 Local State，Chrome 恢复写配置。")
    print("注意：下次启动 Chrome 时 variations_country 会被改回 cn，侧边栏会再次不可用。")


def cmd_restore():
    """从最近一次备份还原 Local State 与各 Preferences。"""
    ud = find_user_data()
    if not ud:
        sys.exit("找不到 Chrome User Data 目录。")
    ls = os.path.join(ud, "Local State")

    if chrome_running():
        print("正在退出 Chrome ...")
        if not quit_chrome():
            sys.exit("Chrome 没能退出，请手动处理。")
    if is_locked(ls):
        set_lock(ls, False)

    baks = sorted(glob.glob(ls + ".bak.*"))
    if not baks:
        sys.exit("没有找到备份。")
    latest = baks[-1]
    shutil.copy2(latest, ls)
    print("已从备份还原:", latest)

    for pref in glob.glob(os.path.join(ud, "*", "Preferences.bak.*")):
        try:
            shutil.copy2(pref, pref.rsplit(".bak.", 1)[0])
            print("  还原:", pref)
        except Exception as e:
            print("  失败:", pref, e)

    print("已还原。Chrome 会恢复正常行为（Gemini 侧边栏也会恢复不可用）。")


def cmd_shortcut():
    exe = find_chrome_exe()
    if not exe:
        sys.exit("找不到 chrome.exe。")
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    lnk = os.path.join(desktop, "Chrome (Gemini).lnk")
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('" + lnk + "'); "
        "$s.TargetPath = '" + exe + "'; "
        "$s.Arguments = '" + OVERRIDE_ARG + "'; "
        "$s.WorkingDirectory = '" + os.path.dirname(exe) + "'; "
        "$s.IconLocation = '" + exe + ",0'; "
        "$s.Description = 'Google Chrome with Gemini sidebar (US region override)'; "
        "$s.Save(); Write-Output 'ok'"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True, timeout=40)
    if "ok" in r.stdout:
        print("已创建快捷方式:", lnk)
    else:
        print("创建失败:", (r.stderr or r.stdout)[:300])


def main():
    ap = argparse.ArgumentParser(
        prog="glic-win",
        description="修复 Chrome 内置 Gemini 侧边栏（Glic）的地区限制 — Windows 版。",
        epilog="不带参数 = doctor（只读体检）。常用：doctor | apply | unlock | shortcut | restore",
    )
    ap.add_argument("action", nargs="?", default="doctor",
                    choices=["doctor", "status", "apply", "unlock", "launch",
                             "on", "off", "shortcut", "restore"])
    ap.add_argument("--no-launch", action="store_true",
                    help="apply 后不自动启动 Chrome")
    a = ap.parse_args()

    action = {"on": "apply", "off": "unlock", "status": "doctor"}.get(a.action, a.action)

    if action == "doctor":
        sys.exit(cmd_doctor())
    elif action == "apply":
        cmd_apply(relaunch=not a.no_launch)
    elif action == "unlock":
        cmd_unlock()
    elif action == "launch":
        sys.exit(0 if cmd_launch() else 1)
    elif action == "shortcut":
        cmd_shortcut()
    elif action == "restore":
        cmd_restore()


if __name__ == "__main__":
    main()
