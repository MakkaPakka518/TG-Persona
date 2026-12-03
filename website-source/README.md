# TG Persona 官网源码

这里只保存官网源码，方便后续修改和找回。官网是纯静态单页，不依赖后端，也不参与面板、任务、签到等运行逻辑。

- `index.html`：单文件官网，CSS / JS 全部内联，无构建步骤；支持深色 / 浅色主题，默认深色，顶部按钮切换，选择保存在 `localStorage` 的 `tgp-site-theme`。
- `worker.js`：由 `index.html` 生成的 Cloudflare Workers 单文件入口，可直接粘贴部署；`/VERSION` 优先读取 GitHub 最新 `VERSION`（缓存 60 秒），读取失败时回退到生成时版本。
- `build-worker.mjs`：修改 `index.html` 后，用它重新生成 `worker.js`；`VERSION` 只在生成时写入兜底版本。
- 不被应用加载，不挂到 `web/`，也不参与应用运行逻辑。
- 已加入仓库根目录 `.dockerignore`，不会进入 Docker 镜像。
- 普通安装仍会随仓库 clone 到服务器，但只是静态文件，安装脚本和应用都不会执行或引用它。
- 版本号运行时读取仓库根目录的 `VERSION`；直接双击 `file://` 打开时会改读 GitHub 上的 `VERSION`。

## 方式一：Cloudflare Workers

适合不想自己维护服务器、直接用一个 `workers.dev` 域名或自定义域名上线的情况。

1. 修改页面后，在 `website-source/` 下重新生成 Worker：

   ```bash
   node build-worker.mjs
   ```

2. 部署 `worker.js`，二选一：

   - Cloudflare Dashboard → Workers & Pages → 创建 Worker → 编辑代码，把 `worker.js` 全文粘贴进去 → Deploy。
   - 或使用 Wrangler：

     ```bash
     cd website-source
     npx wrangler deploy worker.js --name tg-persona-site
     ```

3. 打开 Worker 域名即可。`/` 返回官网 HTML，`/VERSION` 优先返回 GitHub 上的当前版本号，更新 `VERSION` 后无需重新生成 Worker 即可刷新页面徽章（最多约 1 分钟缓存）。

`worker.js` 已经把 HTML 内嵌在文件里，部署时不需要再上传其他静态资源；但每次改动 `index.html` 后都要重新生成，否则 Worker 里仍是旧页面。只改 `VERSION` 时不需要重新生成 Worker，`/VERSION` 会动态读取。也支持挂到 `/site/` 这类子路径，页面会通过 `./VERSION` 回退读取子路径下的版本号。

### 用 GitHub Actions 生成

不想在本地装 Node 时，可以直接在仓库里手动跑：

1. GitHub → Actions → 左侧「手动生成 Cloudflare Worker 单文件」→ Run workflow。
2. 运行完成后，在本页底部 Artifacts 下载 `tg-persona-worker.zip`，解压得到 `worker.js`。
3. 把 `worker.js` 整段粘贴到 Cloudflare Worker，Deploy 即可。

这个 workflow 只读仓库，不会自动提交 `worker.js`，也不会自动部署到 Cloudflare；如果希望仓库里的 `worker.js` 也同步更新，下载后替换并提交即可。运行摘要里也会直接给出下载和部署入口。

## 方式二：VPS / 任意静态站点

适合已经有 Nginx、Caddy 或对象存储，想把 HTML 直接当静态文件托管的情况。

1. 把 `index.html` 和仓库根目录的 `VERSION` 放到同一个站点目录，例如：

   ```text
   /var/www/tg-persona/
   ├── index.html
   └── VERSION
   ```

2. 用 Nginx / Caddy 指向该目录即可，不需要 Node、Python 或任何构建步骤。

3. 版本徽章优先读取页面上一级的 `../VERSION`，找不到时读取同目录 `./VERSION`，所以把 `VERSION` 和 `index.html` 放在一起最稳。

## 本地预览

在仓库根目录运行：

```bash
python3 -m http.server 8000
```

打开 `http://localhost:8000/website-source/index.html`。
