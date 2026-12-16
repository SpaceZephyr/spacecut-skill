import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
  DEFAULT_EGO_TIMEOUT_MS,
  PLATFORM_STATES,
  RESULT_PREFIX,
} from './constants.mjs';
import { RuntimeError } from './errors.mjs';
import { buildCleanupScript, buildEgoScript } from './ego-scripts.mjs';

export function resolveEgoBin(env = process.env) {
  if (env.EGO_BROWSER_BIN) return env.EGO_BROWSER_BIN;
  const preferred = path.join(os.homedir(), '.local', 'bin', 'ego-browser');
  if (fs.existsSync(preferred)) return preferred;
  return 'ego-browser';
}

export function resolveEgoTimeoutMs(env = process.env, override = null) {
  if (Number.isFinite(override) && override > 0) return override;
  const value = Number(env.SPACECUT_PUBLISH_EGO_TIMEOUT_MS);
  return Number.isFinite(value) && value > 0 ? value : DEFAULT_EGO_TIMEOUT_MS;
}

export function parseEgoResult(stdout) {
  const lines = String(stdout || '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    const line = lines[index];
    if (!line.startsWith(RESULT_PREFIX)) continue;
    const jsonText = line.slice(RESULT_PREFIX.length).trim();
    try {
      return JSON.parse(jsonText);
    } catch {
      return { __parseError: true, raw: jsonText };
    }
  }
  return null;
}

function tail(text, max = 2000) {
  const value = String(text || '');
  if (value.length <= max) return value;
  return value.slice(-max);
}

export function runEgoScriptDefault(options) {
  const { script, bin, timeoutMs } = options;
  return new Promise((resolve, reject) => {
    let child;
    try {
      child = spawn(bin, ['nodejs'], { stdio: ['pipe', 'pipe', 'pipe'] });
    } catch (error) {
      reject(new RuntimeError(`无法启动 ego-browser：${error.message}`, 'ego_spawn_failed'));
      return;
    }
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    let settled = false;
    let killTimer = null;

    const timer = setTimeout(() => {
      timedOut = true;
      try {
        child.kill('SIGTERM');
      } catch {
        // 忽略终止错误
      }
      killTimer = setTimeout(() => {
        try {
          child.kill('SIGKILL');
        } catch {
          // 忽略强制终止错误
        }
      }, 1500);
      if (killTimer.unref) killTimer.unref();
    }, timeoutMs);

    child.stdout.setEncoding('utf8');
    child.stderr.setEncoding('utf8');
    child.stdout.on('data', (chunk) => {
      stdout += chunk;
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk;
    });
    child.on('error', (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (killTimer) clearTimeout(killTimer);
      reject(
        new RuntimeError(
          `无法启动 ego-browser（${bin}）：${error.message}`,
          error.code === 'ENOENT' ? 'ego_binary_not_found' : 'ego_spawn_failed',
        ),
      );
    });
    child.on('close', (code, signal) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (killTimer) clearTimeout(killTimer);
      resolve({ stdout, stderr, code, signal, timedOut });
    });

    try {
      child.stdin.write(script);
      child.stdin.end();
    } catch (error) {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (killTimer) clearTimeout(killTimer);
      try {
        child.kill('SIGKILL');
      } catch {
        // 忽略终止错误
      }
      reject(new RuntimeError(`无法向 ego-browser 写入脚本：${error.message}`, 'ego_stdin_failed'));
    }
  });
}

function normalizeEgoResult(parsed) {
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return null;
  }
  if (parsed.__parseError) return null;
  const ok = parsed.ok === true;
  let state = typeof parsed.state === 'string' ? parsed.state : 'failed';
  if (!PLATFORM_STATES.includes(state)) {
    state = 'failed';
  }
  const evidence =
    parsed.evidence && typeof parsed.evidence === 'object' && !Array.isArray(parsed.evidence)
      ? { ...parsed.evidence, via: 'ego' }
      : { via: 'ego' };
  const result = {
    ok,
    state,
    evidence,
    needsAgent: parsed.needsAgent === true,
  };
  if (parsed.blocker && typeof parsed.blocker === 'object') {
    result.blocker = parsed.blocker;
  }
  if (parsed.session && typeof parsed.session === 'object') {
    result.session = parsed.session;
  }
  return result;
}

export function createEgoDriver(options = {}) {
  const runner = options.runner || runEgoScriptDefault;
  const env = options.env || process.env;
  const timeoutMs = resolveEgoTimeoutMs(env, options.timeoutMs ?? null);
  const bin = options.bin || resolveEgoBin(env);

  const runRaw = async (script) => {
    let run;
    try {
      run = await runner({ script, bin, timeoutMs });
    } catch (error) {
      if (error instanceof RuntimeError) throw error;
      throw new RuntimeError(`ego-browser 执行失败：${error.message}`, 'ego_run_failed');
    }
    return run || { stdout: '', stderr: '', code: null, timedOut: false };
  };

  const runStep = async (step, ctx) => {
    const script = buildEgoScript(step, ctx);
    const run = await runRaw(script);
    if (run.timedOut) {
      return {
        ok: false,
        state: 'failed',
        needsAgent: false,
        blocker: {
          kind: 'driver',
          code: 'ego_timeout',
          message: `ego-browser 脚本执行超时（${timeoutMs} 毫秒）`,
          global: false,
        },
        evidence: {
          step,
          platform: ctx.plan.platform,
          timeoutMs,
          stdoutTail: tail(run.stdout),
          stderrTail: tail(run.stderr),
          via: 'ego',
        },
      };
    }
    const parsed = parseEgoResult(run.stdout);
    if (parsed === null) {
      return {
        ok: false,
        state: 'failed',
        needsAgent: false,
        blocker: {
          kind: 'driver',
          code: 'ego_no_result',
          message: 'ego-browser 未输出结果行，脚本可能异常退出',
          global: false,
        },
        evidence: {
          step,
          platform: ctx.plan.platform,
          code: run.code,
          signal: run.signal || null,
          stdoutTail: tail(run.stdout),
          stderrTail: tail(run.stderr),
          via: 'ego',
        },
      };
    }
    if (parsed.__parseError) {
      return {
        ok: false,
        state: 'failed',
        needsAgent: false,
        blocker: {
          kind: 'driver',
          code: 'ego_result_parse_failed',
          message: 'ego-browser 结果行不是合法 JSON',
          global: false,
        },
        evidence: {
          step,
          platform: ctx.plan.platform,
          rawTail: tail(parsed.raw),
          stderrTail: tail(run.stderr),
          via: 'ego',
        },
      };
    }
    const normalized = normalizeEgoResult(parsed);
    if (!normalized) {
      return {
        ok: false,
        state: 'failed',
        needsAgent: false,
        blocker: {
          kind: 'driver',
          code: 'ego_result_invalid',
          message: 'ego-browser 结果行结构无效',
          global: false,
        },
        evidence: {
          step,
          platform: ctx.plan.platform,
          stdoutTail: tail(run.stdout),
          stderrTail: tail(run.stderr),
          via: 'ego',
        },
      };
    }
    return normalized;
  };

  return {
    check: (ctx) => runStep('check', ctx),
    upload: (ctx) => runStep('upload', ctx),
    prefill: (ctx) => runStep('prefill', ctx),
    setCover: (ctx) => runStep('cover', ctx),
    verify: (ctx) => runStep('verify', ctx),
    inspect: (ctx) => runStep('inspect', ctx),
    finalPublish: (ctx) => runStep('finalPublish', ctx),
    async cleanupSpaces({ keepJobIds = [] } = {}) {
      const script = buildCleanupScript({ keepJobIds });
      const run = await runRaw(script);
      if (run.timedOut) {
        throw new RuntimeError(`ego-browser 清理脚本超时（${timeoutMs} 毫秒）`, 'ego_cleanup_timeout');
      }
      const parsed = parseEgoResult(run.stdout);
      if (!parsed || parsed.__parseError || parsed.ok !== true) {
        throw new RuntimeError(
          `ego-browser 清理任务空间失败：${tail(run.stderr || run.stdout, 500)}`,
          'ego_cleanup_failed',
        );
      }
      return parsed;
    },
  };
}
