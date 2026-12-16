import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

export const SKILL_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const CLI_PATH = path.join(SKILL_DIR, 'scripts', 'publisher.mjs');

export const PLATFORM_IDS = ['xiaohongshu', 'douyin', 'bilibili', 'wechat-channels'];

export const TINY_MP4_BASE64 =
  'AAAAIGZ0eXBpc29tAAACAGlzb21pc28yYXZjMW1wNDEAAAMXbW9vdgAAAGxtdmhkAAAAAAAAAAAAAAAAAAAD6AAAA+gAAQAAAQAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAgAAAkF0cmFrAAAAXHRraGQAAAADAAAAAAAAAAAAAAABAAAAAAAAA+gAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAJAAAADAAAAAAAAkZWR0cwAAABxlbHN0AAAAAAAAAAEAAAPoAAAAAAABAAAAAAG5bWRpYQAAACBtZGhkAAAAAAAAAAAAAAAAAABAAAAAQABVxAAAAAAALWhkbHIAAAAAAAAAAHZpZGUAAAAAAAAAAAAAAABWaWRlb0hhbmRsZXIAAAABZG1pbmYAAAAUdm1oZAAAAAEAAAAAAAAAAAAAACRkaW5mAAAAHGRyZWYAAAAAAAAAAQAAAAx1cmwgAAAAAQAAASRzdGJsAAAAwHN0c2QAAAAAAAAAAQAAALBhdmMxAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAJAAwABIAAAASAAAAAAAAAABFUxhdmM2Mi4yOC4xMDAgbGlieDI2NAAAAAAAAAAAAAAAGP//AAAANmF2Y0MBZAAL/+EAGWdkAAus2UJGbARAAAADAEAAAAMAg8UKZYABAAZo6+PLIsD9+PgAAAAAEHBhc3AAAAABAAAAAQAAABRidHJ0AAAAAAAAF0AAAAAAAAAAGHN0dHMAAAAAAAAAAQAAAAEAAEAAAAAAHHN0c2MAAAAAAAAAAQAAAAEAAAABAAAAAQAAABRzdHN6AAAAAAAAAugAAAABAAAAFHN0Y28AAAAAAAAAAQAAA0cAAABidWR0YQAAAFptZXRhAAAAAAAAACFoZGxyAAAAAAAAAABtZGlyYXBwbAAAAAAAAAAAAAAAAC1pbHN0AAAAJal0b28AAAAdZGF0YQAAAAEAAAAATGF2ZjYyLjEyLjEwMAAAAAhmcmVlAAAC8G1kYXQAAAKtBgX//6ncRem95tlIt5Ys2CDZI+7veDI2NCAtIGNvcmUgMTY1IHIzMjIyIGIzNTYwNWEgLSBILjI2NC9NUEVHLTQgQVZDIGNvZGVjIC0gQ29weWxlZnQgMjAwMy0yMDI1IC0gaHR0cDovL3d3dy52aWRlb2xhbi5vcmcveDI2NC5odG1sIC0gb3B0aW9uczogY2FiYWM9MSByZWY9MyBkZWJsb2NrPTE6MDowIGFuYWx5c2U9MHgzOjB4MTEzIG1lPWhleCBzdWJtZT03IHBzeT0xIHBzeV9yZD0xLjAwOjAuMDAgbWl4ZWRfcmVmPTEgbWVfcmFuZ2U9MTYgY2hyb21hX21lPTEgdHJlbGxpcz0xIDh4OGRjdD0xIGNxbT0wIGRlYWR6b25lPTIxLDExIGZhc3RfcHNraXA9MSBjaHJvbWFfcXBfb2Zmc2V0PS0yIHRocmVhZHM9NiBsb29rYWhlYWRfdGhyZWFkcz0xIHNsaWNlZF90aHJlYWRzPTAgbnI9MCBkZWNpbWF0ZT0xIGludGVybGFjZWQ9MCBibHVyYXlfY29tcGF0PTAgY29uc3RyYWluZWRfaW50cmE9MCBiZnJhbWVzPTMgYl9weXJhbWlkPTIgYl9hZGFwdD0xIGJfYmlhcz0wIGRpcmVjdD0xIHdlaWdodGI9MSBvcGVuX2dvcD0wIHdlaWdodHA9MiBrZXlpbnQ9MjUwIGtleWludF9taW49MSBzY2VuZWN1dD00MCBpbnRyYV9yZWZyZXNoPTAgcmNfbG9va2FoZWFkPTQwIHJjPWNyZiBtYnRyZWU9MSBjcmY9MjMuMCBxY29tcD0wLjYwIHFwbWluPTAgcXBtYXg9NjkgcXBzdGVwPTQgaXBfcmF0aW89MS40MCBhcT0xOjEuMDAAgAAAADNliIQAFf/+98nvwKbr2961v5PPSPwstz7CKkgZPVKoHKL9AIff/7kpEAAXwC5Kdp8YCGE=';

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) {
      c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    table[n] = c >>> 0;
  }
  return table;
})();

function crc32(buffer) {
  let crc = 0xffffffff;
  for (const byte of buffer) {
    crc = CRC_TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const typeBuf = Buffer.from(type, 'ascii');
  const length = Buffer.alloc(4);
  length.writeUInt32BE(data.length, 0);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([length, typeBuf, data, crc]);
}

export function makePng(width, height) {
  const signature = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8;
  ihdr[9] = 2;
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;
  const raw = Buffer.alloc((width * 3 + 1) * height, 0);
  const idat = zlib.deflateSync(raw, { level: 1 });
  return Buffer.concat([
    signature,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', idat),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
}

export function makeJpegHeader(width, height) {
  const buffer = Buffer.alloc(2 + 2 + 17 + 2 + 2);
  let offset = 0;
  buffer[offset++] = 0xff;
  buffer[offset++] = 0xd8;
  buffer[offset++] = 0xff;
  buffer[offset++] = 0xc0;
  buffer.writeUInt16BE(17, offset);
  offset += 2;
  buffer[offset++] = 8;
  buffer.writeUInt16BE(height, offset);
  offset += 2;
  buffer.writeUInt16BE(width, offset);
  offset += 2;
  buffer[offset++] = 3;
  for (let i = 0; i < 3; i += 1) {
    buffer[offset++] = i + 1;
    buffer[offset++] = 0x11;
    buffer[offset++] = 0;
  }
  buffer[offset++] = 0xff;
  buffer[offset++] = 0xd9;
  return buffer.subarray(0, offset);
}

export function makeTempDir(t, prefix = 'spacecut-publish-test-') {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  if (t && typeof t.after === 'function') {
    t.after(() => {
      fs.rmSync(dir, { recursive: true, force: true });
    });
  }
  return dir;
}

export function writeJson(filePath, value) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, `${JSON.stringify(value, null, 2)}\n`);
}

export function readJson(filePath) {
  return JSON.parse(fs.readFileSync(filePath, 'utf8'));
}

export function ensureFixtures(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const video = path.join(dir, 'video.mp4');
  if (!fs.existsSync(video)) {
    fs.writeFileSync(video, Buffer.from(TINY_MP4_BASE64, 'base64'));
  }
  const cover3x4 = path.join(dir, 'cover-3x4.png');
  const cover4x3 = path.join(dir, 'cover-4x3.png');
  const cover16x9 = path.join(dir, 'cover-16x9.png');
  if (!fs.existsSync(cover3x4)) fs.writeFileSync(cover3x4, makePng(300, 400));
  if (!fs.existsSync(cover4x3)) fs.writeFileSync(cover4x3, makePng(400, 300));
  if (!fs.existsSync(cover16x9)) fs.writeFileSync(cover16x9, makePng(160, 90));
  return { video, cover3x4, cover4x3, cover16x9, covers: { '3x4': cover3x4, '4x3': cover4x3, '16x9': cover16x9 } };
}

export function makeDraft(dir, overrides = {}) {
  const fixtures = ensureFixtures(dir);
  const base = {
    video: fixtures.video,
    title: '测试标题',
    description: '这是描述 第一行\n第二行',
    topics: ['效率工具', '录屏剪辑', '开源软件', '工作流'],
    covers: { ...fixtures.covers },
    platforms: [...PLATFORM_IDS],
    declarations: {
      original: { value: true, basis: '素材由本人拍摄并剪辑' },
      ai_generated: { value: false, basis: '未使用生成式人工智能生成内容' },
    },
    commercial: 'none',
  };
  return { ...base, ...overrides };
}

export function runCli(args, options = {}) {
  const cwd = options.cwd || SKILL_DIR;
  const env = { ...process.env, ...(options.env || {}) };
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [CLI_PATH, ...args], {
      cwd,
      env,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    child.stdout.setEncoding('utf8');
    child.stderr.setEncoding('utf8');
    child.stdout.on('data', (chunk) => {
      stdout += chunk;
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk;
    });
    child.on('error', reject);
    child.on('close', (code) => resolve({ code, stdout, stderr }));
  });
}

export function parseJsonOutput(result) {
  try {
    return JSON.parse(result.stdout);
  } catch (error) {
    throw new Error(
      `无法解析 CLI JSON 输出：${error.message}\nstdout=${result.stdout}\nstderr=${result.stderr}`,
    );
  }
}

export async function prepareDraft(options = {}) {
  const {
    dir,
    draft,
    stateDir,
    out = null,
    extraArgs = [],
    env = {},
  } = options;
  const draftPath = path.join(dir, 'draft.json');
  writeJson(draftPath, draft);
  const args = ['prepare', '--package', draftPath, '--state-dir', stateDir, '--json', ...extraArgs];
  if (out) args.push('--out', out);
  const result = await runCli(args, { env });
  let json = null;
  try {
    json = JSON.parse(result.stdout);
  } catch {
    json = null;
  }
  return { draftPath, result, json };
}

export async function approvePrepared(preparedPath, hash) {
  const prepared = readJson(preparedPath);
  prepared.approval = {
    package_sha256: hash,
    approved_at: '2026-12-16T00:00:00.000Z',
    note: '测试用户已明确同意发布本次内容',
  };
  writeJson(preparedPath, prepared);
  return preparedPath;
}

export async function prepareAndApprove(options = {}) {
  const { dir, draft, stateDir, env = {}, extraArgs = [] } = options;
  const prepared = await prepareDraft({ dir, draft, stateDir, env, extraArgs });
  if (!prepared.json || !prepared.json.preparedPath) {
    throw new Error(
      `prepare 失败，退出码 ${prepared.result.code}：${prepared.result.stdout}\n${prepared.result.stderr}`,
    );
  }
  const preparedPath = prepared.json.preparedPath;
  await approvePrepared(preparedPath, prepared.json.hash);
  return { ...prepared, preparedPath };
}

export function cliPathForTests() {
  return CLI_PATH;
}
