"""Convert X GIF clips (MP4/WebM) to animated GIFs with ffmpeg."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path


class GifConversionError(Exception):
    """ffmpeg is missing or conversion failed."""


def find_ffmpeg(configured: str = "") -> str | None:
    """Resolve an ffmpeg executable from config, PATH, or imageio-ffmpeg."""
    configured = str(configured or "").strip()
    if configured:
        path = Path(configured).expanduser()
        if path.is_file():
            return str(path)
        resolved = shutil.which(configured)
        if resolved:
            return resolved
    for name in ("ffmpeg", "ffmpeg.exe"):
        resolved = shutil.which(name)
        if resolved:
            return resolved
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


async def extract_first_frame(
    source_path: str,
    output_path: str,
    *,
    width: int = 640,
    ffmpeg_path: str = "",
) -> str:
    """Extract the first video frame as a JPEG thumbnail (for multi-GIF)."""
    executable = find_ffmpeg(ffmpeg_path)
    if not executable:
        raise GifConversionError(
            "未找到 ffmpeg；安装 imageio-ffmpeg 或配置 gif_ffmpeg_path"
        )
    width = max(2, int(width))
    width -= width % 2
    command = [
        executable,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        "0",
        "-i",
        source_path,
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:-1",
        output_path,
    ]
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    if process.returncode != 0:
        message = stderr.decode("utf-8", "replace").strip()[:300]
        raise GifConversionError(f"首帧提取失败：{message or process.returncode}")
    output = Path(output_path)
    if not output.is_file() or output.stat().st_size == 0:
        raise GifConversionError("ffmpeg 没有生成有效的首帧")
    return str(output)


async def convert_to_gif(
    source_path: str,
    output_path: str,
    *,
    width: int = 640,
    fps: int = 15,
    max_seconds: int = 10,
    ffmpeg_path: str = "",
) -> str:
    executable = find_ffmpeg(ffmpeg_path)
    if not executable:
        raise GifConversionError(
            "未找到 ffmpeg；安装 imageio-ffmpeg 或配置 gif_ffmpeg_path"
        )
    width = max(2, int(width))
    width -= width % 2
    fps = max(1, min(30, int(fps)))
    max_seconds = max(0, int(max_seconds))
    filter_complex = (
        f"fps={fps},scale={width}:-1:flags=lanczos,"
        "split[s0][s1];[s0]palettegen=max_colors=128[p];"
        "[s1][p]paletteuse=dither=bayer:bayer_scale=3"
    )
    command = [executable, "-y", "-hide_banner", "-loglevel", "error"]
    if max_seconds:
        command += ["-t", str(max_seconds)]
    command += [
        "-i",
        source_path,
        "-vf",
        filter_complex,
        "-an",
        "-loop",
        "0",
        output_path,
    ]
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await process.communicate()
    if process.returncode != 0:
        message = stderr.decode("utf-8", "replace").strip()[:300]
        raise GifConversionError(f"ffmpeg 转换失败：{message or process.returncode}")
    output = Path(output_path)
    if not output.is_file() or output.stat().st_size == 0:
        raise GifConversionError("ffmpeg 没有生成有效的 GIF")
    return str(output)
