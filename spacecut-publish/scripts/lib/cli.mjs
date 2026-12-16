import fs from 'node:fs';
import path from 'node:path';
import {
  DRIVERS,
  EXIT,
  MANUAL_SET_STATES,
  OPERATIONS,
  PLATFORM_IDS,
  PLATFORM_NAMES,
} from './constants.mjs';
import { ArgError, LockError, RuntimeError, ValidationError } from './errors.mjs';
import {
  atomicWriteJsonSync,
  isReadableFile,
  nowIso,
  resolveStateDir,
  safeFileStem,
  sanitizeEvidence,
} from './fs-utils.mjs';
import { validatePackage } from './package.mjs';
import { applyProjectToDraft, resolveProject } from './project.mjs';
import { formatInspectResult, formatJobSummary, formatPreview } from './preview.mjs';
import {
  assertJobId,
  computeJobStatus,
  computeSelectedExitCode,
  describeExternalEvidence,
  jobSummaryObject,
  listJobs,
  loadJob,
  loadJobSession,
} from './job.mjs';
import { jobLockPath, releaseLock, tryAcquireLock } from './locks.mjs';
import { loadMockScenario } from './mock-driver.mjs';
import { createDriver } from './drivers.mjs';
import { executeRun, inspectJob } from './scheduler.mjs';
import { confirmPublish, expectedConfirmPhrase } from './publish.mjs';
import { runCleanup } from './cleanup.mjs';

const COMMANDS = new Set(['prepare', 'run', 'status', 'inspect', 'confirm-publish', 'cleanup']);

const VALUE_FLAGS = new Set([
  '--package',
  '--platforms',
  '--job-id',
  '--operation',
  '--driver',
  '--state-dir',
  '--mock-scenario',
  '--project',
  '--out',
  '--set',
  '--evidence',
  '--confirm',
]);

const HELP = `spacecut-publish 命令行工具

用法：
  node scripts/publisher.mjs <prepare|run|status|inspect|confirm-publish|cleanup> [选项]

命令：
  prepare          校验草稿内容包、计算批准哈希、生成内容包并打印人可读预览
  run              准备各平台草稿；默认 mock 驱动，真实浏览器必须显式 --driver ego
  status           查看任务状态；配合 --set 和 --evidence 写回人工处理结果
  inspect          只读复核任务平台页面状态，不创建草稿也不点击发布
  confirm-publish  用户明确要求时执行最终发布，必须提供精确确认短语
  cleanup          清理已发布并退役的旧任务与过期任务空间

选项：
  --package <file>      内容包 JSON；prepare 为草稿，run 为带 approval 的内容包
  --platforms <list>    逗号分隔的平台 ID：xiaohongshu,douyin,bilibili,wechat-channels
  --job-id <id>         任务 ID；run 未提供时自动生成；resume、status、inspect、confirm-publish 使用
  --operation <op>      run 操作：new、resume、repost；省略时按任务是否存在自动判断
  --driver <name>       驱动：mock（默认）或 ego；真实浏览器必须显式传 --driver ego
  --mock-scenario <v>   mock 场景 JSON 字符串或文件路径；也可用环境变量 SPACECUT_PUBLISH_MOCK_SCENARIO
  --state-dir <dir>     状态目录；默认 ~/.spacecut-skills/publish；也可用环境变量 SPACECUT_SKILLS_HOME
  --set <platform>:<state>  status 写回平台状态；不允许写回 published 或 unconfirmed
  --evidence <file>     status --set 时记录证据文件路径、大小和哈希
  --confirm <phrase>    confirm-publish 的最终确认短语，格式：发布 <job-id> <平台列表>
  --project <dir>       prepare 时帮助定位 SpaceCut 工程导出成片与封面
  --out <file>          prepare 写入的内容包路径
  --json                输出 JSON
  --help, -h            显示本帮助

确认短语示例：
  --platforms xiaohongshu,douyin --confirm "发布 job-20260101-120000-abcd xiaohongshu,douyin"

退出码：
  0   所选平台全部就绪或已发布
  10  部分就绪或需要人处理
  20  全部未就绪或全局中止
  2   参数或内容包错误
  3   运行失败

安全说明：
  默认驱动是 mock。最终发布只通过 confirm-publish 执行，且必须提供精确确认短语。
  confirm-publish 会先重新 inspect，任何守卫不满足都会停止，不会新建草稿代替。
  平台之间互相隔离，只有用户接管浏览器和共享输入通道损坏会停止整个任务。
`;

function parseArgs(argv) {
  const args = [...argv];
  if (args.length === 0) {
    return { command: null, options: {}, help: true };
  }
  let command = null;
  const options = {};
  const positionals = [];
  for (let index = 0; index < args.length; index += 1) {
    const token = args[index];
    if (token === '--help' || token === '-h') {
      options.help = true;
      continue;
    }
    if (token === '--json') {
      options.json = true;
      continue;
    }
    if (token.startsWith('--')) {
      let flag = token;
      let value = null;
      const eq = token.indexOf('=');
      if (eq !== -1) {
        flag = token.slice(0, eq);
        value = token.slice(eq + 1);
      }
      if (!VALUE_FLAGS.has(flag)) {
        throw new ArgError(`未知选项：${flag}`, 'unknown_option');
      }
      if (value === null) {
        if (index + 1 >= args.length) {
          throw new ArgError(`选项缺少值：${flag}`, 'missing_option_value');
        }
        value = args[index + 1];
        if (typeof value !== 'string' || value.startsWith('--')) {
          throw new ArgError(`选项缺少值：${flag}`, 'missing_option_value');
        }
        index += 1;
      }
      const key = flag.slice(2);
      if (Object.prototype.hasOwnProperty.call(options, key)) {
        throw new ArgError(`选项重复：${flag}`, 'duplicate_option');
      }
      options[key] = value;
      continue;
    }
    if (token.startsWith('-')) {
      throw new ArgError(`未知选项：${token}`, 'unknown_option');
    }
    if (!command) command = token;
    else positionals.push(token);
  }
  if (options.help) return { command, options, help: true };
  if (!command) throw new ArgError('缺少命令', 'missing_command');
  if (!COMMANDS.has(command)) {
    throw new ArgError(`未知命令：${command}`, 'unknown_command');
  }
  if (positionals.length > 0) {
    throw new ArgError(`多余的参数：${positionals.join(' ')}`, 'unexpected_argument');
  }
  return { command, options, help: false };
}

function parsePlatformsOption(value) {
  if (typeof value !== 'string' || value.trim() === '') {
    throw new ArgError('--platforms 不能为空', 'invalid_platforms');
  }
  const parts = value
    .split(',')
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
  if (parts.length === 0) {
    throw new ArgError('--platforms 不能为空', 'invalid_platforms');
  }
  const out = [];
  for (const platform of parts) {
    if (!PLATFORM_IDS.includes(platform)) {
      throw new ArgError(
        `未知平台：${platform}。有效平台：${PLATFORM_IDS.join(', ')}`,
        'invalid_platform',
      );
    }
    if (!out.includes(platform)) out.push(platform);
  }
  return out;
}

function parseDriverOption(options) {
  const driver = options.driver || 'mock';
  if (!DRIVERS.includes(driver)) {
    throw new ArgError(`不支持的驱动：${driver}。有效驱动：mock, ego`, 'invalid_driver');
  }
  return driver;
}

function parseOperationOption(options) {
  if (options.operation === undefined) return null;
  if (!OPERATIONS.includes(options.operation)) {
    throw new ArgError(
      `不支持的 operation：${options.operation}。有效值：new, resume, repost`,
      'invalid_operation',
    );
  }
  return options.operation;
}

function driverFor(options, driverName) {
  if (driverName === 'mock') {
    const scenario = loadMockScenario({
      option: options['mock-scenario'] ?? null,
      env: process.env,
      cwd: process.cwd(),
    });
    return createDriver({ driver: 'mock', scenario });
  }
  return createDriver({ driver: 'ego' });
}

function readJsonArg(filePath, label) {
  const resolved = path.resolve(filePath);
  if (!isReadableFile(resolved)) {
    throw new ArgError(`${label}文件不存在或不可读：${resolved}`, 'file_not_found');
  }
  try {
    return { resolved, data: JSON.parse(fs.readFileSync(resolved, 'utf8')) };
  } catch (error) {
    throw new ArgError(`${label} JSON 无法解析：${resolved}，${error.message}`, 'invalid_json');
  }
}

async function loadPackageForJob(job) {
  const packagePath = job.packagePath ? path.resolve(job.packagePath) : null;
  if (!packagePath || !isReadableFile(packagePath)) {
    throw new RuntimeError(
      `任务绑定的内容包文件不存在或不可读：${packagePath || '(空)'}`,
      'package_file_missing',
    );
  }
  let raw;
  try {
    raw = JSON.parse(fs.readFileSync(packagePath, 'utf8'));
  } catch (error) {
    throw new RuntimeError(`任务绑定的内容包无法解析：${packagePath}，${error.message}`, 'package_corrupt');
  }
  const pkgResult = await validatePackage(raw, { requireApproval: false });
  return { packagePath, pkgResult };
}

function selectPlatformsForJob(job, options) {
  if (!options.platforms) return [...job.selectedPlatforms];
  const selected = parsePlatformsOption(options.platforms);
  for (const platform of selected) {
    if (!job.selectedPlatforms.includes(platform)) {
      throw new ArgError(`平台不在该任务的平台列表中：${platform}`, 'platform_not_in_job');
    }
  }
  return selected;
}

function exitLabel(code) {
  if (code === EXIT.OK) return '所选平台全部就绪或已发布';
  if (code === EXIT.PARTIAL) return '部分就绪或需要人工处理';
  if (code === EXIT.NOT_READY) return '全部未就绪或发生全局中止';
  if (code === EXIT.ARG) return '参数或内容包错误';
  if (code === EXIT.RUNTIME) return '运行失败';
  return `退出码 ${code}`;
}

function writeJson(value) {
  process.stdout.write(`${JSON.stringify(value, null, 2)}\n`);
}

function compactInspectResult(result) {
  if (!result) return null;
  const evidence = result.evidence || {};
  return {
    ok: result.ok,
    state: result.state,
    blocker: result.blocker || null,
    needsAgent: Boolean(result.needsAgent),
    evidence: {
      ready: evidence.ready ?? null,
      published: evidence.published ?? null,
      draft: evidence.draft || null,
      draftMatches: evidence.draftMatches ?? null,
      finalControlVisible: evidence.finalControlVisible ?? null,
      finalControlTexts: evidence.finalControlTexts || [],
      url: evidence.url || null,
      title: evidence.title || null,
      snapshot: sanitizeEvidence(evidence.snapshot || ''),
      via: evidence.via || null,
    },
  };
}

async function cmdPrepare(options) {
  if (!options.package) {
    throw new ArgError('prepare 需要 --package <草稿.json>', 'missing_package');
  }
  const { resolved, data } = readJsonArg(options.package, '草稿内容包');
  let draft = data;
  if (options.project) {
    const project = resolveProject(options.project);
    draft = applyProjectToDraft(draft, project);
  }
  const pkgResult = await validatePackage(draft, { requireApproval: false });
  const selectedPlatforms = options.platforms
    ? parsePlatformsOption(options.platforms)
    : [...pkgResult.selectedPlatforms];
  for (const platform of selectedPlatforms) {
    if (!pkgResult.selectedPlatforms.includes(platform)) {
      throw new ArgError(`平台不在内容包 platforms 中：${platform}`, 'platform_not_in_package');
    }
  }
  const stateDir = resolveStateDir({ stateDir: options['state-dir'] || null });
  let preparedPath;
  if (options.out) {
    preparedPath = path.resolve(options.out);
  } else {
    const base = safeFileStem(path.basename(resolved, path.extname(resolved)));
    preparedPath = path.join(stateDir, 'prepared', `${base}-${pkgResult.hash.slice(0, 8)}.json`);
  }
  atomicWriteJsonSync(preparedPath, pkgResult.normalized);

  const readyCount = selectedPlatforms.filter(
    (platform) => (pkgResult.platformBlockers[platform] || []).length === 0,
  ).length;
  let exitCode;
  if (selectedPlatforms.length > 0 && readyCount === selectedPlatforms.length) exitCode = EXIT.OK;
  else if (readyCount > 0) exitCode = EXIT.PARTIAL;
  else exitCode = EXIT.NOT_READY;

  const preview = formatPreview(pkgResult, {
    packagePath: resolved,
    preparedPath,
    selectedPlatforms,
    approvalPresent: false,
    approvalMatched: false,
  });

  if (options.json) {
    writeJson({
      ok: exitCode === EXIT.OK,
      exitCode,
      command: 'prepare',
      packagePath: resolved,
      preparedPath,
      hash: pkgResult.hash,
      selectedPlatforms,
      normalized: pkgResult.normalized,
      video: pkgResult.video,
      covers: pkgResult.covers,
      titleVariants: Object.fromEntries(
        selectedPlatforms.map((platform) => [platform, pkgResult.titleVariants[platform]]),
      ),
      descriptionChars: pkgResult.descriptionChars,
      platforms: Object.fromEntries(
        selectedPlatforms.map((platform) => [
          platform,
          {
            ready: (pkgResult.platformBlockers[platform] || []).length === 0,
            blockers: pkgResult.platformBlockers[platform] || [],
          },
        ]),
      ),
      warnings: pkgResult.warnings,
      preview,
    });
  } else {
    process.stdout.write(`${preview}\n`);
  }
  return exitCode;
}

async function cmdRun(options) {
  if (!options.package) {
    throw new ArgError('run 需要 --package <带 approval 的内容包.json>', 'missing_package');
  }
  const resolved = path.resolve(options.package);
  if (!isReadableFile(resolved)) {
    throw new ArgError(`内容包文件不存在或不可读：${resolved}`, 'file_not_found');
  }
  let raw;
  try {
    raw = JSON.parse(fs.readFileSync(resolved, 'utf8'));
  } catch (error) {
    throw new ArgError(`内容包 JSON 无法解析：${resolved}，${error.message}`, 'invalid_json');
  }
  const pkgResult = await validatePackage(raw, { requireApproval: true });
  const cliSelection = options.platforms ? parsePlatformsOption(options.platforms) : null;
  if (cliSelection) {
    for (const platform of cliSelection) {
      if (!pkgResult.selectedPlatforms.includes(platform)) {
        throw new ArgError(`平台不在内容包 platforms 中：${platform}`, 'platform_not_in_package');
      }
    }
  }
  const driverName = parseDriverOption(options);
  const driver = driverFor(options, driverName);
  const operation = parseOperationOption(options);
  const stateDir = resolveStateDir({ stateDir: options['state-dir'] || null });
  const jobId = options['job-id'] || null;
  if (jobId) assertJobId(jobId);

  const result = await executeRun({
    stateDir,
    packagePath: resolved,
    pkgResult,
    selectedPlatforms: cliSelection,
    jobId,
    operation,
    driverName,
    driver,
  });

  const summary = jobSummaryObject(result.job, result.selectedPlatforms);
  if (options.json) {
    writeJson({
      ok: result.exitCode === EXIT.OK,
      exitCode: result.exitCode,
      command: 'run',
      jobId: result.jobId,
      operation: result.operation,
      selectedPlatforms: result.selectedPlatforms,
      status: result.job.status,
      abort: result.job.abort || null,
      taskSpaceId: result.job.taskSpaceId ?? null,
      stateDir,
      job: summary,
      platforms: summary.platforms,
    });
  } else {
    process.stdout.write(`${formatJobSummary(result.job, { selectedPlatforms: result.selectedPlatforms })}\n`);
    process.stdout.write(`\n任务结果：${exitLabel(result.exitCode)}（退出码 ${result.exitCode}）\n`);
  }
  return result.exitCode;
}

async function cmdStatus(options) {
  const stateDir = resolveStateDir({ stateDir: options['state-dir'] || null });
  const jobId = options['job-id'] || null;
  const setValue = options.set ?? null;
  const evidenceValue = options.evidence ?? null;

  if (!jobId) {
    if (setValue || evidenceValue) {
      throw new ArgError('--set 和 --evidence 需要同时提供 --job-id', 'missing_job_id');
    }
    const jobs = listJobs(stateDir);
    if (options.json) {
      writeJson({
        ok: true,
        exitCode: EXIT.OK,
        command: 'status',
        stateDir,
        jobs: jobs.map((job) => jobSummaryObject(job)),
      });
    } else if (jobs.length === 0) {
      process.stdout.write(`状态目录中没有任务：${stateDir}\n`);
    } else {
      process.stdout.write(`状态目录：${stateDir}\n`);
      for (const job of jobs) {
        const states = job.selectedPlatforms
          .map((platform) => `${platform}=${job.platforms?.[platform]?.state || 'pending'}`)
          .join(' ');
        process.stdout.write(`- ${job.jobId}  状态：${job.status}  平台：${states}\n`);
      }
    }
    return EXIT.OK;
  }

  assertJobId(jobId);
  if (evidenceValue && !setValue) {
    throw new ArgError('--evidence 必须与 --set 一起使用', 'invalid_evidence');
  }

  let setInfo = null;
  let exitCode = EXIT.OK;
  let job = loadJob(stateDir, jobId);

  if (setValue) {
    const colon = setValue.indexOf(':');
    if (colon <= 0 || colon === setValue.length - 1) {
      throw new ArgError('--set 格式必须是 <platform>:<state>', 'invalid_set');
    }
    const platform = setValue.slice(0, colon).trim();
    const state = setValue.slice(colon + 1).trim();
    if (!PLATFORM_IDS.includes(platform)) {
      throw new ArgError(`--set 平台无效：${platform}`, 'invalid_set');
    }
    if (!job.selectedPlatforms.includes(platform)) {
      throw new ArgError(`平台不在该任务的平台列表中：${platform}`, 'platform_not_in_job');
    }
    if (!MANUAL_SET_STATES.includes(state)) {
      throw new ArgError(
        `--set 状态不受支持：${state}。允许值：${MANUAL_SET_STATES.join(', ')}`,
        'invalid_set',
      );
    }
    let evidenceRecord = null;
    if (evidenceValue) {
      evidenceRecord = await describeExternalEvidence(evidenceValue);
    }
    const acquired = tryAcquireLock(jobLockPath(stateDir, jobId), {
      kind: 'job',
      id: jobId,
    });
    if (!acquired.acquired) {
      throw new LockError(`任务锁被占用，无法写回状态：${jobId}`, 'job_locked', {
        holder: acquired.holder || null,
        reason: acquired.reason,
      });
    }
    try {
      const session = loadJobSession(stateDir, jobId);
      await session.mutate((currentJob) => {
        if (!currentJob.platforms[platform]) {
          throw new ArgError(`任务缺少平台状态：${platform}`, 'platform_state_missing');
        }
        const ps = currentJob.platforms[platform];
        ps.state = state;
        ps.manual = true;
        ps.updatedAt = nowIso();
        if (state === 'ready' || !['blocked', 'needs_user', 'failed'].includes(state)) {
          ps.blocker = null;
          ps.needsAgent = false;
          ps.failedStep = null;
          ps.blockedAt = null;
          ps.lastError = null;
        } else {
          ps.blocker = ps.blocker || {
            kind: 'manual',
            code: 'manual_state',
            message: '由 Agent 或用户人工写回状态',
            global: false,
          };
          ps.needsAgent = true;
          ps.lastError = ps.blocker.message;
        }
        if (evidenceRecord) ps.evidence.push(evidenceRecord);
        currentJob.status = computeJobStatus(currentJob);
      });
      job = session.job;
      setInfo = { platform, state, evidence: evidenceRecord };
    } finally {
      releaseLock(acquired.handle);
    }
  }

  const selected = selectPlatformsForJob(job, options);
  exitCode = computeSelectedExitCode(job, selected);
  const summary = jobSummaryObject(job, selected);

  if (options.json) {
    writeJson({
      ok: exitCode === EXIT.OK,
      exitCode,
      command: 'status',
      jobId,
      stateDir,
      selectedPlatforms: selected,
      set: setInfo,
      job: summary,
      platforms: summary.platforms,
    });
  } else {
    process.stdout.write(`${formatJobSummary(job, { selectedPlatforms: selected })}\n`);
    if (setInfo) {
      process.stdout.write(`\n已写回状态：${setInfo.platform}:${setInfo.state}\n`);
    }
    process.stdout.write(`\n任务结果：${exitLabel(exitCode)}（退出码 ${exitCode}）\n`);
  }
  return exitCode;
}

function buildMockOrEgoDriver(options, driverName) {
  return driverFor(options, driverName);
}

async function cmdInspect(options) {
  if (!options['job-id']) {
    throw new ArgError('inspect 需要 --job-id <任务 ID>', 'missing_job_id');
  }
  const jobId = options['job-id'];
  assertJobId(jobId);
  const stateDir = resolveStateDir({ stateDir: options['state-dir'] || null });
  const listed = loadJob(stateDir, jobId);
  const { pkgResult } = await loadPackageForJob(listed);
  const driverName = parseDriverOption(options);
  const driver = buildMockOrEgoDriver(options, driverName);
  const selected = options.platforms ? parsePlatformsOption(options.platforms) : null;
  const result = await inspectJob({
    stateDir,
    jobId,
    pkgResult,
    driverName,
    driver,
    selectedPlatforms: selected,
  });
  const platforms = Object.fromEntries(
    result.results.map(({ platform, result: platformResult }) => [
      platform,
      compactInspectResult(platformResult),
    ]),
  );
  const summary = jobSummaryObject(result.job, result.selectedPlatforms);
  if (options.json) {
    writeJson({
      ok: result.exitCode === EXIT.OK,
      exitCode: result.exitCode,
      command: 'inspect',
      jobId,
      stateDir,
      selectedPlatforms: result.selectedPlatforms,
      platforms,
      job: summary,
    });
  } else {
    process.stdout.write(`任务复核：${jobId}\n`);
    process.stdout.write(`所选平台：${result.selectedPlatforms.map((id) => `${PLATFORM_NAMES[id] || id} (${id})`).join('、')}\n`);
    for (const { platform, result: platformResult } of result.results) {
      process.stdout.write(`${formatInspectResult(platform, platformResult)}\n`);
    }
    process.stdout.write(`\n复核结果：${exitLabel(result.exitCode)}（退出码 ${result.exitCode}）\n`);
  }
  return result.exitCode;
}

async function cmdConfirm(options) {
  if (!options['job-id']) {
    throw new ArgError('confirm-publish 需要 --job-id <任务 ID>', 'missing_job_id');
  }
  if (!options.platforms) {
    throw new ArgError('confirm-publish 需要 --platforms <平台列表>', 'missing_platforms');
  }
  const jobId = options['job-id'];
  assertJobId(jobId);
  const platforms = parsePlatformsOption(options.platforms);
  const expected = expectedConfirmPhrase(jobId, platforms);
  const confirm = typeof options.confirm === 'string' ? options.confirm.trim() : '';
  if (!confirm) {
    throw new ArgError(`缺少最终确认短语。必须精确提供：${expected}`, 'confirm_required');
  }
  if (confirm !== expected) {
    throw new ArgError(`最终确认短语不匹配。需要精确提供：${expected}`, 'confirm_mismatch');
  }
  const stateDir = resolveStateDir({ stateDir: options['state-dir'] || null });
  const listed = loadJob(stateDir, jobId);
  const { pkgResult } = await loadPackageForJob(listed);
  const driverName = parseDriverOption(options);
  const driver = buildMockOrEgoDriver(options, driverName);
  const result = await confirmPublish({
    stateDir,
    jobId,
    platforms,
    confirm,
    pkgResult,
    driverName,
    driver,
  });
  const summary = jobSummaryObject(result.job, platforms);
  const guards = (result.guards || []).map((guard) => ({
    platform: guard.platform,
    reasons: guard.reasons,
    inspect: guard.inspectResult ? compactInspectResult(guard.inspectResult) : null,
  }));
  if (options.json) {
    writeJson({
      ok: result.exitCode === EXIT.OK,
      exitCode: result.exitCode,
      command: 'confirm-publish',
      jobId,
      stateDir,
      selectedPlatforms: platforms,
      refused: Boolean(result.refused),
      reason: result.reason || null,
      guards,
      targets: result.targets || [],
      job: summary,
      platforms: summary.platforms,
    });
  } else {
    if (result.refused) {
      process.stdout.write('最终发布被拒绝，未点击任何最终控件。\n');
      for (const guard of guards) {
        process.stdout.write(`- ${PLATFORM_NAMES[guard.platform] || guard.platform} (${guard.platform})\n`);
        for (const reason of guard.reasons) {
          process.stdout.write(`  - ${reason.code}：${reason.message}\n`);
        }
      }
    } else {
      process.stdout.write(`${formatJobSummary(result.job, { selectedPlatforms: platforms })}\n`);
      if (result.targets.length > 0) {
        process.stdout.write('\n最终发布结果：\n');
        for (const target of result.targets) {
          process.stdout.write(
            `  - ${PLATFORM_NAMES[target.platform] || target.platform} (${target.platform})：${target.state}${target.publish?.url ? `，链接：${target.publish.url}` : ''}${target.blocker ? `，原因：${target.blocker.message || target.blocker.code}` : ''}\n`,
          );
        }
      }
    }
    process.stdout.write(`\n发布结果：${exitLabel(result.exitCode)}（退出码 ${result.exitCode}）\n`);
  }
  return result.exitCode;
}

async function cmdCleanup(options) {
  const stateDir = resolveStateDir({ stateDir: options['state-dir'] || null });
  const currentJobId = options['job-id'] || null;
  if (currentJobId) assertJobId(currentJobId);
  const driverName = parseDriverOption(options);
  const driver = createDriver({ driver: driverName, scenario: {} });
  const result = await runCleanup({
    stateDir,
    driverName,
    driver,
    currentJobId,
  });
  if (options.json) {
    writeJson({
      ok: true,
      exitCode: result.exitCode,
      command: 'cleanup',
      stateDir,
      retired: result.retired,
      skipped: result.skipped,
      spaces: result.spaces,
      driver: result.driver,
    });
  } else {
    process.stdout.write(`清理状态目录：${stateDir}\n`);
    process.stdout.write(`已退役任务：${result.retired.length}\n`);
    for (const item of result.retired) {
      process.stdout.write(`  - ${item.jobId}，退役时间 ${item.retiredAt}\n`);
    }
    process.stdout.write(`跳过任务：${result.skipped.length}\n`);
    for (const item of result.skipped) {
      process.stdout.write(`  - ${item.jobId}，原因 ${item.reason}\n`);
    }
    if (result.spaces !== null) {
      process.stdout.write(`任务空间处理：${result.spaces.length}\n`);
      for (const space of result.spaces) {
        if (space.finished) process.stdout.write(`  - ${space.name}：已结束\n`);
        else if (space.skipped) process.stdout.write(`  - ${space.name}：跳过（${space.reason}）\n`);
        else process.stdout.write(`  - ${space.name}：失败（${space.error}）\n`);
      }
    }
  }
  return result.exitCode;
}

export async function runCli(argv) {
  let jsonMode = Array.isArray(argv) && argv.includes('--json');
  try {
    const parsed = parseArgs(argv);
    jsonMode = Boolean(parsed.options && parsed.options.json);
    if (parsed.help) {
      process.stdout.write(`${HELP}\n`);
      return EXIT.OK;
    }
    switch (parsed.command) {
      case 'prepare':
        return await cmdPrepare(parsed.options);
      case 'run':
        return await cmdRun(parsed.options);
      case 'status':
        return await cmdStatus(parsed.options);
      case 'inspect':
        return await cmdInspect(parsed.options);
      case 'confirm-publish':
        return await cmdConfirm(parsed.options);
      case 'cleanup':
        return await cmdCleanup(parsed.options);
      default:
        throw new ArgError(`未知命令：${parsed.command}`, 'unknown_command');
    }
  } catch (error) {
    let code = EXIT.RUNTIME;
    if (error instanceof ArgError || error instanceof ValidationError) code = EXIT.ARG;
    else if (error instanceof LockError) code = EXIT.NOT_READY;
    else if (error instanceof RuntimeError) code = EXIT.RUNTIME;
    else code = EXIT.RUNTIME;
    const payload = {
      ok: false,
      exitCode: code,
      error:
        error && typeof error.toJSON === 'function'
          ? error.toJSON()
          : { code: 'unexpected_error', message: String(error && error.message ? error.message : error) },
    };
    if (jsonMode) {
      process.stdout.write(`${JSON.stringify(payload, null, 2)}\n`);
    } else {
      process.stderr.write(`错误：${payload.error.message}\n`);
      if (Array.isArray(payload.error.problems)) {
        for (const problem of payload.error.problems) {
          process.stderr.write(`  - ${problem}\n`);
        }
      }
    }
    return code;
  }
}
