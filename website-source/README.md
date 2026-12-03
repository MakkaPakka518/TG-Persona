# TG Persona 官网源码（归档）

这里只保存官网源码，方便后续修改和找回。

- `index.html`：单文件官网，CSS / JS 全部内联，无构建步骤。
- 不被应用加载，不挂到 `web/`，也不参与面板、任务、签到等运行逻辑。
- 已加入仓库根目录 `.dockerignore`，不会进入 Docker 镜像。
- 普通安装仍会随仓库 clone 到服务器，但只是静态文件，安装脚本和应用都不会执行或引用它。
- 预览：在仓库根目录运行 `python3 -m http.server 8000`，打开 `http://localhost:8000/website-source/index.html`。
- 版本号运行时读取仓库根目录的 `VERSION`；直接双击 `file://` 打开时会改读 GitHub 上的 `VERSION`。
