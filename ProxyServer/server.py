import socket
import threading
import select
import json
import os
import datetime
import time
import base64

# 加载配置

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(SCRIPT_DIR, "config.json"), "r", encoding="utf-8") as f:
    CONFIG = json.load(f)

TIMEOUT = 30
log_lock = threading.Lock()
LOG_FILE = os.path.join(SCRIPT_DIR, "proxy.log")

def log_request(method, url, status_code, blocked, elapsed_ms):
    """打印日志到文件和终端里"""
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if blocked:
        line = f"[{timestamp}] {method} {url} 403 BLOCKED ({elapsed_ms}ms)"
    else:
        line = f"[{timestamp}] {method} {url} {status_code} OK ({elapsed_ms}ms)"
    print(line)
    with log_lock:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")

def send_http_error(conn, status, message):
    """发送 HTTP 错误响应"""
    body = f"<h1>{message}</h1>".encode("utf-8")
    response = (
        b"HTTP/1.1 %d\r\n" % status +
        b"Content-Type: text/html; charset=utf-8\r\n"
        b"Content-Length: %d\r\n" % len(body) +
        b"\r\n"
        + body
    )
    conn.sendall(response)

def should_block(host_bytes):
    """根据mode选择白名单或黑名单"""
    host = host_bytes.decode()
    mode = CONFIG.get("mode", "blacklist")
    if mode == "whitelist":
        allowed = CONFIG.get("allowed_domains", [])
        for domain in allowed:
            if host == domain or host.endswith("." + domain):
                return False
        return True
    else:
        blocked = CONFIG.get("blocked_domains", [])
        for domain in blocked:
            if host == domain or host.endswith("." + domain):
                return True
        return False


def recv_until_marker(sock, marker=b"\r\n\r\n"):
    """循环读取直到遇到标记,默认读到 HTTP 头结束"""
    data = b""
    while marker not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    return data


def is_text_content(response_headers):
    """判断响应是否为文本类型，需要关键词过滤"""
    for line in response_headers.split(b"\r\n"):
        if line.lower().startswith(b"content-type:"):
            ct = line.lower()
            return any(t in ct for t in (b"text/", b"json", b"xml", b"javascript"))
    return False  # 没有 Content-Type 则不认为是文本


def rewrite_absolute_url(data):
    """
    将代理请求的绝对 URI 改写为原始格式。
    GET http://host/path → GET /path
    返回修改后的 data。
    """
    first_line = data.split(b"\r\n")[0]
    method, full_url, version = first_line.split(b" ")
    path = b"/" + full_url.split(b"/", 3)[3]
    return data.replace(first_line, method + b" " + path + b" " + version, 1)


def force_connection_close(data):
    """在请求头中追加 Connection: close,如果不存在"""
    if b"Connection: close" not in data.lower():
        data = data.replace(b"\r\n\r\n", b"\r\nConnection: close\r\n\r\n")
    return data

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
    conn.sendall(response)


def handle_connect(conn, host, port):
    """
    处理 CONNECT 方法,HTTPS 隧道。
    建立透明双向转发通道；仅做域名拦截，不做内容过滤。
    """
    start_time = time.time()
    if should_block(host):
        send_http_error(conn, 403, "该网站已被拦截")
        elapsed = int((time.time() - start_time) * 1000)
        log_request("connect", host, 403, True, elapsed)
        return

    try:
        remote = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        remote.settimeout(TIMEOUT)
        remote.connect((host.decode(), port))
    except Exception:
        send_http_error(conn, 502, "该网站无法访问")
        elapsed = int((time.time() - start_time) * 1000)
        log_request("connect", host, 502, False, elapsed)
        return

    conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
    elapsed = int((time.time() - start_time) * 1000)
    log_request("connect", host, 200, False, elapsed)
    # 双向透明转发
    while True:
        r, _, _ = select.select([conn, remote], [], [])
        for sock in r:
            data = sock.recv(4096)
            if not data:
                remote.close()
                return
            if sock is conn:
                remote.sendall(data)   # 浏览器 → 服务器
            else:
                conn.sendall(data)     # 服务器 → 浏览器

def handle_http(conn, data, host, port, method, blocked_keywords):
    """
    处理 HTTP 请求k,GET/POST 等。
    连接目标服务器 → 转发请求 → 读取响应 → 过滤 → 返回客户端。
    """
    start_time = time.time()
    if should_block(host):
        send_http_error(conn, 403, "该网站已被拦截")
        elapsed = int((time.time() - start_time) * 1000)
        log_request(method, host, 403,True,elapsed)
        return

    # 连接目标服务器
    try:
        remote = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        remote.settimeout(TIMEOUT)
        remote.connect((host.decode(), port))
    except Exception:
        send_http_error(conn, 502, "该网站无法访问")
        elapsed = int((time.time() - start_time) * 1000)
        log_request(method, host, 502, False, elapsed)
        return

    # 改写请求并发送
    data = rewrite_absolute_url(data)
    data = force_connection_close(data)
    remote.sendall(data)

    # 读响应头
    response_head = recv_until_marker(remote)
    # 分离响应头和可能已读入的正文
    response_head, body = response_head.split(b"\r\n\r\n", 1)
    status_code = response_head.split(b"\r\n")[0].split(b" ")[1].decode()

    if is_text_content(response_head):
        # 是文本内容，完整读取后做关键词过滤
        while True:
            chunk = remote.recv(4096)
            if not chunk:
                break
            body += chunk

        for keyword in blocked_keywords:
            if keyword.encode() in body:
                send_http_error(conn, 403, "该网站已被拦截")
                elapsed = int((time.time() - start_time) * 1000)
                log_request(method, host, 403, True, elapsed)
                remote.close()
                return

        conn.sendall(response_head + b"\r\n\r\n" + body)
    else:
        # 非文本内容：流式转发，边读边发
        conn.sendall(response_head + b"\r\n\r\n")
        while True:
            chunk = remote.recv(4096)
            if not chunk:
                break
            conn.sendall(chunk)
    elapsed = int((time.time() - start_time) * 1000)
    log_request(method, host, status_code, False, elapsed)
    remote.close()


def handle_client(conn):
    """客户端连接入口"""
    conn.settimeout(TIMEOUT)
    blocked_keywords = CONFIG["blocked_keywords"]

    try:
        # 读取客户端 HTTP 请求头
        data = recv_until_marker(conn)
        if not data:
            return

        first_line = data.split(b"\r\n")[0]
        method = first_line.split(b" ")[0].decode()

        # 认证检查
        if not check_auth(data):
            send_auth_required(conn)
            log_request(method, "?", 407, True, 0)
            return

        #  CONNECT（HTTPS）分支
        if method == "CONNECT":
            target = first_line.split(b" ")[1]
            host, port = target.split(b":")
            return handle_connect(conn, host, int(port))

        #  HTTP 分支
        # 解析 Host 头
        host = None
        port = 80
        for line in data.split(b"\r\n"):
            if line.startswith(b"Host:"):
                host = line.split(b": ")[1]
                if b":" in host:
                    host, port_str = host.split(b":")
                    port = int(port_str)
                break

        if not host:
            return

        handle_http(conn, data, host, port, method, blocked_keywords)

    except socket.timeout:
        pass
    except Exception:
        pass
    finally:
        conn.close()



if __name__ == "__main__":
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("0.0.0.0", 8088))
    server.listen(5)
    print(f"代理服务器已启动: 0.0.0.0:8088 (监听所有网络接口)")
    # 获取本机局域网 IP 方便其他设备配置
    hostname = socket.gethostname()
    try:
        local_ip = socket.gethostbyname(hostname)
        print(f"局域网地址: {local_ip}:8088")
    except Exception:
        pass
    print(f"模式: {CONFIG.get('mode', 'blacklist')}")
    print(f"域名黑名单: {CONFIG['blocked_domains']}")
    print(f"域名白名单: {CONFIG.get('allowed_domains', [])}")
    print(f"关键词黑名单: {CONFIG['blocked_keywords']}")

    while True:
        conn, addr = server.accept()
        thread = threading.Thread(target=handle_client, args=(conn,))
        thread.daemon = True
        thread.start()
