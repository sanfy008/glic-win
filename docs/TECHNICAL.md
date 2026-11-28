# 技术细节：Chrome 的地区门禁到底怎么工作

这份文档记录根因分析过程和实测数据，便于日后 Chrome 改版时快速定位。

---

## 一、Glic 是什么

Chrome 把内置 Gemini 侧边栏叫 **Glic**，源码在 Chromium 的 `chrome/browser/glic/`。

它的启用判定读两个 pref（Preferences 系统）：

```
Local State  -> variations_country                      地域门禁
Local State  -> profile.info_cache.*.is_glic_eligible   资格门禁
```

**提示文案本身就在本地**（`Resources/<lang>.lproj/locale.pak`），不是远程页面渲染的。
所以你断网也能看到「isn't available」——它是在本地判断完才显示的。

---

## 二、为什么改完会自己变回去

Chrome 的 **variations service** 会定期从 Google 拉一份 seed（实验配置 + 地区信息），
然后把它知道的地区写回 `Local State`。

关键：**它按你的真实网络地域写**。即使你挂着美国代理，只要浏览器层面
认定了 `cn`（比如首次安装时在 CN、或 seed 里带着 CN），它就会持续写回 `cn`。

实测时间线（不锁文件的情况）：

```
T+0s    手动改成 us
T+30s   variations_country 仍是 us，侧边栏短暂可用
T+90s   variations_country = cn  ← 被覆写
T+95s   侧边栏恢复「isn't available」
```

所以本方案的核心不是「改值」，而是**让它改不动**。

---

## 三、五个字段的完整清单

### 3.1 Local State（浏览器级）

路径：`%LOCALAPPDATA%\Google\Chrome\User Data\Local State`

| 字段 | 位置 | 目标值 |
|---|---|---|
| `variations_country` | 根 | `"us"` |
| `variations_permanent_consistency_country` | 根 | `[版本号, "us"]` |
| `is_glic_eligible` | `profile.info_cache.<ProfileName>` | `true`（每个 profile 一条） |

### 3.2 各 Profile 的 Preferences

路径：`%LOCALAPPDATA%\Google\Chrome\User Data\<ProfileName>\Preferences`

| 字段 | 目标值 | 说明 |
|---|---|---|
| `countryid_at_install` | `21843` | "装机时所在国"。CN=17230, US=21843 |
| `glic.previously_not_allowed` | 删除该键 | **负面记忆缓存**，最阴的一个 |
| `glic.profile_enablement.last_ready_state` | 清成 `3` | 5 = 明确未就绪，卡住就不再重试 |

### 3.3 CountryId 编码

Chromium 的 CountryId 是双字母打包：

```python
CountryId = (ord(第一个字母) << 8) | ord(第二个字母)

"CN" -> (ord('C') << 8) | ord('N') = (67 << 8) | 78 = 17230
"US" -> (ord('U') << 8) | ord('S') = (85 << 8) | 83 = 21843
```

---

## 四、为什么要锁文件

Chrome 保存 pref 的方式是：

```
1. 在目标目录写临时文件  Local State.tmp
2. rename 覆盖原文件     Local State.tmp -> Local State
```

**这就是关键**：第 2 步是 `rename`，不是 `open + write`。

各种保护手段的实测结果：

| 手段 | 能否挡住 rename 覆盖 |
|---|---|
| `chmod 444`（只读权限） | ❌ 挡不住，照样被换掉 |
| `chflags uchg`（macOS inode 标志） | ✅ `EPERM: operation not permitted` |
| ACL Deny `Write` | ❌ 挡不住 rename |
| **ACL Deny `Write, Delete`** | ✅ `Permission denied` |

Windows 上没有 `chflags` 的等价物，所以用 ACL。**必须包含 `Delete`** ——
rename 覆盖需要目标文件父级/自身的 DELETE 权限，只 Deny `Write` 时 rename 仍能成功。

> 注：`Write` 权限位在 .NET 的 `FileSystemRights` 里已经隐含了
> `WriteAttributes` 和 `WriteExtendedAttributes`，不需要单独写。

---

## 五、为什么必须带启动开关

`--variations-override-country=us` 是 Chrome 正式版支持的未公开参数
（从二进制里 `strings` 能提取到，同组的还有 `variations-server-url`、
`variations-seed-fetch-interval`）。

它做两件事：
1. 强制 variations 系统认为国家是 `us`
2. 让内存里的国家码不跟随 seed

**但只在启动瞬间有效。** 对已运行的实例传参完全无效——这也是为什么
`open -a ... --args` / 双击原版图标 / 在已开着的 Chrome 里做任何事都没用。

---

## 六、辅助观察指标

`Default/Preferences` 里的 glic 状态是判断「到底好不好使」的关键：

| 字段 | 正常值 | 含义 |
|---|---|---|
| `glic.previously_not_allowed` | `false` / 不存在 | `true` = 被拒绝过，会持续拒绝 |
| `glic.profile_enablement.last_ready_state` | `2` | 2=就绪，3=未加载，5=未就绪 |

⚠️ **只看 `variations_country = us` 会被骗。** 文件里是 `us`，
Chrome 内存里可能已经是 `cn`（锁没生效，只是还没到覆写时机）。

**唯一可信的验证：`last_ready_state == 2`。**

---

## 七、排查记录：我踩过的坑

| 坑 | 说明 |
|---|---|
| `ipinfo.io` 显示 CN | 这类域名常在 Clash 分流规则里走 DIRECT，不代表 VPN 失效。测海外出口用 `https://www.cloudflare.com/cdn-cgi/trace` 看 `loc=` |
| 只改 `variations_country` | 9 个 profile 的 `previously_not_allowed=true` 还在，照样拒绝 |
| 只看 ACL 条目存在 | 条目在 ≠ 拦得住。必须真的写一次看是否 `Permission denied` |
| 非活动 profile 的 `last_ready_state=3` | 正常现象。它从没被加载过，别拿它报警 |
| 改完立刻检查 | Chrome 的覆写是异步的，等 60 秒再看才有意义 |
| `chrome://glic-internals` | 正式版未注册该 host，返回 `ERR_INVALID_URL` |
| `chrome://flags` 里的 `#glic-side-panel` | Chrome 156+ 已移除，老教程才提。只需 `#glic` |

---

## 八、Chrome 版本演进

| 版本 | 变化 |
|---|---|
| ~130 | Glic 首次出现，需要 `#glic` + `#glic-side-panel` 两个 flag |
| 156 | `#glic-side-panel` 移除，只需 `#glic` |
| 157 | 本仓库验证版本（`157.0.8103.79`），判定逻辑未变 |

大版本更新后建议重跑 `apply` —— 它会把新版版本号写进
`variations_permanent_consistency_country`。

---

## 九、如果哪天失效了

按这个顺序排查：

1. `python glic_win.py` —— 看哪一项 FAIL
2. `①` 失败 → 锁没生效，检查 ACL
3. `②③④` 失败 → 字段被覆写了，重跑 `apply`
4. 全部 OK 但侧边栏仍不可用 → **大概率判定移到服务端了**（按账号地区）。
   这种情况本地手段无解，只能换账号或等 Google 放开。

确认方法：用一个明确注册在美区的 Google 账号登录同一台机器试。
如果那个账号能用、你的不能，就是服务端判定。
