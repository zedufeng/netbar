#!/usr/bin/env python3
# <bitbar.title>NetBar</bitbar.title>
# <bitbar.version>5.0</bitbar.version>
# <bitbar.desc>菜单栏实时网速 + 进程排行 + 今日/本周/本月累计</bitbar.desc>
# <swiftbar.hideAbout>true</swiftbar.hideAbout>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>
# <swiftbar.hideDisablePlugin>true</swiftbar.hideDisablePlugin>
import os, subprocess, sqlite3, json, time
from datetime import datetime, timedelta

IFACE = os.environ.get("NETBAR_IFACE", "en0")
ITYPE = os.environ.get("NETBAR_ITYPE", "wifi")
BASE  = os.path.dirname(os.path.abspath(__file__))
DB    = os.path.join(BASE, "netbar.db")
STATE = os.path.join(BASE, ".netbar_state.json")
TOTAL = "@total@"
OTHER = "未归因"

def iface_bytes():
    try:
        out = subprocess.run(["netstat", "-ibn", "-I", IFACE],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return 0, 0
    for line in out.splitlines():
        p = line.split()
        if len(p) > 9 and "Link" in p[2]:
            try: return int(p[6]), int(p[9])
            except ValueError: pass
    return 0, 0

def hum(b):
    b = int(b)
    if b >= 1073741824: return f"{b/1073741824:.2f}G"
    if b >= 1048576:    return f"{b/1048576:.1f}M"
    if b >= 1024:       return f"{b/1024:.0f}K"
    return f"{b}B"

r1, t1 = iface_bytes()
# 读取上次结束时的计数器，补上两次调用之间的空档
prev = None
try:
    with open(STATE) as f:
        prev = json.load(f)
except Exception:
    prev = None
try:
    raw = subprocess.run(["nettop","-P","-L","2","-d","-n","-t",ITYPE,
                          "-J","bytes_in,bytes_out","-x"],
                         capture_output=True, text=True, timeout=8).stdout
except Exception:
    raw = ""
r2, t2 = iface_bytes()
now_ts = time.time()
# dn/up 是“本次采样窗口”的速率，用于菜单栏实时显示
dn, up = max(0, r2-r1), max(0, t2-t1)
# 记账用的是“自上次记录到本次结束”的完整区间，避免 SwiftBar 调用间隙漏记
gap_dn, gap_up = dn, up
if prev:
    age = now_ts - prev.get("ts", 0)
    if 0 < age < 3600:
        d = r2 - prev.get("rx", r2)
        u = t2 - prev.get("tx", t2)
        if d >= 0 and u >= 0:
            gap_dn, gap_up = d, u
try:
    with open(STATE, "w") as f:
        json.dump({"rx": r2, "tx": t2, "ts": now_ts}, f)
except Exception:
    pass

procs = {}
last_seg = raw.split("bytes_in")[-1] if "bytes_in" in raw else raw
for line in last_seg.splitlines():
    parts = line.split(",")
    if len(parts) < 3 or not parts[0]:
        continue
    name = parts[0].rsplit(".", 1)[0]
    try:
        i, o = int(parts[1]), int(parts[2])
    except ValueError:
        continue
    if i + o > 256:
        a = procs.setdefault(name, [0, 0])
        a[0] += i
        a[1] += o

now = datetime.now()
today = now.strftime("%Y-%m-%d")
monday = (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d")
month = now.strftime("%Y-%m")

agent_total = sum(i + o for i, o in procs.values())
rows = []
if agent_total or gap_dn or gap_up:
    try:
        con = sqlite3.connect(DB, timeout=6)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE IF NOT EXISTS usage(day TEXT, proc TEXT, bytes INTEGER, PRIMARY KEY(day,proc))")
        # 把“1 秒采样”按比例摊到“整个记账区间”，保证明细合计 = 总量
        gap_total = gap_dn + gap_up
        sampled = sum(i + o for i, o in procs.values())
        alloc = {}
        if gap_total > 0 and sampled > 0:
            k = min(gap_total / sampled, 30.0)
            for name, (i, o) in procs.items():
                alloc[name] = int((i + o) * k)
            diff = gap_total - sum(alloc.values())
            if diff > 0:
                top = max(alloc, key=alloc.get)
                alloc[top] += diff
        elif gap_total > 0:
            alloc[OTHER] = gap_total
        with con:
            for name, b in alloc.items():
                if b <= 0:
                    continue
                con.execute("INSERT INTO usage(day,proc,bytes) VALUES(?,?,?) "
                            "ON CONFLICT(day,proc) DO UPDATE SET bytes=bytes+excluded.bytes",
                            (today, name, b))
            if gap_dn or gap_up:
                con.execute("INSERT INTO usage(day,proc,bytes) VALUES(?,?,?) "
                            "ON CONFLICT(day,proc) DO UPDATE SET bytes=bytes+excluded.bytes",
                            (today, TOTAL, gap_dn+gap_up))
        for label, where, args in (
            ("今日", "day=?", (today,)),
            ("本周", "day>=?", (monday,)),
            ("本月", "day LIKE ?", (month+"%",)),
        ):
            q = con.execute(f"SELECT proc, SUM(bytes) FROM usage WHERE {where} AND proc<>? "
                            f"GROUP BY proc ORDER BY 2 DESC LIMIT 8", args+(TOTAL,)).fetchall()
            tot = con.execute(f"SELECT COALESCE(SUM(bytes),0) FROM usage WHERE {where} AND proc=?",
                              args+(TOTAL,)).fetchone()[0]
            rows.append((label, tot, q))
        con.close()
    except Exception:
        rows.append(("统计不可用", 0, []))

top = max(procs, key=procs.get) if procs else "idle"
col = " color=red" if dn > 2097152 else (" color=orange" if up > 1048576 else "")
today_tot = rows[0][1] if rows else 0

print(f"↓{hum(dn)} ↑{hum(up)} {top} | font=Menlo size=11{col}")
print("---")
print(f"实时  下行 {hum(dn)}/s   上行 {hum(up)}/s | font=Menlo size=12")
if today_tot:
    print(f"今日 {hum(today_tot)}   本周 {hum(rows[1][1])}   本月 {hum(rows[2][1])} | font=Menlo size=11")
print("---")
prev_key, prev_label = None, ""
for label, tot, q in rows:
    key = (tot, tuple((n, b) for n, b in q))
    if key == prev_key:
        print(f"{label} {hum(tot)}（与{prev_label}相同）| size=11 color=#777777")
        continue
    prev_key, prev_label = key, label
    # 父项只显示总量和条目数，点开才是分项（SwiftBar 子菜单，默认收起）
    print(f"{label}  {hum(tot)}  {len(q)} 项 | size=11 color=#555555")
    if q:
        for name, b in q:
            nm = name if len(name) <= 14 else name[:13] + "…"
            print(f"--{nm:<16}{hum(b):>9} | font=Menlo size=11")
    else:
        print("--暂无记录 | size=11 color=#999999")
print("---")
if procs:
    print(f"实时 {len(procs)} 个进程 | size=11 color=#555555")
    print(f"   {'进程':<12}{'↓':>9}{'↑':>9} | font=Menlo size=10 color=#777777")
    for name, (i, o) in sorted(procs.items(), key=lambda x: -(x[1][0]+x[1][1]))[:15]:
        nm = name if len(name) <= 12 else name[:11] + "…"
        print(f"   {nm:<12}{hum(i):>9}{hum(o):>9} | font=Menlo size=10")
else:
    print("实时排行 — 当前无活动 | size=11")
print("---")
print("活动监视器 | href=x-apple.systempreferences:com.apple.ActivityMonitor")
print("数据文件 netbar.db | size=10 color=gray")
