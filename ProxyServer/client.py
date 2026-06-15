import socket

c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
c.connect(('127.0.0.1', 8088))

# 这是一个标准的 HTTP 请求
request = "GET / HTTP/1.1\r\nHost: alipay.com\r\nConnection: close\r\n\r\n"
c.send(request.encode())

data = c.recv(4096)
print(data.decode('utf-8', errors='ignore'))
c.close()