import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { COVER_RATIOS } from './constants.mjs';
import { ArgError } from './errors.mjs';
import { isReadableFile } from './fs-utils.mjs';
import { MAX_RATIO_DEVIATION, parseImageSize, ratioDeviation } from './image.mjs';

function listMp4Fallback(dirs, name) {
  const matches = [];
  for (const dir of dirs) {
    if (!fs.existsSync(dir)) continue;
    let entries = [];
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      continue;
    }
    for (const entry of entries) {
      if (entry.isFile() && entry.name.toLowerCase().endsWith('.mp4')) {
        if (entry.name === `${name}.mp4` || entry.name.startsWith(`${name}-`)) {
          const full = path.join(dir, entry.name);
          try {
            matches.push({ path: full, mtimeMs: fs.statSync(full).mtimeMs });
          } catch {
            // 忽略无法读取的文件
          }
        }
      }
      if (entry.isDirectory() && (entry.name === name || entry.name.startsWith(`${name}-`))) {
        const subdir = path.join(dir, entry.name);
        let files = [];
        try {
          files = fs.readdirSync(subdir, { withFileTypes: true });
        } catch {
          continue;
        }
        for (const file of files) {
          if (file.isFile() && file.name.toLowerCase().endsWith('.mp4')) {
            if (file.name === `${name}.mp4` || file.name.startsWith(`${name}-`)) {
              const full = path.join(subdir, file.name);
              try {
                matches.push({ path: full, mtimeMs: fs.statSync(full).mtimeMs });
              } catch {
                // 忽略无法读取的文件
              }
            }
          }
        }
      }
    }
  }
  matches.sort((a, b) => b.mtimeMs - a.mtimeMs);
  return matches.map((item) => item.path);
}

export function resolveProject(projectPath, options = {}) {
  const homeDir = options.homeDir || os.homedir();
  const projectDir = path.resolve(projectPath);
  let stat;
  try {
    stat = fs.statSync(projectDir);
  } catch {
    throw new ArgError(`--project 指向的工程目录不存在：${projectDir}`, 'project_not_found');
  }
  if (!stat.isDirectory()) {
    throw new ArgError(`--project 不是目录：${projectDir}`, 'project_not_directory');
  }
  if (!fs.existsSync(path.join(projectDir, 'project.json'))) {
    throw new ArgError(`--project 目录缺少 project.json：${projectDir}`, 'project_json_missing');
  }

  let name = path.basename(projectDir);
  if (name.toLowerCase().endsWith('.srproj')) {
    name = name.slice(0, -'.srproj'.length);
  }

  const outputDirs = [
    path.join(homeDir, 'Documents', 'SpaceCut'),
    path.join(projectDir, 'exports'),
  ];

  const videoCandidates = [];
  for (const dir of outputDirs) {
    videoCandidates.push(path.join(dir, name, `${name}.mp4`));
    videoCandidates.push(path.join(dir, `${name}.mp4`));
  }
  let video = videoCandidates.find((candidate) => isReadableFile(candidate)) || null;
  if (!video) {
    const fallback = listMp4Fallback(outputDirs, name);
    if (fallback.length > 0) video = fallback[0];
  }

  const coverCandidates = [];
  for (const dir of outputDirs) {
    coverCandidates.push(path.join(dir, `${name}-封面.jpg`));
    coverCandidates.push(path.join(dir, name, `${name}-封面.jpg`));
  }
  const cover = coverCandidates.find((candidate) => isReadableFile(candidate)) || null;

  return {
    projectDir,
    name,
    outputDirs,
    searchedVideos: videoCandidates,
    searchedCovers: coverCandidates,
    video,
    cover,
  };
}

function pickCoverRatioForFile(coverPath) {
  let buffer;
  try {
    buffer = fs.readFileSync(coverPath);
  } catch {
    return null;
  }
  const dims = parseImageSize(buffer);
  if (!dims) return null;
  for (const ratio of COVER_RATIOS) {
    const deviation = ratioDeviation(dims.width, dims.height, ratio);
    if (deviation !== null && deviation <= MAX_RATIO_DEVIATION) {
      return { ratio, dims, deviation };
    }
  }
  return { ratio: null, dims, deviation: null };
}

export function applyProjectToDraft(draft, project) {
  if (!draft || typeof draft !== 'object' || Array.isArray(draft)) {
    return draft;
  }
  const out = structuredClone(draft);

  if (
    out.video === undefined ||
    out.video === null ||
    out.video === '' ||
    out.video === '@project'
  ) {
    if (!project.video) {
      throw new ArgError(
        `未能定位工程成片，已查找：${project.searchedVideos.join('、')}`,
        'project_video_not_found',
      );
    }
    out.video = project.video;
  }

  if (out.covers && typeof out.covers === 'object' && !Array.isArray(out.covers)) {
    for (const [ratio, value] of Object.entries(out.covers)) {
      if (value === '@project-cover') {
        if (!project.cover) {
          throw new ArgError(
            `未能定位工程导出封面，已查找：${project.searchedCovers.join('、')}`,
            'project_cover_not_found',
          );
        }
        out.covers[ratio] = project.cover;
      }
    }
  }

  const coversEmpty =
    out.covers === undefined ||
    out.covers === null ||
    (typeof out.covers === 'object' &&
      !Array.isArray(out.covers) &&
      Object.keys(out.covers).length === 0);
  if (coversEmpty) {
    if (!project.cover) {
      throw new ArgError(
        `未能定位工程导出封面，已查找：${project.searchedCovers.join('、')}`,
        'project_cover_not_found',
      );
    }
    const picked = pickCoverRatioForFile(project.cover);
    if (!picked || !picked.ratio) {
      const dims = picked && picked.dims ? `${picked.dims.width}x${picked.dims.height}` : '无法解析';
      throw new ArgError(
        `工程导出封面 ${project.cover} 的尺寸（${dims}）不符合 3x4、4x3、16x9 任一画幅，请手动提供封面`,
        'project_cover_ratio_mismatch',
      );
    }
    out.covers = { [picked.ratio]: project.cover };
  }

  return out;
}
