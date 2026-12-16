import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { DEFAULT_LOCK_TTL_MS } from './constants.mjs';
import { ensureDir, isPidAlive } from './fs-utils.mjs';

export function defaultLockTtlMs(env = process.env) {
  const value = Number(env.SPACECUT_PUBLISH_LOCK_TTL_MS);
  return Number.isFinite(value) && value > 0 ? value : DEFAULT_LOCK_TTL_MS;
}

export function locksDir(stateDir) {
  return path.join(stateDir, 'locks');
}

export function jobLockPath(stateDir, jobId) {
  return path.join(locksDir(stateDir), `job-${jobId}.lock`);
}

export function platformLockPath(stateDir, platform) {
  return path.join(locksDir(stateDir), `platform-${platform}.lock`);
}

function readLockFile(lockPath) {
  let raw;
  try {
    raw = fs.readFileSync(lockPath, 'utf8');
  } catch (error) {
    if (error && error.code === 'ENOENT') {
      return { exists: false, info: null, raw: null, invalid: false };
    }
    throw error;
  }
  try {
    const info = JSON.parse(raw);
    if (!info || typeof info !== 'object' || Array.isArray(info)) {
      return { exists: true, info: null, raw, invalid: true };
    }
    return { exists: true, info, raw, invalid: false };
  } catch {
    return { exists: true, info: null, raw, invalid: true };
  }
}

function timestampOf(info, stat) {
  if (info) {
    for (const field of ['updated_at', 'created_at']) {
      if (typeof info[field] === 'string') {
        const parsed = Date.parse(info[field]);
        if (Number.isFinite(parsed)) return parsed;
      }
    }
  }
  if (stat) return stat.mtimeMs;
  return null;
}

export function inspectLock(lockPath, options = {}) {
  const ttlMs = options.ttlMs ?? defaultLockTtlMs();
  const now = options.now ?? Date.now();
  let stat;
  try {
    stat = fs.statSync(lockPath);
  } catch (error) {
    if (error && error.code === 'ENOENT') {
      return { exists: false, active: false, stale: false, info: null, reason: 'missing' };
    }
    throw error;
  }
  const loaded = readLockFile(lockPath);
  if (!loaded.exists) {
    return { exists: false, active: false, stale: false, info: null, reason: 'missing' };
  }
  if (loaded.invalid || !loaded.info) {
    return { exists: true, active: false, stale: true, info: null, reason: 'invalid_lock_file' };
  }
  const info = loaded.info;
  if (!Number.isInteger(info.pid) || info.pid <= 0) {
    return { exists: true, active: false, stale: true, info, reason: 'invalid_pid' };
  }
  if (!isPidAlive(info.pid)) {
    return { exists: true, active: false, stale: true, info, reason: 'pid_dead' };
  }
  const timestamp = timestampOf(info, stat);
  if (timestamp === null) {
    return { exists: true, active: false, stale: true, info, reason: 'missing_timestamp' };
  }
  if (now - timestamp > ttlMs) {
    return { exists: true, active: false, stale: true, info, reason: 'ttl_expired' };
  }
  return { exists: true, active: true, stale: false, info, reason: 'active' };
}

export function tryAcquireLock(lockPath, options = {}) {
  const kind = options.kind || 'lock';
  const id = options.id || path.basename(lockPath);
  const ttlMs = options.ttlMs ?? defaultLockTtlMs();
  const nowMs = options.now ?? Date.now();
  ensureDir(path.dirname(lockPath));

  for (let attempt = 0; attempt < 4; attempt += 1) {
    const token = crypto.randomUUID();
    const timestamp = new Date(nowMs).toISOString();
    const payload = {
      token,
      kind,
      id,
      pid: process.pid,
      created_at: timestamp,
      updated_at: timestamp,
    };
    try {
      const fd = fs.openSync(lockPath, 'wx', 0o600);
      try {
        fs.writeFileSync(fd, `${JSON.stringify(payload)}\n`, 'utf8');
      } finally {
        fs.closeSync(fd);
      }
      return {
        acquired: true,
        handle: { path: lockPath, token, kind, id },
      };
    } catch (error) {
      if (!error || error.code !== 'EEXIST') throw error;
      const inspected = inspectLock(lockPath, { ttlMs, now: nowMs });
      if (!inspected.exists) continue;
      if (!inspected.stale) {
        return {
          acquired: false,
          holder: inspected.info,
          reason: inspected.reason,
          stale: false,
        };
      }
      const recheck = inspectLock(lockPath, { ttlMs, now: nowMs });
      if (recheck.exists && !recheck.stale) {
        return {
          acquired: false,
          holder: recheck.info,
          reason: recheck.reason,
          stale: false,
        };
      }
      const quarantine = `${lockPath}.stale-${process.pid}-${nowMs}-${crypto.randomBytes(3).toString('hex')}`;
      try {
        fs.renameSync(lockPath, quarantine);
      } catch (renameError) {
        if (renameError && renameError.code === 'ENOENT') continue;
        throw renameError;
      }
      try {
        fs.unlinkSync(quarantine);
      } catch {
        // 隔离文件清理失败不影响新锁创建
      }
    }
  }
  const finalState = inspectLock(lockPath, { ttlMs, now: nowMs });
  return {
    acquired: false,
    holder: finalState.info,
    reason: 'lock_contended',
    stale: finalState.stale,
  };
}

export function releaseLock(handle) {
  if (!handle || !handle.path || !handle.token) return false;
  const loaded = readLockFile(handle.path);
  if (!loaded.exists) return false;
  if (!loaded.info || loaded.info.token !== handle.token) return false;
  try {
    fs.unlinkSync(handle.path);
    return true;
  } catch {
    return false;
  }
}

export function isLockActive(lockPath, options = {}) {
  const inspected = inspectLock(lockPath, options);
  return Boolean(inspected.exists && inspected.active);
}
