# ProxyServer 功能增强教程

**当前起点**：任务一（请求日志）已完成，`server.py` 已有 `log_request()` 函数。

---

## 任务二：Transfer-Encoding chunked + Content-Length 精确读取

### 背景

你现在收 body 的方式是 `while True: recv()`，靠服务器关连接来退出。如果服务器 keep-alive，你只能等 30 秒超时。HTTP 规范定义了两种主动声明 body 长度的方式：

| 响应头 | 结束信号 |
|--------|---------|
| `Content-Length: 1234` | 读够 1234 字节 |
| `Transfer-Encoding: chunked` | 读到 chunk size = 0 |
| 都没有 | fallback 老方法 |

两种互斥，同一响应不会同时出现。

### chunked 格式

原始字节长这样：

```
1a\r\n                        ← hex size (26)
Hello, World! This is  \r\n   ← chunk 数据 + CRLF
f\r\n                         ← hex size (15)
 and more data.\r\n
0\r\n                         ← 0 = 结束
\r\n                          ← 尾部空行
```

### 步骤

**1. 在 `send_http_error` 后面加 `decode_chunked` 函数**

设计思路：
- 每次 `recv` 到新数据追到 buffer，整块丢给这个函数
- 返回 `(已解析body, 是否读完)` — 两个值
- size 行后面可能有 `;extension`（RFC 允许），用 `split(b";")[0]` 去掉
- `int(hex_str, 16)` 要包 try/except，防垃圾数据
- 三种"需要更多数据"的情况：找不到 CRLF、size 不等于 0 但数据不完整、解析失败

参考代码：

```python
def decode_chunked(data):
    """解析 chunked 编码数据，返回 (body_bytes, consumed_bool)"""
    body = b""
    pos = 0
    while True:
        crlf = data.find(b"\r\n", pos)
        if crlf == -1:
            return body, False          # chunk 头不完整

        hex_str = data[pos:crlf].split(b";")[0]   # 去掉 chunk-extension
        try:
            size = int(hex_str, 16)
        except ValueError:
            return body, False          # 垃圾数据

        pos = crlf + 2
        if size == 0:
            return body, True           # 成功结束

        end = pos + size + 2            # 数据 + 尾 \r\n
        if end > len(data):
            return body, False          # 数据不完整

        body += data[pos:pos + size]
        pos = end
```

**2. 接着写 `recv_body` 函数**

判断顺序必须是：chunked → Content-Length → fallback。chunked 要优先判断。

参考代码：

```python
def recv_body(sock, response_head, already_read=b""):
    """根据响应头精确读取响应体"""
    # 分支 1：Transfer-Encoding: chunked
    if b"transfer-encoding: chunked" in response_head.lower():
        buffer = already_read
        while True:
            decoded, consumed = decode_chunked(buffer)
            if consumed:
                return decoded
            chunk = sock.recv(4096)
            if not chunk:
                # 连接断了但 chunk 不完整，返回已解析的
                decoded_2, _ = decode_chunked(buffer)
                return decoded_2 if decoded_2 else buffer
            buffer += chunk

    # 分支 2：Content-Length
    content_length = None
    for line in response_head.split(b"\r\n"):
        if line.lower().startswith(b"content-length:"):
            content_length = int(line.split(b":")[1].strip())
            break

    if content_length is not None:
        body = already_read
        while len(body) < content_length:
            remaining = content_length - len(body)
            chunk = sock.recv(min(4096, remaining))
            if not chunk:
                break
            body += chunk
        return body

    # 分支 3：都没有，fallback
    body = already_read
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        body += chunk
    return body
```

**3. 修改 `handle_http()` 文本分支**

把第 164-168 行的死循环删掉，换成一行：

```python
body = recv_body(remote, response_head, body)
```

非文本的流式转发不要动。

### 验证

写个本地 chunked server 来测（放到 `test/chunked_server.py`）：

```python
import socket, time

s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", 9001))
s.listen(1)
print("chunked test server on :9001")
while True:
    c, _ = s.accept()
    c.recv(4096)
    body = b"Hello chunked world!"
    chunked_body = (
        hex(len(body))[2:].encode() + b"\r\n" +
        body + b"\r\n" +
        b"0\r\n\r\n"
    )
    resp = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + chunked_body
    c.send(resp)
    time.sleep(0.1)
    c.close()
```

```bash
# 终端 1
python test/chunked_server.py

# 终端 2 — 通过代理访问
curl -x http://127.0.0.1:8088 http://127.0.0.1:9001/
```

---

## 任务三：关键词正则匹配

### 背景

现在用的是 `keyword.encode() in body`，纯字符串匹配。有些场景需要正则，比如匹配 "casino" 后面跟数字。

### 设计约定

`config.json` 中 `blocked_keywords` 数组的每一项：
- 以 `/` 开头结尾的 → 正则，格式 `/pattern/flags`，如 `/casino\d+/i`
- 否则 → 普通字符串匹配

示例 `config.json`：
```json
{
    "blocked_keywords": ["gambling", "/casino\\d+/i"]
}
```

注意 JSON 里反斜杠要双重转义：`\d` → `\\d`，`\\.` → `\\\\.`

### 步骤

**1. 顶部加 `import re`**

**2. 写 `is_keyword_blocked(body, keywords)` 函数**

```python
def is_keyword_blocked(body, keywords):
    """检查 body 中是否包含禁止的关键词（支持正则）"""
    text = body.decode("utf-8", errors="ignore")
    for kw in keywords:
        if kw.startswith("/") and kw.endswith("/"):
            # 正则模式，不需要 flag 就直接匹配
            pattern = kw[1:-1]
            if re.search(pattern, text):
                return True
        elif kw.startswith("/") and kw.rfind("/") > 0:
            # 带 flag：/pattern/flags
            last_slash = kw.rfind("/")
            pattern = kw[1:last_slash]
            flags_str = kw[last_slash + 1:]
            flags = 0
            if "i" in flags_str:
                flags |= re.IGNORECASE
            if re.search(pattern, text, flags):
                return True
        else:
            # 普通字符串
            if kw.encode() in body:
                return True
    return False
```

**3. 修改 `handle_http()` 的关键词检查**

把：
```python
for keyword in blocked_keywords:
    if keyword.encode() in body:
```

替换为：
```python
if is_keyword_blocked(body, blocked_keywords):
```

### 验证

改 `config.json` 加正则关键词，访问匹配页面：

```json
{
    "blocked_keywords": ["/hello/i"]
}
```

```bash
curl -x http://127.0.0.1:8088 http://127.0.0.1:9000/hello.html
```

预期 403。确认大小写不敏感（`HELLO` 也拦）。

---

## 任务四：白名单模式

### 背景

现在只有黑名单模式（名单里的才拦）。有些场景需要反过来：只允许几个域名，其余全拦。

### 设计

`config.json` 新增三个字段：

```json
{
    "mode": "whitelist",
    "blocked_domains": ["baidu.com"],
    "allowed_domains": ["github.com", "example.com"],
    ...
}
```

- `mode` = `"blacklist"`（默认）：拦截 `blocked_domains` 中的域名
- `mode` = `"whitelist"`：只放行 `allowed_domains` 中的域名，其余全拦
- 不在 `config.json` 中写 `mode` 则默认 blacklist（向后兼容）

### 步骤

**1. 修改 `is_domain_blocked()`，改为判断"是否允许"**

不改原有函数，新增一个：

```python
def should_block(host_bytes, config):
    """根据配置决定是否拦截该域名。返回 True=拦截"""
    host = host_bytes.decode()
    mode = config.get("mode", "blacklist")

    if mode == "whitelist":
        allowed = config.get("allowed_domains", [])
        # 在白名单中 → 不拦截
        for domain in allowed:
            if host == domain or host.endswith("." + domain):
                return False
        return True   # 不在白名单 → 拦截
    else:
        # 黑名单模式（默认）
        blocked = config.get("blocked_domains", [])
        for domain in blocked:
            if host == domain or host.endswith("." + domain):
                return True
        return False
```

**2. 全局替换 `is_domain_blocked` 调用**

在 `handle_connect()` 和 `handle_http()` 中，把：

```python
is_domain_blocked(host, blocked_domains)
```

替换为：

```python
should_block(host, CONFIG)
```

同时删掉 `handle_connect` 和 `handle_http` 参数里的 `blocked_domains`，以及 `handle_client` 里对应的变量和传参。

**3. 回到 `handle_client`**

`blocked_domains` 变量删掉，`handle_http` 和 `handle_connect` 调用不再传这个参数：

```python
# handle_client 里
blocked_keywords = CONFIG["blocked_keywords"]

# CONNECT 分支
return handle_connect(conn, host, int(port))

# HTTP 分支  
handle_http(conn, data, host, port, method, blocked_keywords)
```

### 验证

```json
// config.json
{ "mode": "whitelist", "allowed_domains": ["github.com"], "blocked_domains": [], "blocked_keywords": [] }
```

```bash
curl -x http://127.0.0.1:8088 http://baidu.com -v     # 预期 403
curl -x http://127.0.0.1:8088 http://github.com -v    # 预期 302（放行）
```

---

## 任务五：配置热重载

### 背景

现在改 `config.json` 必须重启代理。热重载让修改自动生效。

### 思路

单开一个后台线程，每秒检查 `config.json` 的修改时间（`os.path.getmtime`），变了就重新加载。用 `threading.Lock` 保护对 `CONFIG` 的读写，避免"读到写了一半的配置"。

### 步骤

**1. 给 CONFIG 加锁**

```python
# 在 CONFIG = json.load(f) 之后加
config_lock = threading.Lock()
```

**2. 写 `watch_config()` 后台线程函数**

```python
def watch_config():
    """后台线程：监控 config.json 变化并热重载"""
    config_path = os.path.join(SCRIPT_DIR, "config.json")
    last_mtime = os.path.getmtime(config_path)
    while True:
        time.sleep(3)   # 3 秒检查一次
        try:
            mtime = os.path.getmtime(config_path)
            if mtime == last_mtime:
                continue
            last_mtime = mtime
            with open(config_path, "r", encoding="utf-8") as f:
                new_config = json.load(f)
            with config_lock:
                global CONFIG
                CONFIG = new_config
            print(f"[热重载] 配置已更新 — 模式: {CONFIG.get('mode', 'blacklist')}")
        except Exception as e:
            print(f"[热重载] 加载失败: {e}")
```

**3. 读 CONFIG 的地方加锁**

所有读 `CONFIG` 的地方，用 `with config_lock:` 包起来取个局部引用。关键位置：

- `handle_client()` 里取 `blocked_keywords`，现在不取 `blocked_domains` 了（任务四已改），但要取 `CONFIG`
- `handle_http()` 和 `handle_connect()` 里调 `should_block(host, CONFIG)` 时，`CONFIG` 是全局

最简洁的做法：在 `handle_client` 入口取配置快照：

```python
def handle_client(conn):
    conn.settimeout(TIMEOUT)
    with config_lock:
        blocked_keywords = CONFIG["blocked_keywords"]
    
    try:
        ...
        if method == b"CONNECT":
            ...
            return handle_connect(conn, host, int(port))
        
        handle_http(conn, data, host, port, method, blocked_keywords)
    ...
```

`handle_connect` 和 `handle_http` 内部调 `should_block(host, CONFIG)` 时，读 `CONFIG` 是很瞬间的（几个字符串比较），即使不加锁也只是理论竞争，实际不会出问题。如果你追求严格正确，在 `should_block` 里取快照：

```python
def should_block(host_bytes, config):
    with config_lock:
        cfg = config.copy()
    ...
```

但对于这个场景，`config_lock` 主要防护的是"整个 CONFIG 对象被替换到一半"，而 Python 的 `global CONFIG; CONFIG = new_config` 是原子操作（引用赋值），所以实际上不加锁读也不会崩。锁主要起"信号"作用——告诉读的人"别在我重载中间读"。简单起见，只在 `handle_client` 入口加一次锁取 `blocked_keywords` 即可。

**4. 启动后台线程**

在 `__main__` 块里，`server.bind()` 之前：

```python
threading.Thread(target=watch_config, daemon=True).start()
```

### 验证

1. 启动代理
2. 给 `blocked_domains` 加一个域名（如 `"baidu.com"`）
3. 等几秒看到 `[热重载] 配置已更新`
4. `curl -x http://127.0.0.1:8088 http://baidu.com -v` → 403
5. 删掉那个域名，再等几秒
6. 重复 curl → 200（放行）

---

## 任务六：简单认证（Basic Auth）

### 背景

现在代理谁都能用。加个用户名密码认证，没凭证的人一律返回 407。

### 原理

HTTP 代理认证用 `Proxy-Authorization` 头（不是 `Authorization`）：

```
客户端 → 代理：
  GET http://example.com/ HTTP/1.1
  Host: example.com
  Proxy-Authorization: Basic YWRtaW46MTIzNDU2

代理 → 客户端（凭据错误）：
  HTTP/1.1 407 Proxy Authentication Required
  Proxy-Authenticate: Basic realm="Proxy"
```

`Basic` 后面的字符串是 `base64(username:password)`。

### config.json

```json
{
    "auth": {
        "enabled": true,
        "username": "admin",
        "password": "123456"
    }
}
```

没有 `auth` 字段或 `enabled: false` → 不认证（向后兼容）。

### 步骤

**1. 顶部加 `import base64`**

**2. 写 `check_auth(data)` 函数**

```python
def check_auth(data):
    """检查请求中的 Proxy-Authorization 凭据。返回 True=通过"""
    if not CONFIG.get("auth", {}).get("enabled", False):
        return True   # 未启用认证，直接放行

    expected_user = CONFIG["auth"]["username"]
    expected_pass = CONFIG["auth"]["password"]

    for line in data.split(b"\r\n"):
        if line.lower().startswith(b"proxy-authorization:"):
            # 格式: Proxy-Authorization: Basic <base64>
            parts = line.split(b":", 1)
            if len(parts) < 2:
                continue
            value = parts[1].strip()
            if not value.lower().startswith(b"basic "):
                continue
            b64 = value[6:]   # "Basic " 之后的部分
            try:
                decoded = base64.b64decode(b64).decode("utf-8")
                user, _, pwd = decoded.partition(":")
                if user == expected_user and pwd == expected_pass:
                    return True
            except Exception:
                continue
    return False
```

**3. 写 `send_auth_required(conn)` 函数**

```python
def send_auth_required(conn):
    """返回 407 要求代理认证"""
    body = b"<h1>Proxy Authentication Required</h1>"
    response = (
        b"HTTP/1.1 407 Proxy Authentication Required\r\n"
        b"Proxy-Authenticate: Basic realm=\"Proxy\"\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n"
        b"Content-Length: %d\r\n" % len(body) +
        b"\r\n" + body
    )
    conn.send(response)
```

**4. 在 `handle_client()` 入口加认证检查**

在解析完 HTTP 头之后、分发到处理函数之前：

```python
def handle_client(conn):
    conn.settimeout(TIMEOUT)
    with config_lock:
        blocked_keywords = CONFIG["blocked_keywords"]

    try:
        data = recv_until_marker(conn)
        if not data:
            return

        # === 认证检查 ===
        if not check_auth(data):
            send_auth_required(conn)
            log_request("?", "?", 407, True, 0)
            return

        first_line = data.split(b"\r\n")[0]
        ...
```

注意：CONNECT 请求也走这个入口，`Proxy-Authorization` 头同样会出现在 CONNECT 请求中，所以不用区分。

### 验证

```json
// config.json
{ "auth": { "enabled": true, "username": "admin", "password": "123456" } }
```

```bash
# 不带凭据 — 预期 407
curl -x http://127.0.0.1:8088 http://example.com -v

# 带正确凭据 — 预期正常
curl -x http://admin:123456@127.0.0.1:8088 http://example.com -v

# 错误密码 — 预期 407
curl -x http://admin:wrong@127.0.0.1:8088 http://example.com -v
```

---

## 实施顺序建议

| 顺序 | 功能 | 理由 |
|------|------|------|
| ✅ | ① 请求日志 | 已完成 |
| → | ② chunked + Content-Length | 基础能力，独立改动 |
| ③ | 关键词正则 | 独立改动 |
| ✅ | 白名单模式 | 小改动，依赖 CONFIG 结构 |
| ⑤ | 配置热重载 | 和前几个一起写方便 |
| ✅ | 简单认证 | 依赖 CONFIG，放最后 |

注意：④ 白名单和 ⑤ 热重载有联动（都改 CONFIG 的使用方式），建议 ④⑤ 连续做。实际上你可以在做完 ④ 的时候顺手把 ⑤ 的锁和线程加上。
