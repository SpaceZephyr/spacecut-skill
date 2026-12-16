#!/usr/bin/env python3
"""SpaceCut 工程对接：写回 project.json、备份、原子写、最小 MCP stdio 客户端。"""

from __future__ import annotations

import hashlib
import json
import os
import select
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from sub_segment import Cue

DEFAULT_SPACECUT_BIN = "/Applications/SpaceCut.app/Contents/MacOS/SpaceCut"


class SpaceCutError(Exception):
    """工程或 SpaceCut 对接错误。"""


class AppRunningError(SpaceCutError):
    """SpaceCut App 可能正在写 project.json。"""


def spacecut_root(root: str | Path | None = None) -> Path:
    if root:
        return Path(root).expanduser()
    env = os.environ.get("SPACECUT_ROOT")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Movies" / "SpaceCut"


def find_spacecut_bin(explicit: str | Path | None = None) -> str | None:
    if explicit:
        p = Path(explicit).expanduser()
        return str(p) if p.exists() else None
    env = os.environ.get("SPACECUT_BIN")
    if env:
        p = Path(env).expanduser()
        if p.exists():
            return str(p)
    p = Path(DEFAULT_SPACECUT_BIN)
    if p.exists():
        return str(p)
    found = shutil.which("SpaceCut")
    return found


def resolve_project(project_arg: str | Path | None = None, root: str | Path | None = None) -> Path:
    """定位工程目录：显式路径、~/Movies/SpaceCut 下的文件夹名，或最近一条。"""

    base = spacecut_root(root)
    if project_arg:
        raw = str(project_arg)
        p = Path(raw).expanduser()
        candidates = [p, base / raw, base / (raw + ".srproj")]
        for cand in candidates:
            if cand.exists():
                if cand.is_file():
                    if cand.name == "project.json":
                        return cand.parent.resolve()
                    raise SpaceCutError(f"工程路径是文件，不是目录：{cand}")
                if (cand / "project.json").exists() or cand.suffix == ".srproj":
                    return cand.resolve()
        raise SpaceCutError(f"找不到工程：{project_arg}")
    raise SpaceCutError("必须明确指定工程目录，不默认选第一个；可先用 --list-projects 查看候选工程")


def project_json_path(project_dir: str | Path) -> Path:
    return Path(project_dir).expanduser().resolve() / "project.json"


def load_project_json(project_dir: str | Path) -> dict:
    pdir = Path(project_dir).expanduser().resolve()
    if not pdir.exists() or not pdir.is_dir():
        raise SpaceCutError(f"工程目录不存在：{pdir}")
    pj = pdir / "project.json"
    if not pj.exists():
        raise SpaceCutError(f"工程缺少 project.json：{pdir}")
    try:
        raw = pj.read_text(encoding="utf-8-sig")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        raise SpaceCutError(f"project.json 无法解析：{pj}（{exc}）") from exc
    if not isinstance(data, dict):
        raise SpaceCutError(f"project.json 顶层不是对象：{pj}")
    return data


def load_analysis_json(project_dir: str | Path) -> dict | None:
    pdir = Path(project_dir).expanduser().resolve()
    ap = pdir / "autocut" / "analysis.json"
    if not ap.exists():
        return None
    try:
        data = json.loads(ap.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SpaceCutError(f"analysis.json 无法解析：{ap}（{exc}）") from exc
    return data if isinstance(data, dict) else None


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    existing_mode = None
    if target.exists():
        try:
            existing_mode = target.stat().st_mode & 0o777
        except OSError:
            existing_mode = None
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.tmp-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp_name, existing_mode if existing_mode is not None else 0o644)
        except OSError:
            pass
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def atomic_write_json(path: str | Path, data: dict) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write_bytes(path, text.encode("utf-8"))


def backup_file_with_timestamp(path: str | Path) -> Path:
    """在目标文件同目录备份，文件名带时间戳，重复时追加序号。"""

    target = Path(path)
    if not target.exists() or target.is_dir():
        raise SpaceCutError(f"找不到要备份的文件：{target}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = target.with_name(f"{target.name}.bak-{stamp}")
    n = 2
    while candidate.exists():
        candidate = target.with_name(f"{target.name}.bak-{stamp}-{n}")
        n += 1
    try:
        raw = target.read_bytes()
    except OSError as exc:
        raise SpaceCutError(f"无法读取文件进行备份：{target}（{exc}）") from exc
    atomic_write_bytes(candidate, raw)
    return candidate


def backup_project_json(project_dir: str | Path) -> Path:
    """在工程目录里备份 project.json，文件名带时间戳，重复时追加序号。"""

    pdir = Path(project_dir).expanduser().resolve()
    pj = pdir / "project.json"
    if not pj.exists():
        raise SpaceCutError(f"找不到 project.json，无法备份：{pj}")
    return backup_file_with_timestamp(pj)


def is_spacecut_running() -> bool:
    """检测 SpaceCut App 是否在运行，避免和 App 同时写 project.json。"""

    pgrep = shutil.which("pgrep")
    if not pgrep:
        return False
    try:
        res = subprocess.run([pgrep, "-x", "SpaceCut"], capture_output=True, timeout=3)
        return res.returncode == 0
    except Exception:
        return False


def make_cue_id(start: float, end: float, text: str) -> str:
    """由文本和时间稳定生成 8 位十六进制 id。"""

    key = f"{round(float(start), 3):.3f}|{round(float(end), 3):.3f}|{text}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:8].upper()


def build_project_cues(cues: Sequence[Cue]) -> list[dict]:
    out: list[dict] = []
    for cue in cues:
        start = round(float(cue.start), 3)
        end = round(float(cue.end), 3)
        text = str(cue.text)
        out.append(
            {
                "id": make_cue_id(start, end, text),
                "start": start,
                "end": end,
                "text": text,
            }
        )
    return out


def _subtitles_section(data: dict) -> dict:
    subs = data.get("subtitles")
    if not isinstance(subs, dict):
        raise SpaceCutError("project.json 缺少 subtitles 对象")
    if not isinstance(subs.get("cues", []), list):
        raise SpaceCutError("project.json 的 subtitles.cues 不是数组")
    return subs


def _project_cues_match(data: dict, new_cues: Sequence[dict], *, compare_ids: bool = True) -> bool:
    subs = _subtitles_section(data)
    if subs.get("fromWords") is not False:
        return False
    old = subs.get("cues") or []
    if len(old) != len(new_cues):
        return False
    for o, n in zip(old, new_cues):
        if not isinstance(o, dict):
            return False
        try:
            if abs(float(o.get("start", -1.0)) - n["start"]) > 1e-6:
                return False
            if abs(float(o.get("end", -1.0)) - n["end"]) > 1e-6:
                return False
        except (TypeError, ValueError):
            return False
        if str(o.get("text", "")) != n["text"]:
            return False
        if compare_ids and str(o.get("id", "")) != n["id"]:
            return False
    return True


@dataclass
class WriteResult:
    changed: bool
    mode: str
    backup: str | None
    message: str
    cues_count: int = 0
    response: str = ""


def write_cues_direct(
    project_dir: str | Path,
    cues: Sequence[Cue],
    *,
    check_running: bool = True,
    force: bool = False,
    project_data: dict | None = None,
) -> WriteResult:
    """写回 project.json 的 subtitles.cues：先备份、原子写、幂等。"""

    pdir = Path(project_dir).expanduser().resolve()
    pj = pdir / "project.json"
    data = project_data if isinstance(project_data, dict) else load_project_json(pdir)
    subs = _subtitles_section(data)
    new_cues = build_project_cues(cues)
    if _project_cues_match(data, new_cues):
        return WriteResult(
            changed=False,
            mode="json",
            backup=None,
            message="工程字幕与生成结果一致，无需写回",
            cues_count=len(new_cues),
        )
    if check_running and not force and is_spacecut_running():
        raise AppRunningError(
            "检测到 SpaceCut 正在运行，请先退出 App 再写回；或改用 --via mcp；"
            "确认风险后可加 --force 直接写 project.json"
        )
    backup = backup_project_json(pdir)
    subs["cues"] = new_cues
    subs["fromWords"] = False
    atomic_write_json(pj, data)
    return WriteResult(
        changed=True,
        mode="json",
        backup=str(backup),
        message=f"已写回 {len(new_cues)} 条字幕到 {pj}",
        cues_count=len(new_cues),
    )


# ---------------------------------------------------------------------------
# 最小 stdio JSON-RPC 客户端
# ---------------------------------------------------------------------------


class McpClient:
    """SpaceCut --mcp 的最小客户端：initialize、tools/list、tools/call。"""

    def __init__(self, bin_path: str | Path | None = None, timeout: float = 10.0):
        self.bin_path = str(bin_path) if bin_path else find_spacecut_bin()
        self.timeout = timeout
        self.proc: subprocess.Popen | None = None
        self.buf = b""
        self._next_id = 0

    def __enter__(self) -> "McpClient":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def start(self) -> None:
        if not self.bin_path or not Path(self.bin_path).exists():
            raise SpaceCutError("找不到 SpaceCut 可执行文件，无法连接 MCP")
        try:
            self.proc = subprocess.Popen(
                [self.bin_path, "--mcp"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            raise SpaceCutError(f"无法启动 SpaceCut MCP：{exc}") from exc
        self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "spacecut-subtitle", "version": "1.0"},
            },
            timeout=self.timeout,
        )
        self._notify("notifications/initialized", {})

    def _write(self, obj: dict) -> None:
        if not self.proc or not self.proc.stdin:
            raise SpaceCutError("MCP 进程未启动")
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise SpaceCutError(f"MCP 写入失败：{exc}") from exc

    def _notify(self, method: str, params: dict) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _read_message(self, deadline: float) -> dict:
        if not self.proc or not self.proc.stdout:
            raise SpaceCutError("MCP 进程未启动")
        fd = self.proc.stdout.fileno()
        while True:
            if b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    return json.loads(line.decode("utf-8", "replace"))
                except json.JSONDecodeError:
                    continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("MCP 请求超时")
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                raise TimeoutError("MCP 请求超时")
            chunk = os.read(fd, 65536)
            if not chunk:
                raise SpaceCutError("MCP 服务已关闭输出")
            self.buf += chunk

    def _request(self, method: str, params: dict, timeout: float | None = None) -> dict:
        self._next_id += 1
        rid = self._next_id
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        deadline = time.monotonic() + float(timeout if timeout is not None else self.timeout)
        while True:
            try:
                msg = self._read_message(deadline)
            except TimeoutError as exc:
                raise SpaceCutError(f"MCP {method} 超时（{timeout} 秒）") from exc
            if isinstance(msg, dict) and msg.get("id") == rid:
                if "error" in msg:
                    err = msg.get("error") or {}
                    raise SpaceCutError(f"MCP {method} 返回错误：{err.get('message') or err}")
                result = msg.get("result")
                return result if isinstance(result, dict) else {}

    def list_tools(self, timeout: float | None = None) -> list[dict]:
        result = self._request("tools/list", {}, timeout=timeout)
        tools = result.get("tools")
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict, timeout: float | None = None) -> str:
        result = self._request(
            "tools/call", {"name": name, "arguments": arguments}, timeout=timeout
        )
        content = result.get("content") or []
        texts: list[str] = []
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    texts.append(str(item.get("text", "")))
        text = "\n".join(texts)
        if result.get("isError"):
            raise SpaceCutError(text or f"MCP 工具 {name} 返回错误")
        return text

    def close(self) -> None:
        proc = self.proc
        self.proc = None
        if not proc:
            return
        try:
            if proc.poll() is None:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except (ProcessLookupError, PermissionError, OSError):
                        proc.kill()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass


def mcp_probe(bin_path: str | Path | None = None, timeout: float = 8.0) -> dict:
    """探测 SpaceCut MCP 是否可用，返回工具列表。"""

    started = time.monotonic()
    try:
        with McpClient(bin_path, timeout=timeout) as client:
            tools = client.list_tools(timeout=timeout)
        names = [str(t.get("name", "")) for t in tools if isinstance(t, dict)]
        needed = ["transcribe", "get_subtitles", "fix_subtitles", "set_subtitles", "set_subtitle_style", "get_project"]
        missing = [n for n in needed if n not in names]
        return {
            "ok": True,
            "tools": names,
            "missing": missing,
            "elapsed": round(time.monotonic() - started, 2),
        }
    except Exception as exc:
        return {
            "ok": False,
            "tools": [],
            "missing": [],
            "error": str(exc),
            "elapsed": round(time.monotonic() - started, 2),
        }


def write_cues_via_mcp(
    project_dir: str | Path,
    cues: Sequence[Cue],
    *,
    bin_path: str | Path | None = None,
    timeout: float = 60.0,
    project_data: dict | None = None,
) -> WriteResult:
    """通过 SpaceCut MCP 的 set_subtitles 写回，写前同样备份并保持幂等。"""

    pdir = Path(project_dir).expanduser().resolve()
    data = project_data if isinstance(project_data, dict) else load_project_json(pdir)
    new_cues = build_project_cues(cues)
    if _project_cues_match(data, new_cues, compare_ids=False):
        return WriteResult(
            changed=False,
            mode="mcp",
            backup=None,
            message="工程字幕与生成结果一致，无需写回",
            cues_count=len(new_cues),
        )
    backup = backup_project_json(pdir)
    args = {
        "project": str(pdir),
        "cues": [
            {
                "src_start": round(float(c.start), 3),
                "src_end": round(float(c.end), 3),
                "text": str(c.text),
            }
            for c in cues
        ],
    }
    with McpClient(bin_path, timeout=min(10.0, timeout)) as client:
        response = client.call_tool("set_subtitles", args, timeout=timeout)
    return WriteResult(
        changed=True,
        mode="mcp",
        backup=str(backup),
        message=f"已通过 MCP set_subtitles 写回 {len(cues)} 条字幕",
        cues_count=len(cues),
        response=response,
    )


def transcribe_via_mcp(
    project_dir: str | Path,
    *,
    bin_path: str | Path | None = None,
    timeout: float = 60.0,
) -> dict:
    """通过 MCP transcribe 触发 SpaceCut 本地转写，返回工具文本。"""

    pdir = Path(project_dir).expanduser().resolve()
    try:
        with McpClient(bin_path, timeout=min(10.0, timeout)) as client:
            text = client.call_tool("transcribe", {"project": str(pdir)}, timeout=timeout)
        return {"ok": True, "text": text, "message": "MCP transcribe 完成"}
    except Exception as exc:
        return {"ok": False, "text": "", "message": str(exc)}
