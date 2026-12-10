/**
 * 弹窗逻辑：列表展示 + 在弹窗页内完成下载保存。
 * 说明：MV3 后台 Service Worker 没有 URL.createObjectURL，
 * 所以保存文件必须在弹窗（有 DOM）里做。
 */

import {
  downloadExtensionPackage,
  parseExtensionId,
  safeFileName,
} from "./lib/crx.js";

const els = {
  storeInput: document.getElementById("storeInput"),
  btnFetch: document.getElementById("btnFetch"),
  filterInput: document.getElementById("filterInput"),
  formatSelect: document.getElementById("formatSelect"),
  btnExportSelected: document.getElementById("btnExportSelected"),
  btnExportAll: document.getElementById("btnExportAll"),
  btnRefresh: document.getElementById("btnRefresh"),
  checkAll: document.getElementById("checkAll"),
  countLabel: document.getElementById("countLabel"),
  extList: document.getElementById("extList"),
  status: document.getElementById("status"),
};

/** @type {chrome.management.ExtensionInfo[]} */
let allExtensions = [];

/** 自己不能导出自己。 */
const SELF_ID = chrome.runtime.id;

function setStatus(text, kind = "") {
  els.status.textContent = text || "";
  els.status.className = `status${text ? ` ${kind}` : ""}`.trim();
  els.status.hidden = !text;
  // 长错误信息时滚到状态栏，避免被挡住还不知道
  if (text) {
    els.status.scrollIntoView({ block: "nearest" });
  }
}

function currentFormat() {
  return els.formatSelect.value === "crx" ? "crx" : "zip";
}

function canExport(ext) {
  if (!ext || ext.id === SELF_ID) return false;
  if (ext.installType === "development") return false;
  return Boolean(ext.id && /^[a-p]{32}$/.test(ext.id));
}

function installTypeLabel(ext) {
  const map = {
    normal: "商店",
    development: "本地开发",
    sideload: "旁加载",
    admin: "管理员",
    other: "其他",
  };
  return map[ext.installType] || ext.installType || "";
}

/**
 * 在弹窗里把字节写成下载文件（这里才有 createObjectURL）。
 * @param {string} filename
 * @param {Uint8Array} bytes
 * @param {string} mime
 */
async function saveBytes(filename, bytes, mime) {
  const target = `plugin_export_helper/${safeFileName(filename)}`;
  const copy = bytes.buffer.slice(
    bytes.byteOffset,
    bytes.byteOffset + bytes.byteLength
  );
  const blob = new Blob([copy], { type: mime });
  const objectUrl = URL.createObjectURL(blob);
  try {
    const downloadId = await chrome.downloads.download({
      url: objectUrl,
      filename: target,
      saveAs: false,
      conflictAction: "uniquify",
    });
    setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
    return { downloadId, filename: target };
  } catch (err) {
    URL.revokeObjectURL(objectUrl);
    throw err;
  }
}

/**
 * 下载商店安装包并保存到本机。
 * @param {{ id: string, name?: string }} item
 */
async function exportPackage(item) {
  const format = currentFormat();
  const pkg = await downloadExtensionPackage({
    id: item.id,
    name: item.name,
    format,
  });
  const mime =
    format === "crx" ? "application/octet-stream" : "application/zip";
  return saveBytes(pkg.filename, pkg.bytes, mime);
}

async function loadExtensions() {
  setStatus("正在读取已安装扩展…");
  const list = await chrome.management.getAll();
  allExtensions = list
    .filter((ext) => ext.type === "extension" || ext.type === "theme")
    .sort((a, b) => a.name.localeCompare(b.name, "zh-CN"));
  renderList();
  setStatus(`已加载 ${allExtensions.length} 个扩展/主题`);
}

function filteredExtensions() {
  const q = els.filterInput.value.trim().toLowerCase();
  if (!q) return allExtensions;
  return allExtensions.filter(
    (ext) =>
      ext.name.toLowerCase().includes(q) ||
      ext.id.toLowerCase().includes(q) ||
      (ext.description || "").toLowerCase().includes(q)
  );
}

function renderList() {
  const items = filteredExtensions();
  els.extList.innerHTML = "";
  els.countLabel.textContent = `${items.length} 个`;

  for (const ext of items) {
    const exportable = canExport(ext);
    const li = document.createElement("li");
    li.className = `ext-item${exportable ? "" : " disabled"}`;

    const check = document.createElement("input");
    check.type = "checkbox";
    check.dataset.id = ext.id;
    check.disabled = !exportable;
    check.addEventListener("change", syncSelectionState);

    const icon = document.createElement("img");
    icon.className = "icon";
    icon.alt = "";
    const iconUrl = pickIcon(ext);
    if (iconUrl) icon.src = iconUrl;

    const meta = document.createElement("div");
    meta.className = "meta";
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = ext.name;
    if (!exportable) {
      const tag = document.createElement("span");
      tag.className = "tag warn";
      tag.textContent = installTypeLabel(ext) || "不可导出";
      name.appendChild(tag);
    } else if (ext.installType && ext.installType !== "normal") {
      const tag = document.createElement("span");
      tag.className = "tag";
      tag.textContent = installTypeLabel(ext);
      name.appendChild(tag);
    }

    const desc = document.createElement("div");
    desc.className = "desc";
    desc.textContent = `${ext.id} · v${ext.version || "?"}`;
    meta.append(name, desc);

    const actions = document.createElement("div");
    actions.className = "actions";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn tiny";
    btn.textContent = "导出";
    btn.disabled = !exportable;
    btn.addEventListener("click", () => exportOne(ext));
    actions.appendChild(btn);

    li.append(check, icon, meta, actions);
    els.extList.appendChild(li);
  }

  syncSelectionState();
}

function pickIcon(ext) {
  const icons = Array.isArray(ext.icons) ? ext.icons.slice() : [];
  icons.sort((a, b) => (b.size || 0) - (a.size || 0));
  return icons[0]?.url || "";
}

function selectedExportable() {
  return [...els.extList.querySelectorAll('input[type="checkbox"]:checked')]
    .map((el) => allExtensions.find((x) => x.id === el.dataset.id))
    .filter((ext) => ext && canExport(ext));
}

function syncSelectionState() {
  const selected = selectedExportable();
  els.btnExportSelected.disabled = selected.length === 0;

  const boxes = [
    ...els.extList.querySelectorAll('input[type="checkbox"]:not(:disabled)'),
  ];
  const checked = boxes.filter((b) => b.checked).length;
  els.checkAll.checked = boxes.length > 0 && checked === boxes.length;
  els.checkAll.indeterminate = checked > 0 && checked < boxes.length;
}

async function exportOne(ext) {
  const format = currentFormat();
  setStatus(`正在导出：${ext.name}（${format.toUpperCase()}）…`);
  toggleBusy(true);
  try {
    const res = await exportPackage({ id: ext.id, name: ext.name });
    setStatus(`已保存：${res.filename}`, "ok");
  } catch (err) {
    setStatus(`导出失败：${err.message || err}`, "err");
  } finally {
    toggleBusy(false);
  }
}

async function exportMany(items, label) {
  if (!items.length) {
    setStatus("没有可导出的扩展", "warn");
    return;
  }
  const format = currentFormat();
  toggleBusy(true);
  let done = 0;
  let failed = 0;
  /** @type {{ name: string, error: string }[]} */
  const errors = [];

  for (let i = 0; i < items.length; i += 1) {
    const item = items[i];
    setStatus(
      `正在${label}（${i + 1}/${items.length}）：${item.name}（${format.toUpperCase()}）…`
    );
    try {
      await exportPackage({ id: item.id, name: item.name });
      done += 1;
    } catch (err) {
      failed += 1;
      errors.push({ name: item.name, error: err?.message || String(err) });
    }
  }

  const msg = `${label}完成：成功 ${done}，失败 ${failed}`;
  if (failed > 0) {
    const first = errors[0];
    setStatus(
      `${msg}。例如 ${first.name}：${first.error}`,
      "warn"
    );
  } else {
    setStatus(msg, "ok");
  }
  toggleBusy(false);
}

function toggleBusy(busy) {
  els.btnFetch.disabled = busy;
  els.btnExportAll.disabled = busy;
  els.btnExportSelected.disabled = busy || selectedExportable().length === 0;
  els.btnRefresh.disabled = busy;
  els.storeInput.disabled = busy;
  els.formatSelect.disabled = busy;
}

async function fetchFromStoreInput() {
  const raw = els.storeInput.value.trim();
  const id = parseExtensionId(raw);
  if (!id) {
    setStatus("请粘贴有效的商店链接，或 32 位扩展 ID（字母 a-p）", "warn");
    return;
  }

  let name = id;
  const known = allExtensions.find((x) => x.id === id);
  if (known) name = known.name;

  const nameFromUrl = raw.match(/\/detail\/([^/]+)\/[a-p]{32}/i);
  if (!known && nameFromUrl) {
    try {
      name = decodeURIComponent(nameFromUrl[1]).replace(/-/g, " ");
    } catch {
      name = nameFromUrl[1];
    }
  }

  const format = currentFormat();
  setStatus(`正在从商店下载：${name}（${format.toUpperCase()}）…`);
  toggleBusy(true);
  try {
    const res = await exportPackage({ id, name });
    setStatus(`已保存：${res.filename}`, "ok");
  } catch (err) {
    setStatus(`下载失败：${err.message || err}`, "err");
  } finally {
    toggleBusy(false);
  }
}

els.btnRefresh.addEventListener("click", () => loadExtensions());
els.filterInput.addEventListener("input", () => renderList());
els.checkAll.addEventListener("change", () => {
  const on = els.checkAll.checked;
  for (const box of els.extList.querySelectorAll(
    'input[type="checkbox"]:not(:disabled)'
  )) {
    box.checked = on;
  }
  syncSelectionState();
});
els.btnExportSelected.addEventListener("click", () =>
  exportMany(selectedExportable(), "勾选导出")
);
els.btnExportAll.addEventListener("click", () => {
  const items = filteredExtensions().filter(canExport);
  exportMany(items, "全部导出");
});
els.btnFetch.addEventListener("click", () => fetchFromStoreInput());
els.storeInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") fetchFromStoreInput();
});

setStatus("");
loadExtensions().catch((err) => {
  setStatus(`读取扩展列表失败：${err.message || err}`, "err");
});
