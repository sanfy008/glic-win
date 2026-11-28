# glic-win

> 一键解除 Chrome 内置 Gemini 侧边栏（Ask Gemini）的地区限制。**Windows 版。**

[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-blue)](.)
[![Python](https://img.shields.io/badge/python-3.8%2B-green)](.)
[![License](https://img.shields.io/badge/license-MIT-yellow)](LICENSE)

侧边栏一直显示这个？出口 IP 明明已经是美国了？

```
Gemini in Chrome isn't available
Gemini in Chrome is expanding to different locations but isn't available everywhere
```

**那不是网络问题。** Chrome 判定地区读的是**本地文件**，跟你的 IP 无关。

---

## 一键用法

```bash
# 1. 体检（只读，不会改任何东西）
python glic_win.py

# 2. 修复（会自动关掉 Chrome，标签页重启后恢复）
python glic_win.py apply
```

完事后**只用桌面上的「Chrome (Gemini)」图标启动 Chrome**。

---

## 为什么改了 `variations_country` 还是不行

因为 Chrome 会自己改回来。

这是最容易踩的坑：网上大部分教程（以及不少 GitHub 项目）只教你改字段。改完看起来好了，几分钟后又坏 —— 因为 Chrome 每次启动都会从 Google 的 variations seed 把值刷回去。

**必须两个条件同时成立，缺一不可：**

| 条件 | 做法 |
|---|---|
| 1. 让它改不动 | 把 `Local State` 锁成不可写（macOS 用 `chflags uchg`，Windows 用 ACL Deny） |
| 2. 启动就带开关 | `chrome.exe --variations-override-country=us` |

实测对照：

| 组合 | 结果 |
|---|---|
| 只锁文件、不带开关 | `previously_not_allowed` 20 秒内翻回 `true`，失效 |
| 只带开关、不锁文件 | `variations_country` 被覆写回 `cn`，几分钟内失效 |
| **锁文件 + 带开关** | 稳定可用 |

---

## 到底要改哪五个地方

门禁分散在两层文件里，少改一个都不行：

```
Chrome/User Data/
├── Local State                          ← 浏览器级
│   ├── variations_country                       必须 = "us"
│   ├── variations_permanent_consistency_country [version, "us"]
│   └── profile.info_cache.*.is_glic_eligible    必须 = true   (每个 profile 一条)
│
└── Profile N/Preferences                ← 各 profile 级
    ├── glic.previously_not_allowed              必须不存在 / false
    └── countryid_at_install                     必须 = 21843 ("US")
```

其中 **`previously_not_allowed` 是最阴的一个**：它是个负面记忆缓存。你国家码改对了，但它记着「上次拒绝过你」，于是继续拒绝。光改国家码的人会在这里卡死。

`countryid_at_install` 同理，它记着「装机时在 CN」，是 `(ord('C')<<8)|ord('N')` = 17230，要改成 21843。

---

## 命令

| 命令 | 作用 |
|---|---|
| `python glic_win.py` | 体检（= `doctor`）。只读，逐项给结论，退出码 0/1 |
| `python glic_win.py apply` | 一键修复：退出 Chrome → 改五个字段 → 加锁 → 带开关启动 |
| `python glic_win.py launch` | 只带开关启动（Chrome 必须已关闭） |
| `python glic_win.py unlock` | 解锁还原 |
| `python glic_win.py shortcut` | 生成桌面「Chrome (Gemini)」快捷方式 |
| `python glic_win.py restore` | 从最近一次备份还原 |

体检输出长这样：

```
[ OK ] ① variations_country = us
[ OK ] ② is_glic_eligible 全部 true          9 个 profile
[ OK ] ③ previously_not_allowed              没有 profile 被标记为拒绝
[ OK ] ④ countryid_at_install = US           全部已是 21843
[ OK ] ⑤ Local State 已锁定                  ACL Deny 存在
[ OK ] ⑤ 锁实测有效                          写入被拒（Permission denied）
[ OK ] ⑥ glic 就绪状态                       当前 profile [Default] 已就绪（last_ready_state=2）
```

**关键设计：`⑤ 锁实测有效` 是真的去写一下试试。** 光看 ACL 条目存在不算数——权限判断可能被别的规则覆盖。只有真的 `Permission denied` 才算锁住了。

---

## 排查思路（下次遇到类似问题照这个顺序走）

这套顺序不只适用于 Gemini，任何「Chrome 功能被地区限制」都能套：

1. **先确认不是网络** — `curl https://www.cloudflare.com/cdn-cgi/trace` 看 `loc=`。注意 `ipinfo.io` 这类域名常被 Clash 分流规则走 DIRECT，显示 CN 不代表 VPN 挂了。
2. **找门禁读哪个字段** — 别猜。Chrome 的地区判定都在 `Local State` 里，搜 `variations_country` / `is_xxx_eligible`。
3. **改完等 60 秒再看** — 立刻看是假象，Chrome 的覆写是异步的。
4. **判断是不是被覆写了** — 再读一次文件。值变了 = 被覆写，需要加锁；值没变但仍不工作 = 还有别的门禁。
5. **找负面缓存** — 搜 `previously_not_allowed`、`_denied`、`_blocked` 这类字段，改对值但不清缓存照样拒绝。
6. **看内部就绪状态** — `profile_enablement.last_ready_state`：2 = 就绪，5 = 未就绪，3 = 未加载。

---

## 代价（重要）

锁定期间 Chrome 写不了 `Local State`：

| 影响 | 说明 |
|---|---|
| ⚠️ `chrome://flags` 改动**不保存** | `enabled_labs_experiments` 就在这个文件里 |
| ⚠️ 全局 UI 状态不持久化 | 上次用的 profile、崩溃恢复信息等 |
| ✅ 书签 / 历史 / 密码 / Cookie / 扩展 | **完全不受影响**（都在 profile 目录里） |

要改 flags 时：

```bash
python glic_win.py unlock     # 解锁 + 退出 Chrome
# 打开 Chrome，改 flags，完全退出
python glic_win.py apply      # 重新修复 + 加锁 + 带开关启动
```

`apply` 只动 `variations_*` 和资格字段，**不会清掉你设好的 flags**。

---

## 常见问题

**点了原版 Chrome 图标，又坏了？**
对，必须用「Chrome (Gemini)」或 `launch`。原版图标不带开关。

**Chrome 更新后失效？**
跑一次 `apply` 就行，它会写入新版本号。

**体检显示 `⑥ last_ready_state=3`？**
Chrome 刚启动时就是 3，等 60 秒会变 2。一直不变就重跑 `apply`。

**`⑤ 锁实测有效` 显示「文件可写」？**
ACL 没生效，可能被组策略或更高优先级规则覆盖。检查 `Get-Acl` 的输出。

**可以还原吗？**
`python glic_win.py restore`。备份文件是 `Local State.bak.<时间戳>` 和 `Preferences.bak.<时间戳>`。

---

## 已验证环境

- Windows 11 + Chrome **157.0.8103.79**（Stable）
- 9 个 profile 全部一次通过
- 观察 5 分钟：`country=us` / `ready=2` / `prev_not_allowed=False` 全程稳定

---

## 原理来源

思路来自这两个项目，本仓库是它们的 **Windows 移植 + 体检/回滚增强**：

- [jjeejj/chrome-gemini-fix](https://github.com/jjeejj/chrome-gemini-fix) — macOS 版，根因分析写得最透（`docs/修复方案.md` 强烈推荐读）
- [chen86860/modify-chrome-location](https://github.com/chen86860/modify-chrome-location) — Node 版，只改字段不锁文件

关键差异：macOS 用 `chflags uchg`（inode 级不可变标志），Windows 没有对应物。本仓库用 **ACL Deny (Write, Delete)** 实现同等效果——`Delete` 那个权限位很关键，因为 Chrome 保存配置走的是「写临时文件 → rename 覆盖」，只 Deny `Write` 挡不住 rename。

---

## 风险提示

非官方本地绕过手段，不是官方修复。它通过让 Chrome 读不到正确的地区信息来实现目的，因此带有上面的副作用。

如果 Google 后续把这个判定完全移到服务端（用账号地区而非本地字段），本方案会失效。

---

## License

MIT

---

## 附：ego lite（Citro Labs）也支持

同目录下的 `glic_ego.py` 是专门给 **ego lite** 浏览器用的。

ego lite 基于 Chromium 定制，内核里完整保留了 Glic（`Glic` 出现 843 次、
`is_glic_eligible` / `chrome://glic/*` 全在），但发布版默认没开。

```bash
python glic_ego.py            # 体检
python glic_ego.py apply      # 一键开启（所有 profile）
python glic_ego.py shortcut   # 桌面「ego (Gemini)」
```

**两个浏览器的关键差异：**

| | Chrome | ego lite |
|---|---|---|
| `variations_country` | 会被覆写回 `cn` | **本来就是 `us`，不会覆写** |
| 需要锁文件 | ✅ 必须 | ❌ 不需要 |
| 需要启动参数 | `--variations-override-country=us` | `--enable-features=Glic --variations-override-country=us` |
| `chrome://flags` 有 glic 项 | ✅ | ❌ 没有（只能靠启动参数） |
| 负面缓存 `previously_not_allowed` | ✅ 要清 | ✅ 要清 |
| `countryid_at_install` | ✅ 要改 | ✅ 要改（16 个 profile 全是 17230） |

**ego 的额外坑：** 它的 `enabled_labs_experiments` 会丢弃不认识的条目
（写进 `glic@1` 后运行时直接清空），所以功能只能靠 `--enable-features=Glic` 提供。

**未登录的 profile：** Glic 要求登录 Google 账号才给资格。脚本会把它标成
`[跳过]`（而非 `[问题]`），登录后自动可用。

### 实测结论：在 ego lite 上**无法**真正启用（2026-11-28 核实）

配置改完看着很漂亮，但**侧边栏不会出现**。核实过程如下：

| 探测 | 结果 | 含义 |
|---|---|---|
| `chrome://version` 命令行 | `--flag-switches-begin --flag-switches-end`（中间为空） | `--enable-features=Glic` **被丢弃**，feature 白名单不含 Glic |
| `chrome://glic` / `-fre` / `-internals` | `ERR_INVALID_URL`（被重写成 `ego://glic-fre/`） | `chrome://` 被映射到 `ego://`，该 host 未注册 |
| chrome.dll 里 `glic-internals` | **0 次** | 页面根本没编译进去 |
| `browser_ui` target | 只有 `Omnibox Popup` | 工具栏没有 Glic 按钮 |
| `chrome.glicPrivate` | `undefined` | 功能未暴露 |

**根本原因**：Glic 的**数据结构**还在（`is_glic_eligible` / `previously_not_allowed` /
`profile_enablement`），但**启用链路在编译期被裁掉了**。

> 改配置 = 改了个空壳。这不是配置问题，改不回来。

**ego 的真实内核：`Chrome/158.0.8127.89`**（比 Chrome Stable 157 还新），
拿更新版 Chromium 裁的，只是把功能关了。

**能做的**：`glic_ego.py` 仍可用于「诊断」，把 16 个 profile 的本地字段理干净。
但不要指望它能让侧边栏出现。路径应为：日常用 Chrome（已验证可用）。

> 想真正打通只能换内核或塞 `glic_extension` 组件，成本高且 ego 一更新就失效，不建议。
