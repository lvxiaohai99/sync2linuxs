/**
 * Chrome 扩展包（CRX）下载与转换工具。
 * CRX = 自定义头 + 标准 ZIP；转 ZIP 后可用「加载已解压的扩展程序」安装。
 */

const EXT_ID_RE = /^[a-p]{32}$/;

/**
 * 从商店链接或纯 ID 中解析扩展 ID。
 * @param {string} input
 * @returns {string|null}
 */
export function parseExtensionId(input) {
  const text = String(input || "").trim();
  if (!text) return null;
  if (EXT_ID_RE.test(text)) return text;

  // 新版商店：https://chromewebstore.google.com/detail/.../abcdefgh...
  // 旧版商店：https://chrome.google.com/webstore/detail/.../abcdefgh...
  const fromPath = text.match(
    /(?:chromewebstore\.google\.com|chrome\.google\.com\/webstore)\/detail\/(?:[^/]+\/)?([a-p]{32})/i
  );
  if (fromPath) return fromPath[1].toLowerCase();

  const loose = text.match(/\b([a-p]{32})\b/i);
  return loose ? loose[1].toLowerCase() : null;
}

/**
 * 获取本机 Chrome 四段版本号（商店下载接口需要）。
 * @returns {string}
 */
export function getChromeVersion() {
  const match = navigator.userAgent.match(/Chrome\/(\d+\.\d+\.\d+\.\d+)/);
  if (match) return match[1];
  const short = navigator.userAgent.match(/Chrome\/(\d+\.\d+\.\d+)/);
  if (short) return `${short[1]}.0`;
  return "131.0.6778.85";
}

/**
 * 构造 Chrome Web Store 的 CRX 下载地址。
 * @param {string} extensionId
 * @returns {string}
 */
export function buildCrxDownloadUrl(extensionId) {
  const id = parseExtensionId(extensionId);
  if (!id) throw new Error("扩展 ID 无效（应为 32 位 a-p 字符）");
  const prodversion = getChromeVersion();
  const x = encodeURIComponent(`id=${id}&installsource=ondemand&uc`);
  return (
    "https://clients2.google.com/service/update2/crx" +
    `?response=redirect&prodversion=${prodversion}` +
    `&acceptformat=crx2,crx3&x=${x}`
  );
}

/**
 * 把 CRX 二进制转成可解压的 ZIP（去掉 Cr24 头）。
 * @param {ArrayBuffer} buffer
 * @returns {Uint8Array}
 */
export function crxToZip(buffer) {
  const bytes = new Uint8Array(buffer);
  if (bytes.length < 16) {
    throw new Error("文件太小，不是有效的 CRX");
  }

  const magic = String.fromCharCode(bytes[0], bytes[1], bytes[2], bytes[3]);
  if (magic !== "Cr24") {
    // 有些响应已经是 ZIP
    if (bytes[0] === 0x50 && bytes[1] === 0x4b) return bytes;
    throw new Error("不是 CRX 文件（缺少 Cr24 标记）");
  }

  const view = new DataView(buffer);
  const version = view.getUint32(4, true);

  let zipStart;
  if (version === 2) {
    const pubKeyLen = view.getUint32(8, true);
    const sigLen = view.getUint32(12, true);
    zipStart = 16 + pubKeyLen + sigLen;
  } else if (version === 3) {
    const headerSize = view.getUint32(8, true);
    zipStart = 12 + headerSize;
  } else {
    throw new Error(`不支持的 CRX 版本: ${version}`);
  }

  if (zipStart >= bytes.length) {
    throw new Error("CRX 头损坏，找不到 ZIP 内容");
  }

  const zip = bytes.subarray(zipStart);
  if (!(zip[0] === 0x50 && zip[1] === 0x4b)) {
    throw new Error("剥离 CRX 头后不是 ZIP，下载可能失败");
  }
  return zip;
}

/**
 * 清理文件名，避免 Windows 非法字符。
 * @param {string} name
 * @returns {string}
 */
export function safeFileName(name) {
  return String(name || "extension")
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, "_")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 80) || "extension";
}

/**
 * 从商店下载 CRX，并可选转为 ZIP。
 * @param {{ id: string, name?: string, format?: 'crx'|'zip' }} options
 * @returns {Promise<{ filename: string, bytes: Uint8Array, format: string }>}
 */
export async function downloadExtensionPackage(options) {
  const id = parseExtensionId(options.id);
  if (!id) throw new Error("扩展 ID 无效");

  const format = options.format === "crx" ? "crx" : "zip";
  const url = buildCrxDownloadUrl(id);
  const response = await fetch(url, {
    redirect: "follow",
    credentials: "omit",
    cache: "no-store",
  });

  if (response.status === 204 || response.status === 404) {
    throw new Error("商店没有这个扩展的安装包（可能已下架，或仅企业分发）");
  }
  if (!response.ok) {
    throw new Error(`下载失败：HTTP ${response.status}`);
  }

  const buffer = await response.arrayBuffer();
  if (!buffer.byteLength) {
    throw new Error("下载结果为空，请检查扩展 ID 或稍后再试");
  }

  const base = `${safeFileName(options.name || id)}_${id}`;
  if (format === "crx") {
    return {
      filename: `${base}.crx`,
      bytes: new Uint8Array(buffer),
      format: "crx",
    };
  }

  return {
    filename: `${base}.zip`,
    bytes: crxToZip(buffer),
    format: "zip",
  };
}
