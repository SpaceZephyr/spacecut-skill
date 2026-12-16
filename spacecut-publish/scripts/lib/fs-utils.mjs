import fs from 'node:fs';
import fsp from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';

export function nowIso() {
  return new Date().toISOString();
}

export function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
}

export function existsSync(filePath) {
  try {
    fs.accessSync(filePath);
    return true;
  } catch {
    return false;
  }
}

export function isReadableFile(filePath) {
  try {
    const stat = fs.statSync(filePath);
    if (!stat.isFile()) return false;
    fs.accessSync(filePath, fs.constants.R_OK);
    return true;
  } catch {
    return false;
  }
}

export function atomicWriteFileSync(filePath, data) {
  const dir = path.dirname(filePath);
  ensureDir(dir);
  const tmp = `${filePath}.tmp-${process.pid}-${crypto.randomBytes(4).toString('hex')}`;
  let fd = null;
  try {
    fd = fs.openSync(tmp, 'w', 0o600);
    fs.writeFileSync(fd, data);
    try {
      fs.fsyncSync(fd);
    } catch {
      // 文件系统不支持 fsync 时忽略
    }
    fs.closeSync(fd);
    fd = null;
    fs.renameSync(tmp, filePath);
  } catch (error) {
    if (fd !== null) {
      try {
        fs.closeSync(fd);
      } catch {
        // 忽略关闭错误
      }
    }
    try {
      fs.unlinkSync(tmp);
    } catch {
      // 忽略临时文件清理错误
    }
    throw error;
  }
}

export function atomicWriteJsonSync(filePath, value) {
  atomicWriteFileSync(filePath, `${JSON.stringify(value, null, 2)}\n`);
}

export function readJsonFileSync(filePath) {
  return JSON.parse(fs.readFileSync(filePath, 'utf8'));
}

export async function sha256File(filePath) {
  const hash = crypto.createHash('sha256');
  await new Promise((resolve, reject) => {
    const stream = fs.createReadStream(filePath);
    stream.on('data', (chunk) => hash.update(chunk));
    stream.on('error', reject);
    stream.on('end', resolve);
  });
  return hash.digest('hex');
}

export function sha256Text(text) {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex');
}

export function sha256Buffer(buffer) {
  return crypto.createHash('sha256').update(buffer).digest('hex');
}

export function resolveStateDir({ stateDir = null, env = process.env } = {}) {
  if (stateDir) return path.resolve(stateDir);
  if (env.SPACECUT_SKILLS_HOME) {
    return path.join(path.resolve(env.SPACECUT_SKILLS_HOME), 'publish');
  }
  return path.join(os.homedir(), '.spacecut-skills', 'publish');
}

export function isPidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    if (error && error.code === 'EPERM') return true;
    return false;
  }
}

export function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export function safeFileStem(value) {
  return String(value || 'item')
    .replace(/[^A-Za-z0-9._-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 80) || 'item';
}

const SENSITIVE_KEY_RE = /(cookie|token|password|passwd|authorization|secret|qrcode|qr_code)/i;
const EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const MOBILE_RE = /(?<!\d)1[3-9]\d{9}(?!\d)/g;
const MAX_EVIDENCE_STRING = 200000;

export function sanitizeEvidence(value, depth = 0) {
  if (depth > 12) return '[已截断]';
  if (value === null || value === undefined) return value;
  if (typeof value === 'string') {
    let text = value
      .replace(EMAIL_RE, '[已脱敏:邮箱]')
      .replace(MOBILE_RE, '[已脱敏:手机号]');
    if (text.length > MAX_EVIDENCE_STRING) {
      text = `${text.slice(0, MAX_EVIDENCE_STRING)}\n[已截断]`;
    }
    return text;
  }
  if (typeof value === 'number' || typeof value === 'boolean') return value;
  if (Array.isArray(value)) {
    return value.slice(0, 2000).map((item) => sanitizeEvidence(item, depth + 1));
  }
  if (typeof value === 'object') {
    const out = {};
    for (const [key, item] of Object.entries(value)) {
      if (SENSITIVE_KEY_RE.test(key)) {
        out[key] = '[已脱敏:敏感字段]';
      } else {
        out[key] = sanitizeEvidence(item, depth + 1);
      }
    }
    return out;
  }
  return String(value);
}

export async function readFileIfExists(filePath) {
  try {
    return await fsp.readFile(filePath, 'utf8');
  } catch (error) {
    if (error && error.code === 'ENOENT') return null;
    throw error;
  }
}
