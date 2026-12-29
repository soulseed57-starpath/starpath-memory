"""Short-lived Windows loopback BGE worker. No remote fallback or proxy support."""
import ctypes
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import time

_ROOT = Path(__file__).resolve().parents[1]
_SERVER = _ROOT / ".tools/llama.cpp/llama-server.exe"
_MODEL = _ROOT / "models/bge-small-zh-v1.5-f16.gguf"
_HOST = "127.0.0.1"


def _owned(pid, port, peer=0):
    """Check the Windows IPv4 owner table before connecting and again before sending."""
    size = ctypes.c_ulong(65536)
    while True:
        buf = ctypes.create_string_buffer(size.value)
        status = ctypes.windll.iphlpapi.GetExtendedTcpTable(
            buf, ctypes.byref(size), False, socket.AF_INET, 5, 0)
        if status != 122:  # ERROR_INSUFFICIENT_BUFFER
            break
    if status:
        raise ctypes.WinError(status)
    count, = struct.unpack_from("<I", buf)
    loopback = socket.inet_aton(_HOST)
    for i in range(count):
        state, addr, local, remote, other, owner = struct.unpack_from("<I4sI4sII", buf, 4 + 24*i)
        if owner != pid or addr != loopback or socket.ntohs(local & 65535) != port:
            continue
        if not peer and state == 2:  # LISTEN
            return True
        if peer and state == 5 and remote == loopback and socket.ntohs(other & 65535) == peer:
            return True
    return False


def _request(proc, port, token, batch=None):
    if proc.poll() is not None or not _owned(proc.pid, port):
        raise RuntimeError("本地向量进程未持有监听端口")
    conn = http.client.HTTPConnection(_HOST, port, timeout=60 if batch else 3)
    try:
        conn.connect()
        if not _owned(proc.pid, port, conn.sock.getsockname()[1]):
            raise RuntimeError("无法验证本地向量连接归属")
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        if batch:
            body = json.dumps({"input":batch}, ensure_ascii=False).encode()
            conn.request("POST", "/v1/embeddings", body, headers)
        else:
            conn.request("GET", "/health", headers=headers)
        response = conn.getresponse()
        if not batch and response.status == 503:
            return False
        if response.status != 200:
            raise RuntimeError(f"本地向量服务错误 HTTP {response.status}")
        return json.loads(response.read())["data"] if batch else True
    finally:
        conn.close()


def _normalize(values):
    norm = math.hypot(*values)
    if not norm or not math.isfinite(norm):
        raise ValueError("本地模型返回无效向量")
    return [v / norm for v in values]


def embed(texts: list[str]) -> list[list[float]]:
    """Encode short texts in input order, raising on incomplete or invalid results."""
    if not isinstance(texts, list) or any(not isinstance(t,str) or not t.strip() for t in texts):
        raise ValueError("请提供非空短文本列表")
    if not texts:
        return []
    for path in (_SERVER, _MODEL):
        if not path.is_file():
            raise FileNotFoundError(path)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((_HOST, 0))
        port = sock.getsockname()[1]
    token = secrets.token_hex(32)
    env = {k:v for k,v in os.environ.items() if k.upper() in
           {"SYSTEMROOT","WINDIR","TEMP","TMP","PATH","USERPROFILE","LOCALAPPDATA"}}
    env["LLAMA_API_KEY"] = token
    args = [str(_SERVER), "-m", str(_MODEL), "--offline", "--host", _HOST, "--port", str(port),
            "--no-webui", "--embedding", "--pooling", "cls", "--device", "none", "-ngl", "0",
            "-np", "1", "-c", "512", "-b", "512", "-ub", "512", "-t", "4", "--log-disable"]
    proc = subprocess.Popen(args, cwd=_SERVER.parent, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"本地向量进程启动失败 ({proc.returncode})")
            if _owned(proc.pid, port) and _request(proc, port, token):
                break
            time.sleep(0.1)
        else:
            raise TimeoutError("本地向量进程启动超时")
        result = []
        for start in range(0, len(texts), 16):
            batch = texts[start:start+16]
            rows = sorted(_request(proc, port, token, batch), key=lambda r: r["index"])
            if [r["index"] for r in rows] != list(range(len(batch))):
                raise ValueError("本地向量结果不完整")
            for row in rows:
                vector = _normalize(row["embedding"])
                if result and len(vector) != len(result[0]):
                    raise ValueError("向量维度不一致")
                result.append(vector)
        return result
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait()
