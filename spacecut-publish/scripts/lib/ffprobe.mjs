import { execFile } from 'node:child_process';
import fs from 'node:fs';

function runFfprobe(bin, args, timeoutMs) {
  return new Promise((resolve, reject) => {
    execFile(
      bin,
      args,
      { timeout: timeoutMs, maxBuffer: 2 * 1024 * 1024 },
      (error, stdout, stderr) => {
        if (error) {
          if (error.code === 'ENOENT') {
            const notFound = new Error('ffprobe not found');
            notFound.code = 'FFPROBE_NOT_FOUND';
            reject(notFound);
            return;
          }
          const failure = new Error((stderr || error.message || 'ffprobe failed').trim());
          failure.code = 'FFPROBE_FAILED';
          failure.stderr = stderr;
          reject(failure);
          return;
        }
        resolve(stdout);
      },
    );
  });
}

export async function probeVideo(videoPath, options = {}) {
  const bin = options.ffprobePath ?? process.env.SPACECUT_PUBLISH_FFPROBE ?? 'ffprobe';
  const timeoutMs = options.timeoutMs ?? 15000;
  if (bin === null || bin === 'off' || bin === 'none') {
    return {
      mode: 'fallback',
      width: null,
      height: null,
      duration: null,
      note: 'ffprobe 不可用，已降级为只校验文件大小和扩展名',
    };
  }
  if (bin && /[\\/]/.test(bin) && !fs.existsSync(bin)) {
    return {
      mode: 'fallback',
      width: null,
      height: null,
      duration: null,
      note: 'ffprobe 不可用，已降级为只校验文件大小和扩展名',
    };
  }
  const args = [
    '-v',
    'error',
    '-select_streams',
    'v:0',
    '-show_entries',
    'stream=width,height,codec_name,duration:format=duration,format_name',
    '-of',
    'json',
    videoPath,
  ];
  let stdout;
  try {
    stdout = await runFfprobe(bin, args, timeoutMs);
  } catch (error) {
    if (error.code === 'FFPROBE_NOT_FOUND') {
      return {
        mode: 'fallback',
        width: null,
        height: null,
        duration: null,
        note: 'ffprobe 不可用，已降级为只校验文件大小和扩展名',
      };
    }
    throw error;
  }
  let parsed;
  try {
    parsed = JSON.parse(stdout);
  } catch {
    const failure = new Error('无法解析 ffprobe 输出');
    failure.code = 'FFPROBE_PARSE_FAILED';
    throw failure;
  }
  const stream = Array.isArray(parsed.streams) ? parsed.streams[0] : null;
  if (!stream || !stream.width || !stream.height) {
    const failure = new Error('无法从视频读取分辨率');
    failure.code = 'FFPROBE_NO_VIDEO_STREAM';
    throw failure;
  }
  const formatDuration = parsed.format && parsed.format.duration ? Number(parsed.format.duration) : null;
  const streamDuration = stream.duration ? Number(stream.duration) : null;
  const duration = Number.isFinite(formatDuration)
    ? formatDuration
    : Number.isFinite(streamDuration)
      ? streamDuration
      : null;
  return {
    mode: 'ffprobe',
    width: Number(stream.width),
    height: Number(stream.height),
    duration,
    codec: stream.codec_name || null,
    container: parsed.format ? parsed.format.format_name || null : null,
    note: '已通过 ffprobe 读取视频时长和分辨率',
  };
}
