# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概述

基于 Python 标准库的 HTTP/HTTPS 代理服务器，支持域名黑名单（含子域名匹配）和关键词内容过滤。

## 架构

```
server.py ──→ [127.0.0.1:8088] ──→ 浏览器
     │
     ├── handle_connect()    HTTPS 隧道：select.select 双向转发
     ├── handle_http()       HTTP 代理：URL改写 → 转发 → 过滤 → 返回
     └── 工具函数             错误响应/域名检查/内容类型判断/请求改写
```

### 模块职责

| 函数 | 职责 |
|------|------|
| `handle_client()` | 入口：读请求头，分发 CONNECT 或 HTTP |
| `handle_connect()` | HTTPS 隧道，域名拦截 + `select` 双向转发 |
| `handle_http()` | HTTP 代理，域名拦截 → URL改写 → 转发 → 关键词过滤 |
| `send_http_error()` | 统一 403/502 错误响应 |
| `is_domain_blocked()` | 域名黑名单检查（含子域名后缀匹配） |
| `is_text_content()` | 判断响应是否文本类型 |
| `recv_until_marker()` | 循环读直到出现标记（如 `\r\n\r\n`） |
| `rewrite_absolute_url()` | 代理绝对 URL → 原始格式路径 |
| `force_connection_close()` | 给请求加 `Connection: close` |

## 配置

`config.json`:
```json
{
    "blocked_domains": ["baidu.com"],
    "blocked_keywords": ["gambling"]
}
```

域名匹配支持子域名：`www.baidu.com` 匹配 `baidu.com`。

## 依赖

零外部依赖，纯 Python 3 标准库：`socket`, `threading`, `select`, `json`。

## 运行

```bash
cd ProxyServer
.venv\Scripts\python.exe server.py
```

测试步骤见 `TEST.md`。

## 开发经验总结

### TCP/HTTP 代理核心概念

1. **TCP 是流协议** — `recv(4096)` 是"最多读 4096"，不是"精确读 4096"。数据可能分片到达，必须循环读到 `\r\n\r\n`（HTTP 头结束标记）
2. **`recv()` 返回 `b""` 只表示连接断开** — 不是"暂时没数据"，是 TCP FIN 信号。没数据时会阻塞等待，不会返回空
3. **客户端 vs 服务器的关闭行为不同** — 客户端发完请求保持连接等响应；服务器发完响应可能 keep-alive 或 close。所以客户端请求要用 `\r\n\r\n` 判断结束，服务器响应要加 `Connection: close` 或解析 `Content-Length`
4. **响应头和正文可能一次 recv 全进来** — 循环在 `\r\n\r\n` 停止后，正文可能已经跟在后面了。必须 `split(b"\r\n\r\n", 1)` 切开，把尾巴还给 `p_body`

### HTTP 代理 vs CONNECT 隧道

| | HTTP 代理 | CONNECT（HTTPS） |
|---|---|---|
| 代理角色 | 伪装的客户端，重发请求 | 透明管道，原样转发 |
| 内容可见 | ✅ 明文 | ❌ 加密乱码 |
| 关键词过滤 | ✅ 可以 | ❌ 不能（除非 MITM） |
| 域名拦截 | ✅ Host 头 | ✅ CONNECT 目标 |
| 请求格式 | 需改写：绝对 URL → 原始路径 | 不改，透明转发 |

### 代理特有坑

5. **代理收到的请求是绝对 URI 格式** — `GET http://host/path HTTP/1.1`，发给目标服务器前要改成 `GET /path HTTP/1.1`，否则普通 Web 服务器 404
6. **Host 头可能带端口** — `Host: 127.0.0.1:9000`，解析时要拆出端口，不能用默认 80
7. **httpbin.org 兼容两种 URL 格式** — 不要以它为准测转发正确性，用本地 `python -m http.server` 更可靠
8. **浏览器代理产生大量短连接** — `ConnectionAbortedError`/`ConnectionResetError` 是正常现象，不是 bug，`except OSError: pass` 即可

### 过滤相关

9. **子域名要后缀匹配** — `www.baidu.com` 不等于 `baidu.com`，用 `endswith("." + domain)` 而非 `in`
10. **只对文本类型做关键词过滤** — 判断 `Content-Type` 包含 `text/`、`json`、`xml`、`javascript`。非文本内容流式转发节省内存
11. **先判断 Content-Type 再读 body** — 非 HTML 直接流式转发（边读边发），HTML 才全量读入过滤

### 代码质量

12. **`socket.settimeout()` 必须放在 `connect()` 之前** — 否则 connect 阶段无超时保护，卡 21 秒+
13. **`p_data.split("\r\n\r\n")` 后记得加回空行** — 发还给客户端时必须 `p_data + b"\r\n\r\n" + p_body`
14. **`conn.send()` 可能发不完 → 用 `conn.sendall()`** — TCP 缓冲区满时 `send()` 只发一部分，`sendall()` 内部循环保证全发完。代理中所有 `send` 都应改为 `sendall`
15. **转发完一定关 `remote.close()`** — `handle_http` 和 `handle_connect` 中创建的 remote socket，每次 return 前必须 close，否则长期运行耗尽文件描述符
16. **`except Exception` 太宽 → 用 `except (socket.timeout, OSError)`** — `except Exception` 会吞掉变量名写错等代码 bug，只应该捕获连接相关的异常
17. **`Proxy-Authorization` 头解析用 `split(b":", 1)` 不是 `split(b":", 2)`** — 请求头只有一个 `:`（在字段名后面），`split(":", 2)` 只产 2 个元素，`len(parts) < 3` 永远 True，认证永远不会通过
18. **method decode 后比较用 `"CONNECT"` 不是 `b"CONNECT"`** — `.decode()` 后是 str，`str == bytes` 永远 False，CONNECT 请求会被错误分发到 HTTP 分支
19. **日志里 host/method 是 bytes 会打印 `b'...'`** — 传给 `log_request` 之前先 `.decode()`
20. **认证检查要放在请求行解析之后** — 否则 method 和 host 没取到，日志里只能写 `? ?`

### 功能开发经验

21. **黑白名单模式切换** — 用 `should_block()` 替代 `is_domain_blocked()`，读 `config.json` 的 `mode` 字段走不同分支。只改配置不动代码
22. **代理认证用 `Proxy-Authorization` 头（不是 `Authorization`）** — 返回 407 + `Proxy-Authenticate: Basic realm="Proxy"`，浏览器自动弹登录框
23. **Base64 解码认证凭据用 `partition(":")` 而不是 `split(":")`** — 密码中可能含 `:`，`partition` 只按第一个 `:` 分，安全

## 已完成功能

1. ✅ 请求日志（控制台 + 文件），输出 URL、耗时、状态码、是否拦截
2. ✅ 监听 0.0.0.0（局域网可访问）+ 启动显示本机 IP
3. ✅ 黑白名单模式切换（config.json 改 mode 一键切换）
4. ✅ 简单认证（Proxy-Authorization + Basic Auth + 407）
5. ✅ 线程安全的日志写入（threading.Lock）

## 待实现功能（计划）

1. 支持 `Transfer-Encoding: chunked`
2. Content-Length 精确读取（替代死循环 recv）
3. 关键词正则匹配
4. 配置热重载（改 config.json 不重启）
5. 按文件类型拦截（Content-Type 过滤）
