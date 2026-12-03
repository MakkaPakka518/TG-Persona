'use strict';
// 文档校验：VERSION 是唯一版本来源；CHANGELOG 顶部必须是同版本、带日期、按组分类；
// README 不再复制更新历史，只保留版本徽章、快捷导航和文档链接。
const fs=require('fs'),path=require('path'),assert=require('assert'),{spawnSync}=require('child_process');
const root=path.join(__dirname,'..');
const version=fs.readFileSync(path.join(root,'VERSION'),'utf8').trim();
const readme=fs.readFileSync(path.join(root,'README.md'),'utf8');
const changelog=fs.readFileSync(path.join(root,'CHANGELOG.md'),'utf8');
const cmp=(a,b)=>{const x=a.split('.').map(Number),y=b.split('.').map(Number);for(let i=0;i<3;i++){if(x[i]!==y[i])return x[i]-y[i]}return 0};

const headings=[...changelog.matchAll(/^## (.+)$/gm)].map(m=>m[1]);
assert(headings.length>0,'CHANGELOG.md 缺少版本记录');
for(const heading of headings)assert(/^\d+\.\d+\.\d+ · \d{4}-\d{2}-\d{2}$/.test(heading),`CHANGELOG 标题应写成「## x.y.z · YYYY-MM-DD」：${heading}`);
const all=headings.map(h=>h.split(' · ')[0]);
assert.strictEqual(all[0],version,`VERSION(${version}) 与 CHANGELOG 首条版本(${all[0]}) 不一致`);
for(let i=1;i<all.length;i++)assert(cmp(all[i-1],all[i])>0,`CHANGELOG 版本顺序错误：${all[i-1]} 排在 ${all[i]} 前面`);
const dup=[...new Set(all.filter((v,i)=>all.indexOf(v)!==i))];
assert.deepStrictEqual(dup,[],'CHANGELOG 版本记录重复：'+dup.join('、'));

const start=changelog.indexOf('## '+all[0]),next=changelog.indexOf('\n## ',start+3);
const section=changelog.slice(start,next<0?changelog.length:next);
const bullets=(section.match(/^- /gm)||[]).length;
assert(bullets>=2,`${version} 的更新说明只有 ${bullets} 条，至少写 2 条`);
assert(/^### (新增|优化|修复)$/m.test(section),`${version} 的更新说明缺少「新增 / 优化 / 修复」分组`);

const archive=[...changelog.matchAll(/^- \*\*(\d+\.\d+\.\d+)\*\* — /gm)].map(m=>m[1]);
assert(archive.length>0,'CHANGELOG 缺少早期版本折叠摘要');
const oldestVisible=all[all.length-1];
assert(archive.every(v=>cmp(v,oldestVisible)<0),'折叠区只能放比可见版本更早的版本');
assert.deepStrictEqual([...new Set(archive.filter((v,i)=>archive.indexOf(v)!==i))],[],'折叠区版本记录重复');

assert(!/^## \d+\.\d+\.\d+/m.test(readme),'README 不应再复制版本记录');
assert(!readme.includes('最近 10 条'),'README 不应再提「最近 10 条」');
assert(!/VERSION=\d+\.\d+\.\d+/.test(readme),'README 不应硬编码 VERSION 数值');
assert(readme.includes('CHANGELOG.md'),'README 需要指向 CHANGELOG.md 的链接');
assert(readme.includes(`![version](https://img.shields.io/badge/version-v${version}-blue)`),`README 顶部版本徽章要同步为 v${version}`);
const badgeCheck=spawnSync('python3',['release_tools/sync_readme_version.py','--check'],{cwd:root,encoding:'utf8'});
assert.strictEqual(badgeCheck.status,0,badgeCheck.stderr||'README 版本徽章检查失败');
const licensePath=path.join(root,'LICENSE');
assert(fs.existsSync(licensePath),'缺少 LICENSE');
assert(fs.readFileSync(licensePath,'utf8').includes('GNU AFFERO GENERAL PUBLIC LICENSE'),'LICENSE 不是 AGPL-3.0 全文');
assert(readme.includes('AGPL-3.0')&&readme.includes('LICENSE'),'README 需要说明 AGPL-3.0 许可证并链接 LICENSE');

assert(readme.includes('[一键部署](#deploy)') && readme.includes('[更新日志](CHANGELOG.md)'),'README 顶部需要一行快捷导航');
const sections=[...readme.matchAll(/^## (.+)$/gm)].map(m=>m[1]);
assert.deepStrictEqual(sections,['界面预览','功能详情','一键部署','使用流程','在线更新','安全','常见问题'],'README 只保留 7 个用户章节');
assert(!/^## (目录|目录结构|打包发布|版号规则|任务状态|备份清理|反向代理|安全提示|安全说明)/m.test(readme),'README 不应再放目录或开发者/实现细节章节');
assert(readme.includes('<details>') && readme.includes('反向代理（nginx）'),'反向代理需要折叠在安全章节里');
assert(readme.includes('docs/DEVELOPMENT.md') && readme.includes('docs/OPERATIONS.md'),'README 需要链接开发与运维文档');
const development=fs.readFileSync(path.join(root,'docs/DEVELOPMENT.md'),'utf8');
const agents=fs.readFileSync(path.join(root,'AGENTS.md'),'utf8');
const knowledge=fs.readFileSync(path.join(root,'docs/AI_PROJECT_KNOWLEDGE.md'),'utf8');
assert(development.includes('中位 / 首位审批（硬约束）') && development.includes('<!-- minor-approved -->'),'DEVELOPMENT.md 需要保留完整版号审批规则');
for(const [name,text] of [['AGENTS.md',agents],['AI_PROJECT_KNOWLEDGE.md',knowledge]]){
  assert(text.includes('见 `docs/DEVELOPMENT.md`'),`${name} 需要指向 docs/DEVELOPMENT.md`);
  assert(!text.includes('| 改动性质 | 升哪一位 |'),`${name} 不应复制完整版号表`);
  assert(text.includes('<!-- minor-approved -->'),`${name} 需要写清中位/首位审批硬约束`);
}
console.log(`文档检查通过：VERSION ${version}，CHANGELOG 可见 ${all.length} 条 + 折叠 ${archive.length} 条，README 7 个用户章节`);
