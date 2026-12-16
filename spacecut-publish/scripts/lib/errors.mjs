export class ArgError extends Error {
  constructor(message, code = 'invalid_argument', details = null) {
    super(message);
    this.name = 'ArgError';
    this.code = code;
    this.details = details;
    this.exitCode = 2;
  }

  toJSON() {
    return { code: this.code, message: this.message, details: this.details || undefined };
  }
}

export class ValidationError extends Error {
  constructor(message, problems = [], code = 'invalid_package') {
    super(message);
    this.name = 'ValidationError';
    this.code = code;
    this.problems = problems;
    this.exitCode = 2;
  }

  toJSON() {
    return { code: this.code, message: this.message, problems: this.problems };
  }
}

export class ApprovalError extends ValidationError {
  constructor(message, code = 'approval_invalid', problems = []) {
    super(message, problems, code);
    this.name = 'ApprovalError';
  }
}

export class LockError extends Error {
  constructor(message, code = 'lock_busy', details = null) {
    super(message);
    this.name = 'LockError';
    this.code = code;
    this.details = details;
    this.exitCode = 20;
  }

  toJSON() {
    return { code: this.code, message: this.message, details: this.details || undefined };
  }
}

export class RuntimeError extends Error {
  constructor(message, code = 'runtime_error', details = null) {
    super(message);
    this.name = 'RuntimeError';
    this.code = code;
    this.details = details;
    this.exitCode = 3;
  }

  toJSON() {
    return { code: this.code, message: this.message, details: this.details || undefined };
  }
}
