"""Streaming HTTP(S) PUT helper for encrypted TG-Persona migration packages."""
import base64
import http.client
import re
import ssl
from urllib.parse import quote, urlsplit

from pathlib import Path

_REMOTE_NAME = re.compile(r"[A-Za-z0-9._-]{1,120}\Z")


def collection_url(value):
    value = str(value or "").strip()
    if not value or len(value) > 2048 or re.search(r"[\x00-\x20\x7f]", value):
        raise ValueError("WebDAV 地址无效")
    try:
        parsed = urlsplit(value)
        port, hostname = parsed.port, parsed.hostname
    except ValueError:
        raise ValueError("WebDAV 地址无效") from None
    if (parsed.scheme not in ("http", "https") or not parsed.netloc or not hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("WebDAV 地址须为不含账号、查询参数或片段的 HTTP(S) 目录地址")
    return parsed.scheme, hostname, port, parsed.netloc, parsed.path.rstrip("/")


def upload(url, username, password, package_path, remote_name):
    scheme, hostname, port, authority, directory = collection_url(url)
    remote_name = str(remote_name or "")
    if remote_name in (".", "..") or not _REMOTE_NAME.fullmatch(remote_name):
        raise ValueError("WebDAV 文件名无效")
    username, password = str(username or ""), str(password or "")
    if bool(username) != bool(password) or ":" in username or any(ord(char) < 32 for char in username + password):
        raise ValueError("WebDAV 用户名和密码必须同时填写且不能含控制字符")

    target = directory + "/" + quote(remote_name, safe="-._~")
    headers = {"Host": authority, "Content-Type": "application/octet-stream",
               "Content-Length": str(Path(package_path).stat().st_size), "Connection": "close"}
    if username:
        token = base64.b64encode((username + ":" + password).encode("utf-8")).decode("ascii")
        headers["Authorization"] = "Basic " + token

    connection = (http.client.HTTPSConnection(hostname, port, timeout=120, context=ssl.create_default_context())
                  if scheme == "https" else http.client.HTTPConnection(hostname, port, timeout=120))
    try:
        with Path(package_path).open("rb") as source:
            connection.request("PUT", target if target.startswith("/") else "/" + target,
                               body=source, headers=headers)
        response = connection.getresponse()
        status = response.status
        response.read(4096)
        if not 200 <= status < 300:
            raise ValueError("WebDAV 上传失败（HTTP %d）" % status)
        return status
    except ValueError:
        raise
    except (OSError, http.client.HTTPException, ssl.SSLError) as error:
        raise ValueError("WebDAV 连接失败（%s）" % type(error).__name__) from None
    finally:
        connection.close()
