/**
 * 后台 Service Worker。
 * 导出保存逻辑已放在 popup（MV3 后台没有 URL.createObjectURL）。
 * 这里保留最小后台，满足 manifest 要求，并方便以后扩展。
 */

chrome.runtime.onInstalled.addListener(() => {
  // 首次安装 / 重新加载时的占位，当前无需初始化状态。
});
