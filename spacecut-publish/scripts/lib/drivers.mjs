import { ArgError } from './errors.mjs';
import { createMockDriver } from './mock-driver.mjs';
import { createEgoDriver } from './ego-driver.mjs';

export function createDriver(options = {}) {
  const { driver = 'mock', scenario = {}, egoOptions = {} } = options;
  if (driver === 'mock') return createMockDriver(scenario);
  if (driver === 'ego') return createEgoDriver(egoOptions);
  throw new ArgError(`不支持的驱动：${driver}`, 'invalid_driver');
}
