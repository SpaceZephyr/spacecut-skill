#!/usr/bin/env python3
"""旁白生成：长稿分段、后端分档（克隆音色、edge-tts、macOS say）、拼接与硬超时。"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import tempfile
import time
from pathlib import Path

import au_model as M

BACKENDS = ("clone", "edge", "say")
ENCODE_ARGS = {
    ".mp3": ["-c:a", "libmp3lame", "-b:a", "192k"],
    ".m4a": ["-c:a", "aac", "-b:a", "192k"],
    ".wav": ["-c:a", "pcm_s16le"],
    ".aiff": ["-c:a", "pcm_s16be"],
    ".aif": ["-c:a", "pcm_s16be"],
    ".flac": ["-c:a", "flac"],
    ".ogg": ["-c:a", "libvorbis", "-q:a", "5"],
}
COPY_SAFE_SUFFIXES = (".mp3", ".wav", ".aiff", ".aif", ".flac")


def split_text(text: str, max_chars: int = 120) -> list[str]:
    """把口播稿按段落和标点切成不超过 max_chars 的片段，避免一句错整条重来。"""

    if max_chars is None or int(max_chars) <= 0:
        raise M.AudioInputError("分段长度必须是大于 0 的整数")
    max_chars = int(max_chars)
    s = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not s:
        return []
    chunks: list[str] = []
    for para in re.split(r"\n+", s):
        para = re.sub(r"[ \t]+", " ", para).strip()
        if not para:
            continue
        sentences = re.findall(r"[^。！？；!?;…]+[。！？；!?;…]*", para) or [para]
        buf = ""
        for sentence in sentences:
            sentence = sentence.strip()
            if not sentence:
                continue
            if len(buf) + len(sentence) <= max_chars:
                buf += sentence
                continue
            if buf:
                chunks.append(buf)
                buf = ""
            if len(sentence) <= max_chars:
                buf = sentence
                continue
            pieces = re.findall(r"[^，、：,:]+[，、：,:]*", sentence) or [sentence]
            for piece in pieces:
                piece = piece.strip()
                if not piece:
                    continue
                while len(piece) > max_chars:
                    if buf:
                        chunks.append(buf)
                        buf = ""
                    chunks.append(piece[:max_chars])
                    piece = piece[max_chars:]
                if not piece:
                    continue
                if len(buf) + len(piece) <= max_chars:
                    buf += piece
                else:
                    if buf:
                        chunks.append(buf)
                    buf = piece
        if buf:
            chunks.append(buf)
    return [c.strip() for c in chunks if c and c.strip()]


def clone_env_name(rules: dict) -> str:
    return str((rules.get("tts") or {}).get("clone_env") or "SPACECUT_AUDIO_TTS_CLONE_CMD")


def clone_template(rules: dict, clone_cmd: str | None = None) -> str:
    if clone_cmd and str(clone_cmd).strip():
        return str(clone_cmd).strip()
    return (os.environ.get(clone_env_name(rules)) or "").strip()


def available_backends(rules: dict, clone_cmd: str | None = None) -> dict:
    return {
        "clone": bool(clone_template(rules, clone_cmd)),
        "edge": shutil.which("uvx") is not None,
        "say": shutil.which("say") is not None,
        "uvx": shutil.which("uvx"),
        "say_bin": shutil.which("say"),
    }


def backend_ext(backend: str, rules: dict) -> str:
    if backend == "edge":
        return ".mp3"
    if backend == "say":
        return ".aiff"
    if backend == "clone":
        return str((rules.get("tts") or {}).get("clone_ext") or ".wav")
    raise M.AudioInputError(f"未知配音后端：{backend}")


def select_candidates(requested: str, rules: dict, clone_cmd: str | None = None) -> list[tuple[str, dict]]:
    req = (requested or "auto").strip()
    if req not in ("auto",) + BACKENDS:
        raise M.AudioInputError(f"未知配音后端「{requested}」，可选：auto、clone、edge、say")
    avail = available_backends(rules, clone_cmd)
    if req == "auto":
        order = []
        if avail["clone"]:
            order.append("clone")
        if avail["edge"]:
            order.append("edge")
        if avail["say"]:
            order.append("say")
        if not order:
            raise M.AudioEnvError(
                "没有可用的配音后端：未配置克隆音色命令，找不到 uvx（edge-tts），也没有 macOS say；"
                "请安装 uv 或换一台有 say 的 Mac"
            )
    else:
        order = [req]
    candidates: list[tuple[str, dict]] = []
    for name in order:
        if name == "clone":
            tpl = clone_template(rules, clone_cmd)
            if not tpl:
                raise M.AudioEnvError(
                    f"未配置克隆音色命令：设置环境变量 {clone_env_name(rules)} 或传 --clone-cmd，"
                    "模板需包含 {out} 和 {text_file}（或 {text}）"
                )
            candidates.append(("clone", {"template": tpl}))
        elif name == "edge":
            if not avail["uvx"]:
                raise M.AudioEnvError(
                    "找不到 uvx：edge-tts 默认通过 uvx 运行；请先安装 uv（或改用 --backend say）"
                )
            candidates.append(("edge", {"uvx": avail["uvx"]}))
        elif name == "say":
            if not avail["say_bin"]:
                raise M.AudioEnvError("找不到 macOS say 命令；请改用 --backend edge 或配置克隆音色")
            candidates.append(("say", {"say_bin": avail["say_bin"]}))
    return candidates


def resolved_voice_rate(backend: str, voice: str | None, rate: str | None, rules: dict) -> tuple[str | None, str | None]:
    cfg = rules.get("tts") or {}
    if backend == "edge":
        return voice or str(cfg.get("default_voice") or "zh-CN-YunxiNeural"), rate or str(cfg.get("rate") or "+8%")
    if backend == "say":
        return voice or str(cfg.get("say_voice") or "Tingting"), rate
    return voice, rate


def build_backend_command(
    backend: str,
    chunk: str,
    out_path: str | Path,
    text_path: str | Path | None,
    *,
    rules: dict,
    voice: str | None = None,
    rate: str | None = None,
    config: dict | None = None,
) -> list[str]:
    cfg = rules.get("tts") or {}
    conf = config or {}
    v, r = resolved_voice_rate(backend, voice, rate, rules)
    if backend == "edge":
        uvx = conf.get("uvx") or shutil.which("uvx")
        if not uvx:
            raise M.AudioEnvError("找不到 uvx，无法调用 edge-tts")
        return [
            str(uvx),
            "edge-tts",
            "--voice",
            str(v),
            f"--rate={r}",
            "--text",
            chunk,
            "--write-media",
            str(out_path),
        ]
    if backend == "say":
        say_bin = conf.get("say_bin") or shutil.which("say")
        if not say_bin:
            raise M.AudioEnvError("找不到 macOS say 命令")
        return [str(say_bin), "-v", str(v), "-o", str(out_path), chunk]
    if backend == "clone":
        tpl = str(conf.get("template") or "").strip()
        if not tpl:
            raise M.AudioEnvError("克隆音色命令模板为空")
        if "{out}" not in tpl:
            raise M.AudioInputError("克隆音色命令模板缺少 {out} 占位符")
        if "{text_file}" not in tpl and "{text}" not in tpl:
            raise M.AudioInputError("克隆音色命令模板需要 {text_file} 或 {text} 占位符")
        try:
            tokens = shlex.split(tpl)
        except ValueError as exc:
            raise M.AudioInputError(f"克隆音色命令模板无法解析：{exc}") from exc
        out: list[str] = []
        for tok in tokens:
            val = tok
            val = val.replace("{out}", str(out_path))
            val = val.replace("{text_file}", str(text_path) if text_path else "")
            val = val.replace("{text}", chunk)
            val = val.replace("{voice}", str(voice or ""))
            val = val.replace("{rate}", str(rate or ""))
            out.append(val)
        return out
    raise M.AudioInputError(f"未知配音后端：{backend}")


def run_backend_chunk(
    backend: str,
    chunk: str,
    out_path: str | Path,
    text_path: str | Path | None,
    *,
    rules: dict,
    voice: str | None,
    rate: str | None,
    config: dict,
    timeout: float,
) -> dict:
    if backend == "clone":
        if text_path is None:
            raise M.AudioInputError("克隆音色后端缺少文本文件路径")
        Path(text_path).write_text(chunk, encoding="utf-8")
    cmd = build_backend_command(
        backend, chunk, out_path, text_path, rules=rules, voice=voice, rate=rate, config=config
    )
    res = M.run_with_timeout(cmd, timeout)
    if res["returncode"] != 0:
        raise M.AudioEnvError(f"{backend} 生成失败（退出码 {res['returncode']}）：{M.tail_text(res['stderr'])}")
    p = Path(out_path)
    if not p.exists() or p.stat().st_size <= 0:
        raise M.AudioEnvError(f"{backend} 没有生成有效的音频文件：{p}")
    return {"elapsed": res["elapsed"]}


def _concat_line(path: Path) -> str:
    s = str(path.resolve()).replace("'", "'\\''")
    return f"file '{s}'"


def assemble_chunks(chunks: list[Path], out_path: Path, *, timeout: float, rules: dict) -> dict:
    if not chunks:
        raise M.AudioEnvError("没有可拼接的分段音频")
    for p in chunks:
        if not p.exists() or p.stat().st_size <= 0:
            raise M.AudioEnvError(f"分段音频缺失或为空：{p}")
    out_suffix = out_path.suffix.lower()
    if len(chunks) == 1 and chunks[0].suffix.lower() == out_suffix:
        M.atomic_copy_file(chunks[0], out_path)
        return {"method": "copy_single", "concat": False}

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise M.AudioEnvError(
            "多段拼接或格式转换需要 ffmpeg：请安装 ffmpeg，或只生成一段并让输出扩展名与后端一致"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    list_path = chunks[0].parent / "concat-list.txt"
    list_path.write_text("\n".join(_concat_line(p) for p in chunks) + "\n", encoding="utf-8")

    same_suffix = all(p.suffix.lower() == out_suffix for p in chunks)
    if same_suffix and out_suffix in COPY_SAFE_SUFFIXES:
        codec_args = ["-c:a", "copy"]
    else:
        codec_args = ENCODE_ARGS.get(out_suffix)
        if codec_args is None:
            raise M.AudioInputError(f"输出音频扩展名不支持：{out_suffix}")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{out_path.stem}.tts-", suffix=out_suffix, dir=str(out_path.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_path),
            *codec_args,
            str(tmp),
        ]
        res = M.run_with_timeout(cmd, timeout)
        if res["returncode"] != 0:
            raise M.AudioEnvError(f"音频拼接失败：{M.tail_text(res['stderr'])}")
        if not tmp.exists() or tmp.stat().st_size <= 0:
            raise M.AudioEnvError("音频拼接没有产生有效的输出文件")
        os.replace(tmp, out_path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return {"method": "ffmpeg_concat" if len(chunks) > 1 else "ffmpeg_convert", "concat": len(chunks) > 1}


def _probe_duration(path: Path, timeout: float = 10.0) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        res = M.run_with_timeout(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            timeout,
        )
    except M.AudioEnvError:
        return None
    if res["returncode"] != 0:
        return None
    try:
        return round(float(res["stdout"].strip()), 3)
    except ValueError:
        return None


def _dedup(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        s = str(item)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def synthesize(
    text: str,
    out_path: str | Path,
    *,
    rules: dict,
    data_dir: str | Path,
    backend: str = "auto",
    voice: str | None = None,
    rate: str | None = None,
    timeout: float | None = None,
    max_chars: int | None = None,
    clone_cmd: str | None = None,
    overwrite: bool = False,
) -> dict:
    started = time.monotonic()
    cfg = rules.get("tts") or {}
    out = Path(out_path).expanduser()
    allowed_exts = [str(e).lower() for e in (cfg.get("output_exts") or list(ENCODE_ARGS.keys()))]
    out_suffix = out.suffix.lower()
    if out_suffix not in allowed_exts:
        raise M.AudioInputError(f"输出音频扩展名不支持：{out.suffix or '（空）'}；支持：{'、'.join(allowed_exts)}")
    if out.exists() and out.is_dir():
        raise M.AudioInputError(f"输出路径是目录：{out}")
    if out.exists() and not overwrite:
        raise M.AudioInputError(f"输出文件已存在：{out}；请换一个 --out，或确认后加 --overwrite")
    if not (text or "").strip():
        raise M.AudioInputError("文本为空，无法生成旁白")
    chars = int(max_chars if max_chars is not None else cfg.get("chunk_chars", 120))
    chunks = split_text(text, chars)
    if not chunks:
        raise M.AudioInputError("文本为空或没有可读文字")
    per_timeout = float(timeout if timeout is not None else cfg.get("timeout", 120.0))
    if per_timeout <= 0:
        raise M.AudioInputError("--timeout 必须是大于 0 的秒数")
    concat_timeout = float(cfg.get("concat_timeout", 60.0))

    candidates = select_candidates(backend, rules, clone_cmd)
    tmp_root = Path(data_dir).expanduser().resolve() / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="tts-", dir=str(tmp_root)))
    warnings: list[str] = []
    errors: list[str] = []
    try:
        for name, config in candidates:
            ext = backend_ext(name, rules)
            chunk_files: list[Path] = []
            try:
                for i, chunk in enumerate(chunks):
                    out_chunk = workdir / f"{name}-{i:03d}{ext}"
                    text_path = workdir / f"{name}-{i:03d}.txt" if name == "clone" else None
                    run_backend_chunk(
                        name,
                        chunk,
                        out_chunk,
                        text_path,
                        rules=rules,
                        voice=voice,
                        rate=rate,
                        config=config,
                        timeout=per_timeout,
                    )
                    chunk_files.append(out_chunk)
                assembled = assemble_chunks(chunk_files, out, timeout=concat_timeout, rules=rules)
                used_voice, used_rate = resolved_voice_rate(name, voice, rate, rules)
                duration = _probe_duration(out, timeout=10.0)
                return {
                    "mode": "tts",
                    "out": str(out.resolve()),
                    "backend": name,
                    "backend_requested": backend,
                    "voice": used_voice,
                    "rate": used_rate,
                    "chunks": len(chunks),
                    "chunk_chars": chars,
                    "text_chars": len(text.strip()),
                    "duration": duration,
                    "assemble": assembled["method"],
                    "timeout_per_chunk": per_timeout,
                    "warnings": _dedup(warnings),
                    "errors": _dedup(errors),
                    "elapsed": round(time.monotonic() - started, 2),
                }
            except (M.AudioEnvError, M.AudioInputError) as exc:
                errors.append(f"{name}：{exc}")
                if backend != "auto" or len(candidates) == 1:
                    if isinstance(exc, M.AudioInputError):
                        raise
                    raise M.AudioEnvError(f"配音后端 {name} 失败：{exc}") from exc
                warnings.append(f"配音后端 {name} 失败，尝试下一档：{exc}")
                continue
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    raise M.AudioEnvError("所有配音后端都失败：" + "；".join(errors))
