# 代理服务器测试指南

> 总耗时约 4 分钟 | 终端 (curl) + 浏览器 (Edge) 双通道覆盖

## 0. 准备（30 秒）

### 0.1 启动 HTTP 测试服务器

```powershell
cd D:\project\ProxyServer\ProxyServer\test
python -m http.server 9000 --bind 0.0.0.0
```

> 如果 9000 端口已被占用，先 `Stop-Process -Id (Get-NetTCPConnection -LocalPort 9000).OwningProcess -Force`

### 0.2 启动代理服务器

```powershell
cd D:\project\ProxyServer\ProxyServer
.venv\Scripts\python server.py
```

输出应显示 `代理服务器已启动: 0.0.0.0:8088`，同时打印局域网 IP。

### 0.3 config.json 初始配置

```json
{
    "mode": "blacklist",
    "blocked_domains": ["baidu.com"],
    "allowed_domains": ["baidu.com"],
    "blocked_keywords": ["gambling"],
    "auth": {
        "enabled": false,
        "username": "admin",
        "password": "123456"
    }
}
```

### 测试资源速查

| 文件 | 内容 | 预期 |
|------|------|------|
| `test/index.html` | 包含 `gambling` | 🔴 拦截 |
| `test/hello.html` | 纯 Hello World | 🟢 放行 |
| `test/text-blocked.txt` | 含 `gambling` 英文 | 🔴 拦截 |
| `test/text-clean.txt` | 无敏感词 | 🟢 放行 |
| `test/data.json` | 含 `gambling` 分类 | 🔴 拦截 |
| `test/pixel.png` | 图片（非文本） | 🟢 放行（不检查关键字） |

>  浏览器测试使用局域网 IP `10.98.231.237`（Edge 对 `127.0.0.1` 绕过代理），请用实际 IP 替换。
>
> 获取本机 IP：`(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.InterfaceAlias -notmatch 'Loopback' }).IPAddress`

---

## 1. 终端测试 — curl（2 分钟）

> 每次测试前后观察代理终端日志输出。

### 1.1 基准：不通过代理（确认测试服务器正常）

```powershell
curl http://10.89.72.122:9000/index.html
```

**预期**：正常显示 `<html><body>这是一个包含gambling的测试页面</body></html>`

### 1.2 关键字拦截 — HTML

```powershell
curl -x http://127.0.0.1:8088 http://10.89.72.122:9000/index.html
```

**预期**：`<h1>该网站已被拦截</h1>`

### 1.3  关键字拦截 — 纯文本

```powershell
curl -x http://127.0.0.1:8088 http://10.89.72.122:9000/text-blocked.txt
```

**预期**：`<h1>该网站已被拦截</h1>`

### 1.4 关键字拦截 — JSON

```powershell
curl -x http://127.0.0.1:8088 http://10.89.72.122:9000/data.json
```

**预期**：`<h1>该网站已被拦截</h1>`

### 1.5  关键字不拦截 — 干净内容放行

```powershell
# 干净 HTML
curl -x http://127.0.0.1:8088 http://10.89.72.122:9000/hello.html

# 干净文本
curl -x http://127.0.0.1:8088 http://10.89.72.122:9000/text-clean.txt

# 干净 JSON
curl -x http://127.0.0.1:8088 http://10.89.72.122:9000/data-clean.json
```

**预期**：均正常返回原文

### 1.6 非文本不拦截 — 图片流式转发

```powershell
curl -x http://127.0.0.1:8088 -o NUL -w "HTTP %{http_code}" http://10.98.231.237:9000/pixel.png
```

**预期**：`HTTP 200`（图片是二进制，不检查关键字）

### 1.7  域名黑名单 — baidu.com

```powershell
curl -x http://127.0.0.1:8088 http://www.baidu.com
```

**预期**：`<h1>该网站已被拦截</h1>`

### 1.8 子域名黑名单 — 也匹配 baidu.com

```powershell
curl -x http://127.0.0.1:8088 http://tieba.baidu.com
```

**预期**：`<h1>该网站已被拦截</h1>`

### 1.9 白名单模式 — 只允许 baidu.com

> 修改 `config.json` 中 `"mode": "whitelist"`，保存即可（代理会自动读最新配置）。

```powershell
curl -x http://127.0.0.1:8088 http://www.baidu.com
```

**预期**：百度首页 HTML（在白名单中，放行）

```powershell
curl -x http://127.0.0.1:8088 http://10.98.231.237:9000/hello.html
```

**预期**：`<h1>该网站已被拦截</h1>`（不在白名单，拦截）

> 测试完切回 `"mode": "blacklist"`

### 1.10  HTTPS CONNECT 隧道 — 域名拦截

```powershell
# baidu.com 在黑名单 → 拦截
curl -x http://127.0.0.1:8088 https://www.baidu.com -k -v 2>&1 | Select-String "拦截|Connection established"

# bing.com 不在黑名单 → 隧道建立，正常返回页面
curl -x http://127.0.0.1:8088 https://cn.bing.com -k -o NUL -w "HTTP %{http_code}"
```

**预期**：baidu → 403 拦截；bing → 200（隧道建立，内容透明转发，不检查关键字）

### 1.11  代理认证

> 修改 `config.json` 中 `"auth": { "enabled": true }`

```powershell
# 无凭据 → 407
curl -x http://127.0.0.1:8088 http://10.89.72.122:9000/hello.html
```

**预期**：`<h1>Proxy Authentication Required</h1>`

```powershell
# 带凭据 → 放行
curl -x http://admin:123456@127.0.0.1:8088 http://10.89.72.122:9000/hello.html
```

**预期**：正常返回 Hello World

> 测试完切回 `"auth": { "enabled": false }`

---

## 2. 浏览器测试 — Edge（1.5 分钟）

> Edge 对 `127.0.0.1` 硬编码绕过代理，必须用局域网 IP。

### 2.1 配置 Edge 代理

关闭所有 Edge 窗口，确保配置了 Windows 代理 (`127.0.0.1:8088`)。检查：

```powershell
Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings" | Select ProxyServer, ProxyEnable
```

确保输出：`ProxyServer = 127.0.0.1:8088`，`ProxyEnable = 1`

### 2.2 打开 Edge 并依次访问

| # | 地址 | 预期 | 验证点 |
|---|------|------|--------|
| 1 | `http://10.89.72.122:9000/index.html` | 拦截 | 关键字 gambling |
| 2 | `http://10.89.72.122:9000/hello.html` | Hello World | 干净内容放行 |
| 3 | `http://10.89.72.122:9000/text-blocked.txt` | 拦截 | 纯文本关键字 |
| 4 | `http://10.89.72.122:9000/text-clean.txt` | 显示文本 | 干净文本放行 |
| 5 | `http://10.89.72.122:9000/pixel.png` | 显示图片 | 非文本流式转发 |
| 6 | `http://www.baidu.com` | 拦截 | 域名黑名单 |

### 2.3 浏览器认证测试

> 修改 `config.json` 中 `"auth": { "enabled": true }`，等待 1 秒

刷新 `http://10.98.231.237:9000/hello.html`

**预期**：浏览器弹登录框 → 输入 `admin` / `123456` → 页面正常显示

> 测试完切回 `"auth": { "enabled": false }`

---

## 3. 快速验证清单

| # | 测试项 | 终端命令（关键词） | 预期 | ✔ |
|---|--------|-------------------|------|---|
| 1 | 关键字拦截 HTML | `curl -x ...8088 .../index.html` | 403 | ☐ |
| 2 | 关键字拦截 txt | `curl -x ...8088 .../text-blocked.txt` | 403 | ☐ |
| 3 | 关键字拦截 JSON | `curl -x ...8088 .../data.json` | 403 | ☐ |
| 4 | 干净 HTML 放行 | `curl -x ...8088 .../hello.html` | 200 | ☐ |
| 5 | 干净 JSON 放行 | `curl -x ...8088 .../data-clean.json` | 200 | ☐ |
| 6 | 图片不检查关键字 | `curl -x ...8088 .../pixel.png` | 200 | ☐ |
| 7 | 域名黑名单 | `curl -x ...8088 http://www.baidu.com` | 403 | ☐ |
| 8 | 子域名匹配 | `curl -x ...8088 http://tieba.baidu.com` | 403 | ☐ |
| 9 | HTTPS 域名拦截 | `curl -x ...8088 https://www.baidu.com -k` | 403 | ☐ |
| 10 | HTTPS 隧道放行 | `curl -x ...8088 https://cn.bing.com -k` | 200 | ☐ |
| 11 | 白名单模式 | 切 whitelist → 百度可访问 | 200 | ☐ |
| 12 | 白名单拦截 | 切 whitelist → 本地被拦 | 403 | ☐ |
| 13 | 无凭据 407 | auth enabled → 无凭据 | 407 | ☐ |
| 14 | 有凭据放行 | auth enabled → 带凭据 | 200 | ☐ |
| 15 | 浏览器关键字 | Edge → .../index.html | 403 | ☐ |
| 16 | 浏览器域名 | Edge → www.baidu.com | 403 | ☐ |
| 17 | 浏览器认证弹窗 | Edge → auth 刷新 | 弹窗 | ☐ |

---

## 4. 常见问题

| 现象 | 原因 | 解决 |
|------|------|------|
| Edge 访问 127.0.0.1 不拦截 | Edge 绕过本地地址代理 | 换局域网 IP |
| curl 返回 502 | 目标服务器不可达 | 确认测试服务器在 9000 运行 |
| 关键字不生效 | config.json 中的关键词不匹配 | 检查页面内容是否含 `gambling` |
| 认证始终 407 | 凭据格式错误 | curl 用 `user:pass@proxy` 格式 |
