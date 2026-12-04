/* 服务器管理：设置页里的文件管理和 root 命令台 */
(function () {
  'use strict';

  const S = {
    loaded: false,
    loading: false,
    unlocked: false,
    agentInstalled: false,
    agentError: '',
    agentOutdated: false,
    agentVersion: '',
    agentMinVersion: '',
    path: '/',
    entries: [],
    tab: 'files',
    editorPath: '',
    loadSeq: 0,
    selected: new Set(),
    trash: [],
    trashOpen: false
  };
  const T = { term: null, fit: null, ws: null, seq: 0, connected: false, ro: null, themeObserver: null };
  const I = { job: null, timer: null, seq: 0 };

  function el(id) { return document.getElementById(id); }
  function esc(value) {
    if (typeof window.esc === 'function') return window.esc(value);
    return String(value == null ? '' : value).replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }
  function toastSafe(message, error) {
    if (typeof window.toast === 'function') window.toast(message, error);
    else if (error) console.error(message);
  }
  function fmtSize(bytes) {
    const n = Number(bytes || 0);
    if (!n) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0, v = n;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return (v >= 10 || i === 0 ? v.toFixed(0) : v.toFixed(1)) + ' ' + units[i];
  }
  function fmtTime(ts) {
    if (!ts) return '';
    try { return new Date(Number(ts) * 1000).toLocaleString(); } catch (e) { return ''; }
  }
  function joinPath(base, name) {
    const left = String(base || '/').replace(/\/+$/, '');
    return (left || '') + '/' + String(name || '').replace(/^\/+/, '');
  }
  function q(path) { return encodeURIComponent(String(path || '/')); }

  async function request(path, options) {
    const opts = Object.assign({}, options || {});
    const response = await fetch(path, opts);
    let data = {};
    try { data = await response.json(); } catch (e) { data = {}; }
    if (!response.ok) {
      if (response.status === 401 && typeof window.requireAuth === 'function') window.requireAuth();
      const detail = data.detail || data.error || ('请求失败 ' + response.status);
      const error = new Error(String(detail));
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function statePill(text, kind) {
    const node = el('serverStatePill');
    if (!node) return;
    node.textContent = text;
    node.className = 'svc-state' + (kind ? ' ' + kind : '');
  }
  function badge(text, kind) {
    const node = el('serverAgentBadge');
    if (!node) return;
    node.textContent = text;
    node.className = 'cnt' + (kind ? ' ' + kind : '');
  }

  function showPane(name) {
    const locked = el('serverLocked');
    const missing = el('serverMissing');
    const consoleBox = el('serverConsole');
    if (!locked || !missing || !consoleBox) return;
    locked.classList.toggle('hidden', name !== 'locked');
    missing.classList.toggle('hidden', name !== 'missing');
    consoleBox.classList.toggle('hidden', name !== 'console');
  }

  async function loadServerConsole(force) {
    if (S.loading) return;
    if (S.loaded && !force) return;
    S.loading = true;
    statePill('检测中', '');
    badge('检测中', '');
    try {
      const data = await request('/api/server/status');
      S.loaded = true;
      S.agentInstalled = !!data.agent_installed;
      S.agentError = data.agent_error || '';
      S.agentOutdated = !!data.agent_outdated;
      S.agentVersion = data.agent_version || '';
      S.agentMinVersion = data.agent_min_version || '';
      S.unlocked = !!data.unlocked;
      const hint = el('serverInstallHint');
      if (hint && data.install_hint) hint.textContent = data.install_hint;
      const mobile = el('msetServerVal');
      if (mobile) mobile.textContent = data.agent_error ? '异常' : data.agent_outdated ? '需升级' : data.agent_installed ? (data.unlocked ? '已解锁' : '已锁定') : '未安装';
      const title = el('serverMissingTitle');
      const desc = el('serverMissingDesc');
      if (!S.agentInstalled) {
        closeTerm();
        statePill('未安装', 'err');
        badge('未安装', '');
        if (title) title.textContent = '尚未检测到宿主 Agent';
        if (desc) desc.textContent = 'systemd + root 部署可以直接安装或升级 Agent，或修复；Docker 容器内不能提权，仍需在宿主机执行下面的命令。';
        const err = el('serverAgentError');
        if (err) err.textContent = '';
        showPane('missing');
        resumeInstall();
      } else if (S.agentError) {
        closeTerm();
        statePill('连接异常', 'err');
        badge('异常', '');
        if (title) title.textContent = '宿主 Agent 已安装，但连接失败';
        const err = el('serverAgentError');
        if (err) err.textContent = S.agentError;
        showPane('missing');
      } else if (S.agentOutdated) {
        closeTerm();
        statePill('需升级', 'warn');
        badge('需升级', 'warn');
        if (title) title.textContent = '宿主 Agent 版本过旧';
        if (desc) desc.textContent = '当前版本 ' + (S.agentVersion || '未知') + '，root 交互式终端需要 ' + (S.agentMinVersion || '1.2.0') + ' 及以上。输入面板密码后点下方按钮原位升级，账号、配置和已有文件不受影响。';
        const err = el('serverAgentError');
        if (err) err.textContent = '升级前文件管理仍可用，但终端会返回 403。';
        showPane('missing');
        resumeInstall();
      } else if (!S.unlocked) {
        closeTerm();
        statePill('已锁定', 'warn');
        badge('已锁定', '');
        showPane('locked');
        setTimeout(() => { const input = el('serverUnlockPw'); if (input) input.focus({ preventScroll: true }); }, 60);
      } else {
        statePill('已解锁', 'ok');
        badge('在线', 'ok');
        showPane('console');
        if (!S.entries.length) await loadPath(S.path);
      }
    } catch (error) {
      statePill('连接失败', 'err');
      badge('异常', '');
      const title = el('serverMissingTitle');
      if (title) title.textContent = '无法连接服务器管理';
      const err = el('serverAgentError');
      if (err) err.textContent = error.message || String(error);
      showPane('missing');
    } finally {
      S.loading = false;
    }
  }

  async function unlockServerConsole() {
    const input = el('serverUnlockPw');
    const button = el('serverUnlockBtn');
    const password = input ? input.value : '';
    if (!password) { toastSafe('请输入面板密码', true); return; }
    if (button) { button.disabled = true; button.textContent = '验证中…'; }
    try {
      await request('/api/server/unlock', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: password })
      });
      if (input) input.value = '';
      S.loaded = false;
      toastSafe('服务器管理已解锁');
      await loadServerConsole(true);
    } catch (error) {
      toastSafe(error.message || '解锁失败', true);
    } finally {
      if (button) { button.disabled = false; button.textContent = '解锁'; }
    }
  }

  async function lockServerConsole() {
    closeTerm();
    try { await request('/api/server/lock', { method: 'POST' }); } catch (e) {}
    S.unlocked = false;
    S.entries = [];
    S.loaded = false;
    await loadServerConsole(true);
  }

  function renderPath() {
    const box = el('serverPathBar');
    if (!box) return;
    const parts = String(S.path || '/').split('/').filter(Boolean);
    let html = '<button type="button" class="svc-crumb' + (parts.length ? '' : ' cur') + '" data-path="/" onclick="serverGoPath(this)">/</button>';
    let acc = '';
    parts.forEach((part, index) => {
      acc += '/' + part;
      if (index > 0) html += '<span class="svc-sep">/</span>';
      html += '<button type="button" class="svc-crumb' +
        (index === parts.length - 1 ? ' cur' : '') + '" data-path="' + esc(acc) +
        '" onclick="serverGoPath(this)">' + esc(part) + '</button>';
    });
    box.innerHTML = html;
  }

  function iconFor(type) {
    if (type === 'dir') return '<svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>';
    if (type === 'link') return '<svg viewBox="0 0 24 24"><path d="M10 13a5 5 0 0 0 7.1.1l2-2a5 5 0 0 0-7.1-7.1l-1.1 1.1"/><path d="M14 11a5 5 0 0 0-7.1-.1l-2 2A5 5 0 0 0 12 20l1.1-1.1"/></svg>';
    return '<svg viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></svg>';
  }

  function isArchiveName(name) {
    return /\.(zip|tar\.gz|tgz|tar)$/i.test(String(name || ''));
  }

  function renderFiles() {
    const box = el('serverFileList');
    if (!box) return;
    if (!S.entries.length) {
      S.selected.clear();
      box.innerHTML = '<div class="svc-empty">这个目录是空的</div>';
      updateSelectionBar();
      return;
    }
    const existing = new Set(S.entries.map(entry => entry.path));
    S.selected = new Set([...S.selected].filter(path => existing.has(path)));
    box.innerHTML = S.entries.map(entry => {
      const type = entry.type || 'file';
      const canEdit = type === 'file' && !entry.protected && !entry.readonly;
      const canDelete = !entry.protected && !entry.readonly;
      const canSelect = !entry.protected && type !== 'link';
      const checked = S.selected.has(entry.path) ? ' checked' : '';
      const actions = [];
      if (type === 'dir') actions.push('<button class="svc-act" data-path="' + esc(entry.path) + '" data-type="dir" onclick="serverOpenEntry(this)">打开</button>');
      if (type === 'file') actions.push('<button class="svc-act" data-path="' + esc(entry.path) + '" onclick="serverDownload(this.dataset.path)">下载</button>');
      if (canEdit) actions.push('<button class="svc-act" data-path="' + esc(entry.path) + '" onclick="serverEdit(this.dataset.path)">编辑</button>');
      if (type === 'file' && isArchiveName(entry.name) && !entry.protected && !entry.readonly) {
        actions.push('<button class="svc-act" data-path="' + esc(entry.path) + '" onclick="serverExtract(this.dataset.path)">解压</button>');
      }
      if (!entry.protected && !entry.readonly) {
        actions.push('<button class="svc-act" data-path="' + esc(entry.path) + '" data-mode="' + esc(entry.mode || '') + '" onclick="serverChmod(this)">权限</button>');
      }
      actions.push('<button class="svc-act" data-path="' + esc(entry.path) + '" data-name="' + esc(entry.name) + '" onclick="serverRename(this)">重命名</button>');
      if (canDelete) actions.push('<button class="svc-act del" data-path="' + esc(entry.path) + '" data-name="' + esc(entry.name) + '" onclick="serverDelete(this)">删除</button>');
      const meta = [type === 'dir' ? '目录' : type === 'link' ? '符号链接' : fmtSize(entry.size), fmtTime(entry.mtime), entry.mode || '', entry.protected ? '受保护' : '', entry.readonly ? '只读' : ''].filter(Boolean).join(' · ');
      return '<div class="svc-row ' + esc(type) + (checked ? ' is-selected' : '') + '">' +
        '<label class="svc-check"><input type="checkbox" data-path="' + esc(entry.path) + '"' + (canSelect ? '' : ' disabled') + checked + ' onchange="serverToggleSelect(this)"></label>' +
        '<span class="svc-ico">' + iconFor(type) + '</span>' +
        '<span class="svc-main"><button class="svc-name" data-path="' + esc(entry.path) + '" data-type="' + esc(type) + '" onclick="serverOpenEntry(this)">' + esc(entry.name) + '</button><span class="svc-meta">' + esc(meta) + '</span></span>' +
        '<span class="svc-row-actions">' + actions.join('') + '</span></div>';
    }).join('');
    updateSelectionBar();
  }

  function updateSelectionBar() {
    const bar = el('serverBatchBar');
    const count = el('serverSelCount');
    const all = el('serverSelectAll');
    if (count) count.textContent = '已选 ' + S.selected.size + ' 项';
    if (bar) bar.classList.toggle('hidden', !S.entries.length);
    if (all) {
      const selectable = S.entries.filter(entry => !entry.protected && entry.type !== 'link');
      all.checked = selectable.length > 0 && selectable.every(entry => S.selected.has(entry.path));
      all.indeterminate = S.selected.size > 0 && !all.checked;
    }
  }

  function toggleSelect(node) {
    const path = node && node.dataset ? node.dataset.path : '';
    if (!path) return;
    if (node.checked) S.selected.add(path); else S.selected.delete(path);
    const row = node.closest && node.closest('.svc-row');
    if (row) row.classList.toggle('is-selected', node.checked);
    updateSelectionBar();
  }

  function selectAll(checked) {
    S.selected.clear();
    if (checked) {
      S.entries.forEach(entry => {
        if (!entry.protected && entry.type !== 'link') S.selected.add(entry.path);
      });
    }
    renderFiles();
  }

  function clearSelection() {
    S.selected.clear();
    renderFiles();
  }

  function renderTrash() {
    const box = el('serverTrashList');
    if (!box) return;
    if (!S.trash.length) {
      box.innerHTML = '<div class="svc-empty">回收站是空的</div>';
      return;
    }
    box.innerHTML = S.trash.map(item => {
      const when = item.deleted_at ? fmtTime(item.deleted_at) : '';
      const original = item.original || '未知原始路径';
      const label = original.split('/').filter(Boolean).pop() || item.name;
      return '<div class="svc-row trash">' +
        '<span class="svc-ico">' + iconFor(item.type === 'dir' ? 'dir' : 'file') + '</span>' +
        '<span class="svc-main"><span class="svc-name as-text">' + esc(label) + '</span>' +
        '<span class="svc-meta">' + esc([original, item.type === 'dir' ? '目录' : fmtSize(item.size), when].filter(Boolean).join(' · ')) + '</span></span>' +
        '<span class="svc-row-actions">' +
        '<button class="svc-act" data-name="' + esc(item.name) + '" onclick="serverRestore(this.dataset.name)">恢复</button>' +
        '<button class="svc-act del" data-name="' + esc(item.name) + '" onclick="serverTrashDelete(this.dataset.name)">彻底删除</button>' +
        '</span></div>';
    }).join('');
  }

  async function loadTrash(open) {
    try {
      const data = await request('/api/server/files/trash');
      S.trash = Array.isArray(data.items) ? data.items : [];
      S.trashOpen = open !== false;
      const pane = el('serverTrashPane');
      if (pane) pane.classList.toggle('hidden', !S.trashOpen);
      renderTrash();
    } catch (error) {
      toastSafe(error.message || '读取回收站失败', true);
    }
  }

  function toggleTrash() {
    if (S.trashOpen) {
      S.trashOpen = false;
      const pane = el('serverTrashPane');
      if (pane) pane.classList.add('hidden');
      return;
    }
    loadTrash(true);
  }

  async function restore(name) {
    if (!name) return;
    try {
      const data = await request('/api/server/files/trash/restore', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: name })
      });
      toastSafe('已恢复到 ' + (data.path || '原位置'));
      await loadTrash(true);
      await loadPath(S.path);
    } catch (error) {
      toastSafe(error.message || '恢复失败', true);
    }
  }

  async function trashDelete(name) {
    const text = name ? '彻底删除这个条目？此操作不可恢复。' : '清空回收站？此操作不可恢复。';
    if (!window.confirm(text)) return;
    try {
      await request('/api/server/files/trash/delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(name ? { names: [name] } : { all: true })
      });
      toastSafe(name ? '已彻底删除' : '回收站已清空');
      await loadTrash(true);
    } catch (error) {
      toastSafe(error.message || '清理失败', true);
    }
  }

  async function loadPath(path) {
    const seq = ++S.loadSeq;
    const box = el('serverFileList');
    if (box) box.innerHTML = '<div class="svc-empty">读取中…</div>';
    try {
      const data = await request('/api/server/files?path=' + q(path));
      if (seq !== S.loadSeq) return;
      S.path = data.path || path;
      S.entries = Array.isArray(data.entries) ? data.entries : [];
      renderPath();
      renderFiles();
    } catch (error) {
      if (seq !== S.loadSeq) return;
      if (box) box.innerHTML = '<div class="svc-empty">' + esc(error.message || '读取失败') + '</div>';
      toastSafe(error.message || '读取目录失败', true);
    }
  }

  function goPath(node) {
    const path = node && node.dataset ? node.dataset.path : '/';
    if (path) loadPath(path);
  }

  function openEntry(node) {
    const path = node && node.dataset ? node.dataset.path : '';
    const type = node && node.dataset ? node.dataset.type : '';
    if (!path) return;
    if (type === 'dir') loadPath(path);
    else if (type === 'link') toastSafe('符号链接不能直接打开', true);
    else download(path);
  }

  function download(path) {
    window.location.href = '/api/server/files/download?path=' + q(path);
  }

  async function edit(path) {
    try {
      const data = await request('/api/server/files/read?path=' + q(path));
      S.editorPath = data.path || path;
      const box = el('serverEditor');
      const title = el('serverEditorPath');
      const text = el('serverEditorText');
      if (title) title.textContent = S.editorPath;
      if (text) text.value = data.content || '';
      if (box) { box.classList.remove('hidden'); box.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }
    } catch (error) {
      toastSafe(error.message || '读取文件失败', true);
    }
  }

  function closeEditor() {
    const box = el('serverEditor');
    if (box) box.classList.add('hidden');
    S.editorPath = '';
  }

  async function saveFile() {
    if (!S.editorPath) return;
    const text = el('serverEditorText');
    const button = el('serverSaveBtn');
    if (button) { button.disabled = true; button.textContent = '保存中…'; }
    try {
      await request('/api/server/files/write?path=' + q(S.editorPath), {
        method: 'PUT',
        headers: { 'Content-Type': 'text/plain; charset=utf-8' },
        body: text ? text.value : ''
      });
      toastSafe('文件已保存');
      await loadPath(S.path);
    } catch (error) {
      toastSafe(error.message || '保存失败', true);
    } finally {
      if (button) { button.disabled = false; button.textContent = '保存'; }
    }
  }

  async function newFolder() {
    const name = window.prompt('新文件夹名称');
    if (!name) return;
    const base = S.path;
    const path = joinPath(base, name.trim());
    try {
      await request('/api/server/files/mkdir', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: path })
      });
      toastSafe('文件夹已创建');
      if (S.path === base) await loadPath(base);
    } catch (error) {
      toastSafe(error.message || '创建失败', true);
    }
  }

  async function rename(node) {
    const oldPath = node && node.dataset ? node.dataset.path : '';
    const oldName = node && node.dataset ? node.dataset.name : '';
    if (!oldPath) return;
    const name = window.prompt('重命名为', oldName);
    if (!name || name === oldName) return;
    const base = S.path;
    const target = joinPath(base, name.trim());
    try {
      await request('/api/server/files/rename', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: oldPath, target: target })
      });
      toastSafe('已重命名');
      if (S.path === base) await loadPath(base);
    } catch (error) {
      toastSafe(error.message || '重命名失败', true);
    }
  }

  async function remove(node) {
    const path = node && node.dataset ? node.dataset.path : '';
    const name = node && node.dataset ? node.dataset.name : '';
    if (!path) return;
    if (!window.confirm('把「' + name + '」移到回收站？')) return;
    const base = S.path;
    try {
      await request('/api/server/files/delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paths: [path], permanent: false })
      });
      if (S.editorPath === path || String(S.editorPath || '').startsWith(String(path).replace(/\/+$/, '') + '/')) closeEditor();
      toastSafe('已移到回收站');
      if (S.path === base) await loadPath(base);
    } catch (error) {
      toastSafe(error.message || '删除失败', true);
    }
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename || 'download.bin';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  }

  async function archiveSelected(format) {
    if (!S.selected.size) { toastSafe('先勾选要打包的文件', true); return; }
    const fmt = format === 'tar.gz' ? 'tar.gz' : 'zip';
    const base = S.path === '/' ? 'root' : String(S.path).split('/').filter(Boolean).pop();
    const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, '');
    const name = base + '-' + stamp + '.' + fmt;
    try {
      const response = await fetch('/api/server/files/archive', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paths: [...S.selected], format: fmt, name: name })
      });
      if (!response.ok) {
        let data = {};
        try { data = await response.json(); } catch (e) {}
        throw new Error(data.detail || data.error || ('打包失败 ' + response.status));
      }
      downloadBlob(await response.blob(), name);
      toastSafe('打包完成，已开始下载');
    } catch (error) {
      toastSafe(error.message || '打包失败', true);
    }
  }

  async function deleteSelected() {
    if (!S.selected.size) return;
    if (!window.confirm('把选中的 ' + S.selected.size + ' 项移到回收站？')) return;
    try {
      const result = await request('/api/server/files/delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paths: [...S.selected], permanent: false })
      });
      S.selected.clear();
      toastSafe('已移入回收站 ' + (result.trash ? result.trash.length : '') + ' 项');
      await loadPath(S.path);
    } catch (error) {
      toastSafe(error.message || '批量删除失败', true);
    }
  }

  async function extract(path) {
    if (!path) return;
    const name = String(path).split('/').filter(Boolean).pop() || 'archive';
    const folder = name.replace(/\.(zip|tar\.gz|tgz|tar)$/i, '') || 'extracted';
    const dest = joinPath(S.path, folder);
    if (!window.confirm('解压到 ' + dest + ' ？已存在同名文件时不会覆盖。')) return;
    try {
      const result = await request('/api/server/files/extract', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: path, dest: dest, overwrite: false })
      });
      toastSafe('已解压 ' + (result.files || 0) + ' 个文件');
      await loadPath(S.path);
    } catch (error) {
      if (error.status === 409 && window.confirm(error.message + '\n覆盖已有文件后继续？')) {
        try {
          const result = await request('/api/server/files/extract', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: path, dest: dest, overwrite: true })
          });
          toastSafe('已解压 ' + (result.files || 0) + ' 个文件');
          await loadPath(S.path);
          return;
        } catch (again) { toastSafe(again.message || '解压失败', true); return; }
      }
      toastSafe(error.message || '解压失败', true);
    }
  }

  async function chmod(node) {
    const path = node && node.dataset ? node.dataset.path : '';
    const current = node && node.dataset ? node.dataset.mode : '';
    if (!path) return;
    const mode = window.prompt('修改权限（八进制，例如 644 / 755）', current || '644');
    if (!mode) return;
    try {
      const data = await request('/api/server/files/chmod', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: path, mode: mode.trim() })
      });
      toastSafe('权限已改为 ' + (data.mode || mode));
      await loadPath(S.path);
    } catch (error) {
      toastSafe(error.message || '修改权限失败', true);
    }
  }

  function pickUpload() {
    const input = el('serverUploadInput');
    if (input) { input.value = ''; input.click(); }
  }

  function emptyTrash() { return trashDelete(''); }

  function setUploadState(text, kind) {
    const box = el('serverUploadState');
    if (!box) return;
    box.textContent = text || '';
    box.className = 'svc-upload-state' + (kind ? ' ' + kind : '') + (text ? '' : ' hidden');
  }

  async function uploadOne(file, overwrite) {
    const target = joinPath(S.path, file.name);
    const response = await fetch('/api/server/files/upload?path=' + q(target) + '&overwrite=' + (overwrite ? 'true' : 'false'), {
      method: 'PUT', body: file,
      headers: { 'Content-Type': 'application/octet-stream' }
    });
    let data = {};
    try { data = await response.json(); } catch (e) {}
    return { response: response, data: data };
  }

  async function uploadChunked(file, overwrite) {
    const target = joinPath(S.path, file.name);
    const initResponse = await fetch('/api/server/files/upload/init', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: target, size: file.size, overwrite: !!overwrite })
    });
    let init = {};
    try { init = await initResponse.json(); } catch (e) {}
    if (!initResponse.ok) {
      const error = new Error(init.detail || init.error || ('初始化上传失败 ' + initResponse.status));
      error.status = initResponse.status;
      throw error;
    }
    const uploadId = init.upload_id;
    let offset = Number(init.offset || 0);
    const chunkSize = 4 * 1024 * 1024;
    while (offset < file.size) {
      const next = Math.min(file.size, offset + chunkSize);
      const response = await fetch('/api/server/files/upload/chunk?upload_id=' + q(uploadId) + '&offset=' + offset, {
        method: 'PUT', body: file.slice(offset, next),
        headers: { 'Content-Type': 'application/octet-stream' }
      });
      if (response.status === 409) {
        // 服务端已有更多分片（页面刷新/重试）：重新对齐后继续，不重复写。
        const retryResponse = await fetch('/api/server/files/upload/init', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: target, size: file.size, overwrite: !!overwrite })
        });
        const retry = await retryResponse.json().catch(() => ({}));
        if (!retryResponse.ok) throw new Error(retry.detail || '上传任务已失效');
        offset = Number(retry.offset || 0);
        continue;
      }
      let data = {};
      try { data = await response.json(); } catch (e) {}
      if (!response.ok) throw new Error(data.detail || data.error || ('分片上传失败 ' + response.status));
      offset = Number(data.offset || next);
      const percent = file.size ? Math.floor(offset * 100 / file.size) : 100;
      setUploadState('上传 ' + file.name + ' · ' + percent + '%');
    }
    const completeResponse = await fetch('/api/server/files/upload/complete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ upload_id: uploadId })
    });
    let complete = {};
    try { complete = await completeResponse.json(); } catch (e) {}
    if (!completeResponse.ok) throw new Error(complete.detail || complete.error || ('完成上传失败 ' + completeResponse.status));
    return complete;
  }

  async function uploadFiles(files) {
    const list = Array.from(files || []);
    if (!list.length) return;
    let ok = 0;
    for (const file of list) {
      try {
        if (file.size > 4 * 1024 * 1024) {
          try {
            await uploadChunked(file, false);
          } catch (error) {
            if (error.status !== 409) throw error;
            if (!window.confirm('「' + file.name + '」已存在，覆盖？')) continue;
            await uploadChunked(file, true);
          }
        } else {
          let result = await uploadOne(file, false);
          if (result.response.status === 409) {
            if (!window.confirm('「' + file.name + '」已存在，覆盖？')) continue;
            result = await uploadOne(file, true);
          }
          if (!result.response.ok) throw new Error(result.data.detail || result.data.error || ('上传失败 ' + result.response.status));
        }
        ok++;
      } catch (error) {
        toastSafe(file.name + '：' + (error.message || '上传失败'), true);
      }
    }
    setUploadState('');
    if (ok) toastSafe('已上传 ' + ok + ' 个文件');
    await loadPath(S.path);
  }

  function termState(text, kind) {
    const node = el('serverTermState');
    if (!node) return;
    node.textContent = text;
    node.className = 'svc-term-state' + (kind ? ' ' + kind : '');
  }

  function syncTermDims() {
    const node = el('serverTermDims');
    if (!node || !T.term) return;
    node.textContent = ' — ' + T.term.cols + '×' + T.term.rows;
  }

  function termFit() {
    if (!T.fit) return;
    const wrap = el('serverTermWrap');
    if (!wrap || wrap.clientWidth < 40 || wrap.clientHeight < 40) return;
    try { T.fit.fit(); syncTermDims(); } catch (e) {}
  }

  function termCssVar(style, name, fallback) {
    const value = style.getPropertyValue(name);
    return (value || '').trim() || fallback;
  }

  function termTheme() {
    const root = document.documentElement;
    const light = root.dataset.theme === 'light';
    const style = getComputedStyle(root);
    const palette = light ? {
      black: '#495057', red: '#c92a2a', green: '#087f5b', yellow: '#a16207',
      blue: '#1864ab', magenta: '#862e9c', cyan: '#0b7285', white: '#343a40',
      brightBlack: '#868e96', brightRed: '#e03131', brightGreen: '#0ca678',
      brightYellow: '#d9820b', brightBlue: '#4263eb', brightMagenta: '#7048e8',
      brightCyan: '#1098ad', brightWhite: '#14171f'
    } : {
      black: '#3b4252', red: '#ff6b81', green: '#3ddc97', yellow: '#f7c948',
      blue: '#61afef', magenta: '#c678dd', cyan: '#56d4dd', white: '#d7dde8',
      brightBlack: '#6b7688', brightRed: '#ff8fa1', brightGreen: '#6ee7b7',
      brightYellow: '#fde68a', brightBlue: '#93c5fd', brightMagenta: '#d8b4fe',
      brightCyan: '#a5f3fc', brightWhite: '#f8fafc'
    };
    return Object.assign(palette, {
      background: termCssVar(style, '--panel', light ? '#ffffff' : '#11131a'),
      foreground: termCssVar(style, '--txt', light ? '#14171f' : '#dbe4ef'),
      cursor: termCssVar(style, '--acc', '#5b8cff'),
      cursorAccent: light ? '#ffffff' : '#080b11',
      selectionBackground: termCssVar(style, '--acc-soft2', light ? 'rgba(66,99,235,.18)' : 'rgba(91,140,255,.22)')
    });
  }

  function syncTermTheme() {
    if (!T.term || !T.term.options) return;
    const light = document.documentElement.dataset.theme === 'light';
    T.term.options.minimumContrastRatio = light ? 4.5 : 1;
    T.term.options.theme = termTheme();
  }

  function watchTermTheme() {
    if (T.themeObserver || typeof MutationObserver !== 'function') return;
    T.themeObserver = new MutationObserver(syncTermTheme);
    T.themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'data-palette'] });
  }

  function ensureTerm() {
    if (T.term) return true;
    if (typeof window.Terminal !== 'function' || !window.FitAddon || typeof window.FitAddon.FitAddon !== 'function') {
      termState('终端组件未加载', 'err');
      return false;
    }
    const compact = !!(window.matchMedia && window.matchMedia('(max-width: 560px)').matches);
    T.term = new window.Terminal({
      cursorBlink: true,
      cursorStyle: 'bar',
      cursorWidth: 2,
      fontFamily: 'SFMono-Regular, SF Mono, Menlo, Monaco, "Cascadia Code", Consolas, monospace',
      fontSize: compact ? 9 : 13,
      lineHeight: compact ? 1.35 : 1.3,
      minimumContrastRatio: document.documentElement.dataset.theme === 'light' ? 4.5 : 1,
      scrollback: 2000,
      allowTransparency: true,
      theme: termTheme()
    });
    T.fit = new window.FitAddon.FitAddon();
    T.term.loadAddon(T.fit);
    T.term.open(el('serverTerm'));
    watchTermTheme();
    syncTermTheme();
    syncTermDims();
    T.term.onData(data => {
      if (!T.ws || T.ws.readyState !== WebSocket.OPEN) return;
      T.ws.send(new TextEncoder().encode(data));
    });
    T.term.onResize(() => sendTermResize());
    if (window.ResizeObserver) {
      T.ro = new ResizeObserver(() => termFit());
      const screen = el('serverTermScreen');
      if (screen) T.ro.observe(screen);
    }
    return true;
  }

  function sendTermResize() {
    syncTermDims();
    if (!T.term || !T.ws || T.ws.readyState !== WebSocket.OPEN) return;
    T.ws.send(JSON.stringify({ type: 'resize', cols: T.term.cols, rows: T.term.rows }));
  }

  function sendTermKey(name) {
    const activeKey = document.activeElement;
    if (activeKey && activeKey.classList && activeKey.classList.contains('svc-key')) activeKey.blur();
    if (name === 'pgup' || name === 'pgdn') {
      if (T.term) {
        T.term.scrollPages(name === 'pgup' ? -1 : 1);
        T.term.focus({ preventScroll: true });
      }
      return;
    }
    const seq = {
      esc: '\x1b', tab: '\t', ctrlc: '\x03', ctrld: '\x04', ctrll: '\x0c',
      ctrlo: '\x0f', ctrlx: '\x18',
      ctrla: '\x01', ctrle: '\x05', ctrlr: '\x12', ctrlu: '\x15', ctrlk: '\x0b',
      left: '\x1b[D', up: '\x1b[A', down: '\x1b[B', right: '\x1b[C',
      home: '\x1b[H', end: '\x1b[F'
    }[name];
    if (seq == null) return;
    if (!T.ws || T.ws.readyState !== WebSocket.OPEN) {
      toastSafe('终端未连接', true);
      return;
    }
    T.ws.send(new TextEncoder().encode(seq));
    if (T.term) T.term.focus({ preventScroll: true });
  }

  function bindTermKeyPress() {
    const bar = document.querySelector('.svc-term-keys');
    if (!bar || bar.dataset.pressBound) return;
    bar.dataset.pressBound = '1';
    let releaseTimer = 0;
    const clearPressed = () => {
      clearTimeout(releaseTimer);
      document.querySelectorAll('.svc-key.is-pressed').forEach(node => node.classList.remove('is-pressed'));
    };
    bar.addEventListener('pointerdown', (event) => {
      const key = event.target && event.target.closest ? event.target.closest('.svc-key') : null;
      if (!key) return;
      clearTimeout(releaseTimer);
      document.querySelectorAll('.svc-key.is-pressed').forEach(node => node.classList.remove('is-pressed'));
      key.classList.add('is-pressed');
    });
    const release = () => {
      clearTimeout(releaseTimer);
      releaseTimer = setTimeout(clearPressed, 70);
    };
    window.addEventListener('pointerup', release, true);
    window.addEventListener('pointercancel', release, true);
  }

  function closeTerm() {
    T.seq++;
    if (T.ws) {
      const ws = T.ws;
      T.ws = null;
      try { ws.close(1000, 'close'); } catch (e) {}
    }
    T.connected = false;
    termState('未连接', '');
  }

  function connectTerm() {
    if (!ensureTerm()) return;
    closeTerm();
    const seq = T.seq;
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    let ws;
    try {
      ws = new WebSocket(proto + '//' + location.host + '/api/server/pty?cwd=%2F');
      ws.binaryType = 'arraybuffer';
    } catch (e) {
      termState('连接失败', 'err');
      return;
    }
    T.ws = ws;
    termState('连接中…', 'warn');
    ws.onopen = () => {
      if (seq !== T.seq) return;
      T.connected = true;
      termState('已连接 · root', 'ok');
      setTimeout(() => { termFit(); sendTermResize(); if (T.term) T.term.focus(); }, 30);
    };
    ws.onmessage = async event => {
      if (seq !== T.seq) return;
      if (typeof event.data === 'string') {
        let control = null;
        try { control = JSON.parse(event.data); } catch (e) {}
        if (control && control.type === 'error') {
          termState('连接失败', 'err');
          if (T.term) T.term.write('\r\n\x1b[31m' + String(control.message || '终端连接失败') + '\x1b[0m\r\n');
        }
        return;
      }
      let buffer = event.data;
      if (buffer instanceof Blob) buffer = await buffer.arrayBuffer();
      if (seq !== T.seq || !T.term) return;
      T.term.write(new Uint8Array(buffer));
    };
    ws.onerror = () => {
      if (seq === T.seq) termState('连接异常', 'err');
    };
    ws.onclose = event => {
      if (seq !== T.seq) return;
      T.connected = false;
      T.ws = null;
      if (event.code === 1000) termState('已断开', '');
      else termState('连接已断开，点重连', 'err');
    };
  }

  function reconnectTerm() {
    if (!S.unlocked) { toastSafe('请先解锁服务器管理', true); return; }
    closeTerm();
    connectTerm();
  }

  function clearTerm() {
    if (T.term) T.term.clear();
  }

  function setTab(tab) {
    S.tab = tab;
    document.querySelectorAll('[data-svc-tab]').forEach(node => {
      node.classList.toggle('on', node.dataset.svcTab === tab);
      node.setAttribute('aria-selected', node.dataset.svcTab === tab ? 'true' : 'false');
    });
    const files = el('serverFilesPane');
    const cmd = el('serverCmdPane');
    const term = el('serverTermPane');
    if (files) files.classList.toggle('hidden', tab !== 'files');
    if (cmd) cmd.classList.toggle('hidden', tab !== 'cmd');
    if (term) term.classList.toggle('hidden', tab !== 'term');
    if (tab === 'term') {
      ensureTerm();
      setTimeout(() => {
        termFit();
        if (!T.ws || T.ws.readyState > WebSocket.OPEN) connectTerm();
        if (T.term) T.term.focus();
      }, 30);
    }
  }

  function quickCommand(command) {
    const input = el('serverCmdInput');
    if (input) input.value = command;
    runCommand();
  }

  async function runCommand() {
    const input = el('serverCmdInput');
    const output = el('serverCmdOutput');
    const button = el('serverRunBtn');
    const command = input ? input.value.trim() : '';
    if (!command) { toastSafe('请输入命令', true); return; }
    if (output) { output.className = 'svc-output'; output.textContent = '执行中…'; }
    if (button) { button.disabled = true; button.textContent = '执行中…'; }
    try {
      const data = await request('/api/server/exec', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command: command, timeout: 30, cwd: '/' })
      });
      const parts = [];
      parts.push('退出码 ' + data.code + ' · 耗时 ' + data.duration + 's' + (data.timed_out ? ' · 已超时终止' : ''));
      if (data.stdout) parts.push('', data.stdout);
      if (data.stderr) parts.push('', '[stderr]', data.stderr);
      if (output) {
        output.className = 'svc-output ' + ((data.code === 0 && !data.timed_out) ? 'ok' : 'err');
        output.textContent = parts.join('\n');
      }
    } catch (error) {
      if (output) { output.className = 'svc-output err'; output.textContent = error.message || '执行失败'; }
    } finally {
      if (button) { button.disabled = false; button.textContent = '执行'; }
    }
  }

  function installState(text, kind) {
    const node = el('serverInstallState');
    if (!node) return;
    node.textContent = text;
    node.className = 'hint' + (kind ? ' ' + kind : '');
  }

  function installRender(job) {
    if (!job) return;
    I.job = job;
    const progress = el('serverInstallProgress');
    const bar = el('serverInstallBar');
    const pct = el('serverInstallPct');
    const step = el('serverInstallStep');
    const meta = el('serverInstallMeta');
    const output = el('serverInstallOutput');
    const button = el('serverInstallBtn');
    const running = job.status === 'running';
    const failed = job.status === 'error' || job.status === 'timeout';
    const done = job.status === 'ok';
    if (progress) progress.classList.remove('hidden');
    if (bar) bar.style.width = Math.max(0, Math.min(100, Number(job.progress) || 0)) + '%';
    if (pct) pct.textContent = Math.max(0, Math.min(100, Number(job.progress) || 0)) + '%';
    if (step) step.textContent = job.step_label || (running ? '安装中…' : (done ? '安装完成' : '安装失败'));
    if (meta) meta.textContent = '已用 ' + Math.floor(Number(job.elapsed) || 0) + ' 秒 · 页面可以关闭，安装会在后台继续；回来后自动续上进度。';
    const order = ['precheck', 'prepare', 'source', 'deps', 'service', 'start', 'done'];
    const current = done ? order.length - 1 : Math.max(0, order.indexOf(job.step || 'precheck'));
    document.querySelectorAll('[data-install-step]').forEach((node, index) => {
      node.classList.toggle('done', done || index < current);
      node.classList.toggle('on', running && index === current);
    });
    if (output) {
      output.classList.remove('hidden');
      output.className = 'svc-output' + (failed ? ' err' : (done ? ' ok' : ''));
      const text = String(job.output || '');
      output.textContent = text + (job.error && !done ? (text ? '\n\n' : '') + '[错误] ' + job.error : '');
      output.scrollTop = output.scrollHeight;
    }
    if (running) installState('安装中，请稍候…失败或断网都不会吞掉日志。', '');
    else if (done) installState('安装完成，正在重新检测宿主 Agent…', 'ok');
    else installState((job.error || '安装失败') + ' 可修正后重新安装。', 'err');
    if (button) {
      button.disabled = running;
      button.textContent = running ? '安装中…' : '安装 / 升级 Agent';
    }
  }

  async function installPoll(seq) {
    if (seq !== I.seq || !I.job) return;
    I.timer = null;
    const id = encodeURIComponent(I.job.job_id || '');
    try {
      const data = await request('/api/server/agent/install/status?job_id=' + id);
      if (seq !== I.seq) return;
      if (!data.job) {
        I.job = null;
        const button = el('serverInstallBtn');
        if (button) { button.disabled = false; button.textContent = '安装 / 升级 Agent'; }
        installState('安装任务状态已丢失（面板可能重启过），请重新点击安装或重新检测。', 'err');
        return;
      }
      installRender(data.job);
      if (data.job.status === 'running') {
        I.timer = setTimeout(() => installPoll(seq), 1200);
        return;
      }
      if (data.job.status === 'ok') {
        refreshAfterInstall(seq);
      }
    } catch (error) {
      if (seq !== I.seq) return;
      I.timer = setTimeout(() => installPoll(seq), 2000);
    }
  }

  async function refreshAfterInstall(seq) {
    // Agent 刚启动时 socket 可能晚几百毫秒出现，连续重试几次，避免停在“正在重新检测”。
    for (let attempt = 0; attempt < 6; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, attempt === 0 ? 700 : 1200));
      if (seq !== I.seq) return;
      S.loaded = false;
      try { await loadServerConsole(true); } catch (error) {}
      if (S.agentInstalled && !S.agentOutdated) return;
    }
    if (seq === I.seq) installState('安装已完成，但宿主 Agent 仍未就绪（未检测到或版本仍旧）；请点“重新检测”，或查看上方完整日志。', 'err');
  }

  function startInstallPoll(job) {
    I.seq++;
    if (I.timer) { clearTimeout(I.timer); I.timer = null; }
    installRender(job);
    if (job && job.status === 'running') installPoll(I.seq);
  }

  async function resumeInstall() {
    if (I.timer) return;
    try {
      const data = await request('/api/server/agent/install/status');
      const job = data.job;
      if (!job) return;
      // 成功任务不在这里回放，避免 Agent 后来又缺失时显示过期的“100% 完成”。
      if (job.status === 'ok') return;
      if (job.status !== 'running' && (Date.now() / 1000 - Number(job.finished_at || 0)) > 300) return;
      startInstallPoll(job);
    } catch (error) {
      // 未登录或状态接口不可达时保持缺省安装界面，不阻塞用户手动安装。
    }
  }

  async function installAgent() {
    const input = el('serverInstallPw');
    const button = el('serverInstallBtn');
    const output = el('serverInstallOutput');
    const password = input ? input.value : '';
    if (!password) {
      installState('请输入面板密码后再安装。', 'err');
      if (input) input.focus();
      toastSafe('请输入面板密码', true);
      return;
    }
    if (button) { button.disabled = true; button.textContent = '安装中…'; }
    installState('正在提交安装任务…', '');
    if (output) { output.classList.remove('hidden'); output.className = 'svc-output'; output.textContent = '正在创建后台安装任务…'; }
    try {
      const data = await request('/api/server/agent/install', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: password })
      });
      if (input) input.value = '';
      if (input) input.removeAttribute('aria-invalid');
      startInstallPoll(data.job);
      toastSafe(data.resumed ? '安装任务已在运行，已续上进度' : '安装任务已开始，可关闭页面');
    } catch (error) {
      const message = error.message || '安装失败';
      const wrong = error.status === 403 && /密码错误/.test(message);
      const text = wrong
        ? '面板密码错误，请重新输入。若确认密码正确，请清空后手动输入，避免浏览器自动填充旧密码。'
        : message;
      installState(text, 'err');
      if (output) { output.className = 'svc-output err'; output.textContent = text; }
      toastSafe(text, true);
      if (wrong && input) {
        input.setAttribute('aria-invalid', 'true');
        input.focus();
        try { input.select(); } catch (e) {}
      }
      if (button) { button.disabled = false; button.textContent = '安装 / 升级 Agent'; }
    }
  }

  function copyInstall() {
    const node = el('serverInstallHint');
    const text = node ? node.textContent : '';
    if (!text) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => toastSafe('安装命令已复制'), () => toastSafe('复制失败，请手动选择', true));
    } else {
      toastSafe('请手动选择命令复制', true);
    }
  }

  bindTermKeyPress();
  window.loadServerConsole = loadServerConsole;
  window.unlockServerConsole = unlockServerConsole;
  window.lockServerConsole = lockServerConsole;
  window.serverGoPath = goPath;
  window.serverOpenEntry = openEntry;
  window.serverDownload = download;
  window.serverEdit = edit;
  window.serverCloseEditor = closeEditor;
  window.serverSaveFile = saveFile;
  window.serverNewFolder = newFolder;
  window.serverRename = rename;
  window.serverDelete = remove;
  window.serverUploadPick = pickUpload;
  window.serverUploadFiles = uploadFiles;
  window.serverToggleSelect = toggleSelect;
  window.serverSelectAllRows = selectAll;
  window.serverClearSelection = clearSelection;
  window.serverDeleteSelected = deleteSelected;
  window.serverArchiveSelected = archiveSelected;
  window.serverToggleTrash = toggleTrash;
  window.serverRestore = restore;
  window.serverTrashDelete = trashDelete;
  window.serverTrashEmpty = emptyTrash;
  window.serverExtract = extract;
  window.serverChmod = chmod;
  window.serverSetTab = setTab;
  window.serverQuick = quickCommand;
  window.serverRunCommand = runCommand;
  window.serverInstallAgent = installAgent;
  window.serverTermReconnect = reconnectTerm;
  window.serverTermClear = clearTerm;
  window.serverTermKey = sendTermKey;
  window.serverCopyInstall = copyInstall;
  window.serverRefresh = function () { return loadPath(S.path); };
})();
