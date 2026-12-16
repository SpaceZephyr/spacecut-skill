import xiaohongshu from './xiaohongshu.mjs';
import douyin from './douyin.mjs';
import bilibili from './bilibili.mjs';
import wechatChannels from './wechat-channels.mjs';

const CONTRACTS = new Map([
  [xiaohongshu.id, xiaohongshu],
  [douyin.id, douyin],
  [bilibili.id, bilibili],
  [wechatChannels.id, wechatChannels],
]);

export function getContract(platform) {
  const contract = CONTRACTS.get(platform);
  if (!contract) {
    throw new Error(`未知平台：${platform}`);
  }
  return contract;
}

export function listContracts() {
  return [...CONTRACTS.values()];
}

export function hasContract(platform) {
  return CONTRACTS.has(platform);
}
