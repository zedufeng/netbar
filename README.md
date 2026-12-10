# NetBar

macOS 菜单栏网速监视器：**实时上下行 + 进程排行 + 今日/本周/本月累计**。

一个 SwiftBar 插件，单个 Python 文件，零第三方依赖。

```
↓1.2M ↑86K Chrome                     ← 菜单栏常态
```

点开是一个下拉面板，分四段：实时速率、累计总量、进程分项、快捷入口。

---

## 功能

| 模块 | 内容 |
|---|---|
| 菜单栏 | `↓下行速率 ↑上行速率 当前最耗流量进程`，超过 2 MB/s 变红、上行超 1 MB/s 变橙 |
| 实时 | 本次采样窗口内的下行/上行速率 |
| 累计 | 今日 / 本周 / 本月总流量，**每档可展开/收起**看 Top 8 进程分项 |
| 实时排行 | 当前窗口内 15 个最活跃进程的 ↓↑ 明细 |
| 快捷入口 | 直达「活动监视器」 |

---

## 依赖

- macOS（用到 `netstat -ibn` 和 `nettop`）
- Python 3（系统自带即可，`python3 --version` 能跑就行）
- [SwiftBar](https://github.com/swiftbar/SwiftBar)

```bash
brew install --cask swiftbar
```

SwiftBar 首次启动会让你选一个插件目录，记住这个路径（通常是 `~/Documents/SwiftBar` 或 `~/.swiftbar`）。

---

## 安装

```bash
# 1. 把脚本放进 SwiftBar 的插件目录
cp netbar.15s.py ~/Documents/SwiftBar/

# 2. 加执行权限
chmod +x ~/Documents/SwiftBar/netbar.15s.py

# 3. 让 SwiftBar 刷新
#    菜单栏图标 → Refresh All，或重启 SwiftBar
```

文件名里的 `15s` 就是刷新间隔——**每 15 秒采样一次**。想更快就把文件名改成 `netbar.5s.py`，但要注意 `nettop` 本身有开销（见「已知限制」）。

### 开机自启

SwiftBar 菜单 → **Launch at Login** 打勾。插件会跟着一起起来。

---

## 使用

| 操作 | 效果 |
|---|---|
| 点菜单栏 | 展开面板 |
| 面板第 1 段 | 实时速率（无累计，纯瞬时） |
| 面板第 2 段 | 今日 / 本周 / 本月。**点一下展开进程分项，再点收起**——只显示总量和「N 项」，不占版面 |
| 面板第 3 段 | 当前 15 个活跃进程的实时 ↓↑ |
| 面板底部 | 「数据文件 netbar.db」——所有累计都存在这里 |

### 换网卡

默认盯 `en0`（Wi-Fi）。接网线或开了别的接口要改环境变量：

```bash
export NETBAR_IFACE=en1     # 网卡名，用 `ifconfig -l` 查
export NETBAR_ITYPE=wired   # nettop 的类型过滤：wifi / wired / awdl / …
```

写在 `~/.zshrc` 里，然后重启 SwiftBar。

---

## 工作原理

### 1. 总量用硬件计数器，不用进程求和

`netstat -ibn -I en0` 直接从网卡驱动读累计字节数（第 7 列 rx、第 10 列 tx）。这是**操作系统级别的事实**，比任何"把进程流量加起来"的估算都准。

### 2. 进程分项用 nettop 采样

`nettop -P -L 2 -d -n -t wifi -J bytes_in,bytes_out -x` 读一秒钟，拿到每个进程在这段时间内走了多少字节。只统计 `> 256 字节` 的行，滤掉噪音。

### 3. 补上调用间隙

SwiftBar 每 15 秒叫你一次，但脚本跑完到下次启动之间有间隔。如果只记录"这次采样的一秒"，会固定漏掉 14 秒。

所以脚本把**每次结束时的计数器值写进 `.netbar_state.json`**，下次启动时和写进去的值相减，得到"上次结束 → 本次结束"的完整区间流量。这才是记账用的数。

### 4. 按比例摊分，保证明细 = 总量

矛盾在于：总量是 15 秒的，进程明细只有 1 秒的。直接累加会让分项远小于总量。

处理方式：

```python
k = min(gap_total / sampled, 30.0)   # 放大系数，封顶 30
alloc[name] = int(process_bytes * k) # 按原比例摊到整个区间
```

放大后如果有舍入残差，补给最大的那个进程，确保 `Σ分项 == 总量`。封顶 30 是防止某次采样极短时把系数放大到失真。

### 5. 单表累加

```sql
CREATE TABLE usage(day TEXT, proc TEXT, bytes INTEGER, PRIMARY KEY(day, proc));
```

主键 `(day, proc)`，写入用 `ON CONFLICT DO UPDATE SET bytes = bytes + excluded.bytes`。同一天同一进程反复累加，天然幂等、无需事务协调。总量行用进程名 `@total@` 标记，和真实进程名隔开。

---

## 数据文件

| 文件 | 作用 | 能否删 |
|---|---|---|
| `netbar.db` | SQLite，存全部累计 | 删了就清零，历史丢失 |
| `netbar.db-wal` / `-shm` | WAL 日志 | 跟着 db 走，别单独删 |
| `.netbar_state.json` | 上次采样结束时的计数器快照 | 删了会丢一个采样窗口（15 秒量级），无伤大雅 |

想看原始数据：

```bash
sqlite3 ~/Documents/SwiftBar/netbar.db \
  "SELECT day, proc, bytes/1048576.0 || ' MB' FROM usage ORDER BY bytes DESC LIMIT 20;"
```

---

## 已知限制

**1. 开了代理/VPN 时，进程归因会失真。**

这是最需要知道的一条。走代理时，所有流量在系统看来都从代理进程（Clash / Surge / 你学校的客户端）出去，`nettop` 只能看到那一个进程吃满全部带宽。真实发起请求的浏览器、IDE 全都显示 0。

**总量仍然准确**（硬件计数器不管谁发的），只是"谁用的"这一栏失去意义。

**2. nettop 有开销。**

`nettop` 每次运行要采样 1–2 秒，CPU 占用实测约 1.3 CPU 秒/次。15 秒间隔下平均占用约 8%；改成 5 秒间隔会到 25%，风扇会响。**不建议低于 10 秒。**

**3. iOS 热点/路由器的流量统计不能用来对账。**

手机热点页面显示的数字有分钟级延迟，且要等断开才提交。要核对就以本脚本为准——它读的是本机网卡计数器，是硬账。

**4. 只统计一个网卡。**

`en0` 和 `en1` 同时活跃（比如 Wi-Fi + 雷雳网桥）时，只有 `NETBAR_IFACE` 指定的那个被记账。

**5. 重启后 `.netbar_state.json` 若丢失**，第一个采样窗口的流量会少记，之后恢复正常。

---

## 卸载

```bash
rm ~/Documents/SwiftBar/netbar.15s.py
rm ~/Documents/SwiftBar/netbar.db*
rm ~/Documents/SwiftBar/.netbar_state.json
```

SwiftBar 菜单 → Refresh All，图标就消失了。

---

## 许可

自用脚本，随取随改。
