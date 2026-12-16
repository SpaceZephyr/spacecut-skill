import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  inspectLock,
  jobLockPath,
  platformLockPath,
  releaseLock,
  tryAcquireLock,
} from '../scripts/lib/locks.mjs';
import { makeTempDir } from './helpers.mjs';

function oldIso(msAgo) {
  return new Date(Date.now() - msAgo).toISOString();
}

test('任务锁与平台锁路径区分，活动锁阻止重复获取', (t) => {
  const stateDir = makeTempDir(t);
  const jobPath = jobLockPath(stateDir, 'job-a');
  const platformPath = platformLockPath(stateDir, 'douyin');
  assert.notEqual(jobPath, platformPath);
  assert.ok(jobPath.includes('job-job-a.lock'));
  assert.ok(platformPath.includes('platform-douyin.lock'));

  const first = tryAcquireLock(jobPath, { kind: 'job', id: 'job-a' });
  assert.equal(first.acquired, true);
  assert.ok(fs.existsSync(jobPath));

  const second = tryAcquireLock(jobPath, { kind: 'job', id: 'job-a' });
  assert.equal(second.acquired, false);
  assert.equal(second.holder.token, first.handle.token);
  assert.equal(second.stale, false);

  const inspected = inspectLock(jobPath);
  assert.equal(inspected.exists, true);
  assert.equal(inspected.active, true);
  assert.equal(inspected.stale, false);

  assert.equal(releaseLock(first.handle), true);
  assert.equal(fs.existsSync(jobPath), false);
  assert.equal(inspectLock(jobPath).exists, false);

  const third = tryAcquireLock(jobPath, { kind: 'job', id: 'job-a' });
  assert.equal(third.acquired, true);
  releaseLock(third.handle);
});

test('陈旧锁按死亡 pid 判定并可安全接管', (t) => {
  const stateDir = makeTempDir(t);
  const lockPath = platformLockPath(stateDir, 'xiaohongshu');
  fs.mkdirSync(path.dirname(lockPath), { recursive: true });
  const stalePayload = {
    token: 'stale-token',
    kind: 'platform',
    id: 'xiaohongshu',
    pid: 999999,
    created_at: oldIso(1000),
    updated_at: oldIso(1000),
  };
  fs.writeFileSync(lockPath, `${JSON.stringify(stalePayload)}\n`);
  const before = inspectLock(lockPath);
  assert.equal(before.stale, true);
  assert.equal(before.reason, 'pid_dead');

  const acquired = tryAcquireLock(lockPath, { kind: 'platform', id: 'xiaohongshu' });
  assert.equal(acquired.acquired, true);
  assert.notEqual(acquired.handle.token, 'stale-token');
  const after = inspectLock(lockPath);
  assert.equal(after.active, true);
  assert.equal(after.info.token, acquired.handle.token);
  releaseLock(acquired.handle);
});

test('陈旧锁按 TTL 判定，未超时且 pid 存活时不接管', (t) => {
  const stateDir = makeTempDir(t);
  const lockPath = jobLockPath(stateDir, 'job-ttl');
  const first = tryAcquireLock(lockPath, { kind: 'job', id: 'job-ttl' });
  assert.equal(first.acquired, true);

  const notStale = tryAcquireLock(lockPath, {
    kind: 'job',
    id: 'job-ttl',
    ttlMs: 60 * 60 * 1000,
  });
  assert.equal(notStale.acquired, false);

  const expired = tryAcquireLock(lockPath, {
    kind: 'job',
    id: 'job-ttl',
    ttlMs: 60 * 60 * 1000,
    now: Date.now() + 2 * 60 * 60 * 1000,
  });
  assert.equal(expired.acquired, true);
  assert.notEqual(expired.handle.token, first.handle.token);
  releaseLock(expired.handle);
});

test('无效锁文件被视为陈旧锁，释放时校验 token 不误删他锁', (t) => {
  const stateDir = makeTempDir(t);
  const lockPath = jobLockPath(stateDir, 'job-invalid');
  fs.mkdirSync(path.dirname(lockPath), { recursive: true });
  fs.writeFileSync(lockPath, 'not-json');
  const inspected = inspectLock(lockPath);
  assert.equal(inspected.exists, true);
  assert.equal(inspected.stale, true);
  assert.equal(inspected.reason, 'invalid_lock_file');

  const acquired = tryAcquireLock(lockPath, { kind: 'job', id: 'job-invalid' });
  assert.equal(acquired.acquired, true);
  // 模拟另一个持有者替换了锁文件
  fs.writeFileSync(
    lockPath,
    `${JSON.stringify({
      token: 'other-token',
      kind: 'job',
      id: 'job-invalid',
      pid: process.pid,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    })}\n`,
  );
  assert.equal(releaseLock(acquired.handle), false);
  assert.equal(fs.existsSync(lockPath), true);
  const current = inspectLock(lockPath);
  assert.equal(current.info.token, 'other-token');
  // 清理测试自己写入的锁文件
  fs.unlinkSync(lockPath);
});
