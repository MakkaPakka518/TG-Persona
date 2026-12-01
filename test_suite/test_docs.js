'use strict';
// 只校验文档一致性：VERSION、CHANGELOG.md（完整日志）、README.md（最近 10 条摘要）必须对得上。
// 之前出现过 1.30.5 被整段回写带到 1.30.10 前面的事故，这里做静态兜底。
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.join(__dirname,'..');
const version=fs.readFileSync(path.join(root,'VERSION'),'utf8').trim();
const readme=fs.readFileSync(path.join(root,'README.md'),'utf8');
const changelog=fs.readFileSync(path.join(root,'CHANGELOG.md'),'utf8');
const all=[...changelog.matchAll(/^## (\d+\.\d+\.\d+)/gm)].map(m=>m[1]);
const cmp=(a,b)=>{const x=a.split('.').map(Number),y=b.split('.').map(Number);for(let i=0;i<3;i++){if(x[i]!==y[i])return x[i]-y[i]}return 0};
assert(all.length>0,'CHANGELOG.md 缺少版本记录');
// 1.29 早期编号不严格（1.29.11 早于 1.29.2），只对当前次版本系列（VERSION 的前两段）强制降序且必须连续排在文件最前。
const seriesKey=version.split('.').slice(0,2).join('.')+'.';
const series=all.filter(v=>v.startsWith(seriesKey));
assert(series.length>0,'CHANGELOG 缺少 '+seriesKey+' 系列记录');
assert(all.slice(0,series.length).every(v=>v.startsWith(seriesKey)),seriesKey+' 系列记录必须连续排在最前面');
for(let i=1;i<series.length;i++)assert(cmp(series[i-1],series[i])>0,`${seriesKey} 版本记录顺序错误：${series[i-1]} 排在 ${series[i]} 前面`);
const dup=[...new Set(series.filter((v,i)=>series.indexOf(v)!==i))];
assert.deepStrictEqual(dup,[],seriesKey+' 版本记录重复：'+dup.join('、'));
assert.strictEqual(all[0],version,`VERSION(${version}) 与 CHANGELOG 首条版本(${all[0]}) 不一致`);
const start=changelog.indexOf('## '+version),next=changelog.indexOf('\n## ',start+3);
const section=changelog.slice(start,next<0?changelog.length:next);
const bullets=(section.match(/^- /gm)||[]).length;
assert(bullets>=2,`${version} 的更新说明只有 ${bullets} 条，至少写 2 条`);

// README 只保留最近 10 条，必须与 CHANGELOG 开头一致，并给出指向链接。
const kept=[...readme.matchAll(/^## (\d+\.\d+\.\d+)/gm)].map(m=>m[1]);
assert(kept.length>0,'README 缺少版本记录摘要');
assert(kept.length<=10,`README 版本记录有 ${kept.length} 条，超过 10 条上限，旧条目请移到 CHANGELOG.md`);
assert.deepStrictEqual(kept,all.slice(0,kept.length),'README 的版本记录必须与 CHANGELOG 顶部完全一致');
assert(readme.includes('CHANGELOG.md'),'README 需要指向 CHANGELOG.md 的链接');
console.log(`文档检查通过：VERSION ${version}，CHANGELOG ${all.length} 条（${seriesKey}系列 ${series.length} 条严格降序），README 保留最近 ${kept.length} 条且与 CHANGELOG 对齐`);
