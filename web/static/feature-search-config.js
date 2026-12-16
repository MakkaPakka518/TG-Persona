/* 全局功能搜索清单
 *
 * 这里是唯一的搜索索引。以后新增页面、折叠区、弹窗或设置项时，
 * 必须同步在 ITEMS 里登记；alias 写用户会搜的词，py 写名称的拼音首字母。
 *
 * 字段说明：
 *   key            唯一标识，也用于“最近使用”存储。
 *   name           搜索结果里显示的功能名。
 *   path           面包屑路径，例如 ['自动','观看保号','保活中心']。
 *   tab            goTab() 的页面名。
 *   target         CSS 选择器或元素 id；点击后滚动并高亮它。
 *   aliases        别名关键词，中英文都行，不区分大小写。
 *   py             拼音首字母，例如 签到 -> qd，保号 -> bh。
 *   settingsGroup  移动端设置页的入口卡片 id；用于先打开设置详情。
 *   autoCat        移动端自动化分类 key；用于先进入分类再展开卡片。
 *   autoTarget     移动端自动化的卡片 id；默认等于 target。
 *   aiTool         AI 助手内的 tab key，先切换到对应工具。
 *   open           需要先切换的原页签或打开的只读弹窗函数名（不执行保存/提交）。
 *   openArg        传给 open 函数的参数，例如 setLearnPane 的 pane key。
 *   locked         功能仍受原解锁流程保护，搜索只定位，不绕过。
 *   lockTarget     未解锁时的回退定位，例如 serverLocked。
 */
(function () {
  'use strict';

  function f(key, name, path, tab, target, icon, aliases, py, extra) {
    var item = {
      key: key,
      name: name,
      path: path,
      tab: tab,
      target: target,
      icon: icon,
      aliases: aliases || [],
      py: py || ''
    };
    if (extra) Object.keys(extra).forEach(function (k) { item[k] = extra[k]; });
    return item;
  }

  var ITEMS = [
    /* ---------- 总览 ---------- */
    f('page-overview', '总览', ['总览'], 'overview', 'tab-overview', 'grid', ['首页', '概览', 'dashboard', 'home'], 'zl'),
    f('overview-dash', '今日驾驶舱', ['总览', '今日驾驶舱'], 'overview', '#tab-overview .dash-stats', 'bolt', ['驾驶舱', '今日执行', '统计', 'today'], 'jrjs'),
    f('overview-health', '任务健康中心', ['总览', '任务健康中心'], 'overview', '#healthCats', 'shield', ['健康', '异常', '失败任务', 'health'], 'rwjkzx'),
    f('overview-sys', '系统负载', ['总览', '系统负载'], 'overview', '#sysMeter', 'server', ['负载', 'cpu', '内存', '磁盘', 'system'], 'xtfz'),
    f('overview-account', '账号状态', ['总览', '账号状态'], 'overview', '#ovStatus', 'users', ['账号', '在线', '离线', 'account'], 'zhzt'),
    f('overview-demo', '功能演示', ['总览', '功能演示'], 'overview', '#featureDemo', 'spark', ['演示', 'demo', '预览', '动画'], 'gnys'),
    f('overview-flood', '冷却与流控', ['总览', '冷却与流控'], 'overview', '#floodBar', 'shield', ['冷却', '限流', 'floodwait', '风控'], 'lqylk'),
    f('overview-login', '未登录引导', ['总览', '未登录引导'], 'overview', '#ovNoTg', 'key', ['登录', '扫码', 'telegram', 'tg'], 'wdlz'),

    /* ---------- 自动化：抢注册 ---------- */
    f('page-autos', '自动化', ['自动'], 'autos', 'tab-autos', 'bolt', ['任务', '自动化', 'autos', 'robot'], 'zdh'),
    f('auto-register', '抢注册', ['自动', '抢注册'], 'autos', 'registerHubCard', 'key', ['注册', '抢注', 'register', '抢号'], 'qzc'),
    f('auto-timed-register', '定时抢注', ['自动', '抢注册', '定时抢注'], 'autos', 'timedRegisterCard', 'clock', ['定时抢注', '秒杀', '指定秒', 'timed'], 'dsqz', {autoCat: 'register'}),
    f('auto-link-register', '群链接抢注', ['自动', '抢注册', '群链接抢注'], 'autos', 'linkRegisterCard', 'link', ['链接', '入群链接', 'link'], 'qljqz', {autoCat: 'register'}),
    f('auto-code-register', '群兑换码抢注', ['自动', '抢注册', '群兑换码抢注'], 'autos', 'codeRegisterCard', 'code', ['兑换码', 'cdk', 'code'], 'qdhmqz', {autoCat: 'register'}),
    f('auto-button-register', '群按钮开注', ['自动', '抢注册', '群按钮开注'], 'autos', 'buttonRegisterCard', 'button', ['按钮', '开注', 'button'], 'qannkz', {autoCat: 'register'}),
    f('auto-cc-register', 'CC 抢注', ['自动', '抢注册', 'CC 抢注'], 'autos', 'ccRegisterCard', 'cc', ['cc', 'cc抢注', '验证码'], 'ccqz', {autoCat: 'register'}),
    f('auto-grab-monitor', '抢注监控', ['自动', '抢注册', '抢注监控'], 'autos', 'grabMonitorCard', 'monitor', ['监控', '抢注', 'monitor'], 'qzjk', {autoCat: 'register'}),

    /* ---------- 自动化：互动 ---------- */
    f('auto-redpacket', '抢红包', ['自动', '抢红包'], 'autos', 'redpacketCard', 'gift', ['红包', '抢包', 'redpacket'], 'qhb'),
    f('auto-game', '群游戏', ['自动', '群游戏'], 'autos', 'gameCard', 'game', ['游戏', '答题', '古诗填空', '从众跟答', 'game'], 'qyx'),
    f('auto-water', 'AI 水群', ['自动', 'AI 水群'], 'autos', 'waterAiCard', 'water', ['水群', '聊天', 'ai', '自动接话'], 'aisq'),

    /* ---------- 自动化：签到 ---------- */
    f('auto-signin', '定时签到', ['自动', '定时签到'], 'autos', 'signinCard', 'check', ['签到', '打卡', '每日签到', 'checkin', 'signin', 'qiandao', 'dk'], 'dsqd dk qd', {weight: 3}),
    f('auto-bot-signin', 'BOT 签到', ['自动', '定时签到', 'BOT 签到'], 'autos', 'botSigninCard', 'bot', ['bot', '签到', '打卡', '机器人签到'], 'botqd', {autoCat: 'signin'}),
    f('auto-poem-signin', '群诗词签到', ['自动', '定时签到', '群诗词签到'], 'autos', 'poemSigninCard', 'book', ['诗词', '古诗', '签到', 'poem'], 'qscqd', {autoCat: 'signin'}),
    f('auto-guard', '防群验证', ['自动', '定时签到', '防群验证'], 'autos', 'guardFold', 'shield', ['防验证', '群验证', 'guard'], 'fqyz', {autoCat: 'signin'}),
    f('auto-cf-signin', 'MiniApp 签到', ['自动', '定时签到', 'MiniApp 签到'], 'autos', 'cfFold', 'monitor', ['cf', 'miniapp', '小程序', '签到'], 'miniappqd', {autoCat: 'signin'}),
    f('auto-cf-env', 'MiniApp 浏览器环境', ['自动', '定时签到', 'MiniApp 签到', '浏览器环境'], 'autos', 'cfEnvBox', 'monitor', ['ua', 'user agent', '窗口', 'viewport', '时区', '设备', 'pixel', 'iphone'], 'miniapp huanjing', {autoCat: 'signin', open: 'openCfForm'}),
    f('auto-cf-ai', 'MiniApp AI 操控', ['自动', '定时签到', 'MiniApp 签到', 'AI 操控'], 'autos', 'cfAiMode', 'spark', ['ai签到', 'ai 操控', 'cf验证', 'turnstile', '小程序签到'], 'ai miniapp', {autoCat: 'signin', open: 'openCfForm'}),
    f('auto-web-signin', 'WEB 签到', ['自动', '定时签到', 'WEB 签到'], 'autos', 'webSigninCard', 'web', ['web', '网页签到', '账号密码', '签到'], 'webqd', {autoCat: 'signin'}),
    f('auto-batch', '批量操作', ['自动', '定时签到', '批量操作'], 'autos', 'batchOpsCard', 'list', ['批量', '批量改', 'batch'], 'plcz', {autoCat: 'signin'}),

    /* ---------- 自动化：工具 ---------- */
    f('auto-test', '测能力', ['自动', '测能力'], 'autos', 'aiTestCard', 'test', ['能力测试', '测试', 'test'], 'cnl'),
    f('auto-test-captcha', '验证码识别', ['自动', '测能力', '验证码识别'], 'autos', 'aiTestCard', 'test', ['验证码', 'captcha', 'ocr', '识别'], 'yzmsb'),
    f('auto-test-image', '图片识别', ['自动', '测能力', '图片识别'], 'autos', 'aiTestCard', 'image', ['图片', '看图', 'vision', '识别'], 'tpsb'),
    f('auto-test-poem', '古诗填空', ['自动', '测能力', '古诗填空'], 'autos', 'aiTestCard', 'book', ['古诗', '填空', '诗词', 'poem'], 'gstk'),

    /* ---------- 自动化：保号 ---------- */
    f('auto-keepalive', '群聊保号', ['自动', '群聊保号'], 'autos', 'keepaliveCard', 'chat', ['保号', '群聊', '发言', '活跃', 'keepalive'], 'qlbh'),
    f('auto-emby', '观看保号', ['自动', '观看保号'], 'autos', 'embyKaCard', 'play', ['保号', '观看', 'emby', '挂机', '刷观看', 'watch', 'play'], 'gkbh bh gk emby', {weight: 6}),
    f('auto-ka-center', '保活中心', ['自动', '观看保号', '保活中心'], 'autos', '#kaCenter .autof-card', 'monitor', ['保号', '观看', '预演', '播放', 'emby', '中心'], 'bhzx bh gk emby', {open: 'openKaCenter', weight: 5, mobileAuto: false}),

    /* ---------- 自动化：自定义与 AI ---------- */
    f('auto-custom', '自定义任务', ['自动', '自定义'], 'autos', 'customCard', 'custom', ['自定义', 'custom', '模块化', '步骤'], 'zdyrw'),
    f('auto-ai', 'AI 助手', ['自动', 'AI 助手'], 'autos', 'aiAssistantCard', 'spark', ['ai', '助手', '生成任务', '试跑', '体检'], 'aizs', {autoCat: 'tool'}),
    f('ai-draft', 'AI 生成任务', ['自动', 'AI 助手', '生成任务'], 'autos', 'aiAssistantCard', 'spark', ['生成任务', '建任务', 'ai', 'draft'], 'scrw', {autoCat: 'tool', aiTool: 'draft'}),
    f('ai-run', 'AI 试跑', ['自动', 'AI 助手', 'AI 试跑'], 'autos', 'aiAssistantCard', 'play', ['试跑', '演练', 'run', '试运行'], 'aisp', {autoCat: 'tool', aiTool: 'run'}),
    f('ai-audit', '全局体检', ['自动', 'AI 助手', '全局体检'], 'autos', 'aiAssistantCard', 'shield', ['体检', '巡检', 'audit', '检查'], 'qjtj', {autoCat: 'tool', aiTool: 'audit'}),
    f('ai-bulk', '批量改配置', ['自动', 'AI 助手', '批量改配置'], 'autos', 'aiAssistantCard', 'list', ['批量改', '批量配置', 'bulk'], 'plgpz', {autoCat: 'tool', aiTool: 'bulk'}),
    f('ai-upgrade', '升级管家', ['自动', 'AI 助手', '升级管家'], 'autos', 'aiAssistantCard', 'upgrade', ['升级', '更新管家', 'upgrade'], 'sjgj', {autoCat: 'tool', aiTool: 'upgrade'}),
    f('ai-persona', '人格调音台', ['自动', 'AI 助手', '人格调音台'], 'autos', 'aiAssistantCard', 'spark', ['人格', '调音', '人设', 'persona'], 'rgdyt', {autoCat: 'tool', aiTool: 'persona'}),

    /* ---------- 群组 ---------- */
    f('page-groups', '群组', ['群组'], 'groups', 'tab-groups', 'users', ['群', '群聊', 'groups'], 'qz'),
    f('groups-list', '群组列表', ['群组', '群组列表'], 'groups', 'groupListCard', 'list', ['群列表', '群组', 'list'], 'qzlb'),
    f('groups-search', '搜索群组', ['群组', '搜索群组'], 'groups', 'gSearch', 'search', ['搜索', '找群', 'search'], 'ssqz'),
    f('groups-filter', '群组筛选', ['群组', '筛选'], 'groups', 'gFilter', 'filter', ['筛选', '过滤', 'filter'], 'sx'),
    f('groups-batch-add', '批量加入群组', ['群组', '批量加入'], 'groups', 'gBatchAdd', 'plus', ['批量加入', '加群', 'batch'], 'pljr'),
    f('groups-batch', '群组批量操作', ['群组', '批量操作'], 'groups', 'gBatchToggle', 'list', ['批量操作', '批量', 'batch'], 'plcz'),

    /* ---------- 关键词 ---------- */
    f('page-rules', '关键词', ['关键词'], 'rules', 'tab-rules', 'filter', ['规则', '关键词', 'rules', 'keyword'], 'gjc'),
    f('rules-list', '关键词规则', ['关键词', '关键词规则'], 'rules', 'ruleSummary', 'list', ['关键词', '规则', 'keyword', 'rule'], 'gjcgz'),
    f('rules-regex', '匹配方式', ['关键词', '关键词规则', '匹配方式'], 'rules', 'rRegex', 'filter', ['匹配', '正则', 'regex', 'match'], 'ppfs'),
    f('rules-reply', '回复内容', ['关键词', '关键词规则', '回复内容'], 'rules', 'rValue', 'chat', ['回复', '内容', 'reply'], 'hfnr'),
    f('rules-react', '表情回应', ['关键词', '关键词规则', '表情回应'], 'rules', 'rReact', 'spark', ['表情', '回应', 'reaction', 'emoji'], 'bqhy'),
    f('rules-new', '新增关键词规则', ['关键词', '关键词规则', '新增规则'], 'rules', 'af-rule', 'plus', ['新增', '添加规则', 'new rule'], 'xzgz', {open: 'openRuleForm'}),

    /* ---------- 日志 ---------- */
    f('page-logs', '日志', ['日志'], 'logs', 'tab-logs', 'list', ['日志', '记录', 'logs'], 'rz'),
    f('logs-search', '日志搜索', ['日志', '日志搜索'], 'logs', 'logQ', 'search', ['搜索日志', '查日志', 'search'], 'rzss'),
    f('logs-kind', '日志分类', ['日志', '日志分类'], 'logs', 'logSeg', 'filter', ['分类', '筛选', 'kind'], 'rzfl'),
    f('logs-more', '更多日志分类', ['日志', '更多分类'], 'logs', 'logKindMore', 'filter', ['更多', '分类', 'more'], 'gdfl'),
    f('logs-actions', '操作中心', ['日志', '操作中心'], 'logs', 'actCenterCard', 'bolt', ['操作', '中心', 'actions'], 'czzx'),
    f('logs-persona', '人物画像', ['日志', '人物画像'], 'logs', 'personaCenter', 'users', ['画像', '人物', 'persona'], 'rwhx'),

    /* ---------- 设置：主题与组件 ---------- */
    f('page-settings', '设置', ['设置'], 'settings', 'tab-settings', 'gear', ['设置', '配置', 'settings'], 'sz'),
    f('settings-appearance', '主题与组件', ['设置', '主题与组件'], 'settings', 'appearanceCard', 'palette', ['主题', '皮肤', '深色', '浅色', '暗色', '亮色', '组件', '像素', '专注', '手绘'], 'ztyzj', {settingsGroup: 'appearanceCard'}),
    f('settings-theme-color', '主题色', ['设置', '主题与组件', '主题色'], 'settings', 'themeColorStatus', 'palette', ['颜色', '主题色', '苍绿', '墨纸', '罐景', '配色'], 'zts', {settingsGroup: 'appearanceCard'}),
    f('settings-theme', '昼夜切换', ['设置', '主题与组件', '昼夜'], 'settings', 'btnTheme', 'sun', ['主题', '深色', '浅色', '日间', '夜间', 'dark', 'light'], 'zyqh', {settingsGroup: 'appearanceCard', open: 'setAppearanceTab', openArg: 'theme'}),
    f('settings-component', '组件样式', ['设置', '主题与组件', '组件'], 'settings', '#appearanceCard .comp-grid', 'layers', ['组件', '皮肤', '像素', '专注', '手绘', 'component'], 'zjys', {settingsGroup: 'appearanceCard', open: 'setAppearanceTab', openArg: 'component'}),
    f('settings-nav', '底部导航', ['设置', '主题与组件', '底部导航'], 'settings', '#appearanceCard .dock-grid', 'grid', ['导航', '底栏', 'tabbar', 'nav'], 'dbdh', {settingsGroup: 'appearanceCard', open: 'setAppearanceTab', openArg: 'component'}),
    f('settings-history', '历史版本', ['设置', '系统与更新', '历史版本'], 'settings', 'updHistory', 'clock', ['版本', '更新历史', 'changelog'], 'lsbb', {settingsGroup: 'systemUpdateCard'}),

    /* ---------- 设置：通知、时区、安全 ---------- */
    f('settings-notify', '通知与时区', ['设置', '通知与时区'], 'settings', 'notificationCard', 'bell', ['通知', '推送', '时区', '静默'], 'tzysq', {settingsGroup: 'notificationCard'}),
    f('settings-notify-exit', '通知出口', ['设置', '通知与时区', '通知出口'], 'settings', 'sBt', 'bell', ['通知出口', 'bark', 'telegram', '推送'], 'tzck', {settingsGroup: 'notificationCard'}),
    f('settings-push-ok', '成功时推送', ['设置', '通知与时区', '成功时推送'], 'settings', 'sNok', 'check', ['成功', '推送', 'ok'], 'cgsts', {settingsGroup: 'notificationCard'}),
    f('settings-push-fail', '失败时推送', ['设置', '通知与时区', '失败时推送'], 'settings', 'sNof', 'alert', ['失败', '推送', 'fail'], 'sbsts', {settingsGroup: 'notificationCard'}),
    f('settings-digest', '每日汇总', ['设置', '通知与时区', '每日汇总'], 'settings', 'sDigestTime', 'list', ['汇总', '日报', 'digest'], 'mrhz', {settingsGroup: 'notificationCard'}),
    f('settings-quiet', '静默时段', ['设置', '通知与时区', '静默时段'], 'settings', 'sQuietStart', 'moon', ['静默', '免打扰', 'quiet'], 'jmsd', {settingsGroup: 'notificationCard'}),
    f('settings-timezone', '时区', ['设置', '通知与时区', '时区'], 'settings', 'sTz', 'clock', ['时区', 'timezone', 'tz'], 'sq', {settingsGroup: 'timezoneCard'}),
    f('settings-security', '面板与安全', ['设置', '面板与安全'], 'settings', 'panelSecurityCard', 'shield', ['安全', '密码', '登录设备', 'session'], 'mbaq', {settingsGroup: 'panelSecurityCard'}),
    f('settings-password', '修改面板密码', ['设置', '面板与安全', '修改面板密码'], 'settings', 'sOldPw', 'key', ['密码', '改密码', 'password'], 'xgmbmm', {settingsGroup: 'panelSecurityCard'}),
    f('settings-devices', '登录设备', ['设置', '面板与安全', '登录设备'], 'settings', 'loginDeviceCard', 'monitor', ['设备', '登录记录', 'session'], 'dlsb', {settingsGroup: 'panelSecurityCard'}),

    /* ---------- 设置：出口、CF、服务器 ---------- */
    f('settings-proxy', '出口 IP 设置', ['设置', '出口 IP 设置'], 'settings', 'proxyCard', 'globe', ['出口', 'ip', '代理', 'proxy', 'socks5'], 'ckip', {settingsGroup: 'proxyCard'}),
    f('settings-cf', 'CF 验证环境', ['设置', 'CF 验证环境'], 'settings', 'cfEnvCard', 'monitor', ['cf', '验证环境', '浏览器', 'swap', '虚拟内存', 'cloak', 'cloudflare'], 'cfyz cf swap xn', {settingsGroup: 'cfEnvCard', weight: 2}),
    f('settings-cf-swap', 'CF Swap / 虚拟内存', ['设置', 'CF 验证环境', 'Swap'], 'settings', 'cfSwapGb', 'server', ['swap', '虚拟内存', '内存', 'cf'], 'cfswap swap xn', {settingsGroup: 'cfEnvCard'}),
    f('settings-instances', '实例与资源', ['设置', '实例与资源'], 'settings', 'instanceCard', 'server', ['实例', '资源', '本机', '监控', '探针', 'cpu', '内存', '磁盘', 'vps', '各实例详情', '续费', '续费提醒', '公网ip', 'ipv4', 'ipv6', '价格', '币种'], 'gslxq', {settingsGroup: 'instanceCard'}),
    f('settings-server', '服务器管理', ['设置', '服务器管理'], 'settings', 'serverConsoleCard', 'server', ['服务器', 'vps', '主机', '终端', 'ssh', 'docker'], 'fwqgl fwq vps', {settingsGroup: 'serverConsoleCard', locked: true, lockTarget: 'serverLocked', weight: 3}),
    f('settings-server-term', '服务器终端', ['设置', '服务器管理', '终端'], 'settings', '[data-svc-tab="term"]', 'terminal', ['终端', '命令行', 'ssh', 'shell'], 'fwqzd', {settingsGroup: 'serverConsoleCard', locked: true, lockTarget: 'serverLocked'}),
    f('settings-server-files', '服务器文件', ['设置', '服务器管理', '文件'], 'settings', '[data-svc-tab="files"]', 'folder', ['文件', '目录', '上传', 'files'], 'fwqwj', {settingsGroup: 'serverConsoleCard', locked: true, lockTarget: 'serverLocked'}),
    f('settings-server-cmd', '服务器命令', ['设置', '服务器管理', '命令'], 'settings', '[data-svc-tab="cmd"]', 'command', ['命令', '执行', 'shell', 'cmd'], 'fwqml', {settingsGroup: 'serverConsoleCard', locked: true, lockTarget: 'serverLocked'}),
    f('settings-server-trash', '服务器回收站', ['设置', '服务器管理', '回收站'], 'settings', '[data-svc-tab="files"]', 'trash', ['回收站', '删除', 'trash'], 'hsz', {settingsGroup: 'serverConsoleCard', locked: true, lockTarget: 'serverLocked'}),
    f('settings-docker', 'Docker 修复', ['设置', '服务器管理', 'Docker'], 'settings', 'dockerRepairCard', 'server', ['docker', '修复', '容器', 'repair'], 'dockerxf', {settingsGroup: 'serverConsoleCard', locked: true, lockTarget: 'serverLocked'}),

    /* ---------- 设置：数据、账号、API、学习 ---------- */
    f('settings-config', '配置导出', ['设置', '导出与迁移', '配置导出'], 'settings', 'configIoCard', 'download', ['导出', '配置', '备份', 'export'], 'pzdc', {settingsGroup: 'configIoCard'}),
    f('settings-migrate', '配置迁移', ['设置', '导出与迁移', '配置迁移'], 'settings', 'migrationCard', 'upload', ['迁移', '导入', 'migration', 'import'], 'pzqy', {settingsGroup: 'configIoCard'}),
    f('settings-webdav', 'WebDAV 备份', ['设置', '导出与迁移', 'WebDAV 备份'], 'settings', 'webdavFields', 'cloud', ['webdav', '网盘', '坚果云', 'nextcloud', '备份同步'], 'webdav', {settingsGroup: 'configIoCard'}),
    f('settings-accounts', '账号与行为', ['设置', '账号与行为'], 'settings', 'acctHubCard', 'users', ['账号', '行为', '删除账号', 'account'], 'zhyxw', {settingsGroup: 'acctHubCard'}),
    f('settings-api', 'API 与用量', ['设置', 'API 与用量'], 'settings', 'apiHubCard', 'api', ['api', '用量', 'token', '服务商'], 'apiyyl', {settingsGroup: 'apiHubCard'}),
    f('settings-providers', 'AI 服务商', ['设置', 'API 与用量', 'AI 服务商'], 'settings', 'aiProvidersList', 'spark', ['服务商', 'api', '模型', 'provider'], 'aifws', {settingsGroup: 'apiHubCard'}),
    f('settings-usage', 'AI 用量', ['设置', 'API 与用量', 'AI 用量'], 'settings', 'aiUsageCard', 'chart', ['用量', 'token', '统计', 'usage'], 'aiyl', {settingsGroup: 'apiHubCard'}),
    f('settings-learn', 'AI 学习拓展', ['设置', 'AI 学习拓展'], 'settings', 'learnHubCard', 'book', ['学习', 'ai', '知识', '训练'], 'aixxtz', {settingsGroup: 'learnHubCard'}),
    f('settings-knowledge', '知识库', ['设置', 'AI 学习拓展', '知识库'], 'settings', 'knowledgeCard', 'book', ['知识', '文档', '导入', 'knowledge'], 'zsk', {settingsGroup: 'learnHubCard', open: 'setLearnPane', openArg: 'knowledge'}),
    f('settings-people', '人物画像记忆', ['设置', 'AI 学习拓展', '人物画像'], 'settings', 'peopleMemoryCard', 'users', ['画像', '人物', '记忆', 'persona'], 'rwhxjy', {settingsGroup: 'learnHubCard', open: 'setLearnPane', openArg: 'memory'}),
    f('settings-owner-persona', '号主自画像', ['设置', 'AI 学习拓展', '人物画像', '号主自画像'], 'settings', 'ownerPersonaBlock', 'users', ['号主', '自画像', '号主人设', '主人画像', '人设', 'owner persona'], 'hzzhx', {settingsGroup: 'learnHubCard', open: 'setLearnPane', openArg: 'people'}),
    f('settings-mimic', '说话风格蒸馏', ['设置', 'AI 学习拓展', '人物画像', '说话风格蒸馏'], 'settings', 'ownerMimicBlock', 'spark', ['风格蒸馏', '蒸馏风格', '说话风格', '风格画像', '口头禅', '口癖', '清空风格画像', 'mimic'], 'shfzgz', {settingsGroup: 'learnHubCard', open: 'setLearnPane', openArg: 'people', weight: 2}),
    f('settings-chat-archive', '聊天归档', ['设置', 'AI 学习拓展', '人物画像', '聊天归档'], 'settings', 'archiveRetentionBlock', 'chat', ['归档', '消息归档', '保留天数', '归档保留天数', '清理归档', '立即清理', 'archive'], 'ltgd', {settingsGroup: 'learnHubCard', open: 'setLearnPane', openArg: 'people', weight: 3}),
    f('settings-flock', '群学习', ['设置', 'AI 学习拓展', '群学习'], 'settings', 'flockLearningCard', 'chat', ['群学习', '群聊', 'learning'], 'qxx', {settingsGroup: 'learnHubCard', open: 'setLearnPane', openArg: 'learn'}),
    f('settings-owner', '指令与限制', ['设置', 'AI 学习拓展', '指令'], 'settings', 'ownerAiCard', 'shield', ['主人', '指令', '纠正', '群聊总结', 'owner'], 'zlyxz', {settingsGroup: 'learnHubCard', open: 'setLearnPane', openArg: 'owner'}),
    f('settings-ops-ai', '不懂就问我', ['设置', '不懂就问我'], 'settings', 'opsAiCard', 'spark', ['问问ai', 'ai问答', 'ops', '巡检'], 'bdjww', {settingsGroup: 'opsAiCard'}),
    f('settings-update', '系统与更新', ['设置', '系统与更新'], 'settings', 'systemUpdateCard', 'upgrade', ['系统', '更新', '升级', 'update'], 'xtygx', {settingsGroup: 'systemUpdateCard'}),
    f('settings-check-update', '检查更新', ['设置', '系统与更新', '检查更新'], 'settings', 'updBtn', 'upgrade', ['检查更新', '升级', 'update'], 'jcgx', {settingsGroup: 'systemUpdateCard'}),
    f('settings-icons', '共享图标库', ['设置', '共享图标库'], 'settings', 'iconLibraryCard', 'image', ['图标', '图标库', 'icon'], 'gxtbk', {settingsGroup: 'iconLibraryCard'}),
    f('settings-guide', '使用与引导', ['设置', '使用与引导'], 'settings', 'guideCard', 'help', ['引导', '帮助', '教程', 'guide'], 'syyd', {settingsGroup: 'guideCard'}),
    f('settings-exit', '退出面板', ['设置', '退出面板'], 'settings', 'panelExitCard', 'exit', ['退出', '登出', 'logout', 'exit'], 'tcmb tc logout exit')
  ];

  window.FEATURE_SEARCH_ITEMS = ITEMS;
})();
