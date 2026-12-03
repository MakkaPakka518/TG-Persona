// 从 index.html 与仓库根目录 VERSION 生成可直传 Cloudflare Workers 的单文件 worker.js
// 修改 index.html 后运行：node build-worker.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const html = fs.readFileSync(path.join(here, 'index.html'), 'utf8');
const version = fs.readFileSync(path.join(here, '..', 'VERSION'), 'utf8').trim();

const template = `/**
 * TG Persona 官网 Cloudflare Worker 入口。
 * 由 build-worker.mjs 从 index.html 生成，请勿直接改这个文件。
 * 部署：在 Cloudflare Dashboard 新建 Worker 后粘贴本文件，或 npx wrangler deploy worker.js
 */
const FALLBACK_VERSION = __VERSION__;
const HTML = __HTML__;
const VERSION_URL = 'https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/VERSION';
const VERSION_RE = /^\\d+\\.\\d+\\.\\d+(?:[-+][A-Za-z0-9.-]+)?$/;

async function readCurrentVersion() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 3000);
  try {
    const response = await fetch(VERSION_URL, {
      signal: controller.signal,
      cf: { cacheTtl: 60, cacheEverything: true }
    });
    if (!response.ok) return FALLBACK_VERSION;
    const version = (await response.text()).trim();
    return VERSION_RE.test(version) ? version : FALLBACK_VERSION;
  } catch (err) {
    return FALLBACK_VERSION;
  } finally {
    clearTimeout(timer);
  }
}

const HTML_HEADERS = {
  'content-type': 'text/html; charset=utf-8',
  'cache-control': 'no-store',
  'x-content-type-options': 'nosniff',
  'referrer-policy': 'strict-origin-when-cross-origin'
};

const TEXT_HEADERS = {
  'content-type': 'text/plain; charset=utf-8',
  'cache-control': 'no-store',
  'x-content-type-options': 'nosniff'
};

export default {
  async fetch(request) {
    const method = request.method;
    if (method !== 'GET' && method !== 'HEAD') {
      return new Response(method === 'HEAD' ? null : 'Method Not Allowed\\n', {
        status: 405,
        headers: { ...TEXT_HEADERS, allow: 'GET, HEAD' }
      });
    }

    const url = new URL(request.url);
    const head = method === 'HEAD';
    const pathname = url.pathname;

    // 页面里的版本探测会依次请求 ../VERSION 和 ./VERSION。
    // 同时兼容根路径与 /site/ 这类子路径部署。
    // 优先读取 GitHub 上的最新 VERSION；失败时回退到构建时版本。
    if (pathname === '/VERSION' || pathname.endsWith('/VERSION')) {
      const version = await readCurrentVersion();
      return new Response(head ? null : version + '\\n', { headers: TEXT_HEADERS });
    }

    if (pathname === '/' || pathname.endsWith('/') || pathname.endsWith('/index.html')) {
      return new Response(head ? null : HTML, { headers: HTML_HEADERS });
    }

    return new Response(head ? null : 'Not Found\\n', { status: 404, headers: TEXT_HEADERS });
  }
};
`;

const worker = template
  .replace('__VERSION__', () => JSON.stringify(version))
  .replace('__HTML__', () => JSON.stringify(html));

fs.writeFileSync(path.join(here, 'worker.js'), worker);
console.log(`worker.js 已生成：${version}，HTML ${html.length} 字符，worker ${worker.length} 字符`);
