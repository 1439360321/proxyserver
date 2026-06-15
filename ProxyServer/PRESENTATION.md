# ProxyServer 演示准备

---

# 第一部分：现场演示（~3 分钟）

## 1. 启动代理

```bash
cd ProxyServer
.venv\Scripts\python.exe server.py
```

起之前确保本地 web server 已开：`python -m http.server 9000 --directory test`

输出：
```
代理服务器已启动: 0.0.0.0:8088 (监听所有网络接口)
局域网地址: 192.168.x.x:8088
模式: blacklist
域名黑名单: ['baidu.com']
域名白名单: []
关键词黑名单: ['gambling']
```

## 2. 正常转发

```bash
curl -x http://127.0.0.1:8088 http://127.0.0.1:9000/hello.html -v
```

→ 200，`<html><body>Hello World! Welcome to proxy test.</body></html>`

## 3. 关键词拦截

```bash
curl -x http://127.0.0.1:8088 http://127.0.0.1:9000/index.html -v
```

→ 403，`<h1>该网站已被拦截</h1>`。index.html 里有 gambling。

```bash
# 纯文本也拦
curl -x http://127.0.0.1:8088 http://127.0.0.1:9000/text-blocked.txt -v
```

→ 403。`Content-Type: text/plain` 同样会过滤。

```bash
# JSON 也拦
curl -x http://127.0.0.1:8088 http://127.0.0.1:9000/data.json -v
```

→ 403。`application/json` 也在文本类型判断里。

```bash
# 不含关键词的不拦（不误杀）
curl -x http://127.0.0.1:8088 http://127.0.0.1:9000/text-clean.txt -v
```

→ 200。没有 gambling 就正常放行。

## 4. 域名拦截

```bash
curl -x http://127.0.0.1:8088 http://baidu.com -v
```

→ 403。子域名也拦：`www.baidu.com`、`tieba.baidu.com` 全会被命中。

## 5. 模式切换（改 config.json，重启）

```json
"mode": "whitelist",
"allowed_domains": ["baidu.com"]
```

```bash
curl -x http://127.0.0.1:8088 http://baidu.com -v      → 放行
curl -x http://127.0.0.1:8088 http://github.com -v      → 403
```

黑名单 ↔ 白名单，只改配置不动代码。

## 6. 认证

```json
"auth": { "enabled": true, "username": "admin", "password": "123456" }
```

```bash
curl -x http://127.0.0.1:8088 http://example.com -v             → 407
curl -x http://admin:123456@127.0.0.1:8088 http://example.com   → 200
```

浏览器配好代理地址后，会自动弹出登录框。

**浏览器登录/退出机制：**

- **登录**：浏览器访问任意网页 → 代理返回 407 → 浏览器自动弹框 → 输入用户名密码 → 浏览器记住凭据，后续每个请求自动带 `Proxy-Authorization` 头
- **退出**：代理认证没有"退出按钮"。方式：① 完全关闭浏览器再打开 → 凭据丢失，重新弹框；② Windows 设置里关掉代理再开；③ 不想清密码就临时把 `config.json` 里 `auth.enabled` 改 `false` 重启代理
- 和网站登录的区别：网站登录靠 cookie/session 有退出按钮；代理认证是每个请求带凭据，浏览器记住后就一直带，关浏览器才忘

## 7. HTTPS CONNECT 隧道

```bash
curl -x http://127.0.0.1:8088 https://baidu.com -v -k
```

→ 403。CONNECT 阶段就拦截了，根本到不了 TLS 握手。
HTTPS 只能按域名拦（内容是加密的），关键词过滤不了。

## 8. 浏览器演示 🆕

1. Windows 设置 → 网络和 Internet → 代理
2. 手动设置代理：地址 `127.0.0.1`，端口 `8088`，保存
3. Edge 打开 `http://baidu.com` → 展示拦截页面 `<h1>该网站已被拦截</h1>`
4. Edge 打开 `http://10.98.231.237:9000/index.html` → 关键词命中，同样拦截
5. Edge 打开 `http://10.98.231.237:9000/hello.html` → 正常显示
6. **演示完立即关闭系统代理！**

> 浏览器访问外网 HTTP 时请求是绝对 URI 格式（`GET http://baidu.com/`），代理内部自动改写成原始路径，用户无感。

## 9. 展示日志

```bash
type proxy.log
```

```
[2026-06-14 19:30:05] GET baidu.com → 403 BLOCKED (3ms)
[2026-06-14 19:30:08] GET example.com → 200 OK (45ms)
[2026-06-14 19:30:12] CONNECT baidu.com → 403 BLOCKED (1ms)
```

## 10. config.json 全貌

```json
{
    "mode": "blacklist",
    "blocked_domains": ["baidu.com"],
    "allowed_domains": [],
    "blocked_keywords": ["gambling"],
    "auth": {
        "enabled": false,
        "username": "admin",
        "password": "123456"
    }
}
```

---

# 第二部分：做项目遇到的坑（~1 分钟）

### 坑 1：代理必须改写绝对 URL

浏览器发给代理的请求是 `GET http://baidu.com/ HTTP/1.1`，我一开始直接转发，目标服务器返回 404。查了 RFC 才发现普通 Web 服务器只认 `GET / HTTP/1.1` 格式，必须把前面的 `http://host` 去掉。

### 坑 2：recv 读完头，body 可能已经跟过来了

我一开始读到 `\r\n\r\n` 就停，然后单独读 body——结果漏了跟在头后面的数据。后来改成 `split(b"\r\n\r\n", 1)`，把后半段当 `already_read` 继续处理。

### 坑 3：HTTPS 为什么要用 select

HTTP 是一问一答，方向是确定的。但 CONNECT 隧道建立后，浏览器和服务器随时都可能发数据，你不知道下一个包从哪边来，所以必须 `select.select` 同时监听两端。

### 坑 4：白名单不是简单"反过来"

加白名单模式时想着把 `blocked_domains` 改成 `allowed_domains` 就行——结果逻辑完全不一样。黑名单是"名单里的拦"，白名单是"不在名单里的全拦"。`should_block()` 函数要根据 mode 走完全不同的分支，不能只靠取反。

### 坑 5：认证头要用 split(":", 1) 不能 split(":", 2)

`Proxy-Authorization` 请求头只有一个 `:`，`split(":", 2)` 只产 2 个元素，`len(parts) < 3` 永远为 True，认证永远不会通过。改成 `split(":", 1)` 才正确。密码解析用 `partition(":")` 不用 `split(":")`，因为密码里可能含冒号。

### 坑 6：日志多线程要加锁

代理每个连接一个线程，多个请求同时写 `proxy.log` 会交叠乱码。加了 `threading.Lock()` 才保证每条日志完整写入。

---

# 第三部分：提问预测（~1.5 分钟）

| # | 可能问什么 | 你的回答 |
|---|-----------|---------|
| 1 | 把拦截页面改成中文 | 改 `send_http_error` 里的 `body` 变量，换一行 `<h1>访问被拒绝</h1>` |
| 2 | 超时改成可配置 | `config.json` 加 `"timeout": 10`，server.py 读 `CONFIG.get("timeout", 30)` |
| 3 | 加按 IP 拦截 | 仿照 `should_block` 写一个 `is_ip_blocked`，转发前调 `socket.gethostbyname` 解析后比对 |
| 4 | 代码有什么问题 | 没有限流、线程数无上限、同步阻塞可改 asyncio |
| 5 | recv(4096) 什么意思，改 1 行吗 | 一次最多读 4KB。改 1 能跑但慢 4000 倍——每个字节一次系统调用 |
| 6 | HTTP 和 CONNECT 区别在哪 | HTTP 能看到明文内容做关键词过滤；CONNECT 是加密隧道只能按域名拦截 |
| 7 | 为什么要改写 URL | 浏览器给代理的 URL 是 `http://host/path` 绝对格式，普通 web 服务器只认 `/path` |
| 8 | 为什么 daemon=True | 主线程 Ctrl+C 退出时，所有处理线程自动终止，不用手动关 |
| 9 | 白名单和黑名单怎么切换 | `config.json` 改 `mode` 字段，重启即可。`should_block()` 内部根据 mode 走不同分支 |
| 10 | 不在白名单里的能访问吗 | 不能，白名单是"仅允许名单内"，其余全部 403 |
| 11 | Basic Auth 安全吗 | Base64 只是编码不是加密，抓包就能看到密码。生产环境应该走 HTTPS 隧道 |
| 12 | 认证弹框是怎么触发的 | 代理返回 407 + `Proxy-Authenticate: Basic realm="Proxy"` 头，浏览器识别后自动弹登录框 |
| 13 | 日志为什么用锁 | 多线程并发写同一文件，不加锁日志行会交叉黏在一起 |
| 14 | 浏览器配了代理为什么还能上百度 | 百度走了 HTTPS，代理 CONNECT 阶段域名命中就拦了。如果没拦说明系统代理没配对或者浏览器用了直连 |
| 15 | 能拦 HTTPS 的内容吗 | 不能。CONNECT 隧道是端到端加密的，代理只能看到域名和端口，看不到 URL 路径和页面内容。要做内容过滤必须 MITM 中间人解密 |

记住两点：不知道就说不知道，让你改就先说思路再动手。

---

# 第四部分：跨设备测试（虚拟机 / 手机）

代理监听 `0.0.0.0:8088`，同一局域网的其他设备都能连。

## Ubuntu 虚拟机测试

### 1. 虚拟机网络设置

打开 VMware/VirtualBox → 选中虚拟机 → 设置 → 网络：

| 虚拟机软件 | 操作 |
|-----------|------|
| **VMware** | 网络适配器 → 选择**桥接模式**（Bridged）→ 勾选"复制物理网络连接状态" |
| **VirtualBox** | 网络 → 连接方式选**桥接网卡** → 界面名称选你正在上网的网卡（Wi-Fi 或以太网） |

> 桥接模式 = VM 从路由器独立获取 IP，和宿主机在同一网段，互相能直接访问。

### 2. 宿主机防火墙放行

```powershell
# 管理员 PowerShell 执行一次
netsh advfirewall firewall add rule name="Proxy 8088" dir=in action=allow protocol=tcp localport=8088
```

### 3. 查宿主机 IP

启动代理时终端会打印，或手动查：

```powershell
ipconfig | findstr "IPv4"
# 找正在用的那个，如 192.168.1.105
```

### 4. Ubuntu VM 内测试

```bash
# 先确认网络通
ping 宿主机IP

# curl 测试（Ubuntu 一般自带 curl）
# 正常转发
curl -x http://10.89.72.122:8088 http://example.com -v

# 域名拦截
curl -x http://10.89.72.122:8088 http://baidu.com -v         
：→ 403

# 关键词拦截
curl -x http://10.89.72.122:8088 http://10.89.72.122:9000/index.html -v   
→ 403

# 带认证（先改 config.json 启用 auth）
curl -x http://admin:123456@10.89.72.122:8088 http://example.com     → 200
curl -x http://admin:wrong@10.89.72.122:8088 http://example.com      → 407

# HTTPS CONNECT 拦截
curl -x http://10.89.72.122:8088 https://baidu.com -v -k             → 403

# 查看代理日志
ssh 到宿主机看 proxy.log，能看到来自 VM IP 的请求记录
```

### 5. Ubuntu 浏览器测试

Ubuntu 桌面版：

```bash
# 设置 → 网络 → 网络代理 → 手动
# HTTP 代理：宿主机IP  端口：8088
# HTTPS 代理：宿主机IP 端口：8088
```

然后 Firefox/Chrome 访问 `http://baidu.com` → 拦截页面。开启认证后访问任意网页会自动弹登录框。

> Ubuntu Server（无桌面）只能用 curl 测。

### 6. 演示时的技巧

在 VM 里开两个终端窗口：
- 终端 1：`curl` 依次跑上面几条命令
- 终端 2：`ssh` 到宿主机 `type proxy.log` 实时看拦截日志

两边对照展示效果很好。

---

## 手机测试（最快，零安装）

手机和电脑连**同一个 WiFi**，然后：

| 系统 | 代理设置路径 |
|------|-------------|
| **iOS** | 设置 → 无线局域网 → 点当前 WiFi 的 ⓘ → HTTP 代理 → 手动 → 服务器填电脑 IP，端口 8088 |
| **Android** | 设置 → WLAN → 长按当前 WiFi → 修改网络 → 高级选项 → 代理 → 手动 → 主机名填电脑 IP，端口 8088 |

配好后手机浏览器访问 `http://baidu.com` → 拦截页面。`http://example.com` → 正常。
测试完记得把代理关掉，不然手机所有流量都走你电脑。

---

## 常见问题

| 问题 | 解决 |
|------|------|
| VM ping 不通宿主机 | 检查网络是否桥接、Windows 防火墙 |
| 端口不通 | 上面有防火墙放行命令 |
| NAT 模式连不上 | NAT 下 VM IP 是内网的（如 10.0.2.15），用宿主机的虚拟网卡 IP（VMware：`192.168.56.1`，VBox：`10.0.2.2`） |
| 手机连不上 | 关掉手机流量、确认同 WiFi、检查电脑防火墙 |
| VM curl 卡住不动 | 先 `curl -x http://宿主机IP:8088 http://宿主机IP:9000/hello.html` 测本地 web server 通不通，排除代理问题 |
