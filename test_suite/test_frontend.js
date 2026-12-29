'use strict';
// 原前端代码提取后运行；不访问服务器，不依赖第三方 DOM 库。
const fs=require('fs'),path=require('path'),vm=require('vm'),assert=require('assert');
const html=fs.readFileSync(path.join(__dirname,'../web/index.html'),'utf8');
const featureConfigJs=fs.readFileSync(path.join(__dirname,'../web/static/feature-search-config.js'),'utf8');
const featureSearchJs=fs.readFileSync(path.join(__dirname,'../web/static/feature-search.js'),'utf8');
// 按「下一个 autof 表单」截取，避免断言依赖表单兄弟顺序。
function cardOf(id){
  const start=html.indexOf('id="'+id+'"');
  if(start<0)return '';
  const rest=html.slice(start+10);
  const match=rest.search(/<div class="fold sub-fold[^"]*" id="/);
  const next=match<0?-1:start+10+match;
  return html.slice(start,next<0?html.length:next);
}
function formOf(id){
  const start=html.indexOf('id="af-'+id+'"');
  if(start<0)return '';
  const next=html.indexOf('<div class="autof" id="af-',start+10);
  return html.slice(start,next<0?html.length:next);
}

const js=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]).sort((a,b)=>b.length-a.length)[0];
const elements=new Map(),calls=[],intervals=new Map(),readers=[];let intervalId=0,nodeId=0;
class MockFileReader{
  constructor(){readers.push(this)}
  readAsDataURL(file){this.file=file}
  readAsText(file){this.file=file}
  abort(){this.aborted=true;if(this.onabort)this.onabort()}
  complete(result){this.result=result;this.onload()}
  fail(){this.onerror()}
}
const sampleImage='data:image/png;base64,YWJjZA==';
function configureAI(ai=true,ocr=true,key='dummy-test-key'){
  element('#sAiOn').checked=ai;element('#sOcrOn').checked=ocr;
}
function selectImage(file={type:'image/png',size:128},image=sampleImage){
  element('#captchaTestFile').files=file?[file]:[];run('previewCaptchaFile()');
  if(file&&image)readers.at(-1).complete(image);
}
function element(id){
  if(!elements.has(id)){
    const classes=new Set();
    const el={innerHTML:'',textContent:'',children:[],options:[],selectedIndex:0,style:{},dataset:{},disabled:false,src:'',listeners:{},attributes:{},querySelector(){return null},querySelectorAll(){return []},closest(){return null},getAttribute(k){return this.attributes[k]??null},setAttribute(k,v){this.attributes[k]=String(v)},click(){this.clicked=true},focus(){this.focused=true},remove(){this.removed=true},classList:{add(...v){v.forEach(k=>classes.add(k))},remove(...v){v.forEach(k=>classes.delete(k))},contains(k){return classes.has(k)},toggle(k,force){const add=force===undefined?!classes.has(k):force;add?classes.add(k):classes.delete(k);return add}},scrollIntoView(){},addEventListener(t,fn){this.listeners[t]=fn},contains(){return true},removeAttribute(k){delete this[k]},appendChild(node){this.children.push(node);return node},replaceChildren(...nodes){this.children=nodes;this.textContent=''}};
    let value='';Object.defineProperty(el,'value',{get(){return value},set(v){value=String(v)}});
    elements.set(id,el);
  }
  return elements.get(id);
}
let pcAnswer=true;
const context=vm.createContext({console,Buffer,Date,JSON,String,Error,Promise,URL,FileReader:MockFileReader,
  pcConfirm:async opts=>{calls.push(['pcConfirm',opts&&opts.title]);return pcAnswer},
  __setPc:v=>{pcAnswer=v},
  fetch(){throw new Error('测试禁止真实网络请求')},
  window:{confirm(message){calls.push(['confirm',message]);return false}},
  sessionStorage:(()=>{const m=new Map();return {getItem:k=>m.has(String(k))?m.get(String(k)):null,setItem:(k,v)=>m.set(String(k),String(v)),removeItem:k=>m.delete(String(k)),clear:()=>m.clear()}})(),
  document:{querySelector:element,getElementById:id=>element('#'+id),body:{style:{}},createElement(){
    const node=element('#mock-node-'+(++nodeId));
    Object.defineProperty(node,'innerHTML',{get(){return ''},set(){throw new Error('备份名称和 metadata 必须用 textContent')}});
    return node;
  }},
  toast:(...args)=>calls.push(['toast',...args]),
  api:async(...args)=>{calls.push(['api',...args]);return {}},
  addGroup:(...args)=>calls.push(['addGroup',...args]),removeGroup:id=>calls.push(['removeGroup',id]),
  loadSessions(){},loadAutos(){},bootstrap(){},
  btoa:s=>Buffer.from(s,'binary').toString('base64'),unescape,encodeURIComponent,
  setTimeout(){},
  setInterval(fn){const id=++intervalId;intervals.set(id,fn);return id},clearInterval(id){intervals.delete(id)}
});
function run(s){return vm.runInContext(s,context)}
// 保存后页面会继续拉列表/统计，取最后一个带请求体的调用更稳。
function lastBody(list){const hit=[...list].reverse().find(x=>x[1]&&typeof x[1].body==='string');assert(hit,'没有找到带请求体的调用');return JSON.parse(hit[1].body)}
function firstBody(list){assert(list.length&&list[0][1]&&typeof list[0][1].body==='string','第一个调用缺少请求体');return JSON.parse(list[0][1].body)}
function slice(start,end){const a=js.indexOf(start),b=js.indexOf(end,a+start.length);assert(a>=0&&b>a,start);return js.slice(a,b)}
run(js.split('\n').find(line=>line.startsWith('const $=')));
run(js.split('\n').find(line=>line.startsWith('const esc=')));
run(js.split('\n').find(line=>line.startsWith('const DEFAULT_SIGNIN_IMAGE_PROMPT=')));
run(js.split('\n').find(line=>line.startsWith('const DEFAULT_AI_FLOCK_PROMPT=')));
run(js.split('\n').find(line=>line.startsWith('const DEFAULT_REGISTRATION_AI_FLOCK_PROMPT=')));
run(slice('// ---------- AI API 池 ----------','// ---------- 状态 ----------'));
run(slice('// ---------- 账号请求范围 ----------','async function api('));
run(slice('// ---------- 安全图标与共享图标库 ----------','let autos=[], editAuto=null, editAutoAccount=null;'));
run(slice('// ---------- 可视化步骤编辑器 ----------','const autoGroupSel='));
run(slice('let allGroups=[], watchedGroups=[]','async function addGroup(id,name)'));
run(slice('function signinRecognitionMode(a){','function dupAuto'));
run('let autos=[],editAuto=null,editAutoAccount=null;');
// 数字步进与自动填充加固依赖真实 DOM 遍历，切片环境里给空实现，避免 openAutoForm 调用时报未定义。
run('function enhanceNumberFields(){}\nfunction hardenInputAutofill(){}\nfunction nfStep(){}\nfunction nfHoldStart(){}\nfunction nfHoldStop(){}');
// 1.30.11 新增组件按真实代码段加载（DOM 操作都在函数体内，加载阶段不碰 DOM），覆盖空实现。
run(slice('// ---------- 活动中心','// ---------- 输入框防浏览器自动填充'));
run(slice('// ---------- 输入框防浏览器自动填充','// ---------- 数字步进'));
run(slice('// ---------- 数字步进','// ---------- 思考指示'));
run(slice('function thinkingHTML(label){','function goTab(t){'));
run(slice('function editAutoItem(id){','function pickGrabAct(v){'));
run(js.split('\n').find(line=>line.startsWith('const AI_TASK_FIELDS=')));
run(js.split('\n').find(line=>line.startsWith('const AI_LABELS=')));
run(js.split('\n').find(line=>line.startsWith('const AI_TEXT_FIELDS=')));
run(slice('function readableCustomSteps(value){','function readableAIDraft(d){'));
run(slice('function normalizeDraftRecognition(draft){','function applyDraftToForm(d){'));
run(slice('function openAutoForm(type){','async function toggleAuto(id){'));
function prepareSignin(overrides={}){
  run("cancelAutoEdit('signin')");
  element('#sName').value='假签到任务';element('#sTarget').value='@dummy_bot';element('#sCmd').value='/sign';
  for(const [id,value] of Object.entries(overrides))element(id).value=value;
}
function prepareKeepalive(){
  run("cancelAutoEdit('keepalive')");
  element('#kName').value='群保号';element('#kTarget').value='@grp';element('#kText').value='1';
  element('#kEvery').value='7';element('#kUnit').value='86400';element('#kDel').value='3';
}
function editSignin(delays={}){
  context.signinInput={id:42,type:'signin',name:'假签到任务',target:'@dummy_bot',command:'/sign',win_start:'08:00',win_end:'12:00',enabled:0,...delays};
  run('autos=[signinInput];editAutoItem(42)');
}
function mockBackups(count=3,extra={}){
  return {items:Array.from({length:count},(_,i)=>({name:'backup-mock-'+i,bytes:1024,created_at:'2026-01-01T00:00:00Z',kind:'update'})),count,total_bytes:count*1024,cleanup_allowed:true,reason:'',...extra};
}
async function loadMockBackups(data=mockBackups()){
  context.api=async(p,o)=>{assert.strictEqual(p,'/api/backups');assert.strictEqual(o,undefined);return data};
  await run('loadBackups()');
}
run(slice('async function reloadCaptcha(){','async function panelLogin'));
run(slice('async function changePw(){','async function logoutAll'));
run(slice('let updTimer=null','async function checkUpdate'));
run(slice('// ---------- AI 与验证码测试 ----------','async function changePw(){'));
run(slice('// ---------- 群游戏 ----------','async function bootstrap(){'));
for(const id of ['#aiTestResult','#captchaTestResult','#backupsInfo','#backupsReason','#backupsList','#backupsResult']){
  Object.defineProperty(element(id),'innerHTML',{get(){return ''},set(){throw new Error('测试结果必须用 textContent')}});
}
let count=0,lastExpr='';
const failures=[];
async function test(name,fn){
  let timer=null;
  const guard=new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('用例超时（8s）：'+name+(lastExpr?'；最后表达式：'+String(lastExpr).slice(0,120):''))),8000)});
  try{await Promise.race([fn(),guard]);count++;console.log('通过：'+name)}
  catch(e){failures.push([name,e]);console.log('失败：'+name+' → '+String(e&&e.message||e).split('\n')[0]);if(process.env.TEST_DEBUG)console.log(String(e&&e.stack||e).split('\n').slice(0,6).join('\n'))}
  finally{if(timer)clearTimeout(timer)}
}
(async()=>{
  await test('恶意群名只作为文本传递，按钮不含内联脚本',async()=>{
    const name="');globalThis.__injected=1;//<img src=x onerror=globalThis.__injected=2>";
    context.groupInput=[{chat_id:'-100123',name,watched:false}];
    run('allGroups=groupInput;globalThis.__injected=0;renderGroups()');
    const markup=element('#gAll').innerHTML;
    assert(!/onclick=/.test(markup));assert(!markup.includes('<img src=x'));
    assert.strictEqual((markup.match(/<img /g)||[]).length,1,'群名不能注入额外图片');
    assert(markup.includes('/group-avatar?chat_id=-100123'),'群头像走独立图片接口');
    assert(markup.includes('account_id='),'群头像必须带当前账号，不能串号');
    assert(markup.includes('&lt;img'));assert(markup.includes('data-add-group="-100123"'));
    const btn={dataset:{addGroup:'-100123'}};
    element('#gAll').listeners.click({target:{closest:()=>btn}});
    assert.deepStrictEqual(calls.filter(x=>x[0]==='addGroup').at(-1),['addGroup','-100123',name]);
    assert.strictEqual(run('globalThis.__injected'),0);
  });
  await test('数字群ID和空群名正常渲染，ID可搜索',async()=>{
    context.groupInput=[{chat_id:-10012,name:null,watched:false,has_photo:false}];run('allGroups=groupInput;watchedGroups=[];renderGroups()');
    assert(element('#gAll').innerHTML.includes('data-add-group="-10012"'));
    assert(!element('#gAll').innerHTML.includes('/group-avatar?chat_id=-10012'),'已知没有头像的群不再发图片请求');
    element('#gSearch').value='-10012';run('renderGroups()');
    assert(element('#gAll').innerHTML.includes('data-add-group="-10012"'));
    element('#gSearch').value='hello';run('renderGroups()');
    assert(element('#gAll').innerHTML.includes('没有匹配的群'));element('#gSearch').value='';
  });
  await test('已监听/未监听筛选与搜索覆盖全部群',async()=>{
    context.groupInput=[{chat_id:-1,name:'已监听群',watched:true},{chat_id:-2,name:'未监听群',watched:false}];
    context.watchedInput=[{chat_id:-1,name:'已监听群'},{chat_id:-3,name:'只在监听列表里的群'}];
    run('allGroups=groupInput;watchedGroups=watchedInput;groupView="watched";renderGroups()');
    let markup=element('#gAll').innerHTML;
    assert(markup.includes('已监听群')&&markup.includes('只在监听列表里的群')&&!markup.includes('未监听群'));
    assert.strictEqual(element('#gCnt').textContent,'2');
    run('groupView="unwatched";renderGroups()');
    assert(element('#gAll').innerHTML.includes('未监听群')&&!element('#gAll').innerHTML.includes('已监听群'));
  });
  await test('取消监听通过统一列表事件委托传递ID',async()=>{
    run('groupView="all";renderGroups()');
    element('#gAll').listeners.click({target:{closest:()=>({dataset:{removeGroup:'-10012'}})}});
    assert.deepStrictEqual(calls.at(-1),['removeGroup','-10012']);
  });
  await test('群组列表按15条分段展开，第二次点击加载全部',async()=>{
    context.groupInput=Array.from({length:31},(_,i)=>({chat_id:-1100-i,name:'分页群'+i,watched:false}));
    run('allGroups=groupInput;watchedGroups=[];groupView="all";groupShown=15;renderGroups()');
    let markup=element('#gAll').innerHTML;
    assert.strictEqual((markup.match(/class="group-row/g)||[]).length,15,'首屏只显示15个群');
    assert(markup.includes('>查看更多</button>'),'首屏底部显示查看更多');
    run('loadMoreGroups()');
    markup=element('#gAll').innerHTML;
    assert.strictEqual((markup.match(/class="group-row/g)||[]).length,30,'查看更多后再显示15个');
    assert(markup.includes('>加载全部</button>'),'第二批后底部显示加载全部');
    run('loadMoreGroups()');
    markup=element('#gAll').innerHTML;
    assert.strictEqual((markup.match(/class="group-row/g)||[]).length,31,'点击加载全部后显示全部31个');
    assert(!markup.includes('class="group-more"'),'全部加载后不再显示底部按钮');
    run('groupShown=15;renderGroups()');
  });
  await test('日志常用分类：抢注合并成一项，其余走下拉',async()=>{
    const area=html.slice(html.indexOf('<div class="seg log-kinds" id="logSeg">'),html.indexOf('<div class="card" id="logList">'));
    assert(area.includes('data-k="emby"')&&area.includes('观看保活'));
    assert(area.includes('data-k="grab"')&&area.includes("pickLogKind('grab')"));
    assert(area.includes('id="logKindMore"')&&area.includes('<option value="custom"'));
    for(const k of ['scheduled_register','link_register','button_register','code_register','grabcodes'])assert(!area.includes('data-k="'+k+'"'),k);
    assert.strictEqual((html.match(/id="logMore"/g)||[]).length,1);
    assert(js.includes("document.querySelectorAll('#logSeg > button[data-k]')"),'日志计数只能更新分类按钮，不能覆盖自绘下拉触发器');
    assert(js.includes("document.querySelectorAll('#logKindMore option[data-k]')"),'日志下拉计数要更新真实 select');
    assert(!js.includes("document.querySelectorAll('#logMore option[data-k]')"),'不能把加载更早按钮当成下拉容器');
    const kinds=js.slice(js.indexOf('const LOG_KINDS={'),js.indexOf('};',js.indexOf('const LOG_KINDS={'))+2);
    assert(kinds.includes("grab:'抢注'"));
    for(const k of ['scheduled_register','link_register','button_register','code_register','cc_register','grabcodes'])assert(kinds.includes(k+":'抢注'"),k);
    assert(!/定时抢注|链接抢注|按钮开注|兑换码抢注/.test(kinds));
  });
  await test('群组统一列表筛选、ID搜索和批量入口存在',async()=>{
    const area=html.slice(html.indexOf('<section id="tab-groups">'),html.indexOf('<section id="tab-rules"'));
    for(const v of ['all','watched','unwatched'])assert(area.includes('data-group-filter="'+v+'"'));
    assert(area.includes('id="gBatchToggle"')&&area.includes('id="gBatchAdd"'));
    assert(area.includes('搜索群名或群 ID'));
    assert(html.includes('.search input{width:100%;padding-left:12px;padding-right:40px}'));
    assert(!area.includes('id="groupListCard" class="card fold'),'监听群不应再有群组折叠层');
    assert(area.includes('class="group-batch-pill"')&&area.includes('group-filter'));
    assert(js.includes('class="group-switch')&&js.includes('groupMemberText(g.members)')&&!js.includes('class="s mono">${esc(String(g.chat_id))'));
  });
  await test('关键词规则页：标签、开关、更多菜单与快速添加',async()=>{
    const area=html.slice(html.indexOf('<section id="tab-rules">'),html.indexOf('<section id="tab-logs">'));
    assert(area.includes('class="rules-head"')&&area.includes('class="rule-add"')&&!area.includes('class="btn addtask"'));
    assert(area.includes('class="rule-quick"')&&area.includes('data-rule-quick="reply"')&&area.includes('data-rule-quick="react"')&&area.includes('data-rule-quick="both"'));
    assert(js.includes('class="rule-kws"')&&js.includes('class="rule-kw"')&&js.includes('ruleScopeParts'));
    assert(js.includes('class="rule-menu"')&&js.includes('删除规则')&&js.includes('function quickAddRule'));
    assert(!js.includes('onclick="editRule(${r.id})">编辑</button>'),'编辑和删除不应并排');
  });
  await test('背景氛围层：三团柔光，四套主题昼夜各有一套颜色',async()=>{
    assert(html.includes('<div class="bg-aura" aria-hidden="true"><i class="ba1"></i><i class="ba2"></i><i class="ba3"></i></div>'));
    assert(/\.bg-aura\{position:fixed;inset:0;z-index:0;pointer-events:none;overflow:hidden/.test(html));
    assert(html.includes('radial-gradient(circle,var(--aura-a),transparent 64%)'));
    assert(html.includes('@keyframes auraFloat'));
    assert(html.includes('@media(prefers-reduced-motion:reduce){.bg-aura i{animation:none}}'));
    assert(html.includes('html[data-theme="light"] .bg-aura{opacity:.55}'));
    // 底部用页面底色收光，保证页脚回到纯黑
    assert(html.includes('.bg-aura::after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,transparent 52%,var(--bg) 94%)}'));
    assert(html.includes('radial-gradient(circle,var(--aura-a),transparent 64%)'));
    // 基础（森林）暗/亮
    assert(html.includes('--aura-a:rgba(88,180,132,.10)'));
    assert(html.includes('--aura-a:rgba(87,135,72,.072)'));
    // 墨纸
    assert(html.includes('html[data-palette="paper"]{\n  --aura-a:rgba(243,240,231,.032)'));
    assert(html.includes('html[data-palette="paper"][data-theme="light"]{\n  --aura-a:rgba(35,35,31,.028)'));
    // 昼夜（紫，最接近 Drivemby）
    assert(html.includes('html[data-palette="daynight"]{\n  --aura-a:rgba(143,125,255,.115)'));
    assert(html.includes('html[data-palette="daynight"][data-theme="light"]{\n  --aura-a:rgba(179,116,15,.055)'));
    // 罐景
    assert(html.includes('html[data-palette="capsule"]{\n  --aura-a:rgba(48,72,150,.20)'));
    assert(html.includes('html[data-palette="capsule"][data-theme="light"]{\n  --aura-a:rgba(169,99,26,.07)'));
    // 亮色透明度整体低于暗色，避免糊白
    assert(!/--aura-a:rgba\([^)]*,\.(2|3|4|5|6|7|8|9)\)/.test(html.split('html[data-palette="capsule"][data-theme="light"]')[1]||''));
  });

  await test('深色顶部减重与底部托底样式存在',async()=>{
    assert(html.includes('--acc-line:#8fa957'));
    assert(html.includes('html[data-theme="light"]{--acc-line:#527923}'));
    assert(html.includes('border-left-width:2px;border-left-color:var(--acc-line)'));
    assert(html.includes('html[data-theme="dark"] .seg button.on{background:var(--acc-soft)'));
    assert(html.includes('--tabbar-solid:linear-gradient(180deg,rgba(31,72,60,.98),rgba(24,58,48,.98))'));
    assert(html.includes('--tabbar-bg:linear-gradient(180deg,#e9efd8,#d7e4c2)'));
    for(const v of ['#fcfbf8','#f6efdd','#fbf9f6'])assert(html.includes(`--tabbar-bg:linear-gradient(180deg,${v}`));
    assert(html.includes('html[data-theme="light"] .tabbar{background:var(--tabbar-bg)}'));
    assert(!html.includes('html[data-theme="light"] .tabbar{background:rgba(255,255,255,.9)}'));
    assert(html.includes('.tabbar{background:var(--tabbar-solid)'));
    assert(html.includes('.tabbar .tb{padding:7px 0 9px;gap:3px;font-size:11px}'));
    assert(html.includes('.tb-ic{width:32px;height:28px}.tb-ic svg{width:22px;height:22px}'));
    assert(!html.includes('padding-bottom:max(24px,env(safe-area-inset-bottom))'));
    assert(html.includes('padding:20px 16px calc(92px + env(safe-area-inset-bottom))'));
    assert(html.includes("if(typeof navigator!=='undefined'&&/Android/i.test(navigator.userAgent))document.documentElement.classList.add('is-android')"));
    assert(html.includes('html[data-dock="float"] .tabbar{left:50%'));
    assert(html.includes('html[data-dock="float"] main{padding-bottom:calc(108px'));
    assert(html.includes('M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2')&&html.includes('M22 21v-2a4 4 0 0 0-3-3.87'));
    assert(html.includes('.logo .dot.on{background:var(--acc);box-shadow:0 0 0 3px var(--acc-soft);animation:pulse 2s infinite}'));
    assert(html.includes('id="t-autos" onclick="goTab(\'autos\')"')&&html.includes('<span class="tb-label">自动</span>'));
  });
  await test('自动化分类筛选与AI试跑合并，导出入移到设置',async()=>{
    const autos=html.slice(html.indexOf('<section id="tab-autos">'),html.indexOf('<section id="tab-groups">'));
    const settings=html.slice(html.indexOf('<section id="tab-settings">'),html.indexOf('</main>'));
    for(const v of ['all','signin','register','interact','keepalive','custom'])assert(autos.includes('data-auto-view="'+v+'"'));
    assert(autos.includes('id="aiToolTabs"')&&autos.includes('id="aiRunPane"')&&!autos.includes('id="aiRunCard"'));
    assert(!autos.includes('id="configExportAll"')&&settings.includes('id="configExportAll"'));
    assert(settings.includes('</svg>系统与设置</span>')&&settings.includes('</svg>导入与导出</span>')&&settings.includes('</svg>AI学习拓展</span>'));
  });
  await test('移动端自动化按分类与子分类分层，详情独立展开',async()=>{
    const autos=html.slice(html.indexOf('<section id="tab-autos">'),html.indexOf('<section id="tab-groups">'));
    for(const id of ['mAutoHub','mAutoSub','mAutoSubList','mAutoNewBtn','mAutoDetail','mAutoDetailBody'])assert(autos.includes('id="'+id+'"'));
    assert(autos.includes('class="mauto-back"')&&autos.includes('mAutoShowHub()')&&autos.includes('mAutoNewTask()'));
    assert(js.includes('const MAUTO_TOP=')&&js.includes("title:'抢注册'")&&js.includes("title:'定时签到'")&&js.includes("title:'自定义'")&&js.includes("title:'测能力'"));
    for(const group of ['保号与水群','红包与抢注册','AI能力与自定义'])assert(js.includes(group),'缺少大类 '+group);
    assert(js.includes('class="mset-row"')&&js.includes('class="mset-label"'),'自动化大类要复用设置页的分组列表样式');
    assert(js.includes("group:'保号与水群',title:'AI 水群'")&&js.includes("group:'红包与抢注册',title:'抢红包'"));
    for(const fn of ['mAutoOpen','mAutoOpenSub','mAutoShowSub','mAutoShowHub','mAutoOpenCard','mAutoBack','mAutoNewTask','updateAutoHub'])assert(js.includes('function '+fn+'('),'缺少 '+fn);
    assert(js.includes("document.querySelectorAll('#mAutoHub [data-auto-cat]')"),'胶囊筛选要同步过滤分类入口');
    assert(js.includes('if(typeof mAutoApplyFilter===\'function\')mAutoApplyFilter(view)'),'setAutoView 要刷新分类入口');
    assert(js.includes("if(typeof updateAutoHub==='function')updateAutoHub();"),'任务计数渲染后要刷新分类汇总');
    assert(js.includes("el.classList.add('open','mauto-detail-target','mauto-fixed')"),'详情外层要固定展开');
    const css=html.slice(0,html.indexOf('</style>'));
    assert(css.includes('#tab-autos>.card[data-auto-cat]{display:none}'),'移动端要隐藏原来的平铺任务卡');
    assert(css.includes('#tab-autos.m-auto-sub #mAutoSub{display:block}')&&css.includes('#tab-autos.m-auto-detail #mAutoDetail{display:block}'));
  });
  await test('统一备份上传控件包含开关时间账号与手动入口',async()=>{
    const settings=html.slice(html.indexOf('<section id="tab-settings">'),html.indexOf('</main>'));
    for(const id of ['unifiedBackupEnabled','unifiedBackupConfig','unifiedBackupTime','unifiedBackupAccount','unifiedBackupSave','unifiedBackupNow','unifiedBackupStatus'])assert(settings.includes('id="'+id+'"'));
    for(const id of ['webdavEnabled','webdavConfig','webdavUrl','webdavUsername','webdavPassword','webdavSave','webdavStatus'])assert(settings.includes('id="'+id+'"'));
    assert(js.includes('function syncWebdavForm')&&js.includes('/api/migration/webdav'));
    assert(settings.includes('一条消息发送全部备份'));
    assert(settings.includes('各文件原来的单独上传时间全部失效'));
    assert(js.includes('function syncUnifiedBackupForm')&&js.includes('/api/migration/unified-backup'));
  });
  await test('移动端字号与触控放大已回滚，保留原紧凑尺寸',async()=>{
    const css=html.slice(0,html.indexOf('</style>'));
    const mobile=css.slice(css.indexOf('@media(max-width:560px)'));
    assert(!mobile.includes('font-size:16px;min-height:44px'));
    assert(!mobile.includes('.auto-cats button{flex:1 1 calc(33.33% - 6px);min-height:44px'));
    assert(!mobile.includes('.icon{width:44px;height:44px}'));
    assert(!mobile.includes('.fold .fold-h{min-height:44px}'));
    assert(mobile.includes('.card{padding:10px;border-radius:13px;margin-bottom:8px}'));
    assert(mobile.includes('.auto-cats button{min-height:30px;padding:5px 9px}'));
    assert(mobile.includes('.stat-v{font-size:22.5px}'));
  });
  await test('登录页期间停止轮询且不重建登录框',async()=>{
    assert(html.includes('function stopPanelTimers()'));
    assert(html.includes('if(!force&&!gate.classList.contains(\'hidden\'))return'));
    assert(html.includes('if(panelLocked||pageIsHidden())return'));
    assert(html.includes("if(msg==='未登录面板'){const g=document.querySelector('#loginGate')"));
    assert(html.includes('panelLocked=true;stopPanelTimers()'));
  });
  await test('登录页密码不再触发浏览器保存错误凭据',async()=>{
    assert(html.includes('.lg-secret{-webkit-text-security:disc;text-security:disc}'));
    assert(html.includes('id="lgPw" class="lg-secret"')&&!html.includes('<input type="password" id="lgPw"'));
    assert(html.includes('name="panel_access_key"')&&html.includes('name="panel_captcha"'));
    assert(html.includes("if(!masked){el.type='password';el.setAttribute('autocomplete','new-password')}"));
  });
  await test('登录必须填写验证码，退出按钮有真实绑定',async()=>{
    assert(html.includes('id="btnPanelOut" onclick="btnPanelOut()"'));
    assert(html.includes("el.textContent='请输入图形验证码'"));
    assert(html.includes("fetch('/api/settings',{headers:{'Accept':'application/json'}}"));
  });
  await test('重开页面时跟随模式优先使用当前系统外观而非旧缓存',async()=>{
    const match=js.match(/const bootTheme=(\(\(\)=>\{[\s\S]*?\}\)\(\));/);
    assert(match,'启动主题选择逻辑必须存在');
    const resolve=Function('localStorage','matchMedia','return '+match[1]);
    const values={tgp_theme_mode:'system',tgp_theme:'light'};
    const systemDark=resolve({getItem:key=>values[key]||null},query=>{
      assert.strictEqual(query,'(prefers-color-scheme: light)');return {matches:false};
    });
    assert.strictEqual(systemDark,'dark','系统已变暗时不能被旧的亮色缓存覆盖');
    values.tgp_theme_mode='manual';
    assert.strictEqual(resolve({getItem:key=>values[key]||null},()=>({matches:false})),'light',
      '手动模式应继续使用保存的主题');
    assert.strictEqual(resolve({getItem(){throw new Error('blocked')}},query=>{throw new Error('blocked')}),'dark',
      '本地存储不可用时安全回退暗色');
  });
  await test('系统外观恢复时仅在主题真的变化后重应用，不重放动画',async()=>{
    const match=js.match(/function syncSystemAppearance\(\)\{[\s\S]*?\n\}/);
    assert(match,'系统外观同步函数必须存在');
    const make=(mode,matches,current)=>{
      const calls=[];
      const fn=Function('localStorage','systemAppearanceQuery','document','applyTheme','return '+match[0])(
        {getItem:()=>mode},{matches}, {documentElement:{dataset:{theme:current}}}, theme=>calls.push(theme));
      fn();return calls;
    };
    assert.deepStrictEqual(make('system',true,'light'),[],'系统外观未变化时不应重放主题切换动画');
    assert.deepStrictEqual(make('system',false,'light'),['dark'],'系统外观变化后应同步到暗色');
    assert.deepStrictEqual(make('system',true,'dark'),['light'],'系统外观变化后应同步到亮色');
    assert.deepStrictEqual(make('manual',true,'dark'),[],'手动模式不应被系统外观覆盖');
  });
  await test('主题组件：主题/组件两栏，右上角三件套成套切换',async()=>{
    assert(html.includes('主题与组件</span>'));
    assert(html.includes('data-ap-tab="theme"')&&html.includes('data-ap-tab="component"'));
    assert(html.includes('data-ap-pane="theme"')&&html.includes('data-ap-pane="component"'));
    assert(html.includes('data-component-card="pixel"')&&html.includes('data-component-card="focus"')&&html.includes('data-component-card="sketch"'));
    assert(html.includes('data-pixel-mirror')&&html.includes('data-fs-preview'));
    assert(html.includes('id="fsMountTop"'));
    assert(html.includes('customElements.define("focus-switch"'));
    assert(html.includes('html[data-component="focus"] #btnTheme{'));
    assert(html.includes('function applyComponent(')&&html.includes('ui_component:c'));
    assert(html.includes("applyComponent(localStorage.getItem('tgp_component')||'pixel',false)"));
    assert(html.includes("FocusSwitchSet.syncTheme(t)"));
    assert(html.includes('.fs-mount .sr{'));
  });
  await test('刷新首屏用已保存标签显示页面而不是先露出总览',async()=>{
    const initial=html.indexOf("document.documentElement.dataset.initialTab=t");
    assert(initial>0&&initial<html.indexOf('<main>'),'首屏应在主体绘制前读取标签');
    assert(html.includes('html[data-initial-tab="settings"] #tab-overview{display:none!important}'),'设置页首屏必须隐藏总览');
    for(const tab of ['autos','groups','rules','logs','settings'])assert(html.includes(`html[data-initial-tab="${tab}"] #t-${tab}`),`${tab} 首屏必须按记忆选中导航`);
    assert(html.includes('html[data-initial-tab]:not([data-initial-tab="overview"]) #t-overview{color:var(--dim)!important'),'恢复非总览页时首屏必须取消总览高亮');
    assert(html.includes('restoreActiveTab(true)'),'DOM 初始恢复只切视觉');
    assert(html.includes('function goTabWithOptions(t,opts)')&&html.includes('if(opts.visualOnly)return'),'首屏恢复不得提前加载网络数据');
    assert(html.includes("document.documentElement.removeAttribute('data-initial-tab')"),'运行脚本接管导航后应移除首屏临时样式，后续点击沿用原有标签样式');
    assert(html.includes("if(!opts.visualOnly)document.documentElement.dataset.tabSwitching='1'")&&html.includes('html[data-tab-switching] .tabbar .tb{transition-property:flex,padding!important}'),'点击切页时避免旧高亮和新高亮的颜色过渡重叠');
    assert(html.includes('restoreActiveTab(false)'),'初始化完成后再加载目标页');
  });
  await test('底部导航可选经典/悬浮/简约/浮岛，并修复键盘收起后输入框焦点',async()=>{
    assert(html.includes('data-dock-card="classic"')&&html.includes('data-dock-card="hover"')&&html.includes('data-dock-card="compact"')&&html.includes('data-dock-card="float"'));
    assert(html.includes("L.getItem('tgp_dock_v')")&&html.includes("d='float'"),'首屏要做一次性浮岛迁移');
    assert(html.includes("dataset.dock=(d==='compact'||d==='float'||d==='hover')?d:'float'"),'首屏默认浮岛，并恢复之后的选择');
    assert(html.includes('html[data-dock="compact"] .tabbar')&&html.includes('html[data-dock="float"] .tabbar')&&html.includes('html[data-dock="hover"] .tabbar'));
    assert(html.includes('flex:0 0 clamp(96px,28vw,112px)'),'浮岛当前项胶囊要收窄，不能挤占其他图标');
    assert(html.includes('.tb-label')&&html.includes("function applyDock(")&&html.includes('ui_dock:d'));
    assert(html.includes("applyDock(localStorage.getItem('tgp_dock')||'float',false)"),'启动兜底也应是浮岛');
    assert(html.includes('LiquidNav.hide()')&&html.includes("bar.classList.remove('liquid-on','liquid-paint','liquid-drag')"),'切换底栏要清掉液态残留，避免背景变透明');
    assert(html.includes('ops-typing-bubble')&&html.includes('ops-caret')&&html.includes("wrap.id='opsTyping'"),'bot 思考时要有竖条动画占位');
    assert(html.includes("document.addEventListener('pointerdown'")&&html.includes('i.blur()'));
    assert(html.includes('opsInputEl.focus({preventScroll:true})'));
  });
  await test('专注去外框、三件套铁边收边，手绘组件用 sketchy 纸张描边',async()=>{
    assert(html.includes('f=a*.008'));
    assert(!html.includes('f=a*.046'));
    assert(html.includes('html[data-component="focus"] #btnTheme::after'));
    assert(html.includes('0 0 0 1.5px rgba(12,15,20,.62),inset 0 0 0 1px rgba(255,255,255,.45)'));
    assert(html.includes('--focus-cap:45px')&&html.includes('height:var(--focus-cap)'));
    assert(html.includes('--sk-chip:36px')&&html.includes('html[data-theme="dark"][data-component="sketch"] #accountTop'));
    assert(html.includes('filter id="sketchy"')&&html.includes('feTurbulence')&&html.includes('feDisplacementMap'));
    assert(html.includes('filter id="sketchy-sm"')&&html.includes('filter id="sketchy-md"'));
    assert(html.includes('html[data-component="sketch"] #accountTop')&&html.includes('html[data-component="sketch"] #btnFeatureSearch'));
    assert(html.includes('id="skMountTop"')&&html.includes('id="skChk"'));
    assert(html.includes('sketch:{name:\'手绘\''));
    assert(html.includes("input:checked~.sk-box"));
    assert(html.includes('function sketchSync(')&&html.includes('FocusSwitchSet.adoptTheme(chk.checked?'));
    assert(html.includes('skMount.setAttribute(\'aria-hidden\',c===\'sketch\''));
    assert(!html.includes('input:checked+.sk-box'));
    assert(html.includes('.comp-sketch-wrap .sk-switch{font-size:23px'));
    assert(html.includes('  .comp-sketch-wrap .sk-switch{font-size:19px}'));
    assert(html.includes('html[data-component="sketch"] #btnTheme{width:84px;height:var(--sk-chip)'));
    assert(html.includes('border:2px solid #221d16'));
    assert(html.includes('html[data-theme="dark"] .sk-switch .sk-box{border-color:#e9dfc7;'));
    assert(!html.includes('border-color:#0f1319'));
    assert(html.includes('html[data-component="sketch"] #btnTheme .sk-switch{font-size:14.4px}'));
    assert(html.includes('box-shadow:3px 4px 0 1px rgba(26,26,26,.22)')&&!html.includes('rgba(34,29,22,.22)'));
    assert(html.includes('.sk-switch{position:relative;display:block;margin:0;'));
    assert(html.includes('transform:rotate(-.7deg);filter:url(#sketchy-sm)'));
    assert(html.includes('box-shadow:3px 4px 0 1px rgba(26,26,26,.22)'));
    assert(html.includes('开关是手绘的日月、云层与夜空。')&&!html.includes('同款墨线纸片'));
  });
  await test('勾选按钮改为翻转打勾并自动补块',async()=>{
    assert(html.includes('input[type="checkbox"]+.tick{'));
    assert(html.includes('rotateZ(360deg) rotateY(360deg)'));
    assert(html.includes('color:var(--on-acc,#0b0d12)'));
    assert(html.includes('cb.insertAdjacentElement(\'afterend\',t)'));
    assert(html.includes("new MutationObserver(function(ms)"));
    assert(html.includes('input[type="checkbox"]:focus-visible+.tick'));
  });
  await test('复选框已有对勾时复用，重新扫描不会重复插入',async()=>{
    const existing={classList:{contains:name=>name==='tick'}};
    function checkbox(nextElementSibling){
      return {type:'checkbox',nextElementSibling,insertions:[],insertAdjacentElement(position,node){
        assert.strictEqual(position,'afterend');this.nextElementSibling=node;this.insertions.push(node);
      }};
    }
    const appearance=checkbox(existing),plain=checkbox(null);
    const start=html.indexOf('/* 勾选按钮：为每个复选框补一个可见的勾选块');
    const end=html.indexOf('</script>',start);
    assert(start>=0&&end>start);
    let rescan;
    vm.runInNewContext(html.slice(start,end),{
      document:{readyState:'complete',body:{},querySelectorAll:()=>[appearance,plain],
        createElement:()=>({setAttribute(){}})},
      MutationObserver:class{constructor(callback){rescan=callback}observe(){}}
    });
    rescan([{addedNodes:[{querySelectorAll:()=>[appearance,plain]}]}]);
    assert.strictEqual(appearance.__tick,existing);
    assert.strictEqual(appearance.insertions.length,0);
    assert.strictEqual(plain.insertions.length,1);
    assert.strictEqual(plain.__tick.className,'tick');
  });
  await test('退出改为长按3秒确认并走燃烧转场，登录同样走燃烧',async()=>{
    assert(html.includes('id="burnConfirm"')&&html.includes('id="bcHold"')&&html.includes('id="burnFx"'));
    assert(html.includes('const DURATION=3000'));
    assert(html.includes('window.openBurnConfirm();'));
    assert(!html.includes('async function btnPanelOut(){'));
    assert(html.includes("AccountBurn.play({originEl:btn,dest:gate,mode:'consume'})"));
    assert(html.includes("AccountBurn.play({originEl:hold,dest:landing,mode:'reveal'})"));
    assert(html.includes("if(!played)await BurnFX.run({glow:.92,label:'正在验证…'")===false);
    assert(html.includes("await BurnFX.run({glow:1,label:'正在退出…'"));
    assert(html.indexOf("await api('/api/panel/login'")<html.indexOf("mode:'consume'"));
    assert(html.includes("trim()&&cap")||html.includes("if(!cap){const el=$('#lgErr')"));
  });
  await test('位图验证码直接显示且不泄露答案',async()=>{
    context.api=async()=>({image:'data:image/png;base64,aGVsbG8=',required:true});
    await run('reloadCaptcha()');assert.strictEqual(element('#lgCapImg').src,'data:image/png;base64,aGVsbG8=');
  });
  await test('兼容旧SVG验证码便于跨版本升级',async()=>{
    context.api=async()=>({svg:'<svg></svg>'});await run('reloadCaptcha()');
    assert(element('#lgCapImg').src.startsWith('data:image/svg+xml;base64,'));
  });
  await test('拒绝将远程或脚本URL作为验证码图片',async()=>{
    context.api=async()=>({image:'javascript:alert(1)'});await run('reloadCaptcha()');
    assert.strictEqual(element('#lgCapImg').src,undefined);
  });
  await test('旧日期不显示今日已签',async()=>{
    const a={type:'signin',target:'@test',command:'/sign',win_start:'08:00',win_end:'12:00',last_at:'2000-01-01',signed_today:false};
    context.autoInput=a;assert(!run('autoDesc(autoInput)').includes('今日已签'));assert(run('autoDesc(autoInput)').includes('上次成功'));
    a.signed_today=true;assert(run('autoDesc(autoInput)').includes('今日已签'));
  });
  await test('定时抢注表单提供秒级时间和完整单次流程字段',async()=>{
    const form=formOf('scheduled_register');
    for(const id of ['trName','trDate','trTime','trSecond','trTarget','trCommand','trButton','trHistoryFirst','trClosedRetry','trClosedKeywords','trClosedInterval','trTrigger','trReply','trSuccess','trTimeout'])assert(form.includes('id="'+id+'"'));
    const date=form.match(/<input\b[^>]*id="trDate"[^>]*>/)[0];assert(date.includes('type="text"'));assert(date.includes('maxlength="10"'));
    const time=form.match(/<input\b[^>]*id="trTime"[^>]*>/)[0];assert(time.includes('type="text"'));assert(time.includes('readonly'));assert(time.includes("openTimePicker('trTime')"));
    const second=form.match(/<input\b[^>]*id="trSecond"[^>]*>/)[0];for(const attr of ['type="number"','min="0"','max="59"','step="1"'])assert(second.includes(attr));assert(form.includes('执行一次后不会自动重试'));
  });
  await test('定时抢注保存精确提交目标、指令、按钮、触发、回复和成功关键词',async()=>{
    run("cancelAutoEdit('scheduled_register')");
    const values={trName:'限时注册',trDate:'20261030',trTime:'09:00',trSecond:'1',trTarget:'@dummy_bot',trCommand:'/start',trButton:'开始注册',trTrigger:'请输入注册码',trReply:'TEST-CODE',trSuccess:'注册成功',trTimeout:'45'};
    for(const [id,value] of Object.entries(values))element('#'+id).value=value;
    element('#trHistoryFirst').checked=true;
    element('#trClosedRetry').checked=true;element('#trClosedKeywords').value='注册已关闭';element('#trClosedInterval').value='7';
    let body;context.api=async(_path,options)=>{body=JSON.parse(options.body);return {}};
    await run("saveAuto('scheduled_register')");
    assert.deepStrictEqual(JSON.parse(JSON.stringify(body)),{type:'scheduled_register',name:'限时注册',scheduled_at:'2026-10-30T09:00:01',target:'@dummy_bot',command:'/start',click_btn:1,btn_text:'开始注册',button_mode:'script',history_first:1,fail_kw:'注册已关闭',poll_interval:7,keywords:'请输入注册码',reply_text:'TEST-CODE',success_kw:'注册成功',result_timeout:45,retries:0});
  });
  await test('签到表单包含两段中文秒数标签、默认值及范围步进',async()=>{
    const form=formOf('signin');
    for(const [id,label,value] of [['sCommandDelay','发送命令后延迟（秒）','1.6'],['sButtonDelay','点击按钮后延迟（秒）','2']]){
      assert(form.includes('<label for="'+id+'">'+label+'</label>'));
      assert(!form.includes('sPoemMode'));
      const input=form.match(new RegExp('<input\\b[^>]*id="'+id+'"[^>]*>'))[0];
      for(const attr of ['type="number"','value="'+value+'"','min="0"','max="120"','step="0.1"','required'])assert(input.includes(attr));
    }
    assert(form.includes('发送命令 → 等待命令后延迟 → 点击按钮 → 等待按钮后延迟 → 后续图片处理'));
    assert(form.includes('0 秒表示立即进行'));
  });
  await test('诗词签到是独立分组和独立表单，BOT表单不再含诗词字段',async()=>{
    assert(html.includes('id="aCntPoem"')&&html.includes('id="aListPoem"')&&html.includes('id="af-poem"'));
    assert(html.includes('onclick="openPoemForm()"'));
    assert(html.includes('<select id="pTarget" required>'));
    assert(!html.includes('id="pSecondWindow"'));
    assert(!html.includes('id="pFirst"')&&!html.includes('id="pSecond"')&&html.includes('诗句来源：内置诗库')&&html.includes('七言'));
    assert(!formOf('signin').includes('sPoemMode'));
    run("openPoemForm()");
    assert.strictEqual(element('#pName').value,'群诗词签到');
    assert.strictEqual(element('#pFinal').value,'就位');
    assert.strictEqual(element('#pDelete').checked,false);
    run("watchedGroups=[{chat_id:'-1001',name:'有效群'},{chat_id:'-1002',name:'<坏群>'}];renderPoemGroupOptions('-1001')");
    assert(element('#pTarget').innerHTML.includes('有效群'));
    assert(element('#pTarget').innerHTML.includes('&lt;坏群&gt;'));
    assert.strictEqual(element('#pTarget').value,'-1001');
  });
  await test('诗词签到保存为独立 signin_poem 类型并带删除开关',async()=>{
    run("openPoemForm()");
    const values={'#pName':'诗词独立','#pTarget':'-1001234567890','#pFinal':'就位','#pBoxText':'盲盒','#pBoxEmoji':'🎁','#pBoxWait':'8','#pCommandDelay':'2','#pResultTimeout':'40','#pKw':'签到成功','#pFw':'失败','#pPts':'获得积分\\s*(\\d+)','#pRetries':'1'};
    for(const [id,value] of Object.entries(values))element(id).value=value;
    element('#pDelete').checked=true;
    let request;context.api=async(p,o)=>{request=[p,o];return {}};
    await run("saveAuto('poem')");
    assert.strictEqual(request[0],'/api/autos');assert.strictEqual(request[1].method,'POST');
    const body=JSON.parse(request[1].body);
    assert.strictEqual(body.type,'signin_poem');assert.strictEqual(body.signin_poem_mode,1);
    assert.strictEqual(body.command,'');assert.strictEqual(body.reply_text,'');
    assert.strictEqual(body.keywords,'就位');assert.strictEqual(body.poem_delete_on_success,1);
    assert.strictEqual(body.poem_box_wait,8);assert.strictEqual(body.is_chat,1);
  });
  await test('所有任务表单字段 ID 唯一，避免不同表单抢同一个输入框',async()=>{
    const forms=[...html.matchAll(/<form[^>]*onsubmit="saveAuto\(([^)]*)\)[^"]*"[^>]*>([\s\S]*?)<\/form>/g)];
    assert(forms.length>=10);
    const seen=new Map();
    for(const m of forms){
      const type=m[1];if(!type)continue;
      for(const idm of m[2].matchAll(/\bid="([^"]+)"/g)){
        const id=idm[1];if(id.includes('${'))continue;
        if(seen.has(id))throw new Error('任务表单 '+type+' 与 '+seen.get(id)+' 重复使用字段 ID: '+id);
        seen.set(id,type);
      }
    }
  });
  await test('红包任务名称和冷却读取独立字段，不被诗词表单抢占',async()=>{
    run("globalThis.getAutoGroups=()=>'';openAutoForm('redpacket')");
    element('#pName').value='诗词旧值';element('#rpName').value='红包1';element('#rpCd').value='6';
    element('#pSuccessReply').checked=false;element('#pAiFlock').checked=false;element('#pCdUnlimited').checked=false;
    let request;context.api=async(p,o)=>{if(p==='/api/autos'&&o.method==='POST'){request=[p,o];return {id:7}}return {autos:[]}};
    await run("saveAuto('redpacket')");
    assert.strictEqual(request[0],'/api/autos');const body=JSON.parse(request[1].body);
    assert.strictEqual(body.type,'redpacket');assert.strictEqual(body.name,'红包1');assert.strictEqual(body.cooldown,6);
    assert.strictEqual(body.keep_window,0);assert.strictEqual(body.win_start,'08:00');assert.strictEqual(body.win_end,'23:00');
  });
  await test('抢红包时间段可开启保存并校验倒置与相同时间',async()=>{
    run("globalThis.getAutoGroups=()=>'';openAutoForm('redpacket')");
    element('#rpName').value='定时红包';element('#rpTimeOn').checked=true;
    element('#rpWinStart').value='08:00';element('#rpWinEnd').value='23:00';
    let request;context.api=async(p,o)=>{if(p==='/api/autos'&&o.method==='POST'){request=[p,o];return {id:8}}return {autos:[]}};
    await run("saveAuto('redpacket')");
    let body=JSON.parse(request[1].body);
    assert.strictEqual(body.keep_window,1);assert.strictEqual(body.win_start,'08:00');assert.strictEqual(body.win_end,'23:00');
    element('#rpName').value='定时红包';element('#rpTimeOn').checked=true;element('#rpWinStart').value='09:00';element('#rpWinEnd').value='09:00';
    let sent=0;context.api=async()=>{sent++;return {}};await run("saveAuto('redpacket')");assert.strictEqual(sent,0);
    element('#rpName').value='定时红包';element('#rpTimeOn').checked=true;element('#rpWinStart').value='22:00';element('#rpWinEnd').value='02:00';
    context.api=async(p,o)=>{if(p==='/api/autos'&&o.method==='POST'){request=[p,o];return {id:8}}return {autos:[]}};
    await run("saveAuto('redpacket')");body=JSON.parse(request[1].body);
    assert.strictEqual(body.win_start,'22:00');assert.strictEqual(body.win_end,'02:00');
  });
  await test('抢红包回填时间段并显示摘要与取消恢复',async()=>{
    run('globalThis.setAutoGroups=()=>{};globalThis.getAutoGroups=()=>"";globalThis.toggleRedpacketTime=()=>{};globalThis.toggleRedpacketReply=()=>{};globalThis.toggleRedpacketFlock=()=>{}');
    context.redpacketInput={id:9,type:'redpacket',name:'红包',groups:'',cooldown:5,keep_window:1,win_start:'22:00',win_end:'02:00',enabled:1};
    run('autos=[redpacketInput];editAutoItem(9)');
    assert.strictEqual(element('#rpTimeOn').checked,true);
    assert.strictEqual(element('#rpWinStart').value,'22:00');assert.strictEqual(element('#rpWinEnd').value,'02:00');
    assert(run('autoDesc(redpacketInput)').includes('时间段 22:00–02:00'));
    context.redpacketInput.keep_window=0;
    assert(run('autoDesc(redpacketInput)').includes('24 小时运行'));
    run("cancelAutoEdit('redpacket')");
    assert.strictEqual(element('#rpTimeOn').checked,false);
    assert.strictEqual(element('#rpWinStart').value,'08:00');assert.strictEqual(element('#rpWinEnd').value,'23:00');
  });
  await test('新增及取消编辑恢复 1.6 秒和 2 秒默认值',async()=>{
    editSignin({command_delay:0,button_delay:0});run("closeAutoForm('signin');openAutoForm('signin')");
    assert.strictEqual(element('#sCommandDelay').value,'1.6');assert.strictEqual(element('#sButtonDelay').value,'2');
    assert.strictEqual(run('editAuto'),null);
  });
  await test('签到编辑回填保留数值零、字符串零及独立小数',async()=>{
    for(const [command_delay,button_delay] of [[0,0],['0','0'],[0,2.7],[3.1,0],[120,0.1]]){
      editSignin({command_delay,button_delay});
      assert.strictEqual(element('#sCommandDelay').value,String(command_delay));
      assert.strictEqual(element('#sButtonDelay').value,String(button_delay));
    }
  });
  await test('旧任务缺失或 null 延迟时编辑回填默认且不覆盖另一段零',async()=>{
    for(const delays of [{},{command_delay:null,button_delay:null},{command_delay:0},{button_delay:0}]){
      editSignin(delays);
      assert.strictEqual(element('#sCommandDelay').value,String(delays.command_delay??1.6));
      assert.strictEqual(element('#sButtonDelay').value,String(delays.button_delay??2));
    }
  });
  await test('新增保存 JSON 包含数值默认延迟，空值同样回退默认',async()=>{
    for(const overrides of [{},{'#sCommandDelay':'','#sButtonDelay':' '}]){
      prepareSignin(overrides);let request;
      context.api=async(p,o)=>{request=[p,o];return {}};await run("saveAuto('signin')");
      assert.strictEqual(request[0],'/api/autos');assert.strictEqual(request[1].method,'POST');
      const body=JSON.parse(request[1].body);
      assert.strictEqual(body.command_delay,1.6);assert.strictEqual(body.button_delay,2);
      assert.strictEqual(body.type,'signin');assert.strictEqual(body.target,'@dummy_bot');
    }
  });
  await test('新增保存零延迟 JSON 为数值零而非默认值',async()=>{
    prepareSignin({'#sCommandDelay':'0','#sButtonDelay':'0'});let body;
    context.api=async(p,o)=>{body=JSON.parse(o.body);return {}};await run("saveAuto('signin')");
    assert.strictEqual(body.command_delay,0);assert.strictEqual(body.button_delay,0);
  });
  await test('签到验证码可多选 AI API 并在编辑时完整回填',async()=>{
    const first='0123456789abcdef',second='fedcba9876543210';
    context.providerFixture=[{id:first,note:'主线路',enabled:true},{id:second,note:'备用线路',enabled:true},{id:'aaaaaaaaaaaaaaaa',note:'停用线路',enabled:false}];
    run('aiProviders=providerFixture;renderSigninAIProviders()');prepareSignin();element('#sRecognitionMode').value='captcha';
    assert(!element('#sCaptchaProviders').innerHTML.includes('停用线路'));
    for(const id of [first,second])element('#sCaptchaProviders').listeners.click({target:{closest:()=>({dataset:{signinAi:id}})}});
    let body;context.api=async(_p,o)=>{body=JSON.parse(o.body);return {}};await run("saveAuto('signin')");
    assert.strictEqual(body.ai_provider_ids,first+','+second);
    editSignin({ai_provider_ids:second});assert.strictEqual(run("[...signinAIProviderSel].join(',')"),second);
    assert(element('#sCaptchaProviders').innerHTML.includes('备用线路'));
  });
  await test('签到图片处理三选一，图片模式保存自定义提示词并兼容旧验证码任务',async()=>{
    const form=formOf('signin');
    for(const mode of ['none','captcha','image'])assert(form.includes('<option value="'+mode+'"'));
    prepareSignin();assert.strictEqual(element('#sImagePrompt').value,run('DEFAULT_SIGNIN_IMAGE_PROMPT'));
    element('#sRecognitionMode').value='image';element('#sImagePrompt').value='只输出物体名称';let body;
    context.api=async(_p,o)=>{body=JSON.parse(o.body);return {}};await run("saveAuto('signin')");
    assert.strictEqual(body.signin_recognition_mode,'image');assert.strictEqual(body.signin_captcha,0);assert.strictEqual(body.signin_image_prompt,'只输出物体名称');assert.strictEqual(body.signin_image_action,'reply');
    editSignin({signin_recognition_mode:'image',signin_image_prompt:'自定义识图提示',signin_image_action:'click'});assert.strictEqual(element('#sRecognitionMode').value,'image');assert.strictEqual(element('#sImagePrompt').value,'自定义识图提示');assert.strictEqual(element('#sImageAction').value,'click');
    editSignin({signin_captcha:1});assert.strictEqual(element('#sRecognitionMode').value,'captcha');
    prepareSignin();element('#sRecognitionMode').value='image';element('#sImagePrompt').value=' ';let sent=0;context.api=async()=>{sent++;return {}};await run("saveAuto('signin')");assert.strictEqual(sent,0);
  });
  await test('编辑 PUT 保存独立延迟和边界值且保持启用状态',async()=>{
    for(const [command_delay,button_delay] of [[0,120],[120,0],[0.1,3.7]]){
      editSignin();element('#sCommandDelay').value=command_delay;element('#sButtonDelay').value=button_delay;
      let request;context.api=async(p,o)=>{request=[p,o];return {}};await run("saveAuto('signin')");
      assert.strictEqual(request[0],'/api/autos/42');assert.strictEqual(request[1].method,'PUT');
      const body=JSON.parse(request[1].body);
      assert.strictEqual(body.command_delay,command_delay);assert.strictEqual(body.button_delay,button_delay);
      assert.strictEqual(body.enabled,0);
    }
  });
  await test('任一签到延迟越界、非数值或步进不符不会调用接口',async()=>{
    let sent=0;context.api=async()=>{sent++;return {}};
    for(const id of ['#sCommandDelay','#sButtonDelay'])for(const value of ['-0.1','120.1','NaN','Infinity','1.05']){
      prepareSignin({[id]:value});await run("saveAuto('signin')");
      assert(calls.at(-1)[1].includes('0–120 秒'));assert(calls.at(-1)[1].includes('0.1 秒'));
    }
    assert.strictEqual(sent,0);
  });
  await test('签到摘要显示默认、零及独立延迟，异常文本安全转义',async()=>{
    for(const delays of [{},{command_delay:0,button_delay:0},{command_delay:0.1,button_delay:120}]){
      context.autoInput={type:'signin',target:'@dummy_bot',command:'/sign',win_start:'08:00',win_end:'12:00',...delays};
      const desc=run('autoDesc(autoInput)');
      assert(desc.includes('命令后 '+(delays.command_delay??1.6)+'秒'));
      assert(desc.includes('按钮后 '+(delays.button_delay??2)+'秒'));
    }
    context.autoInput.command_delay='<img src=x>';assert(!run('autoDesc(autoInput)').includes('<img'));
    assert(run('autoDesc(autoInput)').includes('&lt;img'));
  });
  await test('结果等待表单包含默认值范围步进及持续轮询语义',async()=>{
    const form=formOf('signin');
    for(const [id,label,value,min,max,step] of [['sResultDelay','结果判断前延迟（秒）','0','0','120','0.1'],['sResultTimeout','等待最终回复上限（秒）','30','1','300','1']]){
      assert(form.includes('<label for="'+id+'">'+label+'</label>'));
      assert(!form.includes('sPoemMode'));
      const input=form.match(new RegExp('<input\\b[^>]*id="'+id+'"[^>]*>'))[0];
      for(const attr of ['type="number"','value="'+value+'"','min="'+min+'"','max="'+max+'"','step="'+step+'"','required'])assert(input.includes(attr));
    }
    for(const text of ['按钮/命令完成或验证提交后','先等待结果判断前延迟','持续轮询最终结果','不是等一次就判断','本日不自动重发'])assert(form.includes(text));
    assert(form.includes('<label for="sResultMode">结果判定依据</label>'));
    assert(form.includes('<option value="auto" selected>新回复 + 消息/按钮变化（推荐）</option>'));
    assert(form.includes('<option value="reply">只看机器人新回复</option>'));
    assert(form.includes('未变化的旧按钮不会误判'));
  });
  await test('结果等待新建及关闭取消恢复零秒和三十秒默认值',async()=>{
    for(const reset of ["cancelAutoEdit('signin')","closeAutoForm('signin');openAutoForm('signin')"]){
      editSignin({result_delay:9.2,result_timeout:123});run(reset);
      assert.strictEqual(element('#sResultDelay').value,'0');assert.strictEqual(element('#sResultTimeout').value,'30');assert.strictEqual(run('editAuto'),null);
    }
  });
  await test('旧任务结果等待缺失或 null 独立回填不影响已有配置',async()=>{
    for(const data of [{},{result_delay:null,result_timeout:null},{result_delay:0},{result_delay:null,result_timeout:1},{result_delay:120,result_timeout:null}]){
      editSignin(data);assert.strictEqual(element('#sResultDelay').value,String(data.result_delay??0));assert.strictEqual(element('#sResultTimeout').value,String(data.result_timeout??30));
    }
  });
  await test('结果等待编辑保留数值零字符串零及合法上下边界',async()=>{
    for(const [result_delay,result_timeout] of [[0,1],['0','300'],[0.1,30],[120,300],[0,0],['0','0']]){
      editSignin({result_delay,result_timeout});assert.strictEqual(element('#sResultDelay').value,String(result_delay));assert.strictEqual(element('#sResultTimeout').value,String(result_timeout));
    }
  });
  await test('结果等待新增保存数值默认值且空白输入独立回退',async()=>{
    for(const fields of [{},{'#sResultDelay':' ','#sResultTimeout':''}]){
      prepareSignin(fields);let request;context.api=async(p,o)=>{request=[p,o];return {}};await run("saveAuto('signin')");
      assert.strictEqual(request[0],'/api/autos');assert.strictEqual(request[1].method,'POST');const body=JSON.parse(request[1].body);
      assert.strictEqual(body.result_delay,0);assert.strictEqual(body.result_timeout,30);
    }
  });
  await test('结果等待 POST PUT 保留完整签到参数零次重试及边界',async()=>{
    for(const editing of [false,true])for(const [delay,timeout] of [[0,1],[120,300],[0.1,30]]){
      editing?editSignin({enabled:0}):prepareSignin();
      const values={'#sName':'完整任务','#sTarget':'@dummy_bot','#sCmd':'/checkin','#sIconUrl':'https://dummy.invalid/icon.png','#sWinStart':'09:00','#sWinEnd':'10:00','#sCommandDelay':'0','#sButtonDelay':'2.7','#sResultDelay':delay,'#sResultTimeout':timeout,'#sBtnText':'签到','#sBtnEmoji':'✅','#sClicks':'3','#sClickGap':'500','#sRefreshButtons':'0','#sKw':'成功','#sFw':'明确失败','#sPts':'积分:(\\d+)','#sRetries':'0'};
      for(const [id,value] of Object.entries(values))element(id).value=value;
      for(const id of ['#sIsChat','#sClickBtn'])element(id).checked=true;element('#sRecognitionMode').value='captcha';
      let request;context.api=async(p,o)=>{request=[p,o];return {}};await run("saveAuto('signin')");
      assert.strictEqual(request[0],editing?'/api/autos/42':'/api/autos');assert.strictEqual(request[1].method,editing?'PUT':'POST');
      const expected={type:'signin',name:'完整任务',target:'@dummy_bot',command:'/checkin',icon_url:'https://dummy.invalid/icon.png',is_chat:1,win_start:'09:00',win_end:'10:00',signin_independent:0,signin_second_enabled:0,signin_second_start:'12:00',signin_second_end:'12:30',signin_windows:'[["09:00","10:00"]]',signin_window_mode:'random',signin_skip_enabled:0,signin_skip_min_days:7,signin_skip_max_days:11,click_btn:1,btn_text:'签到',btn_emoji:'✅',click_times:3,click_interval:500,refresh_buttons:0,button_mode:'script',popup_success_kw:'',popup_fail_kw:'',command_delay:0,button_delay:2.7,result_delay:delay,result_timeout:timeout,result_mode:'auto',success_kw:'成功',fail_kw:'明确失败',points_pat:'积分:(\\d+)',retries:0,signin_recognition_mode:'captcha',signin_image_prompt:run('DEFAULT_SIGNIN_IMAGE_PROMPT'),signin_image_action:'reply',signin_captcha_source:'image',signin_captcha:1};
      if(editing)expected.enabled=0;assert.deepStrictEqual(JSON.parse(request[1].body),expected);
    }
  });
  await test('签到卡片提供批量补签入口并走专用接口',async()=>{
    assert(html.includes('onclick="retryFailedSignins()"'));
    assert(html.includes("api('/api/autos/signin-retry',{method:'POST'"));
    assert(html.includes('今天已经成功的任务会自动跳过'));
    assert(html.includes('正在执行的任务不会重复提交'));
  });
  await test('结果判定模式默认自动并保留仅新回复选择',async()=>{
    editSignin({});assert.strictEqual(element('#sResultMode').value,'auto');
    editSignin({result_mode:'reply'});assert.strictEqual(element('#sResultMode').value,'reply');
    prepareSignin({'#sResultMode':'reply'});let request;context.api=async(p,o)=>{request=[p,o];return {}};await run("saveAuto('signin')");
    assert.strictEqual(JSON.parse(request[1].body).result_mode,'reply');
  });
  await test('结果等待拒绝越界非有限数及错误步进且不发送请求',async()=>{
    let sent=0;context.api=async()=>{sent++;return {}};
    for(const [id,invalid,hint] of [['#sResultDelay',['-0.1','120.1','NaN','Infinity','1.05'],'0–120 秒'],['#sResultTimeout',['0','-1','301','NaN','Infinity','1.1'],'1–300 秒']]){
      for(const value of invalid){prepareSignin({[id]:value});await run("saveAuto('signin')");assert(calls.at(-1)[1].includes(hint));}
    }
    assert.strictEqual(sent,0);
  });
  await test('结果等待任务摘要显示缺省零边界且安全转义',async()=>{
    for(const values of [{},{result_delay:null,result_timeout:null},{result_delay:0,result_timeout:1},{result_delay:120,result_timeout:300}]){
      context.autoInput={type:'signin',...values};const desc=run('autoDesc(autoInput)');
      assert(desc.includes('结果判断前延迟 '+(values.result_delay??0)+'秒'));assert(desc.includes('等待最终回复上限 '+(values.result_timeout??30)+'秒'));
    }
    context.autoInput={type:'signin',result_delay:'<img src=x>',result_timeout:'<script>bad()</script>'};const desc=run('autoDesc(autoInput)');assert(desc.includes('&lt;img')&&desc.includes('&lt;script'));assert(!desc.includes('<img')&&!desc.includes('<script'));
  });
  await test('连点下拉框提供刷新默认及复用两种明确模式',async()=>{
    const select=html.match(/<select id="sRefreshButtons">([\s\S]*?)<\/select>/)[1];
    assert(select.includes('<option value="1" selected>刷新按钮状态'));
    assert(select.includes('<option value="0">复用同一按钮'));
    assert(select.includes('适合会变化按钮')&&select.includes('不重新获取消息'));
  });
  await test('连点模式编辑保留数值零及字符串零，旧任务默认一',async()=>{
    for(const data of [{refresh_buttons:0},{refresh_buttons:'0'},{refresh_buttons:1},{refresh_buttons:'1'},{},{refresh_buttons:null}]){
      editSignin(data);assert.strictEqual(element('#sRefreshButtons').value,String(data.refresh_buttons??1));
    }
  });
  await test('取消编辑和关闭后新建都恢复默认刷新模式',async()=>{
    editSignin({refresh_buttons:0});run("cancelAutoEdit('signin')");
    assert.strictEqual(element('#sRefreshButtons').value,'1');assert.strictEqual(run('editAuto'),null);
    editSignin({refresh_buttons:0});run("closeAutoForm('signin');openAutoForm('signin')");
    assert.strictEqual(element('#sRefreshButtons').value,'1');
  });
  await test('新增连点模式保存数值零或一，默认及空选项为一',async()=>{
    for(const [value,expected] of [[undefined,1],['0',0],['1',1],['',1]]){
      prepareSignin(value===undefined?{}:{'#sRefreshButtons':value});let request;
      context.api=async(p,o)=>{request=[p,o];return {}};await run("saveAuto('signin')");
      assert.strictEqual(request[0],'/api/autos');assert.strictEqual(request[1].method,'POST');
      const body=JSON.parse(request[1].body);assert.strictEqual(body.refresh_buttons,expected);
      assert.strictEqual(typeof body.refresh_buttons,'number');
      assert.strictEqual(body.command_delay,1.6);assert.strictEqual(body.button_delay,2);
    }
  });
  await test('编辑 PUT 保存零或一模式且不改变延迟和启用状态',async()=>{
    for(const refresh_buttons of [0,1]){
      editSignin({refresh_buttons,command_delay:0,button_delay:3.7});let request;
      context.api=async(p,o)=>{request=[p,o];return {}};await run("saveAuto('signin')");
      assert.strictEqual(request[0],'/api/autos/42');assert.strictEqual(request[1].method,'PUT');
      const body=JSON.parse(request[1].body);assert.strictEqual(body.refresh_buttons,refresh_buttons);
      assert.strictEqual(body.command_delay,0);assert.strictEqual(body.button_delay,3.7);assert.strictEqual(body.enabled,0);
    }
  });
  await test('签到摘要显示默认刷新或复用模式并不插入异常字段HTML',async()=>{
    for(const [value,label] of [[undefined,'刷新按钮状态'],[null,'刷新按钮状态'],[1,'刷新按钮状态'],[0,'复用同一按钮'],['0','复用同一按钮'],['<img src=x>','刷新按钮状态']]){
      context.autoInput={type:'signin',target:'@dummy',command:'/sign',click_btn:1,refresh_buttons:value};
      const desc=run('autoDesc(autoInput)');assert(desc.includes(label));assert(!desc.includes('<img'));
    }
    context.autoInput.click_btn=0;assert(!run('autoDesc(autoInput)').includes('刷新按钮状态'));
  });
  await test('备份管理在更新卡片内，默认优先保留最新且清理按钮初始禁用',async()=>{
    const card=html.slice(html.indexOf('id="updInfo"'),html.indexOf('id="sCooldown"'));
    for(const id of ['backupsInfo','backupsReason','backupsList','backupsResult','backupsLoadBtn','backupsKeepBtn','backupsAllBtn'])assert(card.includes('id="'+id+'"'));
    assert(card.indexOf('id="backupsKeepBtn"')<card.indexOf('id="backupsAllBtn"'));
    assert(/id="backupsKeepBtn"[^>]*disabled/.test(card));assert(/id="backupsAllBtn"[^>]*disabled/.test(card));
    assert(card.includes('保留最新一份，清理其余')&&!card.includes('保留最新一份，清理其余（推荐）'));run('syncBackupButtons()');assert(element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
    let sent=0;context.api=async()=>{sent++;return {}};await run("cleanupBackups('all')");assert.strictEqual(sent,0);
  });
  await test('GET 备份展示份数空间及名称元数据，所有文本均拒绝 HTML sink',async()=>{
    const name='<img src=x onerror=globalThis.__backupInjected=1>',created_at='<script>bad()</script>',kind='<b>kind</b>';
    await loadMockBackups(mockBackups(1,{items:[{name,bytes:2048,created_at,kind}],total_bytes:2048}));
    assert.strictEqual(element('#backupsInfo').textContent,'备份共 1 份 · 占用 2.0 KiB');
    const rows=element('#backupsList').children;assert.strictEqual(rows.length,1);
    assert.strictEqual(rows[0].children[0].textContent,name);
    assert.strictEqual(rows[0].children[1].textContent,'大小：2.0 KiB · 创建时间：'+created_at+' · 类型：'+kind);
    assert.strictEqual(run('globalThis.__backupInjected'),undefined);
    assert(element('#backupsKeepBtn').disabled);assert(!element('#backupsAllBtn').disabled);
    await loadMockBackups(mockBackups());assert.strictEqual(element('#backupsList').children.length,3);
  });
  await test('空备份及无清理许可默认禁止删除，理由作为文本显示',async()=>{
    await loadMockBackups(mockBackups(0));assert.strictEqual(element('#backupsList').textContent,'暂无备份');
    assert(element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
    for(const cleanup_allowed of [false,undefined,'true']){
      const reason='活动任务中 <script>alert(1)</script>';
      await loadMockBackups(mockBackups(3,{cleanup_allowed,reason}));
      assert(element('#backupsReason').textContent.includes(reason));assert(element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
      let sent=0;context.api=async()=>{sent++;return {}};
      const confirms=calls.filter(x=>x[0]==='confirm').length;
      await run("cleanupBackups('keep_latest');cleanupBackups('all')");
      assert.strictEqual(sent,0);assert.strictEqual(calls.filter(x=>x[0]==='confirm').length,confirms);
    }
  });
  await test('两种备份删除操作取消确认都不发请求，提示不可回滚且只删备份',async()=>{
    await loadMockBackups();let sent=0;context.api=async()=>{sent++;return {}};
    context.window.confirm=message=>{calls.push(['confirm',message]);return false};
    for(const mode of ['keep_latest','all']){
      await run("cleanupBackups('"+mode+"')");const text=calls.at(-1)[1];
      for(const word of ['不可恢复','不可回滚','备份版本','只删除备份','不删除数据库','会话','venv'])assert(text.includes(word));
      assert(text.includes(mode==='keep_latest'?'保留最新一份':'删除全部备份'));
      assert(!element('#backupsKeepBtn').disabled&&!element('#backupsAllBtn').disabled);
    }
    assert.strictEqual(sent,0);
  });
  await test('推荐清理 POST keep_latest keep=1 并刷新列表及释放空间',async()=>{
    await loadMockBackups();context.window.confirm=()=>true;const requests=[];
    context.api=async(p,o)=>{requests.push([p,o]);return p==='/api/backups/cleanup'?{ok:true,deleted:['backup-mock-1','backup-mock-2'],freed_bytes:2048,remaining:1}:mockBackups(1)};
    await run("cleanupBackups('keep_latest')");assert.strictEqual(requests.length,2);
    assert.strictEqual(requests[0][0],'/api/backups/cleanup');assert.strictEqual(requests[0][1].method,'POST');
    assert.deepStrictEqual(JSON.parse(requests[0][1].body),{mode:'keep_latest',keep:1});
    assert.strictEqual(requests[1][0],'/api/backups');assert.strictEqual(requests[1][1],undefined);
    assert(element('#backupsResult').textContent.includes('已删除 2 份'));assert(element('#backupsResult').textContent.includes('释放 2.0 KiB'));
    assert(element('#backupsInfo').textContent.includes('共 1 份'));assert(element('#backupsKeepBtn').disabled&&!element('#backupsAllBtn').disabled);
  });
  await test('删除全部只发送 mode=all 并刷新为空列表',async()=>{
    await loadMockBackups();const requests=[];
    context.api=async(p,o)=>{requests.push([p,o]);return p==='/api/backups/cleanup'?{ok:true,deleted:['a','b','c'],freed_bytes:3072,remaining:0}:mockBackups(0)};
    await run("cleanupBackups('all')");assert.strictEqual(requests.length,2);
    assert.strictEqual(requests[0][1].method,'POST');assert.deepStrictEqual(JSON.parse(requests[0][1].body),{mode:'all'});
    assert.strictEqual(requests[1][0],'/api/backups');assert.strictEqual(element('#backupsList').textContent,'暂无备份');
    assert(element('#backupsResult').textContent.includes('剩余 0 份'));assert(element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
  });
  await test('备份列表请求中禁止重复加载和任何清理，完成后恢复按钮',async()=>{
    await loadMockBackups();let resolve,sent=0;
    context.api=()=>{sent++;return new Promise(r=>{resolve=r})};
    const pending=run('loadBackups()');assert(element('#backupsLoadBtn').disabled&&element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
    await run("loadBackups();cleanupBackups('all');cleanupBackups('keep_latest')");assert.strictEqual(sent,1);
    resolve(mockBackups());await pending;
    assert(!element('#backupsLoadBtn').disabled&&!element('#backupsKeepBtn').disabled&&!element('#backupsAllBtn').disabled);
  });
  await test('清理请求及后续列表刷新期间都防重复且保持按钮禁用',async()=>{
    await loadMockBackups();context.window.confirm=()=>true;let resolvePost,resolveGet;const requests=[];
    context.api=(p,o)=>{requests.push([p,o]);return new Promise(r=>{if(p==='/api/backups/cleanup')resolvePost=r;else resolveGet=r})};
    const pending=run("cleanupBackups('keep_latest')");
    assert(element('#backupsLoadBtn').disabled&&element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
    await run("cleanupBackups('all');cleanupBackups('keep_latest');loadBackups()");assert.strictEqual(requests.length,1);
    resolvePost({ok:true,deleted:['a','b'],freed_bytes:2048,remaining:1});await new Promise(resolve=>setImmediate(resolve));
    assert.strictEqual(requests.length,2);assert.strictEqual(requests[1][0],'/api/backups');
    assert(element('#backupsLoadBtn').disabled&&element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
    await run("cleanupBackups('all');loadBackups()");assert.strictEqual(requests.length,2);
    resolveGet(mockBackups(1));await pending;assert(!element('#backupsLoadBtn').disabled&&!element('#backupsAllBtn').disabled);
  });
  await test('系统更新活动状态额外拒绝清理，完成更新后恢复许可',async()=>{
    await loadMockBackups();context.updateInput={current:'mock-version',running:true};run('renderUpd(updateInput)');
    assert(element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
    let sent=0;context.api=async()=>{sent++;return {}};await run("cleanupBackups('all');cleanupBackups('keep_latest')");assert.strictEqual(sent,0);
    context.updateInput.running=false;run('renderUpd(updateInput)');assert(!element('#backupsKeepBtn').disabled&&!element('#backupsAllBtn').disabled);
  });
  await test('无效清理模式或仅剩一份时拒绝推荐清理且不弹确认',async()=>{
    await loadMockBackups(mockBackups(1));let sent=0,confirms=0;
    context.api=async()=>{sent++;return {}};context.window.confirm=()=>{confirms++;return true};
    await run("cleanupBackups('keep_latest');cleanupBackups('unexpected')");assert.strictEqual(sent,0);assert.strictEqual(confirms,0);
  });
  await test('列表错误与清理错误都走原有提示且失效旧清理许可',async()=>{
    await loadMockBackups();context.api=async()=>{throw new Error('mock list unavailable')};await run('loadBackups()');
    assert(element('#backupsInfo').textContent.includes('mock list unavailable'));assert.deepStrictEqual(calls.at(-1),['toast','mock list unavailable',1]);
    assert(!element('#backupsLoadBtn').disabled&&element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
    await loadMockBackups();context.window.confirm=()=>true;context.api=async()=>{throw new Error('mock cleanup unavailable')};
    await run("cleanupBackups('all')");assert(element('#backupsResult').textContent.includes('mock cleanup unavailable'));
    assert.deepStrictEqual(calls.at(-1),['toast','mock cleanup unavailable',1]);assert(!element('#backupsLoadBtn').disabled&&element('#backupsAllBtn').disabled);
    await loadMockBackups();assert(!element('#backupsKeepBtn').disabled);
  });
  await test('清理后列表刷新失败及 ok=false 不恢复清理许可或伪报成功',async()=>{
    await loadMockBackups();context.window.confirm=()=>true;
    context.api=async p=>{if(p==='/api/backups')throw new Error('mock refresh unavailable');return {ok:true,deleted:['a'],freed_bytes:1,remaining:2}};
    await run("cleanupBackups('all')");assert(element('#backupsResult').textContent.includes('mock refresh unavailable'));assert(element('#backupsAllBtn').disabled);
    await loadMockBackups();let sent=0;context.api=async()=>{sent++;return {ok:false,error:'mock denied'}};
    await run("cleanupBackups('all')");assert.strictEqual(sent,1);assert(element('#backupsResult').textContent.includes('mock denied'));assert(element('#backupsAllBtn').disabled);
  });
  await test('备份真实 api 包装通过 mock fetch 展示 409 活动冲突与 401 登录错误',async()=>{
    let gated=0;const requests=[];
    const apiContext=vm.createContext({fetch:async(p,o)=>{requests.push([p,o]);return {status:409,ok:false,json:async()=>({detail:'mock 活动任务中，禁止清理'})}},showLoginGate(){gated++},requireAuth(){gated++}});
    vm.runInContext(slice('// ---------- 账号请求范围 ----------','const esc='),apiContext);
    await loadMockBackups();context.api=apiContext.api;context.window.confirm=()=>true;await run("cleanupBackups('keep_latest')");
    assert.strictEqual(requests.length,1);assert.strictEqual(requests[0][0],'/api/backups/cleanup');
    assert(element('#backupsResult').textContent.includes('mock 活动任务中'));assert(element('#backupsKeepBtn').disabled&&element('#backupsAllBtn').disabled);
    apiContext.fetch=async()=>({status:401});await run('loadBackups()');assert.strictEqual(gated,1);
    assert(element('#backupsInfo').textContent.includes('未登录面板'));assert(!element('#backupsLoadBtn').disabled&&element('#backupsAllBtn').disabled);
  });
  await test('改密码缺少原密码不会调用接口',async()=>{
    let sent=0;context.api=async()=>{sent++;return {}};
    element('#sNewPw').value='new-dummy-password';element('#sOldPw').value='';
    await run('changePw()');assert.strictEqual(sent,0);
    element('#sOldPw').value='old-dummy-password';await run('changePw()');assert.strictEqual(sent,1);
  });
  await test('更新完成后自动停止轮询',async()=>{
    context.api=async()=>({current:'1.0.4',running:true,phase:'restart'});
    await run('loadUpd(false)');assert.strictEqual(intervals.size,1);
    context.api=async()=>({current:'1.0.4',running:false,ok:true});await run('pollUpd()');
    assert.strictEqual(intervals.size,0);assert(element('#updInfo').innerHTML.includes('健康检查已通过'));
  });
  await test('更新完成自动刷新且更新期间 520–524 不报错',async()=>{
    assert(js.includes("tgp_update_pending_until")&&js.includes('scheduleUpdateReload'),'更新中要记录待恢复窗口并在成功后刷新');
    assert(js.includes('resumeUpdateWatch')&&js.includes('_tgp_refresh'),'刷新要带缓存穿透参数，并在页面重开后恢复观察');
    assert(js.includes("status>=520&&status<=524"),'Cloudflare 520–524 要识别为暂时状态');
    const pending=Date.now()+60000;
    const ctx=vm.createContext({Date,Number,String,Error,JSON,localStorage:{getItem:k=>k==='tgp_service_pending_until'?String(pending):null}});
    vm.runInContext("function updServicePending(){try{const until=Number(localStorage.getItem('tgp_service_pending_until')||0);return Number.isFinite(until)&&until>Date.now()}catch(e){return false}};"+slice('function apiErrorMessage(data,status){','async function api('),ctx);
    assert.strictEqual(ctx.apiErrorMessage({},521),'服务正在重启，稍候会自动恢复');
    assert.strictEqual(ctx.apiErrorMessage({},400),'请求失败 400，请稍后重试');
  });
  await test('重启中临时请求失败仍保持轮询',async()=>{
    context.api=async()=>({current:'1.0.4',running:true});await run('loadUpd(false)');
    context.api=async()=>{throw new Error('暂时重启')};await run('pollUpd()');assert.strictEqual(intervals.size,1);
  });
  await test('Docker 修复卡展示自检结果且不会隐藏匿名卷命令',async()=>{
    assert(html.includes('dockerRepairCard')&&html.includes('一键同步停机配置'),'设置页要有 Docker 修复入口');
    assert(js.includes('loadDockerRepair')&&js.includes('repairDockerSupervisor'),'设置打开要加载自检，修复按钮要可用');
    assert(js.includes("api('/api/docker/repair'")&&js.includes("action:'supervisor'"),'修复必须走后端接口');
    assert(js.includes('匿名卷')&&js.includes('dockerRepairCmd'),'匿名卷要显示并复制后端给出的宿主机迁移命令');
    assert(js.includes('dockerRepairCopy')&&js.includes('copyDockerRepairCommand'),'命令要能复制');
  });
  await test('检查更新失败不会被吞掉且恢复按钮',async()=>{
    context.api=async()=>{throw new Error('mock network error')};
    await assert.rejects(()=>run('loadUpd(true)'),/mock network error/);
    assert.strictEqual(element('#updCheck').disabled,false);
  });
  await test('AI API 已移到设置，自动化 AI 测试卡不包含密钥表单',async()=>{
    const captcha=html.slice(html.indexOf('>测能力<'),html.indexOf('id="aCntSign"'));
    const settings=html.slice(html.indexOf('<section id="tab-settings">'),html.indexOf('</section>',html.indexOf('<section id="tab-settings">')));
    for(const id of ['aiProvidersList','aiProviderAdd','aiProviderNote','aiProviderBase','aiProviderKey','aiProviderModel'])assert(settings.includes('id="'+id+'"'));
    assert(settings.includes('type="password" id="aiProviderKey"'));
    assert(!captcha.includes('AI API Key')&&!captcha.includes('aiProviderKey'));
  });
  await test('AI API 列表安全显示备注、状态和输入输出 Token',async()=>{
    context.providerFixture=[{id:'0123456789abcdef',note:'主线路<img>',base:'https://dummy.invalid/v1',model:'dummy',enabled:true,key_present:true,input_tokens:1234,output_tokens:56}];
    run('aiProviders=providerFixture;renderAIProviders()');const out=element('#aiProvidersList').innerHTML;
    assert(out.includes('主线路&lt;img&gt;')&&out.includes('输入 1,234')&&out.includes('输出 56'));
    assert(!out.includes('<img>')&&!out.includes('dummy-provider-secret'));
  });
  await test('新增和编辑 AI API 支持备注且空 Key 沿用',async()=>{
    run('openAIProviderForm()');element('#aiProviderNote').value='主线路';element('#aiProviderBase').value='https://dummy.invalid/v1';element('#aiProviderKey').value='new-key';element('#aiProviderModel').value='dummy';
    const requests=[];context.api=async(p,o)=>{requests.push([p,o]);return {ok:true,provider:{id:'0123456789abcdef'}}};context.loadAIProviders=async()=>{};
    await run('saveAIProvider()');assert.strictEqual(requests[0][0],'/api/ai/providers');assert.strictEqual(JSON.parse(requests[0][1].body).note,'主线路');
    context.providerFixture=[{id:'0123456789abcdef',note:'主线路',base:'https://dummy.invalid/v1',model:'dummy',enabled:true,key_present:true,input_tokens:0,output_tokens:0}];run("aiProviders=providerFixture;openAIProviderForm('0123456789abcdef')");
    assert.strictEqual(element('#aiProviderKey').value,'');assert(element('#aiProviderKey').placeholder.includes('留空不修改'));
  });
  await test('AI API 思考强度保存回填渲染且旧配置默认跟随模型',async()=>{
    const options=html.match(/<select id="aiProviderReasoning"[\s\S]*?<\/select>/)[0];
    for(const effort of ['default','none','low','medium','high','xhigh','max'])assert(options.includes('value="'+effort+'"'));
    context.providerFixture=[{id:'0123456789abcdef',note:'旧线路',base:'https://dummy.invalid/v1',model:'dummy',enabled:true}];
    run('aiProviders=providerFixture;renderAIProviders()');assert(element('#aiProvidersList').innerHTML.includes('思考强度：模型默认'));
    run("openAIProviderForm('0123456789abcdef')");assert.strictEqual(element('#aiProviderReasoning').value,'default');
    context.providerFixture=[{id:'0123456789abcdef',note:'高强度',base:'https://dummy.invalid/v1',model:'dummy',enabled:true,reasoning_effort:'xhigh'}];
    run('aiProviders=providerFixture;renderAIProviders()');assert(element('#aiProvidersList').innerHTML.includes('思考强度：极高（xhigh）'));
    run("openAIProviderForm('0123456789abcdef')");assert.strictEqual(element('#aiProviderReasoning').value,'xhigh');
    let saved;context.api=async(_p,o)=>{saved=JSON.parse(o.body);return {ok:true}};context.loadAIProviders=async()=>{};
    await run('saveAIProvider()');assert.strictEqual(saved.reasoning_effort,'xhigh');
    run('closeAIProviderForm()');assert.strictEqual(element('#aiProviderReasoning').value,'default');
    context.providerFixture=[{id:'fedcba9876543210',note:'切换',base:'https://dummy.invalid/v1',model:'dummy',enabled:true,reasoning_effort:'max'}];run('aiProviders=providerFixture');
    context.api=async(_p,o)=>{saved=JSON.parse(o.body);return {ok:true}};
    await run("mutateAIProvider('fedcba9876543210','toggle')");assert.strictEqual(saved.reasoning_effort,'max');assert.strictEqual(saved.enabled,false);
  });
  await test('AI API 客户端伪装保存回填切换与关闭',async()=>{
    const options=html.match(/<select id="aiProviderProfile"[\s\S]*?<\/select>/)[0];
    for(const profile of ['none','opencode','codex','claude'])assert(options.includes('value="'+profile+'"'));
    context.providerFixture=[{id:'0123456789abcdef',note:'中转',base:'https://dummy.invalid/v1',model:'dummy',enabled:true}];
    run('aiProviders=providerFixture;renderAIProviders()');assert(element('#aiProvidersList').innerHTML.includes('客户端：不伪装'));
    run("openAIProviderForm('0123456789abcdef')");assert.strictEqual(element('#aiProviderProfile').value,'none');
    context.providerFixture=[{id:'0123456789abcdef',note:'中转',base:'https://dummy.invalid/v1',model:'dummy',enabled:true,client_profile:'opencode'}];
    run('aiProviders=providerFixture;renderAIProviders()');assert(element('#aiProvidersList').innerHTML.includes('客户端：opencode'));
    run("openAIProviderForm('0123456789abcdef')");assert.strictEqual(element('#aiProviderProfile').value,'opencode');
    let saved;context.api=async(_p,o)=>{saved=JSON.parse(o.body);return {ok:true}};context.loadAIProviders=async()=>{};
    await run('saveAIProvider()');assert.strictEqual(saved.client_profile,'opencode');
    run('closeAIProviderForm()');assert.strictEqual(element('#aiProviderProfile').value,'none');
    context.providerFixture=[{id:'fedcba9876543210',note:'备用',base:'https://dummy.invalid/v1',model:'dummy',enabled:true,client_profile:'codex'}];run('aiProviders=providerFixture');
    await run("mutateAIProvider('fedcba9876543210','toggle')");assert.strictEqual(saved.client_profile,'codex');assert.strictEqual(saved.enabled,false);
  });
  await test('单条 AI API 测试结果显示在对应线路卡片并展示回复耗时和错误',async()=>{
    context.providerFixture=[{id:'0123456789abcdef',note:'主线路',base:'https://dummy.invalid/v1',model:'dummy',enabled:true},{id:'fedcba9876543210',note:'备用线路',base:'https://dummy2.invalid/v1',model:'dummy2',enabled:true}];run('aiProviders=providerFixture;renderAIProviders()');
    assert.strictEqual(run('Object.keys(aiTestResults).length'),0);run('renderAIProviders()');
    context.api=async(p)=>{assert.strictEqual(p,'/api/ai/providers/0123456789abcdef/test');return {ok:true,reply:'测试成功',elapsed_ms:27}};context.loadAIProviders=async()=>{};
    await run("mutateAIProvider('0123456789abcdef','test')");
    let results=run('JSON.stringify(aiTestResults)');assert(results.includes('0123456789abcdef')&&results.includes('主线路')&&results.includes('连接测试成功')&&results.includes('27 ms'));assert(!results.includes('fedcba9876543210'));
    context.api=async()=>({ok:false,reply:'<img>',error:'失败 <script>',elapsed_ms:9});await run("mutateAIProvider('0123456789abcdef','test')");
    results=run('JSON.stringify(aiTestResults)');assert(results.includes('<img>')&&results.includes('失败 <script>'));
    assert(run('aiTestResults["0123456789abcdef"].includes("主线路")'));assert(!run('aiTestResults["fedcba9876543210"]'));
  });
  await test('被引用的 AI API 可确认后级联清理并删除',async()=>{
    context.providerFixture=[{id:'0123456789abcdef',note:'被引用线路',base:'https://dummy.invalid/v1',model:'dummy',enabled:true}];run("aiProviders=providerFixture;aiTestResults['0123456789abcdef']='旧测试结果'");let confirmText='',request,loads=0;context.window.confirm=message=>(confirmText=message,true);context.api=async(p,o)=>{request=[p,o];if(o?.method==='DELETE')return {ok:true,affected_references:4,configurations_changed:3};throw new Error('仍被任务引用，无法停用（409）')};context.loadAIProviders=async()=>{loads++};
    await run("mutateAIProvider('0123456789abcdef','toggle')");assert(element('#aiTestResult').textContent.includes('409'));assert(element('#aiTestResult').textContent.includes('仍被任务引用'));
    await run("mutateAIProvider('0123456789abcdef','delete')");assert(confirmText.includes('所有账号')&&confirmText.includes('自动停用')&&confirmText.includes('不可恢复'));assert.strictEqual(request[0],'/api/ai/providers/0123456789abcdef');assert.strictEqual(request[1].method,'DELETE');assert(element('#aiTestResult').textContent.includes('已处理 4 处'));assert.strictEqual(run("aiTestResults['0123456789abcdef']"),undefined);assert.strictEqual(loads,1);context.window.confirm=()=>false;
  });
  await test('选择图片仅本地预览、清理结果且无上传',async()=>{
    let sent=0;context.api=async()=>{sent++;return {}};
    element('#captchaTestResult').textContent='旧结果';selectImage();
    assert.strictEqual(sent,0);assert.strictEqual(element('#captchaTestPreview').src,sampleImage);
    assert.strictEqual(element('#captchaTestPreview').style.display,'block');
    assert.strictEqual(element('#captchaTestResult').textContent,'');assert(!element('#captchaTestBtn').disabled);
  });
  await test('拒绝超大、空文件和不支持的上传格式',async()=>{
    for(const file of [{type:'image/png',size:2*1024*1024+1},{type:'image/png',size:0},{type:'image/svg+xml',size:20},{type:'',size:20}]){
      const n=readers.length;element('#captchaTestFile').files=[file];run('previewCaptchaFile()');
      assert.strictEqual(readers.length,n);assert(element('#captchaTestBtn').disabled);
      assert(element('#captchaTestResult').textContent.length>0);
      assert.strictEqual(element('#captchaTestPreview').src,undefined);
    }
  });
  await test('PNG/JPEG/WebP 与 2MB 边界可预览，取消选择清空',async()=>{
    for(const type of ['image/png','image/jpeg','image/webp']){
      selectImage({type,size:2*1024*1024},'data:'+type+';base64,YWJjZA==');
      assert(!element('#captchaTestBtn').disabled);
    }
    selectImage(null);assert(element('#captchaTestBtn').disabled);
    assert.strictEqual(element('#captchaTestPreview').src,undefined);assert.strictEqual(element('#captchaTestResult').textContent,'');
  });
  await test('FileReader 竞态下旧图及旧错误不能覆盖新图',async()=>{
    selectImage({type:'image/png',size:10},null);const old=readers.at(-1);
    selectImage({type:'image/webp',size:10},null);const latest=readers.at(-1);assert(old.aborted);
    const newImage='data:image/webp;base64,YWJjZA==';latest.complete(newImage);
    old.complete(sampleImage);old.fail();
    assert.strictEqual(element('#captchaTestPreview').src,newImage);
    assert.strictEqual(element('#captchaTestResult').textContent,'');assert(!element('#captchaTestBtn').disabled);
  });
  await test('读取错误、恶意数据 URL 与同步异常禁用识别',async()=>{
    selectImage({type:'image/png',size:10},null);readers.at(-1).fail();
    assert(element('#captchaTestResult').textContent.includes('读取失败'));assert(element('#captchaTestBtn').disabled);
    for(const data of ['javascript:alert(1)','data:image/svg+xml;base64,YWJjZA==',sampleImage+'<img>']){
      selectImage({type:'image/png',size:10},data);assert(element('#captchaTestBtn').disabled);
      assert.strictEqual(element('#captchaTestPreview').src,undefined);
    }
    context.FileReader=class{readAsDataURL(){throw new Error('mock file failure')}abort(){}};
    selectImage({type:'image/png',size:10},null);assert(element('#captchaTestResult').textContent.includes('mock file failure'));
    assert(element('#captchaTestBtn').disabled);context.FileReader=MockFileReader;
  });
  await test('无有效图片、无通道或字符数越界不调用识别',async()=>{
    let sent=0;context.api=async()=>{sent++;return {}};configureAI();
    selectImage(null);await run('testCaptchaRecognition()');assert(element('#captchaTestResult').textContent.includes('有效图片'));
    selectImage();configureAI(false,false);element('#captchaTestLength').value='0';
    await run('testCaptchaRecognition()');assert(element('#captchaTestResult').textContent.includes('至少启用'));
    configureAI();
    for(const length of ['-1','17','1.5','bad']){
      element('#captchaTestLength').value=length;await run('testCaptchaRecognition()');
      assert(element('#captchaTestResult').textContent.includes('0 到 16'));assert(!element('#captchaTestBtn').disabled);
    }
    assert.strictEqual(sent,0);
  });
  await test('验证码请求携带当前配置、图片和可选字符数',async()=>{
    selectImage();configureAI(false,true,' ');let request;
    context.api=async(p,o)=>{request=[p,o];return {ok:true,text:'aB42',channel:'ocr',errors:[],elapsed_ms:48}};
    for(const length of ['', '0', '16']){
      element('#captchaTestLength').value=length;await run('testCaptchaRecognition()');
      assert.strictEqual(request[0],'/api/captcha/test');assert.strictEqual(request[1].method,'POST');
      assert.deepStrictEqual(JSON.parse(request[1].body),{image:sampleImage,length:Number(length),mode:'captcha',provider_ids:'',ai_enabled:'0',ocr_enabled:'1'});
      const out=element('#captchaTestResult').textContent;
      assert(out.includes('识别成功')&&out.includes('aB42')&&out.includes('本地 OCR')&&out.includes('48 ms'));
      assert(!element('#captchaTestBtn').disabled);
    }
    configureAI(true,false);element('#captchaTestLength').value='4';
    context.api=async(p,o)=>{request=JSON.parse(o.body);return {ok:true,text:'1234',channel:'ai',elapsed_ms:5}};
    await run('testCaptchaRecognition()');assert.strictEqual(request.ai_enabled,'1');assert.strictEqual(request.ocr_enabled,'0');
    assert(element('#captchaTestResult').textContent.includes('使用通道：AI'));
  });
  await test('自动化 AI 测试可切换图片识别、自定义提示词并选择 API',async()=>{
    assert(html.includes('>测能力<')&&html.includes('data-ai-test-mode="captcha"')&&html.includes('data-ai-test-mode="image"')&&html.includes('data-ai-test-mode="poem"'));
    context.providerFixture=[{id:'0123456789abcdef',note:'主线路',enabled:true},{id:'aaaaaaaaaaaaaaaa',note:'停用线路',enabled:false}];run("aiProviders=providerFixture;aiTestProviderSel=new Set(['aaaaaaaaaaaaaaaa']);renderAITestProviders()");assert.strictEqual(run('aiTestProviderSel.size'),0);assert(!element('#aiTestProviders').innerHTML.includes('停用线路'));
    selectImage();run("setAITestMode('image');aiTestProviderSel=new Set(['0123456789abcdef'])");element('#aiTestImagePrompt').value='识别并只输出物体名称';element('#aiTestImageMaxTokens').value='6000';let body;
    context.api=async(_p,o)=>{body=JSON.parse(o.body);return {ok:true,text:'苹果',channel:'ai',errors:[],elapsed_ms:12}};
    await run('testCaptchaRecognition()');assert.deepStrictEqual(body,{image:sampleImage,length:0,mode:'image',prompt:'识别并只输出物体名称',options:'',max_tokens:6000,provider_ids:'0123456789abcdef'});
    assert(element('#captchaTestResult').textContent.includes('图片答案：苹果'));assert(element('#captchaTestResult').textContent.includes('12 ms'));
    element('#aiTestImageAction').value='click';element('#aiTestImageOptions').value='苹果\n香蕉';context.api=async(_p,o)=>{body=JSON.parse(o.body);return {ok:true,text:'苹果',channel:'ai',errors:[],elapsed_ms:8}};await run('testCaptchaRecognition()');assert.strictEqual(body.options,'苹果\n香蕉');assert(element('#captchaTestResult').textContent.includes('匹配选项：苹果'));
    run("setAITestMode('captcha');aiTestProviderSel.clear()");
  });
  await test('能力测试支持古诗填空，显示答案与使用通道',async()=>{
    selectImage();element('#sOcrOn').checked=true;run("setAITestMode('poem')");
    assert(!element('#aiTestImagePromptWrap').classList.contains('hidden'));
    assert(element('#captchaTestLengthWrap').classList.contains('hidden'));
    assert(element('#captchaTestBtn').textContent==='开始古诗识别');
    assert(!element('#aiTestCaptchaSettings').classList.contains('hidden'));
    element('#aiTestImagePrompt').value='';
    let body;context.api=async(_p,o)=>{body=JSON.parse(o.body);return {ok:true,text:'西',channel:'ocr',ocr_text:'蜀僧抱绿绮，O下峨眉峰。',errors:[],elapsed_ms:301}};
    await run('testCaptchaRecognition()');
    assert.strictEqual(body.mode,'poem');assert.strictEqual(body.length,0);
    const txt=element('#captchaTestResult').textContent;
    assert(txt.includes('古诗答案：西')&&txt.includes('本地 OCR')&&txt.includes('301 ms')&&txt.includes('OCR 原文'));
    run("setAITestMode('captcha')");element('#sOcrOn').checked=false;
  });
  await test('能力测试按模式提示通道优先顺序',async()=>{
    run("setAITestMode('captcha')");
    assert(element('#aiTestChannelHint').textContent.includes('AI 优先'));
    run("setAITestMode('poem')");
    assert(element('#aiTestChannelHint').textContent.includes('OCR 优先'));
    assert(element('#aiTestChannelHint').textContent.includes('AI 兜底'));
    run("setAITestMode('image')");
    assert(element('#aiTestChannelHint').classList.contains('hidden'));
    run("setAITestMode('captcha')");
  });
  await test('能力测试提示词可一键恢复默认且默认含古诗填空',async()=>{
    run("setAITestMode('image')");
    element('#aiTestImagePrompt').value='被改坏的提示词';
    run('applyDefaultImagePrompt()');
    assert.strictEqual(element('#aiTestImagePrompt').value,run('DEFAULT_SIGNIN_IMAGE_PROMPT'));
    assert(run('DEFAULT_SIGNIN_IMAGE_PROMPT').includes('古诗填空'));
    assert(html.includes('onclick="applyDefaultImagePrompt()"'));
    run("setAITestMode('captcha')");
  });
  await test('古诗填空任务表单可呼出、保存并关闭',async()=>{
    context.api=async(p,o)=>{if(p==='/api/game-tasks'&&(!o||!o.method))return {items:[]};return {ok:true,id:7}};
    await run('loadGameTasks()');
    run('openGameForm()');
    assert(element('#gameForm').classList.contains('show'));
    element('#gChat').value='-1001234567890';assert(html.includes('id="gChatSearch"'));assert(html.includes('id="gChatPicker"'));assert(html.includes('pickGameGroup('));assert(html.includes('renderGameGroupOptions'));assert(html.includes('probeGameTask'));assert(html.includes("flockActiveEnabled"));assert(html.includes('saveFlockActive'));assert(html.includes('/api/ai/flock/active'));assert(html.includes('积极模式'));assert(html.includes('waterAiJobGapMin'));assert(html.includes('waterAiJobGapMax'));assert(html.includes('兜底最少分钟'));assert(html.includes('兜底分钟'));assert(html.includes('AI 水群 · '));assert(html.includes('waterAIGroupName'));assert(html.includes('data-game-action="probe"'));assert(html.includes('id="waterAiJobSkipReason"'));assert(html.includes('id="waterAiJobGroupMemory"'));assert(html.includes('id="waterAiJobQualityReview"'));assert(html.includes('loadFlockMemory'));assert(html.includes('flockMemoryList'));assert(html.includes('skip_note'));assert(html.includes('ownerPersonaBlock'));assert(html.includes('loadOwnerPersona'));assert(html.includes('personaText'));assert(html.includes('loadPersonHistory'));
    element('#gSender').value='@hsuys_bot';
    let sent;context.api=async(p,o)=>{sent=[p,JSON.parse(o.body)];return {ok:true}};
    await run('saveGameTask()');
    assert.strictEqual(sent[0],'/api/game-tasks');
    assert.strictEqual(sent[1].chat,'-1001234567890');
    assert.strictEqual(sent[1].sender_filter,'@hsuys_bot');
    assert.strictEqual(sent[1].answer_mode,'poem');
    assert(!element('#gameForm').classList.contains('show'));
  });
  await test('群游戏可从古诗填空切换为从众跟答并只保存单字模式',async()=>{
    context.api=async(p,o)=>{if(p==='/api/game-tasks'&&(!o||!o.method))return {items:[]};return {ok:true,id:8}};
    await run('loadGameTasks()');
    run('openGameForm()');
    element('#gChat').value='-1001234567890';
    element('#gKeyword').value='猜字游戏开始';
    element('#gAnswerMode').value='crowd';
    run("setGameMode('crowd')");
    assert(element('#gPromptLabel').classList.contains('hidden')&&element('#gPrompt').classList.contains('hidden'));
    assert(element('#gWaitLabel').classList.contains('hidden')&&element('#gWait').disabled);
    assert(element('#gDefendLabel').classList.contains('hidden'));
    assert.strictEqual(element('#gWaitTimeoutLabel').textContent,'观察时长（秒）');
    element('#gDefend').checked=true;element('#gWait').checked=true;
    let sent;context.api=async(p,o)=>{sent=[p,JSON.parse(o.body)];return {ok:true}};
    await run('saveGameTask()');
    assert.strictEqual(sent[1].answer_mode,'crowd');
    assert.strictEqual(sent[1].wait_others,0);
    assert.strictEqual(sent[1].defend_ai,0);
    run("setGameMode('poem')");
    assert(!element('#gPrompt').classList.contains('hidden')&&!element('#gWait').disabled);
  });
  await test('群游戏卡片含古诗填空任务与可信出题人配置',async()=>{
    assert(html.includes('id="gameCard"')&&html.includes('从众跟答'));
    for(const id of ['gChat','gChatSearch','gKeyword','gSender','gDelay','gPrompt','gDefend','gEnabled','gAnswerMode','gAnswerModeSeg'])assert(html.includes('id="'+id+'"'));
    assert(html.includes('/api/game-tasks'));
    context.api=async(p)=>{if(p==='/api/game-tasks')return {items:[{id:3,subtype:'poem',chat:'-100123',trigger_kw:'猜字游戏开始',sender_filter:'@hsuys_bot',reply_delay:1,defend_ai:1,enabled:1,total:2,last_status:'success',last_detail:'西（ocr）'}]};return {ok:true}};
    await run('loadGameTasks()');
    assert.strictEqual(element('#gameTaskCount').textContent,'1');
    assert(html.includes('auto-details')&&html.includes('最近执行：')&&html.includes('gameLastResult'));
    assert(html.includes('auto-details')&&html.includes('最近执行：')&&html.includes('gameLastResult'));
  });
  await test('AI 失败但 OCR 回退成功保留通道提醒与实际文本',async()=>{
    configureAI();context.api=async()=>({ok:true,text:'<img onerror=alert(1)>',channel:'ocr',errors:[{channel:'ai',message:'AI 超时 <script>'}],elapsed_ms:73});
    await run('testCaptchaRecognition()');const out=element('#captchaTestResult').textContent;
    assert(out.includes('识别成功')&&out.includes('通道提醒')&&out.includes('本地 OCR'));
    assert(out.includes('<img onerror=alert(1)>')&&out.includes('AI 超时 <script>')&&out.includes('73 ms'));
    assert(!element('#captchaTestBtn').disabled);
  });
  await test('识别失败展示所有错误、通道与实际非空文本',async()=>{
    context.api=async()=>({ok:false,text:'bad-length',channel:'none',errors:[{channel:'ai',message:'模型失败'},{channel:'ocr',message:'长度不符'}],elapsed_ms:21});
    await run('testCaptchaRecognition()');const out=element('#captchaTestResult').textContent;
    for(const text of ['识别失败','bad-length','使用通道：无','模型失败','长度不符','21 ms'])assert(out.includes(text));
    assert(!element('#captchaTestBtn').disabled);
  });
  await test('未知通道、缺失或非字符串识别结果可读且不会伪报成功',async()=>{
    for(const data of [{},{ok:true,text:''},{ok:true,text:123,errors:[null]},{ok:false,text:'other',channel:'unknown',errors:'invalid'}]){
      context.api=async()=>data;await run('testCaptchaRecognition()');const out=element('#captchaTestResult').textContent;
      assert(out.includes('识别失败')&&out.includes('未知')&&out.includes('失败原因'));
      assert(!element('#captchaTestBtn').disabled);
    }
  });
  await test('识别忙时防重复，失败恢复并展示现有错误提示',async()=>{
    let reject,sent=0;context.api=()=>{sent++;return new Promise((_,r)=>{reject=r})};
    const pending=run('testCaptchaRecognition()');assert(element('#captchaTestBtn').disabled);
    await run('testCaptchaRecognition()');assert.strictEqual(sent,1);reject(new Error('mock OCR unavailable'));await pending;
    assert(!element('#captchaTestBtn').disabled);assert(element('#captchaTestResult').textContent.includes('mock OCR unavailable'));
    assert.deepStrictEqual(calls.at(-1),['toast','mock OCR unavailable',1]);
  });
  await test('识别过程中换图忽略旧响应且完成后可识别新图',async()=>{
    let resolve;context.api=()=>new Promise(r=>{resolve=r});const pending=run('testCaptchaRecognition()');
    const next='data:image/jpeg;base64,YWJjZA==';selectImage({type:'image/jpeg',size:20},next);
    assert(element('#captchaTestBtn').disabled);assert.strictEqual(element('#captchaTestResult').textContent,'');
    resolve({ok:true,text:'OLD',channel:'ai'});await pending;
    assert(!element('#captchaTestBtn').disabled);assert.strictEqual(element('#captchaTestResult').textContent,'');
    let image;context.api=async(p,o)=>{image=JSON.parse(o.body).image;return {ok:true,text:'NEW',channel:'ai'}};
    await run('testCaptchaRecognition()');assert.strictEqual(image,next);assert(element('#captchaTestResult').textContent.includes('NEW'));
  });
  await test('识别过程中取消或换成无效图片不会恢复错误按钮状态',async()=>{
    for(const file of [null,{type:'text/plain',size:20}]){
      selectImage();let reject;context.api=()=>new Promise((_,r)=>{reject=r});const pending=run('testCaptchaRecognition()');
      selectImage(file,null);const out=element('#captchaTestResult').textContent;
      reject(new Error('stale error'));await pending;assert(element('#captchaTestBtn').disabled);
      assert.strictEqual(element('#captchaTestResult').textContent,out);
    }
  });
  await test('真实 api 函数的 HTTP 错误使用模拟 fetch 显示原因与登录提示',async()=>{
    let gated=0;
    const apiContext=vm.createContext({fetch:async()=>({status:400,ok:false,json:async()=>({error:'mock HTTP 参数错误'})}),showLoginGate(){gated++},requireAuth(){gated++}});
    vm.runInContext(slice('// ---------- 账号请求范围 ----------','const esc='),apiContext);
    context.api=apiContext.api;selectImage();await run('testCaptchaRecognition()');
    assert(element('#captchaTestResult').textContent.includes('mock HTTP 参数错误'));assert(!element('#captchaTestBtn').disabled);
    apiContext.fetch=async()=>({status:401});selectImage();await run('testCaptchaRecognition()');assert.strictEqual(gated,1);
    assert(element('#captchaTestResult').textContent.includes('未登录面板'));
  });
  await test('签到日志显示来源和失败原因且不执行服务端文本',async()=>{
    context.LOG_KINDS={signin:'签到'};context.fmt=()=>'';
    run(slice('let logOpenIds=new Set();','let logQ='));
    context.logFixture={action:'signin',ok:0,ts:1,chat_id:'@dummy',detail:{task:'fixture',command:'/start',error:'<img src=x onerror=bad()>',button_mode:'ai',button_ai_result:'AI 未返回可映射的按钮或调用失败',captcha_message_id:102,captcha_prompt:'请输入测试信息',command_delay:0,button_delay:3,refresh_buttons:0}};
    const markup=run('logRow(logFixture)');
    assert(markup.includes('失败原因'));assert(markup.includes('图片来源'));assert(markup.includes('消息 #102'));
    assert(markup.includes('命令后等待'));assert(markup.includes('0 秒'));assert(markup.includes('复用同一按钮'));
    assert(markup.includes('&lt;img'));assert(!markup.includes('<img'));
    assert(markup.includes('AI 选按钮')&&markup.includes('AI 未返回可映射'));assert(!markup.includes('脚本按钮'));
    assert(markup.includes('class="desc"'));assert(markup.includes('<div>类型<b>'));assert(markup.includes('结果<b>失败</b>'));
    assert(markup.includes('class="log-steps st-no"'));assert(markup.includes('class="lstep end"'));
    assert((markup.match(/class="dot"/g)||[]).length>=6);assert(!markup.includes('<div class="line"><span class="k">'));
  });
  await test('定时抢注日志区分历史按钮和真实发送指令',async()=>{
    context.logFixture={action:'scheduled_register',ok:0,ts:1,chat_id:'@dummy',content:'/start',detail:{task:'抢注',status:'unconfirmed',button_source:'history',test_only:true,command:'/start',error:'未收到指定内容'}};
    const history=run('logRow(logFixture)');assert(history.includes('历史卡片按钮'));assert(history.includes('测试流程'));assert(!history.includes('已发送指令'));
    context.logFixture.detail={...context.logFixture.detail,button_source:'command',test_only:false};const command=run('logRow(logFixture)');assert(command.includes('发送指令'));assert(command.includes('已发送指令'));
    delete context.logFixture.detail.button_source;const legacy=run('logRow(logFixture)');assert(legacy.includes('配置指令'));assert(!legacy.includes('已发送指令'));
  });
  await test('签到日志展示结果等待零边界且兼容缺少新字段',async()=>{
    for(const values of [{result_delay:0,result_timeout:1},{result_delay:120,result_timeout:300}]){
      context.logFixture={action:'signin',ok:1,ts:1,detail:{...values}};const markup=run('logRow(logFixture)');
      for(const [label,value] of [['结果判断前延迟',values.result_delay],['等待最终回复上限',values.result_timeout]])assert(markup.includes('<span class="lstep-k">'+label+'</span><span class="lstep-v">'+value+' 秒</span>'));
    }
    context.logFixture={action:'signin',ok:1,ts:1,detail:{}};const old=run('logRow(logFixture)');assert(!old.includes('结果判断前延迟')&&!old.includes('等待最终回复上限'));assert(old.includes('成功'));
    context.logFixture.detail={result_delay:'<img src=x>',result_timeout:'<script>bad()</script>'};const safe=run('logRow(logFixture)');assert(safe.includes('&lt;img')&&safe.includes('&lt;script'));assert(!safe.includes('<img')&&!safe.includes('<script'));
  });
  await test('待确认日志优先识别状态展示原因且不误报失败',async()=>{
    for(const ok of [false,0,null,undefined,true])for(const reason of [{reason:'<img src=x onerror=bad()>'},{error:'等待超时'},{}]){
      context.logFixture={action:'signin',ok,ts:1,detail:{status:'unconfirmed',...reason}};const markup=run('logRow(logFixture)');
      assert(markup.includes('class="st pending">待确认'));assert(markup.includes('待确认原因'));assert(markup.includes('本日不自动重发'));
      assert(!markup.includes('>失败<')&&!markup.includes('失败原因')&&!markup.includes('<img'));assert(markup.includes(reason.reason?'&lt;img':reason.error||'等待最终回复超时，结果仍未知'));
    }
    for(const [ok,label] of [[true,'成功'],[false,'失败'],[null,'记录']]){context.logFixture={action:'signin',ok,ts:1,detail:{}};assert(run('logRow(logFixture)').includes('>'+label+'</span>'));}
  });
  // 整份真实前端脚本在独立离线 VM 中运行，避免仅测试复制实现。
  const fullCalls=[],downloaded=[],timers=[],store=new Map(),sessionStore=new Map();
  const q=id=>element('#full-'+id);
  const fullDocument={visibilityState:'visible',listeners:{},addEventListener(t,fn){this.listeners[t]=fn},querySelector:q,querySelectorAll:()=>[],getElementById:id=>q('#'+id),documentElement:{dataset:{},style:{}},body:{style:{},appendChild(n){downloaded.push(n);return n}},createElement(){const node=q('node-'+(++nodeId));Object.defineProperty(node,'innerHTML',{get(){return ''},set(){throw new Error('新功能禁止不可信 HTML sink')}});return node}};
  const pcBox={v:true};
  const app=vm.createContext({pcConfirm:async o=>{fullCalls.push(['pcConfirm',o&&o.title]);return pcBox.v},__setPc:v=>{pcBox.v=v},console,FileReader:MockFileReader,Blob,URL:Object.assign(class extends URL {},{createObjectURL(blob){fullCalls.push(['blob',blob]);return 'blob:mock-config'},revokeObjectURL(url){fullCalls.push(['revoke',url])}}),document:fullDocument,window:{confirm(message){fullCalls.push(['confirm',message]);return false}},confirm:()=>false,sessionStorage:{getItem:k=>sessionStore.get(k)||null,setItem:(k,v)=>sessionStore.set(k,String(v))},localStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,String(v))},fetch(){throw new Error('离线测试禁止真实网络')},setTimeout(fn){timers.push(fn);return timers.length},clearTimeout(){},setInterval(){return 1},clearInterval(){},btoa:s=>Buffer.from(s,'binary').toString('base64'),unescape,encodeURIComponent});
  const ex=s=>{lastExpr=s;return vm.runInContext(s,app)},copy=x=>JSON.parse(JSON.stringify(x));
  ex(js.replace(/\nbootstrap\(\);\s*$/,''));
  const realApi=app.api, realLogLoader=app.loadLogs;
  const mockConfig=(name='纯配置')=>({format:'tg-persona-config',schema_version:1,account:{id:'default',label:'默认'},automations:[{type:'custom',name,target:'@dummy',custom_trigger:'{"mode":"manual"}',custom_steps:'[{"t":"send","to":"target","text":"/start","reply":false}]',enabled:1}],rules:[],watched_groups:[]});
  function useConfig(data=mockConfig()){q('#configFile').files=[{name:'backup.json',type:'application/json',size:1024}];ex('readConfigFile()');readers.at(-1).complete(JSON.stringify(data))}
  function resetBatch(kind='window'){ex('batchBusy=false;selectedAutoIds=new Set([1,2]);invalidateBatchPreview()');q('#batchKind').value=kind;q('#batchStart').value='08:00';q('#batchEnd').value='12:00';q('#batchEvery').value='1';q('#batchUnit').value='60'}
  await test('浅色主题同步 iOS Safari 系统栏取色与 html 背景',async()=>{
    const meta=q('meta[name="theme-color"]');
    ex("applyThemeColor('forest',false)");
    ex("applyTheme('light')");
    assert.strictEqual(meta.getAttribute('content'),'#f3f2e9');assert.strictEqual(app.document.documentElement.style.backgroundColor,'#f3f2e9');assert.strictEqual(app.document.documentElement.style.colorScheme,'light');assert.strictEqual(app.document.documentElement.dataset.theme,'light');
    ex("applyTheme('dark')");
    assert.strictEqual(meta.getAttribute('content'),'#0b211e');assert.strictEqual(app.document.documentElement.style.backgroundColor,'#0b211e');assert.strictEqual(app.document.documentElement.dataset.theme,'dark');
    assert(html.includes('<meta name="theme-color" id="themeColor"'));assert(html.includes("localStorage.getItem('tgp_theme')"));
  });
  await test('外观配色支持苍绿、墨纸、罐景与昼夜并同步服务器',async()=>{
    for(const c of ['forest','paper','capsule','daynight'])assert(html.includes(`data-theme-color="${c}"`));
    assert(html.includes('苍绿')&&html.includes('墨纸')&&html.includes('宣纸暖白')&&html.includes('罐景')&&html.includes('深蓝罐窗')&&html.includes('昼夜')&&html.includes('夜紫微光'));
    for(const s of ['深林绿底 · 青柠高亮','宣纸暖白 · 墨黑高亮','深蓝罐窗 · 暖橘灯光','夜紫微光 · 日间暖阳'])assert(html.includes(s));
    assert(html.includes('html[data-palette="paper"][data-theme="light"]')&&html.includes('--bg:#f6f4f0'));
    assert(html.includes('html[data-palette="capsule"][data-theme="dark"]')&&html.includes('--bg:#0a0d1c'));
    assert(html.includes('html[data-palette="capsule"][data-theme="light"]')&&html.includes('--bg:#f2ecdc'));
    assert(html.includes('--acc:#ffbd66')&&html.includes('--acc:#a9631a'));
    assert(html.includes('html[data-palette="daynight"][data-theme="dark"]')&&html.includes('--bg:#08080c'));
    assert(html.includes('html[data-palette="daynight"][data-theme="light"]')&&html.includes('--bg:#f1efea'));
    assert(html.includes('--acc:#8f7dff')&&html.includes('--acc:#b3740f'));
    assert(html.includes('--header-bg:rgba(10,13,28,.86)')&&html.includes('--header-bg:rgba(242,236,220,.9)'));
    assert(html.includes('var(--tabbar-solid)')&&html.includes('var(--input-bg)')&&html.includes('var(--glow-a)'));
    assert(!html.includes('background:rgba(11,33,30,.86)'));
    assert(html.includes("localStorage.getItem('tgp_theme_color')")&&html.includes("theme_color:currentThemeColor()"));
    assert(html.includes("if(!B[c])c='daynight'"));
    assert(html.includes("THEME_COLORS[value]?value:'daynight'"));
    assert(html.includes("L.getItem('tgp_theme_v2')")&&html.includes("L.setItem('tgp_theme_color','daynight')"));
    assert(html.includes('background:var(--sw-off)')&&html.includes('.switch.on::after{background:var(--on-acc)}'));
    assert(!html.includes('.switch.on{background:#22c55e'));
    assert(html.includes('--sw-off:rgba(35,35,31,.19)')&&html.includes('--sw-off:rgba(244,241,232,.24)'));
    ex("applyThemeColor('paper',false);applyTheme('light')");
    const meta=q('meta[name="theme-color"]');
    assert.strictEqual(app.document.documentElement.dataset.palette,'paper');assert.strictEqual(meta.getAttribute('content'),'#f6f4f0');
    assert.strictEqual(store.get('tgp_theme_color'),'paper');
    ex("applyThemeColor('capsule',false);applyTheme('light')");
    assert.strictEqual(app.document.documentElement.dataset.palette,'capsule');assert.strictEqual(meta.getAttribute('content'),'#f2ecdc');
    ex("applyThemeColor('capsule',false);applyTheme('dark')");
    assert.strictEqual(meta.getAttribute('content'),'#0a0d1c');
    ex("applyThemeColor('daynight',false);applyTheme('dark')");
    assert.strictEqual(app.document.documentElement.dataset.palette,'daynight');assert.strictEqual(meta.getAttribute('content'),'#08080c');
    ex("applyThemeColor('daynight',false);applyTheme('light')");
    assert.strictEqual(meta.getAttribute('content'),'#f1efea');
    ex("applyThemeColor('forest',false);applyTheme('dark')");
    assert.strictEqual(app.document.documentElement.dataset.palette,'forest');assert.strictEqual(meta.getAttribute('content'),'#0b211e');
  });
  await test('日夜切换为像素开关：随主题取色、带音效、可无障碍切换',async()=>{
    assert(html.includes('id="themeToggleCanvas"')&&html.includes('role="switch"')&&html.includes('aria-checked="false"'));
    assert(!html.includes('id="icMoon"')&&!html.includes('id="icSun"'));
    assert(html.includes('const PixelSwitch=')&&html.includes("PixelSwitch.set(t)"));
    assert(html.includes("PixelSwitch.sound(t==='light')")&&html.includes('const prevTheme=document.documentElement.dataset.theme'));
    assert(!html.includes("PixelSwitch.sound(cur==='light')"));
    assert(html.includes('paint(SUN,outA,t*1.2)')&&html.includes('paint(MOON,inA,(1-t)*1.2+0.02)'));
    assert(html.includes("const AC=window.AudioContext||window.webkitAudioContext"));
    assert(html.includes("ctx.createBiquadFilter()")&&html.includes("o.type='triangle'"));
    assert(html.includes("prefers-reduced-motion: reduce"));
    assert(html.includes("btn.setAttribute('aria-checked'"));
    assert((html.match(/--tg-track:/g)||[]).length===8);
    for(const v of ['#0e2b26','#dbe4cf','#171714','#e6e3da','#0b0f22','#e7dcc6','#101018','#e7e3da'])assert(html.includes('--tg-track:'+v));
    assert(html.includes('#btnTheme{width:64px;height:34px')&&html.includes('#btnTheme{width:52px;height:28px'));
  });
  await test('顶部账号、日夜开关、搜索统一为同款玻璃胶囊',async()=>{
    assert(html.includes('#accountTop,#btnFeatureSearch{')&&html.includes('height:34px;border-radius:999px'));
    assert(html.includes('background-color:var(--tg-track)'));
    assert(html.includes('#accountTop:hover,#btnFeatureSearch:hover{border-color:var(--acc)'));
    assert(html.includes('#accountTop,#btnFeatureSearch{height:31px}')&&html.includes('#accountTop,#btnFeatureSearch{height:28px}'));
    assert(html.includes('#accountTop,#btnFeatureSearch{height:33px}'));
    assert(html.includes('#btnFeatureSearch{padding:0 14px')&&html.includes('#btnFeatureSearch svg{width:15px'));
    assert(!html.includes('#btnFeatureSearch::before'));
    assert(html.includes('class="pill" id="btnFeatureSearch" type="button" onclick="openFeatureSearch()"'));
    const accRule=(html.match(/#accountTop\{[^}]*appearance:none[^}]*\}/)||[''])[0];
    assert(accRule.length>0&&!accRule.includes('svg+xml'));
    assert(html.includes('@media(max-width:390px)'));
  });
  await test('底部导航整条胶囊液态：任意位置拉出液团、断开液滴，不改按钮样式',async()=>{
    assert(html.includes('const LiquidNav=')&&html.includes('tabbar-liquid'));
    assert(html.includes("matchMedia('(max-width:759px)').matches"));
    assert(html.includes("matchMedia('(prefers-reduced-motion: reduce)').matches"));
    assert(html.includes(".tabbar-liquid{position:absolute;left:0;right:0;bottom:0;height:calc(100% + 154px);width:100%;pointer-events:none;z-index:55"));
    assert(html.includes('.tabbar .tb{position:relative;z-index:56}'));
    assert(html.includes('function liqEdge(px,py)')&&html.includes('let k=\'top\';for(const e of [\'left\',\'right\'])'));
    assert(html.includes('function liqGuard(e)')&&html.includes('function liqUp()'));
    assert(html.includes('S.drop={x:tx,y:ty'));
    assert(html.includes("bar.classList.add('liquid-paint')")&&html.includes('uBlob2'));
    assert(!html.includes('backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:none!important'));
    assert(html.includes('float sa=sh*sh*(0.20*(1.0-uDark)+0.10*uDark);'));
    assert(!html.includes('float ang=sin(p.x*0.014+p.y*0.011+uTime*0.5);'));
    assert(!html.includes('.tabbar.liquid-on .tb{')&&!html.includes('.tb.liquid'));
  });
  await test('自定义表单只提供最新六类步骤、严格JSON和移动触控约束',async()=>{
    const form=formOf('custom');
    for(const type of ['send','wait','click','wait_reply','extract','captcha'])assert(form.includes("fillStep('"+type+"')"));
    for(const legacy of ["fillStep('until')","fillStep('manual')",'旧版配置无损保留'])assert(!form.includes(legacy));
    assert(form.includes('custom_trigger')===false);assert(form.includes('严格格式原始 JSON'));assert(html.includes('viewport-fit=cover'));assert(html.includes('#af-custom input:not([type=checkbox])'));
  });
  await test('手动、秒级定时和监听群触发完整往返',async()=>{
    ex("setCustomTrigger('{\"mode\":\"manual\"}')");assert.deepStrictEqual(copy(ex('buildCustomTrigger()')),{mode:'manual'});
    const schedule={mode:'schedule',at:'2026-12-03T09:08:07'};app.fixture=schedule;ex('setCustomTrigger(JSON.stringify(fixture))');assert.strictEqual(q('#date').value,'2026-12-03');assert.strictEqual(q('#time').value,'09:08:07');assert.deepStrictEqual(copy(ex('buildCustomTrigger()')),schedule);
    const group={mode:'group',groups:['-1001','-1002'],sender:'bot',logic:'all',text:'开放.*注册',text_regex:true,button:'立即注册',button_regex:false,cooldown:45};app.fixture=group;ex('setCustomTrigger(JSON.stringify(fixture))');assert.deepStrictEqual(copy(ex('[...autoGroupSel.custom]')),group.groups);assert.deepStrictEqual(copy(ex('buildCustomTrigger()')),group);
    assert(!q('#cTriggerGroupFields').classList.contains('hidden'));assert(q('#cTriggerScheduleFields').classList.contains('hidden'));
  });
  await test('六类步骤卡展示全部新类型，秒数精确转成毫秒并可排序删除',async()=>{
    ex("setVisualSteps('[]')");for(const type of ['send','wait','click','wait_reply','extract','captcha'])ex("fillStep('"+type+"')");
    let list=JSON.parse(q('#cSteps').value);assert.deepStrictEqual(list.map(step=>step.t),['send','wait','click','wait_reply','extract','captcha']);
    assert.deepStrictEqual(q('#stepCards').children.map(card=>card.children[0].textContent),['第 1 步 · 发一句话','第 2 步 · 等一会儿','第 3 步 · 点一下按钮','第 4 步 · 等对方回复','第 5 步 · 从回复里取内容','第 6 步 · 识别验证码/文本题']);
    const waitInput=q('#stepCards').children[1].children[2].children[0];waitInput.value='0.125';waitInput.listeners.input();assert.strictEqual(JSON.parse(q('#cSteps').value)[1].ms,125);
    ex('moveStep(visualSteps,1,1)');assert.strictEqual(JSON.parse(q('#cSteps').value)[2].ms,125);ex('removeStep(visualSteps,2)');assert.strictEqual(JSON.parse(q('#cSteps').value).length,5);
  });
  await test('严格步骤校验逐步编号并拒绝旧字段、错误类型和上限',async()=>{
    assert(ex("stepIssue([{t:'wait',ms:-1}],true)").startsWith('1：'));
    assert(ex("stepIssue([{t:'send',to:'',text:'',reply:false}],true)").includes('1：请填写'));
    assert(ex("stepIssue([{t:'wait',ms:0,v:0}],true)").includes('1：包含未知字段 v'));
    assert(ex("stepIssue([{t:'captcha',from:'last.text',length:'4',send_to:'',template:'{code}'}],true)").includes('1：数值字段必须是整数'));
    assert(ex("stepIssue([{...STEP_HINTS.click,timeout_ms:0}],true)").includes('等待上限'));
    assert(ex("stepIssue([{...STEP_HINTS.extract,regex:'(.)',save:'bad name'}],true)").includes('变量名'));
    assert(ex("stepIssue([{...STEP_HINTS.click,ai:true,mode:'ai',text:'{credential.secret}'}],true)").includes('AI 选按钮'));
    assert(ex("triggerIssue({mode:'schedule',at:'2026-02-30T09:00:00'})").includes('日期无效'));
    assert.throws(()=>ex("parseSteps(JSON.stringify(Array.from({length:51},()=>({t:'wait',ms:0}))))"),/50/);
    ex("setVisualSteps(JSON.stringify(Array.from({length:50},()=>({t:'wait',ms:0}))));fillStep('wait')");assert.strictEqual(JSON.parse(q('#cSteps').value).length,50);
  });
  await test('四个模板都确认替换，注册链接模板使用触发变量和凭证',async()=>{
    ex("setVisualSteps(JSON.stringify([{t:'wait',ms:1}]))");q('#stepTemplate').value='basic';const before=q('#cSteps').value;app.window.confirm=()=>false;ex('applyStepTemplate()');assert.strictEqual(q('#cSteps').value,before);
    app.window.confirm=()=>true;ex('applyStepTemplate()');assert.deepStrictEqual(JSON.parse(q('#cSteps').value).map(step=>step.t),['send','wait','click','wait_reply']);assert.deepStrictEqual(copy(ex('buildCustomTrigger()')),{mode:'manual'});
    q('#stepTemplate').value='registration';ex('applyStepTemplate()');const registration=q('#cSteps').value;assert(registration.includes('{trigger.bot}')&&registration.includes('{trigger.payload}')&&registration.includes('{credential.user}')&&registration.includes('{credential.secret}'));assert.strictEqual(copy(ex('buildCustomTrigger()')).mode,'group');assert.strictEqual(q('#cTarget').value,'{trigger.bot}');
    q('#stepTemplate').value='scheduled';ex('applyStepTemplate()');assert.strictEqual(copy(ex('buildCustomTrigger()')).mode,'schedule');assert(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(copy(ex('buildCustomTrigger()')).at));
    q('#stepTemplate').value='miniapp';ex('applyStepTemplate()');const mini=JSON.parse(q('#cSteps').value);assert.deepStrictEqual(mini.map(step=>step.t),['miniapp_open','wait_cf','browser_click','browser_wait_result']);assert.strictEqual(mini[0].bot,'target');assert.strictEqual(q('#cTarget').value,'@holivator_bot');assert.strictEqual(copy(ex('buildCustomTrigger()')).mode,'manual');
  });
  await test('自定义任务精确保存触发与步骤，凭证只通过独立POST发送',async()=>{
    ex("cancelAutoEdit('custom');editAutoAccount=accountContext()");q('#cName').value='凭证流程';q('#cTarget').value='{trigger.bot}';q('#cRetry').value='2';q('#cUser').value='测试用户';q('#cSecret').value='test-secret';
    const trigger={mode:'group',groups:[],sender:'any',logic:'any',text:'',text_regex:false,button:'注册',button_regex:false,cooldown:30};const steps=[{t:'send',to:'{trigger.bot}',text:'/start {trigger.payload}',reply:false},{t:'send',to:'{trigger.bot}',text:'{credential.user}',reply:false},{t:'send',to:'{trigger.bot}',text:'{credential.secret}',reply:false}];app.triggerFixture=trigger;app.stepsFixture=steps;ex('setCustomTrigger(JSON.stringify(triggerFixture));setVisualSteps(JSON.stringify(stepsFixture))');
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true,id:88}};app.loadAutos=async()=>{};await ex("saveAuto('custom')");
    assert.deepStrictEqual(requests,[['/api/autos',{type:'custom',name:'凭证流程',target:'{trigger.bot}',custom_trigger:JSON.stringify(trigger),custom_steps:JSON.stringify(steps),chain_retry:2,retries:2,enabled:0}],['/api/autos/88/link-credential',{user:'测试用户',secret:'test-secret'}]]);
  });
  await test('自定义任务编辑、空凭证保留、重置及恶意文本均完整安全',async()=>{
    const trigger={mode:'schedule',at:'2026-12-03T09:08:07'},steps=[{t:'send',to:'@dummy',text:'<img src=x onerror=bad()>',reply:true},{t:'wait_reply',from:'@dummy',success:'完成',fail:'失败',regex:false,timeout_ms:1234,save:'reply'}];app.customTask={id:44,type:'custom',name:'编辑任务',target:'@dummy',custom_trigger:JSON.stringify(trigger),custom_steps:JSON.stringify(steps),chain_retry:3,retries:1,enabled:1,link_credential_set:true};
    ex('autos=[customTask];editAutoItem(44)');assert.deepStrictEqual(copy(ex('buildCustomTrigger()')),trigger);assert.deepStrictEqual(JSON.parse(q('#cSteps').value),steps);assert.strictEqual(q('#cUser').value,'');assert.strictEqual(q('#cSecret').value,'');assert.strictEqual(q('#stepCards').children[0].children[3].children[0].value,steps[0].text);
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true}};app.loadAutos=async()=>{};await ex("saveAuto('custom')");assert.deepStrictEqual(requests,[['/api/autos/44',{type:'custom',name:'编辑任务',target:'@dummy',custom_trigger:JSON.stringify(trigger),custom_steps:JSON.stringify(steps),chain_retry:3,retries:1,enabled:1}]]);
    ex("cancelAutoEdit('custom')");assert.deepStrictEqual(copy(ex('buildCustomTrigger()')),{mode:'manual'});assert.strictEqual(q('#cSteps').value,'[]');assert.strictEqual(q('#cTarget').value,'');assert.strictEqual(ex('autoGroupSel.custom.size'),0);
  });
  await test('启用中的自定义任务首次添加凭据会先停用再独立保存凭据',async()=>{
    const trigger={mode:'group',groups:[],sender:'any',logic:'any',text:'注册',text_regex:false,button:'',button_regex:false,cooldown:0},steps=[{t:'send',to:'{trigger.bot}',text:'{credential.user} {credential.secret}',reply:false}];
    app.customTask={id:45,type:'custom',name:'首次凭据',target:'{trigger.bot}',custom_trigger:JSON.stringify(trigger),custom_steps:JSON.stringify(steps),chain_retry:1,retries:2,enabled:1,link_credential_set:false};ex('autos=[customTask];editAutoItem(45)');q('#cUser').value='user';q('#cSecret').value='secret';
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true}};app.loadAutos=async()=>{};await ex("saveAuto('custom')");assert.strictEqual(requests[0][1].enabled,0);assert.deepStrictEqual(requests[1],['/api/autos/45/link-credential',{user:'user',secret:'secret'}]);
  });
  await test('批量全选取消计数跨各任务类型且间隔单位转秒',async()=>{
    ex("autos=[{id:1,type:'signin'},{id:2,type:'keepalive'},{id:3,type:'custom'}];selectAllAutos(true)");assert.strictEqual(q('#autoSelectedCount').textContent,'已选 1 项');
    assert(!q('#autoSelectAll').indeterminate);
    ex('selectAllAutos(false)');assert.strictEqual(ex('selectedAutoIds.size'),0);
    resetBatch('interval');for(const [unit,value,seconds] of [['60','2',120],['3600','1.5',5400],['86400','1',86400],['60','0',0]]){q('#batchUnit').value=unit;q('#batchEvery').value=value;assert.strictEqual(ex('buildBatchRequest().patch.poll_interval'),seconds)}
    q('#batchEvery').value='-1';assert.throws(()=>ex('buildBatchRequest()'),/间隔/);resetBatch();q('#batchStart').value='25:00';assert.throws(()=>ex('buildBatchRequest()'),/时间/);
  });
  await test('批量JSON预览再确认提交并安全显示skip',async()=>{
    resetBatch();let requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true,updated:[{id:1,name:'签到'}],updated_count:1,skipped:[{id:2,name:'<img src=x>',reason:'该类型不支持'}]}};
    await ex('previewBatch()');assert.strictEqual(requests[0][0],'/api/autos/batch');assert.deepStrictEqual(requests[0][1],{ids:[1],action:'update',patch:{win_start:'08:00',win_end:'12:00'},preview:true});
    assert(q('#batchResult').textContent.includes('跳过 <img src=x>'));assert(!q('#batchApplyBtn').disabled);
    app.window.confirm=()=>false;await ex('applyBatch()');assert.strictEqual(requests.length,1);
    app.window.confirm=()=>true;await ex('applyBatch()');assert.strictEqual(requests[1][1].preview,false);assert.deepStrictEqual(requests[1][1].patch,requests[0][1].patch);
  });
  await test('删除启停需要预览确认，改选项使旧预览失效',async()=>{
    for(const action of ['delete','enable','disable']){resetBatch(action);let req=[];app.api=async(p,o)=>{req.push(JSON.parse(o.body));return {updated:[{id:1,name:'A'}],skipped:[]}};await ex('previewBatch()');assert.deepStrictEqual(req[0],{ids:[1],action,patch:{},preview:true});app.window.confirm=message=>{assert(action!=='delete'||message.includes('不可恢复'));return false};await ex('applyBatch()');assert.strictEqual(req.length,1)}
    resetBatch();app.api=async()=>({updated:[{id:1}]});await ex('previewBatch()');q('#batchEnd').value='14:00';app.window.confirm=()=>{throw new Error('选项变化不应确认')};await ex('applyBatch()');assert(q('#batchApplyBtn').disabled);
  });
  await test('批量失败释放按钮且账号切换忽略旧预览',async()=>{
    resetBatch();app.api=async()=>{throw new Error('mock批量冲突')};await ex('previewBatch()');assert(q('#batchResult').textContent.includes('mock批量冲突'));assert(!q('#batchPreviewBtn').disabled);
    let done;app.api=()=>new Promise(r=>done=r);const pending=ex('previewBatch()');ex("selectedAccount='second';accountEpoch++;batchBusy=false;invalidateBatchPreview()");done({updated:[{id:1,name:'旧任务'}]});await pending;assert.strictEqual(ex('batchPreview'),null);assert(!q('#batchResult').textContent.includes('旧任务'));ex("selectedAccount='default';accountEpoch++");
  });
  await test('导出全部与选中任务使用Blob下载且无秘密历史字段',async()=>{
    const data=mockConfig();let req=[];app.api=async(p,o)=>{req.push([p,o]);return data};ex('selectedAutoIds=new Set([1,2])');await ex('exportConfig(false)');await ex('exportConfig(true)');assert.strictEqual(req[0][0],'/api/tasks/export');assert.strictEqual(req[0][1].method,undefined);assert.deepStrictEqual(JSON.parse(req[1][1].body),{ids:[1]});
    const blob=fullCalls.filter(c=>c[0]==='blob').at(-1)[1];assert.deepStrictEqual(JSON.parse(await blob.text()),data);assert(downloaded.at(-1).clicked);assert(downloaded.at(-1).removed);
    for(const field of ['api_key','api_hash','api_id','phone','session','history','last_at','ai_key']){app.unsafe={...data,[field]:'should-not-leave'};assert.throws(()=>ex('assertSafeConfig(unsafe)'),/拒绝处理/)}
    const n=downloaded.length;app.api=async()=>({...data,session:'mock-session'});await ex('exportConfig(false)');assert.strictEqual(downloaded.length,n);assert(!q('#configExportAll').disabled);
  });
  await test('导入文件大小空文件后缀及格式限制，只读取不上传',async()=>{
    let sent=0;app.api=async()=>{sent++;return {}};
    for(const file of [{name:'x.json',size:0},{name:'x.json',size:2*1024*1024+1},{name:'x.txt',size:1}]){q('#configFile').files=[file];ex('readConfigFile()');assert(q('#configPreviewBtn').disabled)}
    q('#configFile').files=[{name:'x.json',size:2*1024*1024}];ex('readConfigFile()');readers.at(-1).complete(JSON.stringify(mockConfig()));assert(!q('#configPreviewBtn').disabled);assert.strictEqual(sent,0);
    useConfig({...mockConfig(),phone:'mock-phone'});assert(q('#configPreviewBtn').disabled);assert(!q('#configResult').textContent.includes('mock-phone'));
    q('#configFile').files=[{name:'x.json',size:16}];ex('readConfigFile()');readers.at(-1).complete('{broken');assert(q('#configResult').textContent.includes('无法读取'));
  });
  await test('文件读取竞态与取消：旧文件成功错误不能覆盖新文件',async()=>{
    q('#configFile').files=[{name:'a.json',size:10}];ex('readConfigFile()');const a=readers.at(-1);
    useConfig(mockConfig('新文件'));a.complete(JSON.stringify(mockConfig('旧文件')));a.fail();assert.strictEqual(ex('configData.automations[0].name'),'新文件');assert(!q('#configPreviewBtn').disabled);
    ex('cancelConfigImport()');a.complete(JSON.stringify(mockConfig('迟到')));assert.strictEqual(ex('configData'),null);assert(q('#configApplyBtn').disabled);assert.strictEqual(q('#configMode').value,'merge');
  });
  await test('导入默认追加activate false，预览counts警告名称后确认才应用',async()=>{
    ex('cancelConfigImport()');useConfig();const req=[];app.api=async(p,o)=>{req.push(JSON.parse(o.body));return {ok:true,preview:true,counts:{tasks:1,rules:0,groups:0,duplicates:0},tasks:[{name:'<img src=x>',type:'custom'}],warnings:['mock提醒']}};
    await ex('previewImport()');assert.strictEqual(req[0].mode,'merge');assert.strictEqual(req[0].activate,false);assert.strictEqual(req[0].include_rules,true);assert.strictEqual(req[0].include_groups,true);assert.strictEqual(req[0].preview,true);
    assert(q('#configResult').textContent.includes('<img src=x>'));assert(q('#configResult').textContent.includes('mock提醒'));app.window.confirm=()=>false;await ex('applyImport()');assert.strictEqual(req.length,1);
    app.window.confirm=()=>true;app.loadRules=app.loadRuleGroups=app.loadDialogs=()=>{};await ex('applyImport()');assert.strictEqual(req[1].preview,false);assert.deepStrictEqual({...req[1],preview:true},req[0]);
  });
  await test('覆盖导入两次强确认且取消无写入，activate true仅显式勾选',async()=>{
    ex('cancelConfigImport()');useConfig();q('#configMode').value='replace';q('#configActivate').checked=true;ex('invalidateImportPreview()');const req=[];app.api=async(p,o)=>{req.push(JSON.parse(o.body));return {counts:{tasks:1},tasks:[],warnings:[]}};await ex('previewImport()');assert.strictEqual(req[0].activate,true);
    let confirmations=0;app.window.confirm=message=>{confirmations++;assert(message.includes('恢复')||message.includes('执行'));return confirmations===1};await ex('applyImport()');assert.strictEqual(confirmations,2);assert.strictEqual(req.length,1);
    app.window.confirm=()=>true;await ex('applyImport()');assert.strictEqual(req[1].mode,'replace');assert.strictEqual(req[1].preview,false);
  });
  await test('导入预览换文件换选项取消及换账号全部忽略旧结果',async()=>{
    for(const change of ['file','mode','cancel','account']){
      ex('cancelConfigImport()');useConfig();let resolve;app.api=()=>new Promise(r=>resolve=r);const pending=ex('previewImport()');
      if(change==='file')useConfig(mockConfig('新版'));if(change==='mode'){q('#configMode').value='replace';ex('invalidateImportPreview()')};if(change==='cancel')ex('cancelConfigImport()');if(change==='account')ex("selectedAccount='new';accountEpoch++;cancelConfigImport()");
      resolve({counts:{tasks:9},tasks:[{name:'迟到旧预览'}],warnings:[]});await pending;assert.strictEqual(ex('configPreview'),null);assert(!q('#configResult').textContent.includes('迟到旧预览'));assert(q('#configApplyBtn').disabled);assert.strictEqual(ex('configBusy'),false);if(change==='account')ex("selectedAccount='default';accountEpoch++");
    }
    useConfig();app.api=async()=>{throw new Error('mock导入错误')};await ex('previewImport()');assert(!q('#configPreviewBtn').disabled);assert(q('#configResult').textContent.includes('mock导入错误'));
  });
  await test('真实API对账号范围加头，面板账户管理更新备份不依赖选择',async()=>{
    ex("selectedAccount='profile-a';accountEpoch++");const req=[];app.fetch=async(p,o)=>{req.push([p,o]);return {ok:true,status:200,json:async()=>({ok:true})}};
    for(const route of ['/api/autos','/api/settings','/api/rules','/api/watched','/api/dialogs','/api/logs','/api/state','/api/tg/send_code','/api/tasks/import'])await realApi(route,{method:'POST',body:'{}',headers:{Custom:'test'}});
    for(const [,o] of req){assert.strictEqual(o.headers['X-Account-ID'],'profile-a');assert.strictEqual(o.headers.Custom,'test');assert(!('_account' in o))}
    req.length=0;for(const route of ['/api/panel/login','/api/panel/password','/api/accounts','/api/accounts/other','/api/version?check=1','/api/update','/api/backups/cleanup'])await realApi(route);for(const [,o] of req)assert.strictEqual(o.headers['X-Account-ID'],undefined);
    ex("selectedAccount='default';accountEpoch++");
  });
  await test('请求冻结头部，账号A→B→A仍拒绝旧响应与旧错误且不弹toast',async()=>{
    const before=fullCalls.filter(c=>c[0]==='confirm').length;ex("selectedAccount='a';accountEpoch++");let resolve,options;app.fetch=(p,o)=>{options=o;return new Promise(r=>resolve=r)};const pending=realApi('/api/autos/42',{method:'PUT',body:'{"name":"a"}'}).catch(e=>e);
    ex("selectedAccount='b';accountEpoch++;selectedAccount='a';accountEpoch++");resolve({ok:true,status:200,json:async()=>({name:'旧账号'})});const error=await pending;assert(error.staleAccount);assert.strictEqual(error.message,'');assert.strictEqual(options.headers['X-Account-ID'],'a');assert.strictEqual(fullCalls.filter(c=>c[0]==='confirm').length,before);
    let reject;app.fetch=()=>new Promise((r,j)=>reject=j);const failed=realApi('/api/state').catch(e=>e);ex("selectedAccount='default';accountEpoch++");reject(new Error('旧账号网络失败'));assert((await failed).staleAccount);
  });
  await test('缓存清理含任务群规则日志勾选表单和凭证，不在localStorage保存秘密',async()=>{
    ex("autos=[{id:42,type:'custom'}];allGroups=[{chat_id:1}];allRules=[{id:42}];watchedGroups=[{chat_id:1}];selectedAutoIds=new Set([42]);editAuto={id:42};editingRule=42;tgPhase='ready';state={tg:{me:{name:'旧client'}},logged_in:true};logQ='old';ruleGroupSel.add('1');autoGroupSel.grabcodes.add('1')");
    q('#logList').innerHTML='旧日志';q('#aiProviderKey').value='mock-secret';q('#aiProviderForm').classList.remove('hidden');q('#tgCard').innerHTML='旧手机号';ex('resetAccountCaches()');
    for(const name of ['autos','allGroups','allRules','watchedGroups'])assert.strictEqual(ex(name+'.length'),0);assert.strictEqual(ex('selectedAutoIds.size'),0);assert.strictEqual(ex('editAuto'),null);assert.strictEqual(ex('editingRule'),null);assert.strictEqual(ex('state.logged_in'),false);assert.strictEqual(q('#aiProviderKey').value,'');assert(q('#aiProviderForm').classList.contains('hidden'));assert.strictEqual(q('#cSteps').value,'[]');assert.strictEqual(ex('logQ'),'');assert.strictEqual(q('#autoSelectedCount').textContent,'已选 0 项');
    const loaders=['loadState','loadSettings','loadAutos','loadRules','loadRuleGroups','loadDialogs','loadLogs','renderTgCard'];for(const name of loaders)app[name]=()=>{};
    ex("switchAccount('account-new')");assert.strictEqual(store.get('tgp_selected_id'),'account-new');assert(![...store.keys()].some(k=>/key|phone|session/.test(k)));
  });
  await test('状态、任务缓存和TG表单过期响应不覆盖当前账号',async()=>{
    const clean=vm.createContext({...app,fetch(){throw new Error('禁止网络')},localStorage:{getItem:()=>null,setItem(){}},document:fullDocument,window:{confirm:()=>false},setTimeout(){},clearTimeout(){}});vm.runInContext(js.replace(/\nbootstrap\(\);\s*$/,''),clean);const cx=s=>vm.runInContext(s,clean);
    for(const fn of ['loadState','loadAutos','loadSettings']){let done;clean.api=()=>new Promise(r=>done=r);const pending=cx(fn+'()');cx("selectedAccount='other';accountEpoch++;state={tg:{},logged_in:false};autos=[]");done(fn==='loadState'?{tg:{me:{name:'迟到client'}},logged_in:true,stats:{}}:fn==='loadAutos'?{autos:[{id:42,name:'迟到任务'}]}:{api_id:123456,api_hash:'mock-old-hash'});await pending;assert.strictEqual(cx('state.logged_in'),false);assert.strictEqual(cx('autos.length'),0);assert.notStrictEqual(q('#tgApiHash').value,'mock-old-hash');cx("selectedAccount='default';accountEpoch++")}
  });
  await test('账号标签纯文本，未登录默认隐藏，默认账号可清空移除，其他账号长按确认',async()=>{
    assert(html.includes('data-fixed-label="切换账号"'),'顶栏账号按钮必须固定显示切换账号');assert(html.includes('#accountTop+.cs-control.cs-header .cs-chev{display:none}'),'顶栏账号按钮必须隐藏下拉箭头');ex("accounts=[{id:'default',label:'<img src=x>',logged_in:false},{id:'work',label:'工作',logged_in:true,me:{name:'工作昵称'}}];selectedAccount='default';renderAccounts()");assert.strictEqual(q('#accountTop').children[0].textContent,'在线 · 工作 · 工作昵称');assert(!q('#dotHead').classList.contains('on'));assert(!q('#accountDelete').disabled);
    ex("accounts=[{id:'default',label:'默认',logged_in:false},{id:'work',label:'',logged_in:true,me:{name:'无备注昵称'}}];selectedAccount='work';renderAccounts()");assert.strictEqual(q('#accountTop').children[0].textContent,'在线 · 无备注昵称');assert(q('#dotHead').classList.contains('on'));
    ex("accounts=[{id:'default',label:'历史默认',logged_in:false},{id:'a',label:'A',logged_in:true},{id:'b',label:'B',logged_in:true},{id:'c',label:'C',logged_in:true}];selectedAccount='a';renderAccounts();updateSettingsHub()");assert.strictEqual(q('#msetAccountVal').textContent,'3 个账号');
    ex("accounts=[{id:'default',label:'历史默认',logged_in:false,phase:'error',error:'未找到登录会话，请重新登录'},{id:'a',label:'A',logged_in:true}];selectedAccount='default';renderAccounts()");assert(q('#accountStatus').textContent.includes('未找到登录会话，请重新登录'));
    let sent=0,holds=[];app.api=async()=>{sent++;return {}};app.holdConfirm=opts=>{holds.push(opts);return true};await ex("manageAccount('delete')");assert.strictEqual(sent,0);
    ex("selectedAccount='work';renderAccounts()");holds=[];await ex("manageAccount('delete')");assert.strictEqual(holds.length,1);assert(holds[0].label.includes('长按'));assert(holds[0].sub.includes('不可恢复'));assert.strictEqual(sent,0);
    ex("accounts=[{id:'default',label:'大号',logged_in:true,me:{name:'大号昵称'}},{id:'work',label:'工作',logged_in:true,me:{name:'工作昵称'}}];selectedAccount='default';renderAccounts()");assert.strictEqual(q('#accountTop').children[0].textContent,'在线 · 大号 · 大号昵称');assert(q('#dotHead').classList.contains('on'));assert(!q('#accountDelete').disabled);
    const oldLoad=app.loadAccounts;let endpoint='';holds=[];app.api=async p=>{endpoint=p;return {ok:true,hidden:true}};app.loadAccounts=async()=>{ex("accounts=accounts.filter(a=>a.id!=='default');selectedAccount='work';renderAccounts();$('#accountResult').textContent=''")};
    await ex("manageAccount('delete')");assert.strictEqual(holds.length,1);assert(holds[0].title.includes('移除默认账号'));assert.strictEqual(endpoint,'');
    await holds[0].onConfirm();assert.strictEqual(endpoint,'/api/accounts/default/detach');assert.strictEqual(q('#accountResult').textContent,'默认账号已从列表移除');app.loadAccounts=oldLoad;
    ex("accounts=[{id:'default',label:'大号',logged_in:true},{id:'work',label:'工作',logged_in:true}];selectedAccount='work';renderAccounts()");
    q('#accountLabel').value='重命名';app.api=async()=>{throw new Error('mock账号冲突')};await ex("manageAccount('rename')");assert(!q('#accountRename').disabled);assert(q('#accountResult').textContent.includes('mock账号冲突'));
  });
  await test('危险操作统一走长按确认，点按钮不会直接执行',async()=>{
    const holds=[];app.holdConfirm=opts=>{holds.push(opts);return true};
    const confirmsBefore=fullCalls.filter(c=>c[0]==='confirm').length;
    const writes=[];app.api=async(p,o)=>{if(o&&o.method&&o.method!=='GET')writes.push([p,o.method]);return {}};
    ex("accounts=[{id:'default',label:'大号',logged_in:true},{id:'work',label:'工作',logged_in:true}];selectedAccount='work';renderAccounts()");
    await ex("manageAccount('delete')");assert.strictEqual(holds.length,1);
    await ex("doUpdate()");assert.strictEqual(holds.length,2);assert(holds[1].title.includes('更新并重启')&&holds[1].label.includes('长按'));
    await ex("reloadProKernel()");assert.strictEqual(holds.length,3);assert(holds[2].title.includes('重启出口内核'));
    ex("migrationBusy=false;migrationStage='mock-stage';migrationPasswords=()=>({panel:'p',backup:'mock-pass'})");
    await ex("applyMachineBackup()");assert.strictEqual(holds.length,4);assert(holds[3].title.includes('覆盖现机数据'));
    assert.deepStrictEqual(writes,[]);assert.strictEqual(fullCalls.filter(c=>c[0]==='confirm').length,confirmsBefore);
    for(const h of holds)assert(String(h.label||'').includes('长按')&&String(h.hint||'').includes('3 秒'));
  });
  await test('账号管理和登录合并，自定义 API 只保存到当前账号',async()=>{
    assert.strictEqual((html.match(/id="foldTg"/g)||[]).length,1);assert.strictEqual((html.match(/id="tgCard"/g)||[]).length,1);
    assert(html.includes('登录新账号'));assert(html.includes('登录表单默认使用内置公共 API'));assert(html.includes('扫码登录新账号'));assert(html.includes('使用自定义 API'));assert(html.includes('id="foldTgApi"'));assert(!/<div class="fold sub-fold open" id="foldTgApi"/.test(html));assert(!html.includes('添加账号并登录'));assert(!html.includes('Telegram 多账号'));
    q('#tgApiId').value='12345';q('#tgApiHash').value='dummy-shared-api-hash';const requests=[];
    app.api=async(p,o)=>{requests.push([p,o]);return {}};await ex('saveTgApi()');
    assert.deepStrictEqual(requests.map(x=>x[0]),['/api/tg/api']);assert.deepStrictEqual(JSON.parse(requests[0][1].body),{mode:'custom',api_id:'12345',api_hash:'dummy-shared-api-hash'});
  });
  await test('登录新账号在发送验证码时才创建并切换账号',async()=>{
    const oldApi=app.api,oldSwitch=app.switchAccount,oldLoad=app.loadAccounts,oldRender=app.renderTgCard;
    let created=null,switched='',sent=[];
    app.api=async(p,o)=>{if(p==='/api/accounts'){created=JSON.parse(o.body);return {ok:true,id:'new-account'}}if(p==='/api/tg/send_code'){sent.push(o);return {ok:true}}throw new Error('unexpected '+p)};
    app.loadAccounts=async()=>{};app.switchAccount=id=>{switched=id;ex("selectedAccount='"+id+"';accountEpoch++")};app.renderTgCard=async()=>{};
    ex("selectedAccount='default';accountEpoch++;tgAddMode=true;tgRemarkDraft='测试小号';tgPhoneDraft='8613800138000';tgLoginAccountId='';tgAutoRename=false;tgUseCustomApi=false");q('#tgPhone').value='8613800138000';
    await ex('sendTgCode()');
    assert.strictEqual(created.label,'测试小号');assert.strictEqual(switched,'new-account');assert.strictEqual(sent.length,1);assert.strictEqual(sent[0]._account.id,'new-account');
    assert.strictEqual(ex('tgLoginAccountId'),'new-account');assert.strictEqual(ex('tgAutoRename'),false);assert.strictEqual(ex('tgAddMode'),false);
    app.api=oldApi;app.switchAccount=oldSwitch;app.loadAccounts=oldLoad;app.renderTgCard=oldRender;
  });
  await test('登录新账号备注留空时创建后自动用 TG 昵称',async()=>{
    const oldApi=app.api,oldSwitch=app.switchAccount,oldLoad=app.loadAccounts,oldRender=app.renderTgCard;
    let created=null;
    app.api=async(p,o)=>{if(p==='/api/accounts'){created=JSON.parse(o.body);return {ok:true,id:'new-account'}}if(p==='/api/tg/send_code')return {ok:true};throw new Error('unexpected '+p)};
    app.loadAccounts=async()=>{};app.switchAccount=id=>{ex("selectedAccount='"+id+"';accountEpoch++")};app.renderTgCard=async()=>{};
    ex("selectedAccount='default';accountEpoch++;tgAddMode=true;tgRemarkDraft='';tgPhoneDraft='8613800138000';tgLoginAccountId='';tgAutoRename=false;tgUseCustomApi=false");q('#tgPhone').value='8613800138000';
    await ex('sendTgCode()');
    assert.strictEqual(created.label,'TG 账号');assert.strictEqual(ex('tgAutoRename'),true);
    app.api=oldApi;app.switchAccount=oldSwitch;app.loadAccounts=oldLoad;app.renderTgCard=oldRender;
  });
  await test('API 选择默认公共，自定义 API 需有效才能提交',async()=>{
    ex("tgUseCustomApi=false");q('#tgApiId').value='';q('#tgApiHash').value='';assert.strictEqual(ex('tgCanSubmit()'),true);
    ex("tgUseCustomApi=true");assert.strictEqual(ex('tgCanSubmit()'),false);
    q('#tgApiId').value='12345';q('#tgApiHash').value='custom-hash';assert.strictEqual(ex('tgCanSubmit()'),true);
  });
  await test('当前账号使用内置 API 时无需填写凭据即可请求验证码',async()=>{
    const oldApi=app.api,oldRender=app.renderTgCard,requests=[];
    app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body),o._account.id]);return {ok:true}};
    app.renderTgCard=()=>{};
    try{
      ex("selectedAccount='default';accountEpoch++;tgAddMode=false;tgBusy=false;tgPhase='idle';tgUseCustomApi=false");
      q('#tgApiId').value='';q('#tgApiHash').value='';q('#tgPhone').value='00000000001';
      await ex('sendTgCode()');
      assert.deepStrictEqual(requests,[
        ['/api/tg/api',{mode:'builtin'},'default'],
        ['/api/tg/send_code',{phone:'00000000001'},'default'],
      ]);
      assert.strictEqual(ex('tgPhase'),'code_sent');
    }finally{
      ex("tgPhase='idle';tgPhoneDraft='';tgLoginAccountId=''");
      app.api=oldApi;app.renderTgCard=oldRender;
    }
  });
  await test('新账号扫码使用内置公共 API 并生成二维码状态',async()=>{
    const oldApi=app.api,oldRender=app.renderTgCard,oldTick=app.tgQrStartTick,oldPoll=app.tgQrPoll;let body=null,tick=0,poll=0;
    app.api=async(p,o)=>{if(p==='/api/tg/qr/start'){body=JSON.parse(o.body);return {qr_id:'q-test',image:'data:image/png;base64,AAAA',status:'waiting',expires_in:55}}throw new Error('unexpected '+p)};
    app.renderTgCard=async()=>{};app.tgQrStartTick=()=>{tick++};app.tgQrPoll=()=>{poll++};
    ex("selectedAccount='default';accountEpoch++;tgAddMode=true;tgUseCustomApi=false;tgRemarkDraft='扫码小号';tgApiId='';tgApiHash='';tgQrId=''");q('#tgApiId').value='';q('#tgApiHash').value='';
    await ex('startTgQr()');
    assert.strictEqual(body.new_account,true);assert.strictEqual(body.api_mode,'builtin');assert.strictEqual(body.label,'扫码小号');assert.strictEqual(body.api_id,undefined);assert.strictEqual(ex('tgQrId'),'q-test');assert.strictEqual(ex('tgQrStatus'),'waiting');assert.strictEqual(tick,1);assert.strictEqual(poll,1);
    ex("tgQrId='';tgQrStatus=''");app.api=oldApi;app.renderTgCard=oldRender;app.tgQrStartTick=oldTick;app.tgQrPoll=oldPoll;
  });
  await test('已有账号扫码选择自定义 API 会先保存账号级模式',async()=>{
    const oldApi=app.api,oldRender=app.renderTgCard,oldTick=app.tgQrStartTick,oldPoll=app.tgQrPoll;let calls=[];let qrBody=null;
    app.api=async(p,o)=>{calls.push([p,JSON.parse(o.body||'{}')]);if(p==='/api/tg/api')return {};if(p==='/api/tg/qr/start'){qrBody=JSON.parse(o.body);return {qr_id:'q2',image:'data:image/png;base64,BBBB',status:'waiting',expires_in:55}}throw new Error('unexpected '+p)};
    app.renderTgCard=async()=>{};app.tgQrStartTick=()=>{};app.tgQrPoll=()=>{};
    ex("selectedAccount='work';accountEpoch++;tgAddMode=false;tgUseCustomApi=true;tgApiId='';tgApiHash='';tgQrId=''");q('#tgApiId').value='12345';q('#tgApiHash').value='custom-hash';
    await ex('startTgQr()');
    assert.deepStrictEqual(calls[0],['/api/tg/api',{mode:'custom',api_id:'12345',api_hash:'custom-hash'}]);assert.strictEqual(qrBody.api_mode,'custom');assert.strictEqual(qrBody.api_id,'12345');
    ex("tgQrId='';tgQrStatus=''");app.api=oldApi;app.renderTgCard=oldRender;app.tgQrStartTick=oldTick;app.tgQrPoll=oldPoll;
  });
  await test('已有账号重新登录不会自动用 TG 昵称覆盖备注',async()=>{
    const oldApi=app.api,oldLoadState=app.loadState,oldLoadAccounts=app.loadAccounts,oldRender=app.renderTgCard,oldState=app.state;
    let puts=[];
    app.api=async(p,o)=>{puts.push([p,o]);return {ok:true}};app.loadState=async()=>{ex("state={logged_in:true,tg:{me:{name:'新昵称'}}}")};app.loadAccounts=async()=>{};app.renderTgCard=async()=>{};
    ex("selectedAccount='work';accountEpoch++;tgAutoRename=false;tgLoginAccountId='work';tgAddMode=false");
    await ex('afterTgLogin()');
    assert.strictEqual(puts.length,0);assert.strictEqual(ex('tgAutoRename'),false);assert.strictEqual(ex('tgLoginAccountId'),'');
    app.api=oldApi;app.loadState=oldLoadState;app.loadAccounts=oldLoadAccounts;app.renderTgCard=oldRender;app.state=oldState;
  });
  await test('定时抢注测试按钮真实调用测试接口但不调用立即执行',async()=>{
    ex("selectedAccount='default';accountEpoch++;autos=[{id:77,type:'scheduled_register',name:'测试抢注',enabled:1}];autoTestBusy.clear()");const requests=[];
    app.window.confirm=()=>true;app.api=async(p,o)=>{requests.push([p,o]);return {ok:true,tested:true}};app.loadAutos=async()=>{};
    await ex('testAuto(77)');assert.deepStrictEqual(requests.map(x=>x[0]),['/api/autos/77/test']);assert.strictEqual(requests[0][1].method,'POST');assert.strictEqual(ex('autoTestBusy.size'),0);app.window.confirm=()=>false;
  });
  await test('按钮三模式保存回填且只读试运行不要求确认',async()=>{
    for(const id of ['sButtonMode','sPopupSuccess','sPopupFail','trButtonMode','brButtonMode','lkButtonMode','crButtonMode'])assert(html.includes('id="'+id+'"'));
    assert(html.includes('AI 模式')&&html.includes('AI 兜底')&&html.includes('脚本模式'));
    ex("selectedAccount='replay';accountEpoch++;autos=[{id:61,type:'signin',name:'回放签到',enabled:1,target:'@bot',button_mode:'fallback'}];autoReplayBusy.clear();autoReplayResults.clear()");
    const requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {ok:true,dry_run:true,task:'回放签到',type:'signin',button_mode:'fallback',plan:['发送签到指令','按fallback模式选择按钮'],sources:[{target:'@bot',messages:[{id:8,text:'请选择功能',buttons:['Check now'],script_match:'',ai_needed:true,trigger_match:null}]}],notice:'只读试运行未发送消息、未点击按钮、未调用 AI'}};
    await ex("replayAuto(61,accountContext())");assert.strictEqual(requests[0][0],'/api/autos/61/replay');assert.strictEqual(requests[0][1].method,'POST');assert(ex('autoReplayResults.get(61)').includes('执行时需要 AI'));assert(ex('autoReplayResults.get(61)').includes('未调用 AI'));assert.strictEqual(ex('autoReplayBusy.size'),0);
    ex("watchedGroups=[];aiProviders=[{id:'0123456789abcdef',enabled:true}];editAuto=null;cancelAutoEdit('signin')");q('#sName').value='模式';q('#sTarget').value='@bot';q('#sCmd').value='/sign';q('#sClickBtn').checked=true;q('#sButtonMode').value='ai';let body;app.api=async(_p,o)=>{body=JSON.parse(o.body);return {ok:true,id:62}};app.loadAutos=async()=>{};await ex("saveAuto('signin')");assert.strictEqual(body.button_mode,'ai');
    ex("autos=[{id:62,type:'signin',name:'模式',target:'@bot',command:'/sign',click_btn:1,button_mode:'fallback',enabled:0,win_start:'08:00',win_end:'12:00'}];editAutoItem(62)");assert.strictEqual(q('#sButtonMode').value,'fallback');
  });
  await test('群链接抢注表单与凭据分离保存，任务体不含安全码',async()=>{
    const form=formOf('link_register');
    for(const id of ['lkName','lkGroups','lkButton','lkReady','lkExisting','lkUser','lkSecret','lkMode','lkLimit','lkWwait','lkSuccess','lkFail','lkGroupReply','lkGroupReplyText','lkGroupReplyDelay','lkTimeout'])assert(form.includes('id="'+id+'"'));
    assert(!form.includes('id="lkTarget"'));assert(form.includes('start=服务名-天数-Register_代码'));
    assert(form.includes('type="password"')&&form.includes('串行接力')&&form.includes('随机一条'));
    ex("selectedAccount='default';accountEpoch++;editAuto=null;editAutoAccount=null;cancelAutoEdit('link_register')");
    assert.strictEqual(q('#lkAiFlock').checked,false);assert.strictEqual(q('#lkAiFlockMinutes').value,'5');assert.strictEqual(q('#lkAiFlockPrompt').value,ex('DEFAULT_REGISTRATION_AI_FLOCK_PROMPT'));assert.deepStrictEqual(['15','400','8000','600'].map((v,i)=>q('#lkAiFlock'+['ContextMessages','MessageChars','SkillChars','MaxTokens'][i]).value),['15','400','8000','600']);assert(ex('DEFAULT_REGISTRATION_AI_FLOCK_PROMPT').includes('NO_REPLY'));assert.strictEqual((html.match(/只输出聊天内容。<\/textarea>/g)||[]).length,4);
    app.providerFixture=[{id:'0123456789abcdef',note:'AI',enabled:true},{id:'fedcba9876543210',note:'备用',enabled:true}];ex("aiProviders=providerFixture;registrationAIProviderSel.lk=new Set(['0123456789abcdef','fedcba9876543210'])");q('#lkAiFlock').checked=true;q('#lkAiFlockPrompt').value='注册成功人格';q('#lkAiFlockReaction').value='👍';
    q('#lkName').value='链接抢注';q('#lkButton').value='注册';
    q('#lkReady').value='已进入注册状态';q('#lkExisting').value='已有号';q('#lkSuccess').value='注册成功';q('#lkUser').value='测试用户';q('#lkSecret').value='测试安全码';
    q('#lkGroupReply').checked=true;q('#lkGroupReplyText').value='拿下';q('#lkGroupReplyDelay').value='7';
    q('#lkMode').value='1';q('#lkLimit').value='3';q('#lkWwait').value='6';q('#lkTimeout').value='30';
    const requests=[];app.api=async(p,o)=>{requests.push([p,o]);return p==='/api/autos'?{ok:true,id:88}:{ok:true}};app.loadAutos=async()=>{};
    await ex("saveAuto('link_register')");
    assert.deepStrictEqual(requests.map(x=>x[0]),['/api/autos','/api/autos/88/link-credential']);
    const body=JSON.parse(requests[0][1].body);
    assert(!('lkUser' in body)&&!('link_secret' in body)&&!JSON.stringify(body).includes('测试安全码'));
    assert.deepStrictEqual(body,{type:'link_register',name:'链接抢注',groups:'',btn_text:'注册',button_mode:'script',keywords:'已进入注册状态',success_kw:'注册成功',fail_kw:'',link_mode:1,link_limit:3,link_wait:6,result_timeout:30,retries:0,existing_kw:'已有号',success_reply_enabled:1,success_reply_text:'拿下',success_reply_delay:7,ai_flock_enabled:1,ai_flock_minutes:5,ai_flock_prompt:'注册成功人格',ai_flock_provider_ids:'0123456789abcdef,fedcba9876543210',ai_flock_reaction:'👍',ai_flock_context_messages:15,ai_flock_message_chars:400,ai_flock_skill_chars:8000,ai_flock_max_tokens:600,ai_flock_knowledge_chars:2000,ai_flock_knowledge_on_demand:0});
    assert.deepStrictEqual(JSON.parse(requests[1][1].body),{user:'测试用户',secret:'测试安全码'});
  });
  await test('群链接抢注测试按钮调用测试接口',async()=>{
    ex("selectedAccount='default';accountEpoch++;autos=[{id:88,type:'link_register',name:'链接抢注',enabled:1}];autoTestBusy.clear()");const requests=[];
    app.window.confirm=()=>true;app.api=async(p,o)=>{requests.push([p,o]);return {ok:true,tested:true}};app.loadAutos=async()=>{};
    await ex('testAuto(88)');assert.deepStrictEqual(requests.map(x=>x[0]),['/api/autos/88/test']);assert.strictEqual(ex('autoTestBusy.size'),0);app.window.confirm=()=>false;
  });
  await test('群按钮开注使用实测模板保存触发条件和成功群回复',async()=>{
    const form=formOf('button_register');
    assert(form.includes('brAnnouncement')&&form.includes('brAnnouncementButton'));
    assert(!form.includes('history_first')&&!form.includes('关闭弹窗重试'));
    ex("selectedAccount='default';accountEpoch++;cancelAutoEdit('button_register')");
    assert.strictEqual(q('#brGroupReply').checked,true);assert.strictEqual(q('#brCommand').value,'/start');
    assert.strictEqual(q('#brAnnouncement').value,'定时注册');assert.strictEqual(q('#brButton').value,'创建');
    assert.strictEqual(q('#brReady').value,'注册状态');assert.strictEqual(q('#brSuccess').value,'成功');
    assert.strictEqual(q('#brReplyText').value,'拿下！');assert.strictEqual(q('#brReplyDelay').value,'5');
    q('#brName').value='Bot 公告';q('#brUser').value='tester';q('#brSecret').value='offline-secret';ex("registrationAIProviderSel.br=new Set(['0123456789abcdef'])");q('#brAiFlockReaction').value='🔥';q('#brAiFlockContextMessages').value='1';q('#brAiFlockMessageChars').value='40';q('#brAiFlockSkillChars').value='0';q('#brAiFlockMaxTokens').value='50';
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true,id:99}};app.loadAutos=async()=>{};
    await ex("saveAuto('button_register')");
    assert.strictEqual(requests[0][0],'/api/autos');assert.strictEqual(requests[0][1].type,'button_register');
    assert.strictEqual(requests[0][1].command,'/start');assert.strictEqual(requests[0][1].announcement_button,'点击注册');
    assert.strictEqual(requests[0][1].success_reply_enabled,1);assert.strictEqual(requests[0][1].success_reply_text,'拿下！');
    assert.strictEqual(requests[0][1].ai_flock_provider_ids,'0123456789abcdef');assert.strictEqual(requests[0][1].ai_flock_reaction,'🔥');
    assert.deepStrictEqual([requests[0][1].ai_flock_context_messages,requests[0][1].ai_flock_message_chars,requests[0][1].ai_flock_skill_chars,requests[0][1].ai_flock_max_tokens],[1,40,0,50]);
    assert.strictEqual(requests[0][1].enabled,0);
    assert(!JSON.stringify(requests[0]).includes('offline-secret'));
    assert.strictEqual(requests[1][0],'/api/autos/99/link-credential');
  });
  await test('群按钮开注编辑回填并保存原群回复、延迟和自定义指令',async()=>{
    ex("selectedAccount='default';accountEpoch++;autos=[{id:99,type:'button_register',name:'公告',announcement_kw:'开放注册',announcement_button:'进入',command:'/register',btn_text:'注册',keywords:'注册状态',success_kw:'创建成功',existing_kw:'已有号',enabled:1,link_credential_set:true,success_reply_enabled:1,success_reply_text:'拿下',success_reply_delay:0,ai_flock_context_messages:9,ai_flock_message_chars:222,ai_flock_skill_chars:4567,ai_flock_max_tokens:333}];editAutoItem(99)");
    assert.strictEqual(q('#brCommand').value,'/register');assert.strictEqual(q('#brReplyDelay').value,'0');assert(q('#brGroupReply').checked);
    assert(!q('#brGroupReplyFields').classList.contains('hidden'));assert.strictEqual(q('#brSecret').value,'');assert.deepStrictEqual(['ContextMessages','MessageChars','SkillChars','MaxTokens'].map(s=>q('#brAiFlock'+s).value),['9','222','4567','333']);
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true}};
    await ex("saveAuto('button_register')");assert.strictEqual(requests.length,1);
    assert.strictEqual(requests[0][0],'/api/autos/99');assert.strictEqual(requests[0][1].command,'/register');
    assert.strictEqual(requests[0][1].success_reply_text,'拿下');assert.strictEqual(requests[0][1].success_reply_delay,0);
    assert.deepStrictEqual([requests[0][1].ai_flock_context_messages,requests[0][1].ai_flock_message_chars,requests[0][1].ai_flock_skill_chars,requests[0][1].ai_flock_max_tokens],[9,222,4567,333]);
    assert.strictEqual(requests[0][1].enabled,1);
  });
  await test('兑换码抢注只能选一个群，保存固定Bot和现有接力配置',async()=>{
    const groupInput=html.match(/<input\b[^>]*id="crGroup"[^>]*>/)[0];
    assert(groupInput.includes('type="hidden"'));(function(){const m=html.match(/<input\b[^>]*id="crGroupSearch"[^>]*>/);assert(m&&m[0].includes('oninput'))})();
    assert(html.includes('id="crGroupPicker"'));
    ex("selectedAccount='default';accountEpoch++;cancelAutoEdit('code_register')");
    assert.strictEqual(q('#crGroup').value,'');assert.strictEqual(q('#crMode').value,'1');
    assert.strictEqual(q('#crWait').value,'3');assert.strictEqual(q('#crExisting').value,'无法启用续期功能');
    assert.strictEqual(q('#crGroupReply').checked,false);
    q('#crName').value='兑换码任务';q('#crUser').value='tester';q('#crSecret').value='test-secret';ex("registrationAIProviderSel.cr=new Set(['fedcba9876543210'])");q('#crAiFlockReaction').value='👏';q('#crAiFlockContextMessages').value='50';q('#crAiFlockMessageChars').value='2000';q('#crAiFlockSkillChars').value='200000';q('#crAiFlockMaxTokens').value='8192';
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true,id:100}};app.loadAutos=async()=>{};
    await ex("saveAuto('code_register')");assert.strictEqual(requests.length,0);
    q('#crGroup').value='-100123';q('#crBot').value='@fixed_bot';
    await ex("saveAuto('code_register')");
    assert.strictEqual(requests[0][0],'/api/autos');const body=requests[0][1];
    assert.strictEqual(body.type,'code_register');assert.strictEqual(body.groups,'-100123');assert.strictEqual(body.target,'@fixed_bot');
    assert.strictEqual(body.link_limit,4);assert.strictEqual(body.link_mode,1);assert.strictEqual(body.link_wait,3);
    assert.strictEqual(body.ai_flock_provider_ids,'fedcba9876543210');assert.strictEqual(body.ai_flock_reaction,'👏');
    assert.deepStrictEqual([body.ai_flock_context_messages,body.ai_flock_message_chars,body.ai_flock_skill_chars,body.ai_flock_max_tokens],[50,2000,200000,8192]);
    assert.strictEqual(body.enabled,0);assert(!JSON.stringify(body).includes('test-secret'));
    assert.strictEqual(requests[1][0],'/api/autos/100/link-credential');
  });
  await test('兑换码编辑保留单群Bot和零延迟，不回填安全码',async()=>{
    ex("selectedAccount='default';accountEpoch++;watchedGroups=[{chat_id:'-100456',name:'有效群'}];watchedGroupsLoaded=true;autos=[{id:100,type:'code_register',name:'兑换码',groups:'-100456',target:'@another_bot',btn_text:'注册',keywords:'注册状态',success_kw:'成功',enabled:1,link_credential_set:true,link_mode:0,link_limit:4,link_wait:3,success_reply_enabled:1,success_reply_text:'拿下',success_reply_delay:0}];editAutoItem(100)");
    assert.strictEqual(q('#crGroup').value,'-100456');assert.strictEqual(q('#crBot').value,'@another_bot');
    assert.strictEqual(q('#crSecret').value,'');assert.strictEqual(q('#crReplyDelay').value,'0');
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true}};
    await ex("saveAuto('code_register')");assert.strictEqual(requests.length,1);
    assert.strictEqual(requests[0][0],'/api/autos/100');assert.strictEqual(requests[0][1].groups,'-100456');
    assert.strictEqual(requests[0][1].success_reply_delay,0);assert.strictEqual(requests[0][1].enabled,1);
  });
  await test('白名单抢注只能选一个群，不填用户名安全码也能保存',async()=>{
    const groupInput=html.match(/<input\b[^>]*id="wlGroup"[^>]*>/)[0];
    assert(groupInput.includes('type="hidden"'));(function(){const m=html.match(/<input\b[^>]*id="wlGroupSearch"[^>]*>/);assert(m&&m[0].includes('oninput'))})();
    assert(html.includes('id="wlGroupPicker"'));
    ex("selectedAccount='default';accountEpoch++;cancelAutoEdit('whitelist_register')");
    assert.strictEqual(q('#wlGroup').value,'');assert.strictEqual(q('#wlMode').value,'1');
    assert.strictEqual(q('#wlButton').value,'白名单码');assert.strictEqual(q('#wlReady').value,'白名单激活码');
    assert.strictEqual(q('#wlExisting').value,'需要您先拥有 Emby 账户');assert.strictEqual(q('#wlSuccess').value,'签出的白名单');
    assert.strictEqual(q('#wlWait').value,'3');assert.strictEqual(q('#wlLimit').value,'4');assert.strictEqual(q('#wlTimeout').value,'30');
    assert.strictEqual(ex("maskWhitelistLog('Example Server-Whitelist_AAAA1111')"),'***-Whitelist_****');assert.strictEqual(ex("maskWhitelistLog('普通文本')"),'普通文本');
    q('#wlName').value='白名单任务';ex("registrationAIProviderSel.wl=new Set(['fedcba9876543210'])");q('#wlAiFlockReaction').value='👏';q('#wlAiFlockContextMessages').value='50';q('#wlAiFlockMessageChars').value='2000';q('#wlAiFlockSkillChars').value='200000';q('#wlAiFlockMaxTokens').value='8192';
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true,id:101}};app.loadAutos=async()=>{};
    await ex("saveAuto('whitelist_register')");assert.strictEqual(requests.length,0);assert.strictEqual(q('#toast').textContent,'请选择一个监听群');
    q('#wlGroup').value='-100123';q('#wlBot').value='@fixed_bot';
    await ex("saveAuto('whitelist_register')");
    assert.strictEqual(requests.length,1);assert.strictEqual(requests[0][0],'/api/autos');
    const body=requests[0][1];
    assert.strictEqual(body.type,'whitelist_register');assert.strictEqual(body.groups,'-100123');assert.strictEqual(body.target,'@fixed_bot');
    assert.strictEqual(body.existing_kw,'需要您先拥有 Emby 账户');assert.strictEqual(body.success_kw,'签出的白名单');
    assert.strictEqual(body.link_mode,1);assert.strictEqual(body.link_limit,4);assert.strictEqual(body.link_wait,3);assert.strictEqual(body.result_timeout,30);
    assert.strictEqual(body.ai_flock_provider_ids,'fedcba9876543210');assert.strictEqual(body.ai_flock_reaction,'👏');
    assert.deepStrictEqual([body.ai_flock_context_messages,body.ai_flock_message_chars,body.ai_flock_skill_chars,body.ai_flock_max_tokens],[50,2000,200000,8192]);
    assert(!('link_credential' in body));assert(!JSON.stringify(body).includes('test-secret'));
  });
  await test('白名单编辑回填单群Bot和零延迟，不请求账号接口',async()=>{
    ex("selectedAccount='default';accountEpoch++;watchedGroups=[{chat_id:'-100456',name:'有效群'}];watchedGroupsLoaded=true;autos=[{id:101,type:'whitelist_register',name:'白名单',groups:'-100456',target:'@another_bot',btn_text:'兑换',button_mode:'script',keywords:'白名单激活码',existing_kw:'需要您先拥有 Emby 账户',success_kw:'签出的白名单',enabled:1,link_mode:0,link_limit:2,link_wait:5,success_reply_enabled:1,success_reply_text:'拿下',success_reply_delay:0}];editAutoItem(101)");
    assert.strictEqual(q('#wlGroup').value,'-100456');assert.strictEqual(q('#wlBot').value,'@another_bot');
    assert.strictEqual(q('#wlName').value,'白名单');assert.strictEqual(q('#wlButton').value,'兑换');
    assert.strictEqual(q('#wlExisting').value,'需要您先拥有 Emby 账户');assert.strictEqual(q('#wlSuccess').value,'签出的白名单');
    assert.strictEqual(q('#wlReplyDelay').value,'0');assert(!q('#wlReplyFields').classList.contains('hidden'));
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {ok:true}};
    await ex("saveAuto('whitelist_register')");assert.strictEqual(requests.length,1);
    assert.strictEqual(requests[0][0],'/api/autos/101');assert.strictEqual(requests[0][1].groups,'-100456');
    assert.strictEqual(requests[0][1].success_reply_delay,0);assert.strictEqual(requests[0][1].enabled,1);
    assert(!('link_credential' in requests[0][1]));
  });
  await test('三种注册成功水群限制控件范围一致，重置恢复默认且非法整数不请求',async()=>{
    const specs=[['ContextMessages','15','1','50'],['MessageChars','400','40','2000'],['SkillChars','8000','0','200000'],['MaxTokens','600','50','8192']];
    for(const prefix of ['br','lk','cr','wl'])for(const [suffix,def,min,max] of specs){const input=html.match(new RegExp('<input\\b[^>]*id="'+prefix+'AiFlock'+suffix+'"[^>]*>'))[0];for(const attr of ['value="'+def+'"','min="'+min+'"','max="'+max+'"','step="1"'])assert(input.includes(attr))}
    let sent=0;app.api=async()=>{sent++;return {}};for(const [type,prefix] of [['button_register','br'],['link_register','lk'],['code_register','cr'],['whitelist_register','wl']]){ex("cancelAutoEdit('"+type+"')");q('#'+prefix+'AiFlockContextMessages').value='1.5';await ex("saveAuto('"+type+"')");assert(q('#toast').textContent.includes('整数'));assert.strictEqual(sent,0);ex("cancelAutoEdit('"+type+"')");assert.deepStrictEqual(specs.map(([suffix])=>q('#'+prefix+'AiFlock'+suffix).value),specs.map(x=>x[1]))}
  });
  await test('四个AI水群表情选择器共享真实按钮并支持选择清除编辑重置',async()=>{
    ex('renderAIFlockReactionPickers()');const fields=['waterAiJobReaction','brAiFlockReaction','lkAiFlockReaction','crAiFlockReaction','wlAiFlockReaction'];for(const field of fields){const box=q('#'+field+'Picker');assert.strictEqual(box.children.length,ex('EMOJIS.length'));const first=box.children[0];assert.strictEqual(first.type,'button');assert.strictEqual(first.getAttribute('aria-pressed'),'false');assert(!first.attributes.onclick);ex(`toggleAIFlockReaction('${field}','👍')`);assert.strictEqual(q('#'+field).value,'👍');assert.strictEqual(first.getAttribute('aria-pressed'),'true');ex(`toggleAIFlockReaction('${field}','👍')`);assert.strictEqual(q('#'+field).value,'');assert.strictEqual(first.getAttribute('aria-pressed'),'false');q('#'+field).value='🧠';ex(`syncAIFlockReactionPicker('${field}')`);assert(!box.children.some(button=>button.getAttribute('aria-pressed')==='true'))}
    ex("setRegistrationAIFlock('br','','🔥');waterAIJobs=[{id:301,name:'表情任务',groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'',reaction:'👏'}];openWaterAIJobForm(301)");assert.strictEqual(q('#brAiFlockReaction').value,'🔥');assert(q('#brAiFlockReactionPicker').children.some(button=>button.dataset.reactionEmoji==='🔥'&&button.getAttribute('aria-pressed')==='true'));assert.strictEqual(q('#waterAiJobReaction').value,'👏');assert(q('#waterAiJobReactionPicker').children.some(button=>button.dataset.reactionEmoji==='👏'&&button.getAttribute('aria-pressed')==='true'));
    ex("resetWaterAIJobForm();cancelAutoEdit('button_register');cancelAutoEdit('link_register');cancelAutoEdit('code_register');cancelAutoEdit('whitelist_register')");for(const field of fields)assert.strictEqual(q('#'+field).value,'');assert(html.includes('.ai-flock-emojis button{min-width:44px!important;min-height:44px!important'));assert.strictEqual((html.match(/const EMOJIS=/g)||[]).length,1);for(const id of ['waterAiJobReactionPicker','brAiFlockReactionPicker','lkAiFlockReactionPicker','crAiFlockReactionPicker','wlAiFlockReactionPicker']){const fragment=html.slice(html.indexOf('id="'+id+'"'),html.indexOf('</div>',html.indexOf('id="'+id+'"')));assert(!fragment.includes('onclick='))}
  });
  await test('结构化detail及Pydantic数组提取人话，不输出input或对象',async()=>{
    for(const [detail,want] of [[{message:'当前账号任务不存在',ids:[42],input:'mock-secret'},'当前账号任务不存在'],[[{msg:'Field required',input:'mock-secret',loc:['body','name']}],'请补齐必填项'],[[{msg:'Input should be a valid integer',input:'mock-secret'}],'请填写有效的整数']]){
      app.fetch=async()=>({ok:false,status:422,json:async()=>({detail})});await assert.rejects(()=>realApi('/api/autos/batch'),e=>e.message.includes(want)&&!e.message.includes('mock-secret')&&!e.message.includes('[object Object]'));
    }
  });
  await test('旧账号同ID任务保存不写新账号，已发PUT不关新表单',async()=>{
    ex("selectedAccount='a';accountEpoch++;editAuto={id:42,type:'custom',enabled:1};editAutoAccount=accountContext()");q('#cName').value='任务A';q('#cTarget').value='@dummy';q('#cRetry').value='1';ex("setCustomTrigger('{\"mode\":\"manual\"}');setVisualSteps('[{\"t\":\"wait\",\"ms\":0}]')");let done,request;
    app.api=(p,o)=>{request=[p,o];return new Promise(r=>done=r)};const pending=ex("saveAuto('custom')");assert.strictEqual(request[0],'/api/autos/42');assert.strictEqual(request[1]._account.id,'a');
    ex("selectedAccount='b';accountEpoch++;editAuto={id:42,type:'custom',enabled:0};editAutoAccount=accountContext()");q('#cName').value='任务B';done({ok:true});await pending;assert.strictEqual(q('#cName').value,'任务B');assert.strictEqual(ex('editAuto.enabled'),0);
    ex("editAutoAccount={id:'a',epoch:0}");let sent=0;app.api=async()=>{sent++;return {}};await ex("saveAuto('custom')");assert.strictEqual(sent,0);
  });
  await test('文件读取期间修改导入模式保留最新文件，需重新预览',async()=>{
    ex('cancelConfigImport()');q('#configFile').files=[{name:'latest.json',size:128}];ex('readConfigFile()');const reader=readers.at(-1);q('#configMode').value='replace';ex('invalidateImportPreview()');reader.complete(JSON.stringify(mockConfig('最新配置')));
    assert.strictEqual(ex('configData.automations[0].name'),'最新配置');assert.strictEqual(ex('buildImportRequest().mode'),'replace');assert(!q('#configPreviewBtn').disabled);assert(q('#configApplyBtn').disabled);
  });
  await test('签到窗口时区改变后旧批量预览必须重新确认',async()=>{
    resetBatch();ex("autos=[{id:1,type:'signin'}];selectAllAutos(true)");q('#sTz').value='UTC';let sent=0;app.api=async()=>{sent++;return {updated:[{id:1,name:'窗口任务'}],skipped:[]}};await ex('previewBatch()');assert(q('#batchResult').textContent.includes('时区：UTC'));assert(q('#batchResult').textContent.includes('签到窗口 08:00–12:00'));
    q('#sTz').value='Asia/Shanghai';app.window.confirm=()=>{throw new Error('改变时区不得提交旧预览')};await ex('applyBatch()');assert.strictEqual(sent,1);assert(q('#batchApplyBtn').disabled);
  });
  await test('头像冻结账号查询参数无token，缓存自定义兜底及旧图片隔离',async()=>{
    const avatar=q('avatar-fixture');avatar.querySelector=()=>avatar.children.find(n=>!!n.src)||null;app.avatarFixture=avatar;
    ex("selectedAccount='工作 /a';accountEpoch++;state={logged_in:true,tg:{me:{id:7}}};setAvatar(avatarFixture,'','Alpha')");const first=avatar.children[0];assert.strictEqual(first.src,'/avatar?account_id='+encodeURIComponent('工作 /a'));assert(!first.src.includes('token'));
    ex("setAvatar(avatarFixture,'','Alpha')");assert.strictEqual(avatar.children[0],first);
    ex("setAvatar(avatarFixture,'https://example.invalid/avatar','Beta')");const custom=avatar.children[0];custom.onerror();assert.strictEqual(custom.src,'/avatar?account_id='+encodeURIComponent('工作 /a'));custom.onerror();assert.strictEqual(avatar.children[0].textContent,'B');
    ex("setAvatar(avatarFixture,'https://example.invalid/old','Old')");const old=avatar.children[0];ex("selectedAccount='second';accountEpoch++;setAvatar(avatarFixture,'','New')");const current=avatar.children[0];old.onerror();assert.strictEqual(avatar.children[0],current);assert.strictEqual(current.src,'/avatar?account_id=second');
    assert(html.includes('任务消息或规则文本可能包含你自行填写的敏感内容'));assert(html.includes('请妥善保存备份文件，勿公开分享'));
  });
  // 新增 UI / 图标 / 统一签到时间回归：全部使用 mock，不联网获取 JSON 或图片。
  await test('旧签到图标缺省空串，编辑回填，新建关闭取消全部清空',async()=>{
    ex("selectedAccount='default';accountEpoch++;signinGlobalDirty=false;signinGlobal={enabled:false,start:'00:05',end:'00:41'}");
    app.iconTask={id:42,type:'signin',name:'图标任务',target:'@dummy',command:'/sign',win_start:'08:00',win_end:'12:00',enabled:0};
    ex('autos=[iconTask];editAutoItem(42)');assert.strictEqual(q('#sIconUrl').value,'');
    app.iconTask.icon_url='https://dummy.invalid/icon.png';ex('editAutoItem(42)');assert.strictEqual(q('#sIconUrl').value,app.iconTask.icon_url);
    ex("closeAutoForm('signin');openAutoForm('signin')");assert.strictEqual(q('#sIconUrl').value,'');assert.strictEqual(q('#sIconPreview').children[0].textContent,'?');
  });
  await test('新增与编辑签到JSON独立保存安全图标URL并保持禁用状态',async()=>{
    let requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {}};app.loadAutos=async()=>{};
    q('#sName').value='图标签到';q('#sTarget').value='@dummy';q('#sCmd').value='/sign';await ex("saveAuto('signin')");assert.strictEqual(JSON.parse(requests[0][1].body).icon_url,'');
    app.iconTask.icon_url='https://dummy.invalid/picture.png';ex('autos=[iconTask];editAutoItem(42)');q('#sIconUrl').value='https://dummy.invalid/new.png';await ex("saveAuto('signin')");
    assert.strictEqual(requests[1][0],'/api/autos/42');assert.strictEqual(requests[1][1].method,'PUT');assert.strictEqual(requests[1][1]._account.id,'default');assert.strictEqual(JSON.parse(requests[1][1].body).icon_url,'https://dummy.invalid/new.png');assert.strictEqual(JSON.parse(requests[1][1].body).enabled,0);
  });
  await test('任务卡不再放改图标入口，编辑窗口头部可设置图标',async()=>{
    ex("selectedAccount='default';accountEpoch++;openedAutoIds.clear();accounts=[{id:'default',label:'当前账号'}];iconsLoaded=true;iconItems=[]");
    app.iconCard={id:77,type:'keepalive',name:'群聊保号',target:'@dummy',enabled:1};
    ex("autos=[iconCard];renderAutoList('keepalive')");
    const markup=q('#aListKeep').innerHTML;
    assert(!markup.includes('data-auto-action="icon"'),'任务卡头像不能再是图标编辑按钮，避免误触');
    assert(!markup.includes('>改图标</button>'),'任务操作行不再挤入改图标按钮');
    assert(markup.includes('task-icon-static'),'任务卡头像只负责展示');
    assert(js.includes('installEditTaskIconButtons()'),'页面加载时要把图标入口装进任务编辑窗口');
    assert(js.includes('openEditTaskIcon(type)'),'编辑窗口头部的图标按钮要按任务类型打开图标库');
    ex("editAuto=iconCard;editAutoAccount=accountContext()");
    let requests=[];app.api=async(p,o)=>{requests.push([p,o]);const body=JSON.parse(o.body);return {ok:true,icon_url:body.icon_url}};
    ex("openEditTaskIcon('keepalive')");assert.strictEqual(q('#iconClear').style.display,'');
    await ex("iconPickerApply('https://dummy.invalid/keep.png')");
    assert.strictEqual(requests[0][0],'/api/autos/77/icon');assert.strictEqual(requests[0][1].method,'POST');assert.strictEqual(JSON.parse(requests[0][1].body).icon_url,'https://dummy.invalid/keep.png');assert.strictEqual(ex('autos[0].icon_url'),'https://dummy.invalid/keep.png');
    await ex("saveTaskIcon(77,'')");
    assert.strictEqual(JSON.parse(requests[1][1].body).icon_url,'');assert.strictEqual(ex('autos[0].icon_url'),'');
    ex("editAuto=null;syncEditTaskIconButtons()");
  });
  await test('脚本数据相对URL凭据控制字符及HTML注入图标全部拒绝保存',async()=>{
    let sent=0;app.api=async()=>{sent++;return {}};
    for(const url of ['javascript:alert(1)','data:image/svg+xml,<svg/>','//dummy.invalid/a','/image.png','https://user:pass@dummy.invalid/a','https://dummy.invalid/\nscript','https://dummy.invalid/\" onerror=alert(1)','https://dummy.invalid/<svg>','https://dummy.invalid/\\evil']){
      ex("cancelAutoEdit('signin');openAutoForm('signin')");q('#sName').value='测试';q('#sTarget').value='@dummy';q('#sCmd').value='/sign';q('#sIconUrl').value=url;await ex("saveAuto('signin')");assert.strictEqual(ex('safeHttpUrl('+JSON.stringify(url)+')'),'');
    }
    assert.strictEqual(sent,0);assert.strictEqual(ex("safeHttpUrl(' HTTP://dummy.invalid/a.png ')"),'HTTP://dummy.invalid/a.png');
  });
  await test('图标img只赋安全返回URL，lazy加载且失败用安全首字母兜底',async()=>{
    const name='<img src=x onerror=bad()>';app.iconName=name;app.fixtureIcon=ex("makeTaskIcon(iconName,'https://dummy.invalid/a%22.png')");
    const box=app.fixtureIcon,img=box.children[0];assert.strictEqual(img.src,'https://dummy.invalid/a%22.png');assert.strictEqual(img.loading,'lazy');assert.strictEqual(img.referrerPolicy,'no-referrer');assert.strictEqual(img.alt,name);assert(!img.onclick);
    img.listeners.error();assert.strictEqual(box.children.length,0);assert.strictEqual(box.textContent,'<');
    const bad=ex("makeTaskIcon('Alpha','javascript:alert(1)')");assert.strictEqual(bad.textContent,'A');assert.strictEqual(bad.children.length,0);
  });
  await test('设置入口进入即刷新图标库/工作方式/服务器摘要',async()=>{
    ex("iconLibraries=[];iconLibrariesLoaded=false;updateSettingsHub()");assert.strictEqual(q('#msetIconVal').textContent,'TFEL');
    ex("iconLibraries=[{id:'tfel',name:'TFEL',enabled:true},{id:'off',name:'备用',enabled:false}];iconLibrariesLoaded=true;updateSettingsHub()");assert.strictEqual(q('#msetIconVal').textContent,'TFEL');
    ex("iconLibraries=[{id:'tfel',name:'TFEL',enabled:true},{id:'x',name:'备用',enabled:true}];updateSettingsHub()");assert.strictEqual(q('#msetIconVal').textContent,'TFEL、备用');
    assert(html.includes('/api/ai/ops/summary')&&html.includes('loadOpsSummary();'),'设置页加载工作方式摘要');
    assert(html.includes('loadServerSummary();'),'设置页加载服务器状态摘要');
    assert(html.includes('if(!iconLibrariesLoaded&&!iconLibrariesBusy)loadIconLibraries();'),'设置页只加载图标库配置，不加载图标');
    ex("iconLibraries=[];iconLibrariesLoaded=false;updateSettingsHub()");
  });
  await test('图标选择打开时自动加载已启用图标库，名称URL只通过DOM赋值',async()=>{
    let sent=0;app.api=async()=>{sent++;return {libraries:[{id:'lib1',name:'默认',enabled:true}],icons:[{name:"');bad();//<img>",url:'https://dummy.invalid/a.png',library_id:'lib1'}],errors:[]}};
    ex("cancelAutoEdit('signin');openAutoForm('signin');iconsLoaded=false;iconItems=[];openIconPicker()");await new Promise(r=>setTimeout(r,20));assert.strictEqual(sent,1);
    const choice=q('#iconGrid').children[0];assert.strictEqual(choice.children[1].textContent,"');bad();//<img>");assert(!choice.onclick);
    choice.listeners.click();assert.strictEqual(q('#sIconUrl').value,'https://dummy.invalid/a.png');assert(!q('#iconPicker').classList.contains('show'));assert(q('#af-signin').classList.contains('show'));
  });
  await test('搜索与分页先最多80项，更多累加80，重新搜索重置上限',async()=>{
    app.iconsFixture={libraries:[{id:'l',name:'搜索库',enabled:true}],icons:Array.from({length:191},(_,i)=>({name:'图标 '+i,url:'https://dummy.invalid/'+i+'.png',library_id:'l'})),errors:[]};
    ex('acceptIcons(iconsFixture);openIconPicker()');assert.strictEqual(q('#iconGrid').children.length,80);assert.strictEqual(q('#iconsMore').style.display,'block');ex('moreIcons()');assert.strictEqual(q('#iconGrid').children.length,160);
    q('#iconSearch').value='图标 190';ex('resetIconSearch()');assert.strictEqual(q('#iconGrid').children.length,1);assert.strictEqual(ex('iconsLimit'),80);q('#iconSearch').value='搜索库';ex('resetIconSearch()');assert.strictEqual(q('#iconGrid').children.length,80);
  });
  await test('恶意图标URL禁选并首字母回退，禁用库不出现在选择列表',async()=>{
    app.iconsFixture={libraries:[{id:'off',enabled:false},{id:'on',enabled:true}],icons:[{name:'禁用',url:'https://dummy.invalid/a.png',library_id:'off'},{name:'危险',url:'javascript:alert(1)',library_id:'on'}],errors:[]};ex('acceptIcons(iconsFixture)');q('#iconSearch').value='';ex('resetIconSearch()');
    assert.strictEqual(q('#iconGrid').children.length,1);const b=q('#iconGrid').children[0];assert(b.disabled);assert.strictEqual(b.children[0].textContent,'危');const before=q('#sIconUrl').value;b.listeners.click();assert.strictEqual(q('#sIconUrl').value,before);
  });
  await test('共享库名称URL及错误来源安全文本渲染，不拼进onclick',async()=>{
    const malicious="<img src=x onerror=bad()>');bad();//";app.iconsFixture={libraries:[{id:'bad /id',name:malicious,url:malicious,enabled:true,builtin:false}],icons:[],errors:[{library_id:'bad /id',message:malicious}]};ex('acceptIcons(iconsFixture)');
    const row=q('#iconLibrariesList').children[0];assert(row.children[0].textContent.includes(malicious));assert.strictEqual(row.children[1].textContent,malicious);assert(q('#iconLibraryErrors').textContent.includes(malicious+'：'+malicious));assert.strictEqual(q('#iconPickerErrors').textContent,q('#iconLibraryErrors').textContent);
    for(const b of row.children[2].children)assert(!b.onclick);
  });
  await test('共享图标库标题有统一SVG，整机迁移上传先预览后才能恢复',async()=>{
    const iconCard=html.slice(html.indexOf('>共享图标库<')-200,html.indexOf('>共享图标库<')+100);assert(iconCard.includes('<svg viewBox="0 0 24 24">'));
    for(const id of ['migrationCard','migrationPanelPassword','migrationBackupPassword','migrationBackupPasswordConfirm','migrationExport','migrationFile','migrationPreview','migrationApply','migrationResult'])assert(html.includes('id="'+id+'"'));
    q('#migrationPanelPassword').value='panel-password';q('#migrationBackupPassword').value='backup-password';q('#migrationFile').files=[{size:1024,name:'backup.tgp'}];let request;
    app.fetch=async(p,o)=>{request=[p,o];return {ok:true,status:200,json:async()=>({ok:true,preview:{id:'a'.repeat(32),accounts:2,files:5,bytes:2048,source_version:'1.16.1'}})}};
    await ex('previewMachineBackup()');assert.strictEqual(request[0],'/api/migration/import');assert.strictEqual(request[1].method,'PUT');assert.strictEqual(request[1].body.name,'backup.tgp');assert(!q('#migrationApply').disabled);assert(q('#migrationResult').textContent.includes('2 个账号'));
    const holds=[];app.holdConfirm=opts=>{holds.push(opts);return true};let applied=0;app.api=async()=>{applied++;return {}};await ex('applyMachineBackup()');assert.strictEqual(applied,0);assert.strictEqual(holds.length,1);assert(holds[0].title.includes('覆盖现机数据')&&holds[0].label.includes('长按'));
  });
  await test('共享图标库新增参数持久化，仅名称URL启用字段且安全库URL校验',async()=>{
    let requests=[];app.api=async(p,o)=>{requests.push([p,o]);return p==='/api/icon-libraries'&&!o?{libraries:[{id:'external',name:'共享',url:'https://dummy.invalid/icons.json',enabled:true,builtin:false}]}:{ok:true,library:{id:'external'}}};
    q('#iconLibraryName').value=' ';q('#iconLibraryUrl').value='https://dummy.invalid/icons.json';await ex('addIconLibrary()');assert.strictEqual(requests[0][0],'/api/icon-libraries');assert.strictEqual(requests[0][1].method,'POST');assert.deepStrictEqual(JSON.parse(requests[0][1].body),{name:'',url:'https://dummy.invalid/icons.json',enabled:true});assert.strictEqual(requests[1][0],'/api/icon-libraries');assert.strictEqual(ex('iconsLoaded'),false);
    q('#iconLibraryUrl').value='javascript:alert(1)';await ex('addIconLibrary()');assert.strictEqual(requests.length,2);
  });
  await test('共享图标库PUT启停和可选名称、DELETE编码ID，内置库不能删',async()=>{
    let requests=[];app.api=async(p,o)=>{requests.push([p,o]);return !o?{libraries:[{id:'external /id',enabled:true,builtin:false},{id:'builtin',name:'TFEL',enabled:true,builtin:true}]}:{ok:true}};
    await ex("updateIconLibrary('external /id',{enabled:false,name:'新名称',unsafe:'ignored'})");assert.strictEqual(requests[0][0],'/api/icon-libraries/external%20%2Fid');assert.strictEqual(requests[0][1].method,'PUT');assert.deepStrictEqual(JSON.parse(requests[0][1].body),{enabled:false,name:'新名称'});
    const before=requests.length;await ex("deleteIconLibrary('builtin')");assert.strictEqual(requests.length,before);const builtin=q('#iconLibrariesList').children[1];assert.strictEqual(builtin.children[2].children.length,2);
    ex("__setPc(true)");await ex("deleteIconLibrary('external /id')");assert.strictEqual(requests[before][1].method,'DELETE');assert.strictEqual(requests[before][0],'/api/icon-libraries/external%20%2Fid');assert(!('body' in requests[before][1]));
  });
  await test('图标刷新可按id或全部，返回错误保留来源，失败按钮恢复',async()=>{
    let requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {libraries:[{id:'l',name:'失败来源',enabled:true}],icons:[],errors:[{library_id:'l',message:'<script>timeout</script>'}]}};
    await ex("refreshIcons('l')");assert.strictEqual(requests[0][0],'/api/icons/refresh');assert.strictEqual(requests[0][1].method,'POST');assert.deepStrictEqual(JSON.parse(requests[0][1].body),{id:'l'});assert(q('#iconLibraryErrors').textContent.includes('失败来源：<script>timeout</script>'));
    await ex('refreshIcons()');assert.deepStrictEqual(JSON.parse(requests[1][1].body),{});
    app.api=async()=>{throw new Error('<img>mock failure')};await ex('loadIconLibraries()');assert(q('#iconLibrariesResult').textContent.includes('<img>mock failure'));assert(!q('#iconLibrariesLoad').disabled);await ex('loadIcons()');assert(q('#iconPickerStatus').textContent.includes('<img>mock failure'));assert(!q('#iconsLoad').disabled);
  });
  await test('共享图标接口不带账号头，JSON仅显式按钮加载且无五秒图标轮询',async()=>{
    let requests=[];app.fetch=async(p,o)=>{requests.push([p,o]);return {ok:true,status:200,json:async()=>({})}};
    for(const path of ['/api/icons','/api/icon-libraries','/api/icon-libraries/a','/api/icons/refresh'])await realApi(path);assert(requests.every(r=>!r[1].headers['X-Account-ID']));
    const intervals=js.match(/setInterval\([\s\S]*?\);/g)||[];assert(intervals.every(s=>!/(loadIcons|loadIconLibraries|refreshIcons)/.test(s)));assert(html.includes('https://icon.ouo.xwx.me/TFEL-Emby.json'));
  });
  await test('统一签到默认禁用00:05–00:41且字段收起，旧设置缺失兼容',async()=>{
    ex('signinGlobalDirty=false;acceptSigninGlobalSettings({})');assert.strictEqual(ex('signinGlobal.enabled'),false);assert.strictEqual(q('#signinGlobalStart').value,'00:05');assert.strictEqual(q('#signinGlobalEnd').value,'00:41');assert(!q('#signinGlobalEnabled').checked);
    assert(/id="signinGlobalFields" class="hidden"/.test(html));assert(html.includes('所有跟随统一的任务及失败重试轮完成后只推送一条汇总'));assert(html.includes('独立任务完全排除在统一窗口和统一汇总之外'));const button=q('global-toggle');app.globalButton=button;ex('toggleSigninGlobalFields(globalButton)');assert.strictEqual(button.getAttribute('aria-expanded'),'true');ex('toggleSigninGlobalFields(globalButton)');assert.strictEqual(button.getAttribute('aria-expanded'),'false');
  });
  await test('统一设置独立POST只保存三个keys，不连带AI或其他设置',async()=>{
    ex("selectedAccount='default';accountEpoch++;signinGlobalDirty=true;signinGlobalBusy=false");q('#signinGlobalEnabled').checked=true;q('#signinGlobalStart').value='00:05';q('#signinGlobalEnd').value='00:41';q('#aiProviderKey').value='mock-unsaved-key';q('#aiProviderBase').value='mock-unsaved-base';let requests=[];
    app.api=async(p,o)=>{requests.push([p,o]);return {ok:true}};app.loadAutos=async()=>{};await ex('saveSigninGlobal()');assert.strictEqual(requests.length,1);assert.strictEqual(requests[0][0],'/api/settings');assert.strictEqual(requests[0][1].method,'POST');assert.deepStrictEqual(JSON.parse(requests[0][1].body),{signin_global_enabled:'1',signin_global_start:'00:05',signin_global_end:'00:41',signin_global_second_enabled:'0',signin_global_second_start:'12:00',signin_global_second_end:'12:30',signin_global_window_mode:'all',signin_global_skip_enabled:'0',signin_global_skip_min_days:'7',signin_global_skip_max_days:'11'});assert.strictEqual(q('#aiProviderKey').value,'mock-unsaved-key');assert.strictEqual(q('#aiProviderBase').value,'mock-unsaved-base');assert.strictEqual(ex('signinGlobal.enabled'),true);assert(!q('#signinGlobalSave').disabled);
  });
  await test('统一设置修改及远端变更均清旧批量预览且提示单任务暂不生效',async()=>{
    ex('batchPreview={old:true};batchSeq=100;markSigninGlobalDirty()');assert.strictEqual(ex('batchPreview'),null);assert(q('#batchApplyBtn').disabled);assert.strictEqual(ex('batchSeq'),101);
    ex("batchPreview={old:true};signinGlobalDirty=false;acceptSigninGlobalSettings({signin_global_enabled:'1',signin_global_start:'01:00',signin_global_end:'01:30'})");assert.strictEqual(ex('batchPreview'),null);assert(ex("describeBatchPatch({win_start:'08:00',win_end:'12:00'})").includes('此修改暂不生效'));
  });
  await test('统一时间启用禁用切换保留原任务窗口，摘要使用有效时间与兼容缺字段',async()=>{
    app.iconTask.win_start='08:00';app.iconTask.win_end='12:00';ex('autos=[iconTask];editAutoItem(42)');assert(q('#sWinStart').disabled&&q('#sWinEnd').disabled);assert.strictEqual(q('#sWinStart').value,'08:00');assert.strictEqual(q('#sWinEnd').value,'12:00');assert(q('#sWindowHint').textContent.includes('第一时间段跟随统一'));
    assert(ex('autoDesc(iconTask)').includes('跟随统一 01:00–01:30'));app.windowTask={...app.iconTask,uses_global_window:true,effective_win_start:'02:00',effective_win_end:'02:10'};assert.strictEqual(ex('autoWindow(windowTask)'),'跟随统一 02:00–02:10');
    ex("signinGlobalDirty=false;acceptSigninGlobalSettings({signin_global_enabled:'0'});syncSigninWindow()");assert(!q('#sWinStart').disabled);assert.strictEqual(q('#sWinStart').value,'08:00');assert(ex('autoWindow(iconTask)').includes('单任务窗口 08:00–12:00'));
  });
  await test('统一时间支持第二时间段并随保存提交',async()=>{
    ex("signinGlobalDirty=false;acceptSigninGlobalSettings({signin_global_enabled:'1',signin_global_start:'00:05',signin_global_end:'00:41',signin_global_second_enabled:'1',signin_global_second_start:'12:00',signin_global_second_end:'12:30'})");
    assert(q('#signinGlobalSecondEnabled').checked);assert(!q('#signinGlobalSecondWindow').classList.contains('hidden'));
    assert(q('#signinGlobalSummary').textContent.includes('第二段 12:00–12:30'));
    let saved;app.api=async(p,o)=>{if(o&&o.method==='POST'&&p==='/api/settings')saved=JSON.parse(o.body);return {ok:true}};app.loadAutos=async()=>{};
    q('#signinGlobalSecondEnabled').checked=true;q('#signinGlobalSecondStart').value='12:05';q('#signinGlobalSecondEnd').value='12:35';ex('signinGlobalBusy=false');await ex('saveSigninGlobal()');
    assert.strictEqual(saved.signin_global_second_enabled,'1');assert.strictEqual(saved.signin_global_second_start,'12:05');assert.strictEqual(saved.signin_global_second_end,'12:35');
    q('#signinGlobalSecondEnabled').checked=false;assert(true);
    ex("signinGlobalDirty=false;acceptSigninGlobalSettings({signin_global_enabled:'0',signin_global_second_enabled:'0'})");
  });
  await test('签到第二时间段可叠加统一时间，独立开关可永久排除统一窗口',async()=>{
    ex("signinGlobal={enabled:true,start:'00:09',end:'00:28'};editAuto=null;cancelAutoEdit('signin')");q('#sName').value='AskAsh';q('#sTarget').value='@ask';q('#sCmd').value='/start';q('#sSecondEnabled').checked=true;q('#sSecondStart').value='12:09';q('#sSecondEnd').value='12:28';ex('syncSigninTaskWindows()');assert(q('#sWinStart').disabled);assert(!q('#sSecondWindow').classList.contains('hidden'));assert(q('#sWindowHint').textContent.includes('00:09–00:28')&&q('#sWindowHint').textContent.includes('12:09–12:28'));
    let body;app.api=async(_p,o)=>{body=JSON.parse(o.body);return {ok:true,id:91}};app.loadAutos=async()=>{};await ex("saveAuto('signin')");assert.strictEqual(body.signin_independent,0);assert.strictEqual(body.signin_second_enabled,1);assert.strictEqual(body.signin_second_start,'12:09');assert.strictEqual(body.signin_second_end,'12:28');
    ex("autos=[{id:91,type:'signin',name:'AskAsh',target:'@ask',command:'/start',win_start:'08:00',win_end:'12:00',signin_independent:1,signin_second_enabled:1,signin_second_start:'13:00',signin_second_end:'13:30',uses_global_window:false,effective_windows:[['08:00','12:00'],['13:00','13:30']],signin_done_slots:1,signin_total_slots:2,enabled:1}];editAutoItem(91)");assert(q('#sIndependent').checked);assert(!q('#sWinStart').disabled);assert(ex('autoWindow(autos[0])').includes('独立任务窗口 08:00–12:00 + 13:00–13:30'));assert(ex('autoDesc(autos[0])').includes('今日 1/2 次'));ex("signinGlobal={enabled:false,start:'00:05',end:'00:41'};cancelAutoEdit('signin')");
  });
  await test('统一执行规则三种模式可保存并回显，未知值回退全部执行',async()=>{
    ex("signinGlobalDirty=false;acceptSigninGlobalSettings({signin_global_enabled:'1',signin_global_start:'00:05',signin_global_end:'00:41',signin_global_second_enabled:'1',signin_global_second_start:'12:00',signin_global_second_end:'12:30',signin_global_window_mode:'random'})");
    assert.strictEqual(q('#signinGlobalWindowMode').value,'random');assert(q('#signinGlobalSummary').textContent.includes('随机选一个时间段执行一次'));assert(q('#signinGlobalModeHint').textContent.includes('全部有效时间段'));
    let saved;app.api=async(p,o)=>{if(o&&o.method==='POST'&&p==='/api/settings')saved=JSON.parse(o.body);return {ok:true}};app.loadAutos=async()=>{};
    q('#signinGlobalWindowMode').value='task';ex('signinGlobalBusy=false');await ex('saveSigninGlobal()');assert.strictEqual(saved.signin_global_window_mode,'task');assert.strictEqual(ex('signinGlobal.mode'),'task');assert(q('#signinGlobalModeHint').textContent.includes('跟随单任务'));
    ex("signinGlobalDirty=false;acceptSigninGlobalSettings({signin_global_enabled:'1',signin_global_start:'00:05',signin_global_end:'00:41',signin_global_window_mode:'bad'})");assert.strictEqual(q('#signinGlobalWindowMode').value,'all');assert(q('#signinGlobalSummary').textContent.includes('每个时间段各执行一次'));
  });
  await test('单任务默认随机一次，已有全部执行任务保持原设置',async()=>{
    ex("editAuto=null;cancelAutoEdit('signin')");assert.strictEqual(q('#sWindowMode').value,'random','cancelAutoEdit 默认');
    ex("autos=[{id:42,type:'signin',name:'旧任务',target:'@dummy',command:'/sign',win_start:'08:00',win_end:'12:00',signin_window_mode:'all',enabled:0}];editAutoItem(42)");assert.strictEqual(q('#sWindowMode').value,'all','已有 all 任务');
    ex("autos=[{id:43,type:'signin',name:'旧任务无字段',target:'@dummy',command:'/sign',win_start:'08:00',win_end:'12:00',enabled:0}];editAutoItem(43)");assert.strictEqual(q('#sWindowMode').value,'random','缺省回填 random');
    ex("cancelAutoEdit('signin')");
  });
  await test('统一随机规则覆盖单任务全部执行并在表单提示当前规则',async()=>{
    ex("signinGlobal={enabled:true,start:'00:05',end:'00:41',secondEnabled:true,secondStart:'12:00',secondEnd:'12:30',mode:'random'};editAuto=null;cancelAutoEdit('signin')");
    q('#sSecondEnabled').checked=true;q('#sSecondStart').value='12:09';q('#sSecondEnd').value='12:28';ex('syncSigninTaskWindows()');
    assert(q('#sWindowHint').textContent.includes('每日随机选一个'));assert(q('#sWindowHint').textContent.includes('当前统一规则：随机选一个时间段执行一次'));
    assert(ex("autoWindow({type:'signin',uses_global_window:true,effective_win_start:'00:05',effective_win_end:'00:41',effective_windows:[['00:05','00:41']],effective_window_mode:'random',signin_window_count:2})").includes('每日随机一个'));
    ex("signinGlobal={enabled:false,start:'00:05',end:'00:41',secondEnabled:false,secondStart:'12:00',secondEnd:'12:30',mode:'all'};cancelAutoEdit('signin')");
  });
  await test('统一时间非法HH:MM不请求，保存失败恢复按钮且不强制run或停任务',async()=>{
    let sent=0;app.api=async()=>{sent++;throw new Error('<script>mock save failure')};q('#signinGlobalStart').value='24:00';await ex('saveSigninGlobal()');assert.strictEqual(sent,0);
    q('#signinGlobalStart').value='00:05';q('#signinGlobalEnd').value='00:41';await ex('saveSigninGlobal()');assert.strictEqual(sent,1);assert(!q('#signinGlobalSave').disabled);assert(q('#signinGlobalResult').textContent.includes('<script>mock save failure'));
    const save=slice('async function saveSigninGlobal(){','function followsGlobalWindow');assert(!/\/run|\/toggle|\/api\/tg|\/api\/ai/.test(save));
  });
  await test('BOT签到搜索框位于批量操作下方并过滤任务字段',async()=>{
    const searchPos=html.indexOf('id="signinSearchWrap"'),batchPos=html.indexOf('id="batchOpsCard"'),listPos=html.indexOf('id="aListSign"');
    assert(searchPos>batchPos&&searchPos<listPos,'BOT签到搜索框要放在批量操作下方、任务列表上方');
    ex("autos=[{id:1,type:'signin',name:'纸片人签到',target:'@paper_bot',command:'/start',btn_kw:'签到',success_kw:'完成'},{id:2,type:'signin',name:'404签到',target:'@four_bot',command:'/go',btn_kw:'签到',success_kw:'成功'}];renderAutoList('signin')");
    let markup=q('#aListSign').innerHTML;assert(markup.includes('纸片人签到')&&markup.includes('404签到'));
    ex("onSigninSearch('paper')");
    markup=q('#aListSign').innerHTML;assert(markup.includes('纸片人签到')&&!markup.includes('404签到'));
    ex("onSigninSearch('成功')");
    markup=q('#aListSign').innerHTML;assert(markup.includes('404签到')&&!markup.includes('纸片人签到'));
    ex("onSigninSearch('不存在')");
    markup=q('#aListSign').innerHTML;assert(!markup.includes('纸片人签到')&&!markup.includes('404签到'));
    assert(q('#aEmptySign').textContent.includes('没有匹配'));
    q('#signinSearch').value='不存在';ex("resetAccountCaches()");
    assert.strictEqual(ex('signinQuery'),'');assert.strictEqual(q('#signinSearch').value,'');
  });
  await test('任务卡片默认收起，紧凑头部含选择图标名称状态执行箭头，底部保留管理',async()=>{
    ex("selectedAccount='default';accountEpoch++;openedAutoIds.clear();accounts=[{id:'default',label:'当前账号'}]");app.cardTask={id:7,type:'signin',name:'签到卡片',target:'@dummy',command:'/sign',win_start:'08:00',win_end:'12:00',enabled:1,last_result:{ts:1,ok:true,reply:'完成',detail:'测试详情'}};ex('autos=[cardTask];renderAutoList(\'signin\')');
    const markup=q('#aListSign').innerHTML;for(const token of ['data-auto-action="select"','data-task-icon="7"','签到卡片','已启用','data-auto-action="run"','data-auto-action="expand"','aria-expanded="false"','data-auto-action="toggle"','data-auto-action="edit"','data-auto-action="duplicate"','data-auto-action="delete"'])assert(markup.includes(token));
    assert(!markup.includes('auto-details'));assert(!markup.includes('测试详情'));assert(!markup.includes('命令后'));assert(!markup.includes('onclick='));assert.strictEqual(ex('openedAutoIds.size'),0);
  });
  await test('自定义任务卡摘要显示触发模式和准确步骤数',async()=>{
    for(const [mode,label] of [['manual','手动触发'],['schedule','定时触发'],['group','监听群触发']]){
      app.summaryTask={type:'custom',target:'@dummy',custom_trigger:JSON.stringify(mode==='schedule'?{mode,at:'2026-12-03T09:08:07'}:mode==='group'?{mode,groups:[],sender:'any',logic:'any',text:'注册',text_regex:false,button:'',button_regex:false,cooldown:0}:{mode}),custom_steps:JSON.stringify([{t:'wait',ms:0},{t:'send',to:'target',text:'/start',reply:false}]),chain_retry:1};
      const summary=ex('autoDesc(summaryTask)');assert(summary.includes(label));assert(summary.includes('2 步'));
      assert.strictEqual(ex('autoCanRun(summaryTask)'),mode==='manual');
    }
  });
  await test('展开显示原配置当前账号有效窗口上次执行结果，错误回复详情全部转义',async()=>{
    const attack='<img src=x onerror=bad()>';app.cardTask.last_result={ts:1710000000,ok:0,reply:attack,detail:{error:attack}};ex('toggleAutoExpanded(7)');const markup=q('#aListSign').innerHTML;
    for(const token of ['aria-expanded="true"','命令后','归属当前账号：当前账号（default）','有效窗口：单任务窗口 08:00–12:00','上次执行：','失败','实际回复：','错误：','原始详情（排错用）','&lt;img'])assert(markup.includes(token));assert(!markup.includes('<img src=x'));ex('toggleAutoExpanded(7)');assert(!q('#aListSign').innerHTML.includes('auto-details'));
  });
  await test('缺上次结果有效窗口与全局标记的旧任务兼容，成功0/1与字符串安全',async()=>{
    app.cardTask.last_result=null;ex('toggleAutoExpanded(7)');assert(q('#aListSign').innerHTML.includes('上次执行结果：暂无记录'));
    for(const ok of [true,1,'1']){app.cardTask.last_result={ts:'<script>time</script>',ok,reply:'done',detail:null};ex("renderAutoList('signin')");assert(q('#aListSign').innerHTML.includes('成功'));assert(q('#aListSign').innerHTML.includes('&lt;script&gt;time'));assert(!q('#aListSign').innerHTML.includes('<script>time'))}
    ex('autos=[{...cardTask,id:"<img>"}];renderAutoList(\'signin\')');assert(!q('#aListSign').innerHTML.includes('auto-card'));
  });
  await test('同账号列表刷新保留打开任务，删除后清理，不跨账号复用taskID',async()=>{
    ex(slice('async function loadAutos(){','function renderAutoList(type){'));app.api=async()=>({autos:[app.cardTask,{id:8,type:'custom',name:'第二任务',target:'@dummy',custom_steps:'[]'}]});ex('openedAutoIds=new Set([7,8,999])');await ex('loadAutos()');assert.deepStrictEqual(copy(ex('[...openedAutoIds]')),[7,8]);assert(q('#aListSign').innerHTML.includes('aria-expanded="true"'));
    app.api=async()=>({autos:[{...app.cardTask,id:9}]});await ex('loadAutos()');assert.strictEqual(ex('openedAutoIds.size'),0);assert(q('#aListSign').innerHTML.includes('aria-expanded="false"'));
    ex('openedAutoIds.add(9)');app.loadAutos=async()=>{};ex("switchAccount('other-account')");assert.strictEqual(ex('openedAutoIds.size'),0);assert.strictEqual(ex('autos.length'),0);ex('autos=[{...cardTask,id:9}];renderAutoList(\'signin\')');assert(!q('#aListSign').innerHTML.includes('auto-details'));
  });
  await test('旧任务DOM事件冻结账号，A到B同taskID不能编辑执行或删除B',async()=>{
    ex("selectedAccount='a';accountEpoch++;autos=[cardTask];renderAutoList('signin')");const oldHandler=q('#aListSign').onclick;app.loadAutos=async()=>{};ex("switchAccount('b');autos=[{...cardTask,name:'账号B任务'}];renderAutoList('signin')");
    let sent=0;app.api=async()=>{sent++;return {}};for(const action of ['edit','run','toggle','delete','duplicate','select','expand'])oldHandler({target:{closest:()=>({dataset:{autoAction:action,autoId:'7'},checked:true})}});
    assert.strictEqual(ex('editAuto'),null);assert.strictEqual(ex('openedAutoIds.size'),0);assert.strictEqual(ex('selectedAutoIds.size'),0);assert.strictEqual(sent,0);
    q('#aListSign').onclick({target:{closest:()=>({dataset:{autoAction:'edit',autoId:'7'}})}});assert.strictEqual(q('#sName').value,'账号B任务');assert.strictEqual(ex('editAutoAccount.id'),'b');
  });
  await test('图标选择换账号清弹窗，旧选择闭包不能改同ID新任务表单',async()=>{
    app.iconsFixture={libraries:[{id:'l',enabled:true}],icons:[{name:'icon',url:'https://dummy.invalid/old.png',library_id:'l'}],errors:[]};ex('acceptIcons(iconsFixture);openIconPicker()');q('#iconSearch').value='';ex('resetIconSearch()');const old=q('#iconGrid').children[0];
    ex("switchAccount('c');autos=[cardTask];editAutoItem(7)");q('#sIconUrl').value='https://dummy.invalid/current.png';old.listeners.click();assert.strictEqual(q('#sIconUrl').value,'https://dummy.invalid/current.png');assert(!q('#iconPicker').classList.contains('show'));assert.strictEqual(ex('iconPickerAccount'),null);
  });
  await test('记忆页展示学习过滤统计',async()=>{
    const summary=String(ex("learningFilterSummary({total:42,kept:30,dropped:{过于简短:8,纯语气词:4},would_drop:5})"));
    assert(summary.includes('共 42 条'));assert(summary.includes('丢弃 12'));assert(summary.includes('低信息量标记 5'));
    assert(String(ex("learningFilterSummary(null)")).includes('尚未采集'));
    assert(html.includes("learningFilterSummary(data.filter)"));
    assert(html.includes('loadLearningFilter()'));
    assert(html.includes('/api/ai/flock/learning-filter'));
    assert(html.includes('memoryPinned'));
    assert(html.includes('已固定'));
    assert(html.includes('未固定'));
    assert(html.includes('pinned_count'));
    assert(html.includes('把这段记忆钉住'));
    assert(html.includes('peopleNormalEnabled'));
    assert(html.includes('peopleWhiteEnabled'));
    assert(html.includes('peopleHistoryEnabled'));
    assert(html.includes('近到远翻群历史'));
    assert(html.includes('waterAiPeopleRefHint'));
    assert(html.includes('peopleHistoryStart'));
    assert(html.includes('消息记忆'));
    assert(html.includes('id="peopleProfileCard"'));
    assert(html.includes('id="peopleMemoryCard"'));
    assert(html.includes("loadGithubToken();loadPeople()"));
    assert(html.includes('peopleStatusBox'));
    assert(html.includes('renderPeopleStatus'));
    assert(html.includes('已有画像 '));
    assert(html.includes('friendsUploadEnabled'));
    assert(html.includes('/api/ai/flock/friends/upload'));
    assert(html.includes('renderFriendsUpload'));
    assert(html.includes('friends.md 引用预算'));
    assert(html.includes('重建 friends.md'));
    assert(html.includes('peopleOpenIds'));
    assert(html.includes('renderPeopleList'));
    assert(html.includes('memory-preview'));
    assert(html.includes('peopleProviders'));
    assert(html.includes("provider_ids:[...peopleProviderSel]"));
    assert(html.includes('三份文件引用无上限'));
    assert(/id="flockLearningCard"/.test(html)&&/id="peopleMemoryCard"/.test(html));
    assert(html.includes('peopleGroups'));
    assert(html.includes('画像监控群'));
    assert(html.includes('grp-search'));
    assert(html.includes('本地 OCR 未命中，已回退 AI'));
    assert(html.includes('const ocrLines='));
    assert(html.includes('/api/game-logs'));
    assert(html.includes('loadGameLogs'));
    assert(html.includes('今日 成功 '));
    assert(html.includes('等 1–3 人答对后再跟'));
    assert(html.includes('gWaitTimeout'));
    assert(html.includes('id="crGroupSearch"'));
    assert(html.includes('没有匹配的群'));
    assert(html.includes('id="crGroupPicker"'));
    assert(html.includes('pickCodeGroup('));
    assert(html.includes(`data-k="game"`));
    assert(html.includes('loadGameLogsPage'));
    assert(html.includes('openedGameIds'));
    assert(html.includes('gameLastResult'));
    assert(html.includes('id="ghToken"'));
    assert(html.includes('/api/github-token'));
    assert(html.includes('最近执行：'));
    assert(html.includes('setGroupFilter('));
    assert(!html.includes("$('#waterAiJobName').focus()"));
    assert(html.includes('datetime-local'));
    assert(html.includes('人物画像命中'));
    assert(html.includes("/api/ai/flock/people"));
    assert(html.includes('loadPeople()'));
    assert(html.includes('记录白名单'));
    assert(html.includes('人物画像'));
    assert(html.includes('备注：这是谁'));
    assert(html.includes('savePerson('));
    assert(html.includes('peopleAutoDistill'));
    assert(html.includes('每攒够 10 条'));
  });
  await test('AI 水群星星形象在总览与水群共用一套状态',async()=>{
    assert(html.includes('id="overviewBotAvatar"')&&html.includes('id="waterBotAvatar"'));
    assert(html.includes('id="overviewBotCanvas"')&&html.includes('id="waterBotCanvas"'));
    assert.strictEqual((html.match(/data-ai-bot data-state="sleeping"/g)||[]).length,2);
    assert(js.includes("const AI_BOT_LABELS=Object.freeze({default:'待命',working:'工作中',sleeping:'休眠'})"));
    assert(js.includes("api('/api/ai/flock/avatar'"));
    assert(js.includes("document.querySelectorAll('[data-ai-bot]')")&&js.includes('view.root.update({...view.options,state})'));
    assert(html.includes('<script data-bot-avatar-engine>')&&html.includes('window.__LeiBoxBotAvatar='));
    assert(html.includes('class="water-ai-active flock-memory-row"')&&html.includes('.flock-memory-row{display:flex'));
    assert(js.includes('mountAiBotAvatars();refreshAiBotState();'));
  });
  await test('旧水群频率超出上限时回填到边界并标明具体字段',async()=>{
    app.legacyFreqJob={id:90,name:'旧频率任务',enabled:1,groups:'-1001',start_time:'09:00',end_time:'22:00',prompt:'旧人格',provider_ids:'',reaction:'',gap_min:1,gap_max:60,active_minutes:60,budget_messages:0};
    ex("selectedAccount='legacy-freq';accountEpoch++;watchedGroups=[{chat_id:'-1001',name:'群'}];waterAIJobs=[legacyFreqJob];openWaterAIJobForm(90)");
    assert.strictEqual(q('#waterAiJobGapMax').value,'30');
    assert.strictEqual(q('#waterAiJobActiveMinutes').value,'30');
    assert(!q('#waterAiFrequencyNotice').classList.contains('hidden'));
    assert(q('#waterAiFrequencyNotice').textContent.includes('60→30'));
    q('#waterAiJobGapMax').value='60';q('#waterAiJobActiveMinutes').value='30';q('#waterAiJobName').value='旧频率任务';ex("waterAIJobGroupSel=new Set(['-1001'])");
    const requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {ok:true}};
    await ex('saveWaterAIJob()');
    assert.strictEqual(requests.length,0);
    assert(q('#toast').textContent.includes('兜底最多分钟须为 1–30 的整数'));
    assert.strictEqual(q('#waterAiJobGapMax').getAttribute('aria-invalid'),'true');
    ex('resetWaterAIJobForm()');
  });
  await test('总览驾驶舱渲染今日执行、接下来任务和系统状态',async()=>{
    ex("selectedAccount='dash-a';accountEpoch++");
    const dashboardMock={today:{success:12,failed:2,pending:1,total:15,success_rate:85.7,running:1,queued:0,prev:{success:7,failed:3,total:10,success_rate:70},last_failure:{task_id:7,name:'主号签到',ts:1795902000,error:'按钮未找到',category:'button',category_label:'按钮不匹配'}},upcoming:[{id:1,name:'主号签到',type:'signin',type_label:'签到',target:'@SignBot',next_run_at:1795905600,running:false,queued:false},{id:2,name:'群聊保号',type:'keepalive',type_label:'群聊保号',target:'Emby 群',next_run_at:1795912800,running:false,queued:false},{id:3,name:'Emby 小号',type:'emby',type_label:'观看保号',target:'',next_run_at:1795916400,running:false,queued:true}],health:{open:2,failed_events:5,days:7,categories:[{key:'button',label:'按钮不匹配',count:1},{key:'timeout',label:'等待超时',count:1}],issues:[{id:7,name:'主号签到',type:'signin',type_label:'签到',status:'failed',running:false,queued:false,retry_count:2,retry_limit:3,last_attempt:1795902000,last_failure_ts:1795902000,fail_count:4,error:'按钮未找到',category:'button',category_label:'按钮不匹配',hint:'核对按钮匹配',can_retry:true,can_confirm:true,history:[{ts:1795902000,error:'按钮未找到',category:'button',category_label:'按钮不匹配'},{ts:1795898400,error:'等待超时',category:'timeout',category_label:'等待超时'}]},{id:8,name:'晚间红包',type:'redpacket',type_label:'红包',status:'unconfirmed',running:false,queued:false,retry_count:1,retry_limit:2,last_attempt:1795901800,last_failure_ts:1795901800,fail_count:1,error:'等待超时',category:'timeout',category_label:'等待超时',hint:'检查机器人',can_retry:true,can_confirm:false}]},ai:{used:900,limit:1000,warning:true,paused:false},session:{logged_in:true,phase:'ready',error:''},backup:{enabled:true,mode:'统一上传',time:'03:30',last_run:'2026-11-29 03:30',last_error:''},now:'2026-11-29 09:00'};
    const requests=[];app.api=async(p,o)=>{requests.push([p,o]);assert.strictEqual(p,'/api/dashboard?days=7');assert.strictEqual(o._account.id,'dash-a');return copy(dashboardMock)};
    await ex('loadDashboard(true)');assert.strictEqual(q('#dashOk').textContent,'12');assert.strictEqual(q('#dashFail').textContent,'2');assert(q('#dashTodaySub').textContent.includes('85.7%'));assert(q('#dashTodaySub').innerHTML.includes('dash-trend up'));assert(q('#tbLogBadge').textContent==='2');assert(q('#dashNext').innerHTML.includes('主号签到'));assert(q('#dashNext').innerHTML.includes('data-cd="'));assert(q('#dashNext').innerHTML.includes('dash-cd'));assert(q('#healthList').innerHTML.includes('按钮不匹配'));assert(q('#healthList').innerHTML.includes('晚间红包'));assert(q('#healthList').innerHTML.includes('data-health-history'));assert(q('#healthList').innerHTML.includes('data-health-history-box'));assert(q('#sysTokens').textContent.includes('900'));assert(q('#sysBackup').textContent.includes('统一上传'));assert(q('#dashNext').innerHTML.includes('Emby 小号'));assert(q('#dashNext').innerHTML.includes('观看保号'));assert(q('#dashNext').innerHTML.includes('排队'));assert.strictEqual(requests.length,1);
  });
  await test('任务健康分类筛选和重试提交只带任务与动作',async()=>{
    ex("selectedAccount='dash-b';accountEpoch++");
    const dashboardMock={today:{success:0,failed:0,pending:0,total:0,success_rate:0,running:0,queued:0,last_failure:null},upcoming:[],health:{open:2,failed_events:5,days:7,categories:[{key:'button',label:'按钮不匹配',count:1},{key:'timeout',label:'等待超时',count:1}],issues:[{id:7,name:'主号签到',type:'signin',type_label:'签到',status:'failed',running:false,queued:false,retry_count:2,retry_limit:3,last_attempt:1,last_failure_ts:1,fail_count:1,error:'按钮未找到',category:'button',category_label:'按钮不匹配',hint:'核对按钮匹配',can_retry:true,can_confirm:true},{id:8,name:'晚间红包',type:'redpacket',type_label:'红包',status:'unconfirmed',running:false,queued:false,retry_count:1,retry_limit:2,last_attempt:1,last_failure_ts:1,fail_count:1,error:'等待超时',category:'timeout',category_label:'等待超时',hint:'检查机器人',can_retry:true,can_confirm:false,can_mark_failed:true}]},ai:{used:0,limit:0,warning:false,paused:false},session:{logged_in:true,phase:'ready',error:''},backup:{enabled:false,mode:'',time:'',last_run:'',last_error:''},now:'2026-11-29 09:00'};
    const requests=[];app.api=async(p,o)=>{requests.push([p,o]);if(p.startsWith('/api/anomalies/'))return {ok:true};assert.strictEqual(p,'/api/dashboard?days=7');return copy(dashboardMock)};
    await ex('loadDashboard(true)');ex("healthFilter='button';renderHealth()");assert(q('#healthList').innerHTML.includes('主号签到'));assert(!q('#healthList').innerHTML.includes('晚间红包'));assert.strictEqual(q('#healthMore').classList.contains('hidden'),true);
    const oldLoadAutos=app.loadAutos,oldLoadState=app.loadState,oldConfirm=app.window.confirm;app.loadAutos=()=>{};app.loadState=()=>{};app.window.confirm=()=>true;
    await ex("healthAction(7,'retry_once')");const resolve=requests.find(([p,o])=>p==='/api/anomalies/7/resolve');assert(resolve);assert.strictEqual(resolve[1].method,'POST');assert.deepStrictEqual(JSON.parse(resolve[1].body),{action:'retry_once'});assert.strictEqual(resolve[1]._account.id,'dash-b');
    app.loadAutos=oldLoadAutos;app.loadState=oldLoadState;app.window.confirm=oldConfirm;
  });
  await test('已阅与标记失败提交对应动作并保留其他健康操作',async()=>{
    const oldAccount=ex('selectedAccount'),oldEpoch=ex('accountEpoch');
    ex("selectedAccount='dash-c';accountEpoch++");
    const dashboardMock={today:{success:0,failed:0,pending:1,total:1,success_rate:0,running:0,queued:0,last_failure:null},upcoming:[],health:{open:1,failed_events:1,days:7,categories:[{key:'pending',label:'待确认',count:1}],issues:[{id:9,name:'待确认签到',type:'signin',type_label:'签到',status:'unconfirmed',running:false,queued:false,retry_count:0,retry_limit:2,last_attempt:1,last_failure_ts:1,fail_count:1,error:'等待最终回复超时',category:'pending',category_label:'待确认',hint:'确认或标记失败',can_retry:true,can_confirm:true,can_mark_failed:true}]},ai:{used:0,limit:0,warning:false,paused:false},session:{logged_in:true,phase:'ready',error:''},backup:{enabled:false,mode:'',time:'',last_run:'',last_error:''},now:'2026-11-29 09:00'};
    const requests=[];app.api=async(p,o)=>{requests.push([p,o]);if(p.startsWith('/api/anomalies/'))return {ok:true};assert.strictEqual(p,'/api/dashboard?days=7');return copy(dashboardMock)};
    await ex('loadDashboard(true)');const markup=q('#healthList').innerHTML;
    assert(markup.includes('标记失败'));assert(markup.includes('已阅'));assert(markup.includes('重试'));assert(markup.includes('确认成功'));
    const oldLoadAutos=app.loadAutos,oldLoadState=app.loadState,oldConfirm=app.window.confirm;app.loadAutos=()=>{};app.loadState=()=>{};app.window.confirm=()=>true;
    await ex("healthAction(9,'mark_failed')");let resolve=requests.filter(([p])=>p==='/api/anomalies/9/resolve').at(-1);assert.deepStrictEqual(JSON.parse(resolve[1].body),{action:'mark_failed'});
    await ex("healthAction(9,'ack')");resolve=requests.filter(([p])=>p==='/api/anomalies/9/resolve').at(-1);assert.deepStrictEqual(JSON.parse(resolve[1].body),{action:'ack'});
    app.loadAutos=oldLoadAutos;app.loadState=oldLoadState;app.window.confirm=oldConfirm;app.api=realApi;ex(`selectedAccount=${JSON.stringify(oldAccount)};accountEpoch=${oldEpoch}`);
  });
  await test('自动与设置只对外层折叠卡启用长按排序',async()=>{
    assert(html.includes('function setupLongPressReorder'));
    assert(html.includes("REORDER_KEYS={autos:'tgp_order_autos',settings:'tgp_order_settings'}"));
    assert(html.includes("card.parentElement!==section")&&html.includes("card.classList.contains('fold')"));
    assert(html.includes("setupLongPressReorder(document.querySelector('#tab-autos'),REORDER_KEYS.autos)"));
    assert(html.includes("setupLongPressReorder(document.querySelector('#tab-settings'),REORDER_KEYS.settings)"));
    assert(html.includes('id="configIoCard"'));
    assert(html.includes("ghost.classList.remove('open','reordering')")&&html.includes('.reorder-ghost{position:fixed!important'));
    assert(html.includes('#tab-autos>.card.fold>.fold-h .cnt')&&html.includes('#tab-settings>.card.fold>.fold-h .cnt'));
    assert(html.includes('.id-card .grow{flex:1;min-width:0}'));
    assert(html.includes('.reorder-ghost .cnt{display:none}')&&html.includes('function reorderLayoutTop'));
    assert(html.includes("api('/api/ui-order'")&&html.includes("method:'PUT'")&&html.includes('ui-order(?:'));
    assert(html.includes("document.addEventListener('touchmove'")&&html.includes('{passive:false}'));
    const autos=['registerHubCard','redpacketCard','gameCard','waterAiCard','signinCard','aiTestCard','keepaliveCard','embyKaCard','customCard','aiAssistantCard'];
    let last=-1;for(const id of autos){const pos=html.indexOf('id="'+id+'"');assert(pos>last);last=pos;}
  });
  await test('总览功能演示四场景轮播与互动辩解',async()=>{
    assert(html.includes('id="featureDemo"'));
    const demos=['signin','water','keep','interact'];
    for(const key of demos){
      assert(html.includes('data-demo="'+key+'"'));
      assert(html.includes('data-scene="'+key+'"'));
    }
    assert(html.includes('人形分身能干什么？'));
    assert(html.includes('验证码已识别'));
    assert(html.includes('群聊水群')&&html.includes('class="demo-typing"'));
    assert(html.includes('浏览详情页 · 自动起播')&&html.includes('模拟拖动进度'));
    assert(html.includes('群友：抢这么快，是脚本吧？')&&html.includes('手速快而已，真人在线'));
    assert(html.includes("interact:['AUTO / INTERACT','互动']"));
    assert(html.includes("water:['AUTO / CHAT','水群']"));
    assert(html.includes('4500')&&html.includes('%tabs.length'));
    assert(html.includes("card.addEventListener('mouseenter',stop)")&&html.includes("document.addEventListener('visibilitychange'"));
    assert(html.includes('class="demo-collapse"')&&html.includes('tgp_feature_demo_collapsed')&&html.includes('tgp_feature_demo_seen'),'功能演示要支持收起并记住首次展开');
    assert(html.includes('name="tgp-version"')&&html.includes('FEATURE_DEMO_VERSION')&&html.includes("'tgp_feature_demo_collapsed:'+FEATURE_DEMO_VERSION"),'演示收起状态要按版本隔离，升级后重新首次展开');
    assert(html.includes("card.classList.toggle('collapsed'")&&html.includes("localStorage.setItem(FEATURE_DEMO_COLLAPSED_KEY,collapsed?'1':'0')"),'收起状态要持久化');
  });
  await test('未登录首页先看功能演示，右下角再点登录',async()=>{
    assert(html.includes('id="previewGate"')&&html.includes('id="previewDemo"'));
    assert(html.includes('id="pvLogin"')&&html.includes('onclick="openLoginGateFromPreview()"'));
    assert(html.includes('function openLoginGateFromPreview(){'));
    const gate=slice('function showLoginGate(force){','panelLocked=true;');
    assert(gate.includes("const pv=$('#previewGate');if(pv)pv.classList.add('hidden');"));
    assert(html.includes('function showAuthLanding(){')&&html.includes('function requireAuth(){'));
    assert(html.includes('if(!panelAuthed){showAuthLanding();return}'));
    assert(html.includes('{requireAuth();throw'));
    assert(!html.includes('{showLoginGate();throw'));
    assert(html.includes('function mountFeatureDemo(card){')&&html.includes('mountFeatureDemo(host)'));
    assert(html.includes('host.innerHTML=main.innerHTML'));
    assert(html.includes("host.querySelectorAll('.demo-collapse').forEach(el=>el.remove())"),'登录页预览不显示收起按钮');
    assert(html.includes('if(main&&!host.dataset.built)')||html.includes('if(host&&main&&!host.dataset.built)'));
    const logout=slice('async function doBurnLogout(){','toast(\'已退出面板\');');
    assert(logout.includes('showAuthLanding()')&&!logout.includes('showLoginGate(true)'));
    assert(logout.includes("const landing=$('#previewGate')")&&logout.includes('dest:landing'));
    assert(html.includes('.ab-dest>#previewGate{'));
    assert(html.includes("toast('已退出全部设备');showAuthLanding()"));
    assert(html.includes('.pv-login{')&&html.includes('.pv-foot{'));
  });
  await test('登录页与未登录首页都有 GitHub 点星入口',async()=>{
    const link='href="https://github.com/MakkaPakka518/TG-Persona" target="_blank" rel="noopener noreferrer"';
    assert(html.includes('class="lg-ico lg-star" id="lgStar"'));
    assert(!html.includes('>Star'));
    // 3 个点星入口 + 页脚 AGPL 源码入口
    assert.strictEqual(html.split(link).length-1,4);
    assert.strictEqual(html.split('onclick="starRepoHint()"').length-1,3);
    assert(html.includes('function starRepoHint(){')&&html.includes('点右上角 Star 就能点亮'));
    assert(html.includes('.lg-star:hover{color:#e3b341')&&html.includes('.pv-actions{position:fixed'));
    assert(html.includes('class="lg-ico lg-gh" id="lgGh" href="https://github.com/MakkaPakka518"'));
    assert(html.includes('class="pv-ico pv-gh" id="previewGh" href="https://github.com/MakkaPakka518"'));
    assert(html.includes('class="lg-ico lg-tg" id="lgTg" href="https://t.me/MakkaPakkaOvO"'));
    assert(html.includes('class="pv-ico pv-tg" id="previewTg" href="https://t.me/MakkaPakkaOvO"'));
    assert(html.includes('class="pv-ico pv-star" id="previewStar"')&&html.includes('.pv-star svg{width:17px;height:17px}'));
    assert(html.includes('border-radius:999px'));
  });
  await test('面板页脚居中放 Telegram、GitHub 与点星入口',async()=>{
    assert(html.includes('<footer class="app-foot" id="appFoot">'));
    assert(html.includes('id="footTg" href="https://t.me/MakkaPakkaOvO"'));
    assert(html.includes('id="footGh" href="https://github.com/MakkaPakka518"'));
    assert(html.includes('id="footStar" href="https://github.com/MakkaPakka518/TG-Persona"')&&html.includes('onclick="starRepoHint()"'));
    assert(html.includes('id="footLicense" href="https://github.com/MakkaPakka518/TG-Persona"')&&html.includes('AGPL-3.0 源码'));
    assert(html.includes('.af-note a{color:inherit;text-decoration:none;border-bottom:1px dotted var(--dim)'));
    assert(html.includes('.app-foot{display:flex;flex-direction:column;align-items:center'));
    // 内容少的页面页脚也要贴底：main 纵向 flex + 弹性空档
    assert(html.includes('display:flex;flex-direction:column;min-height:calc(100dvh - var(--hdr-h,78px))'));
    assert(html.includes('.af-spacer{flex:1 1 auto;min-height:44px}'));
    // 登录页项目名：色散拼合动画
    assert(html.includes('<span class="lg-wm" id="lgWm">'));
    assert(html.includes('id="brandWordmark"') && html.includes('href="#brandWordmark"'));
    assert(html.includes('function chromaticAssemble('));
    assert(html.includes("chromaticAssemble($('#lgWm'),$('#lgDot'))"));
    assert(html.includes('<span class="lg-wm" id="pvWm">'));
    assert(html.includes("chromaticAssemble($('#pvWm'),$('#pvDot'))"));
    // uiverse 组件移植：开关发光 / 按钮霓虹 / 聚焦环 / ghost 扫光 / AI 试跑光球
    assert(html.includes('0 0 16px -1px var(--tg-glow)'));
    assert(html.includes('html[data-theme="dark"] .btn{box-shadow'));
    assert(html.includes('inset 0 0 14px var(--acc-soft)'));
    assert(html.includes('.ghost::before{content:""'));
    // ThreeUI 批次三：账号检测 HUD / 桌面邻近 Dock / 任务健康线框插图
    assert(html.includes('.hud{position:relative;margin:10px 0 12px'));
    assert(html.includes('id="kaHud"'));
    assert(html.includes('function kaHudSync(live)'));
    assert(html.includes('kaHudSync(live);'));
    assert(html.includes("live.mode==='probe'"));
    // 保活中心自动任务控制台：任务名标题、统一四字步骤、无时间档位和手动控制按钮
    assert(html.includes('id="kaPlay"'));
    assert(html.includes('id="kaModalTitle"'));
    assert(html.includes('function kaPlaySync(live)'));
    assert(html.includes('kaPlaySync(live);'));
    ['准备观看','登录账号','连接服务','浏览片库','看详情页','加载播放',
     '模拟弱网','稳定播放','快进播放','断开播放','结尾操作','结束任务'].forEach(label=>{
      assert(html.includes(`['${label}',`), '保活步骤缺少：'+label);
    });
    assert(html.includes("title.textContent=running?(live.account||'保活中心'):(kaPendingAccount||'保活中心')"));
    assert(html.includes('class="ka-flow" id="kaFlow"'));
    assert(html.includes('grid-template-columns:repeat(4,minmax(0,1fr))'),'保活步骤要按 4 列 3 行排布');
    assert(html.includes('var KA_INTRO_MS=10000,KA_OUTRO_MS=5000'),'启动预演 10 秒、收尾 5 秒');
    assert(html.includes('function kaPlayIntro(account,item,accountData)'));
    assert(html.includes('function kaIntroStates(a,idx)'));
    assert(html.includes('function kaBridge(account,item,accountData)'));
    assert(html.includes("kaBridge(account.name||'当前任务',introItem,account)"));
    assert(html.includes("pctBox.innerHTML='0<i>%</i>'")&&html.includes("bar.style.width='0%'"),'预演只能走步骤，不能推进度条');
    assert(html.includes('const idx=Math.min(4,Math.floor(t*5))'),'预演只走到看详情页');
    assert(html.includes('kaPreviewStep=4')&&html.includes('kaFlowStates(live,preview)'),'真实播放从加载播放接续预演');
    assert(html.includes('!(previewFloor&&index<minStep)'),'预演已走完的可选步骤不能误判为跳过');
    assert(html.includes('function kaStartOutro(account,item,endingAction)'));
    assert(html.includes('function kaEndingLabel(action)'));
    assert(html.includes('function kaScheduleStates(a)'));
    assert(html.includes('function kaScheduleSync(a)'));
    assert(html.includes('const optional=new Set([6,8])'));
    assert(html.includes("if((index===6&&!weakOn)||(index===8&&!seekOn))state='skip';"));
    assert(html.includes("label:index===10?kaEndingLabel(ending):item[0]"));
    assert(html.includes("已观看 ${watched} / 本次任务 ${plan}"));
    assert(html.includes("if(!live.running&&!kaIntro&&!kaOutro&&!kaPendingAccount&&sched.length)kaScheduleSync(sched[0]);"));
    assert(html.includes("开始执行 '+embyFmt(a.next_run_at)"));
    assert(html.includes("if(idx===3)return '正在打开剧集'"),'浏览片库时顶部显示通用打开剧集文案');
    assert(html.includes("if(idx>=5&&idx<=8)return item?('正在播放：'+item)"),'加载播放后才显示正在播放');
    assert(!html.includes('快速 · 25 秒'));
    assert(html.includes('id="eWeakNet"')&&html.includes('id="eSeek"')&&html.includes('id="eEnding"'));
    assert(html.includes('<option value="random">随机</option>')&&html.includes('<option value="mark">标记看完</option>'));
    assert(html.includes('<option value="keep">保留进度</option>')&&html.includes('<option value="random">随机一种</option>'));
    assert(!html.includes('id="eClean"'),'旧清除记录复选框应被结尾操作替代');
    assert(html.includes("weak_net_mode:$('#eWeakNet').value"));
    assert(html.includes("ending_action:$('#eEnding').value"));
    assert(html.includes("$('#eEnding').value=a?(a.ending_action||(a.clean_userdata?'clean':'keep')):'keep';"),'新任务默认保留进度');
    assert(!html.includes('id="kaLiveTitle"'));
    assert(html.includes('@media(min-width:901px) and (hover:hover)'));
    assert(html.includes('class="empty empty-wf"'));
    assert(html.includes('canvas.wf-empty'));
    assert((html.match(/class="ctl-ico"/g)||[]).length===3);
    assert(html.includes('class="ctl-ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="1.4"')&&html.includes('</svg>监听开关</div>'),'监听开关要有与相邻卡片一致的图标');
    assert(html.includes('.ctl-t .ctl-ico{width:17px;height:17px'));
    assert(html.includes('id="tbLogBadge"'));
    assert(html.includes('class="skl"'));
    assert(html.includes('@keyframes sklsh'));
    assert(html.includes('onclick="restartTour()"'));
    assert(html.includes('window.pcConfirm')&&html.includes('.tour-hole')&&html.includes('float-top'));
    assert(html.includes('bottom:calc(102px + env(safe-area-inset-bottom))'),'回顶按钮要避开底栏并叠加手机安全区');
    assert(html.includes('function prepareStep(step)')&&html.includes('goTab(step.tab)'),'引导每一步要先切到目标页签');
    assert(html.includes("key:'autos'")&&html.includes("key:'theme'")&&html.includes("key:'notify'"),'引导要覆盖自动化、主题和更新通知');
    assert(html.includes("split(',')")&&html.includes('openSettingsDetail(nodes[n])'),'多目标设置入口要能展开通知卡片');
    assert(html.includes('.tour-a button{flex:1 1 0'),'引导底部按钮要等宽');
    assert(html.includes('function tickCountdowns')&&html.includes('tgp_tour_done_v2'));
    assert(!html.includes('tgp_tour_done_v1'),'2.8.5 必须让旧引导完成标记失效');
    assert(html.includes("tour-skip').onclick=function(){finish(false)}"),'跳过不能标记引导完成');
    assert(html.includes("e.key==='Escape')finish(false)"),'Esc 不能标记引导完成');
    assert(html.includes("if(i>=tourSteps.length){finish(true);return}"),'只有最后一步才能标记完成');
    assert(html.includes('ctx.moveTo(cx,top)'));
    // uiverse 批次二：滑动分段 / 圆形勾选 / 胶囊提示 / 细进度 / 3D 统计卡
    assert(html.includes('.seg.segx .segx-hl{position:absolute'));
    assert(html.includes("seg.classList.add('segx')"));
    assert(html.includes('input[type="checkbox"]+.tick{width:22px;height:22px;border-radius:50%'));
    assert(html.includes('input[type="checkbox"]:checked+.tick{transform:scale(1.06)'));
    assert(html.includes('.toast::before{content:"\\2713"'));
    // 1.30.9 结果格子提示
    assert(html.includes('.toast.grid{align-items:center'));
    assert(html.includes('@keyframes tgCell')&&html.includes('@keyframes tgPulse'));
    assert(html.includes('function toastGrid(cfg)'));
    assert(html.includes("t.classList.remove('grid')"));
    assert(html.includes('aiRunFinishToast(data)'));
    assert((html.match(/toastGrid\(\{/g)||[]).length>=4);
    assert(html.includes('.slim-prog>i{position:absolute'));
    assert(html.includes('class="slim-prog hidden" id="aiRunProg"'));
    assert(html.includes('.card.stat-card::before'));
    assert(html.includes('class="ai-orb-wrap hidden" id="aiRunOrb"'));
    assert(html.includes("orb.classList.toggle('hidden',data.status!=='running')"));
    assert(html.includes('<div class="af-spacer" aria-hidden="true"></div>'));
    assert(html.includes("document.documentElement.style.setProperty('--hdr-h'"));
    assert(html.includes('.af-links{display:flex;align-items:center;justify-content:center'));
    // 页脚必须挂在 main 里、tabbar 之前，登录后的每个页面底部都能看到
    assert(html.indexOf('id="appFoot"')>html.indexOf('id="tab-settings"')&&html.indexOf('id="appFoot"')<html.indexOf('<div class="tabbar">'));
  });
  await test('结果格子提示：逐项上色、超过 48 格截断、普通提示清空格子',async()=>{
    run(slice('let toastTimer=null;','// ---------- 账号请求范围'));
    const t=element('#toast');
    run("toastGrid({title:'加入 3 / 5 个群',sub:'2 个失败，可重试',cells:['ok','ok','ok','bad','bad']})");
    assert(t.innerHTML.includes('class="tg-grid"')&&t.innerHTML.includes('--tg-c:3'));
    assert((t.innerHTML.match(/class="ok"/g)||[]).length===3);
    assert((t.innerHTML.match(/class="bad"/g)||[]).length===2);
    assert(t.innerHTML.includes('加入 3 / 5 个群')&&t.innerHTML.includes('2 个失败，可重试'));
    assert(t.classList.contains('grid')&&t.classList.contains('show'));
    run("toastGrid({title:'全是失败',cells:['bad','bad']})");
    assert(t.classList.contains('err')&&(t.innerHTML.match(/class="bad"/g)||[]).length===2);
    assert(t.innerHTML.includes('--tg-c:2'));
    const many=Array.from({length:60},(_,i)=>i%3?'ok':'skip');
    run('toastGrid({title:"大批量",cells:'+JSON.stringify(many)+'})');
    assert((t.innerHTML.match(/class="(ok|bad|skip|live)"/g)||[]).length===48);
    run("toast('已保存')");
    assert.strictEqual(t.innerHTML,'');
    assert.strictEqual(t.textContent,'已保存');
    assert(!t.classList.contains('grid'));
  });
  await test('观看时长支持三种模式并在卡片显示周期累计',async()=>{
    assert(html.includes('<select id="eDurMode" onchange="eDurModeSync()">'));
    for(const mode of ['bytes','range','quota'])assert(html.includes(`<option value="${mode}">`),'缺少模式 '+mode);
    assert(html.includes('id="eDurMin"')&&html.includes('id="eDurMax"'));
    assert(html.includes('id="eQuotaDays"')&&html.includes('id="eQuotaMin"'));
    assert(html.includes('function eDurModeSync()'));
    assert(html.includes('function embyDurationText(a)'));
    assert(html.includes('${esc(embyDurationText(a))}'),'账号卡要显示观看模式与累计');
    assert(html.includes("观看任务：${win} 天 ${target} 分钟 · 已看 ${watched.toFixed(1)} 分钟"));
    assert(html.includes("duration_mode:$('#eDurMode').value"));
    assert(html.includes("dur_min_sec:Math.max(1,Number($('#eDurMin').value)||3)*60"));
    assert(html.includes("quota_days:Math.max(1,Number($('#eQuotaDays').value)||14)"));
    assert(html.includes('拉流上限是这个任务自己的'),'账号表单要说明上限按任务设置');
    assert(html.includes('max="3072"'),'拉流上限最高值要放宽到 3072');
    assert(html.includes("cap.disabled=m!=='bytes'"),'按时长观看时应禁用流量上限输入');
    assert(html.includes('只看时间不看流量'),'按时长观看要提示不看流量');
    // 全局设置只留并发、重试和总时间范围，不再有拉流上限 / 观看时长
    assert(!html.includes('id="kaCapCfg"'),'全局不应再有默认拉流上限');
    assert(!html.includes('id="kaDurMode"'),'全局不应再有观看时长设置');
    assert(html.includes("const body={concurrency:Number($('#kaConc').value)||1,retry_hours:Number($('#kaRetry').value)||4,"));
    assert(html.includes("return cap+'MB';"),'卡片直接显示任务自己的上限');
    assert(html.includes("return '不限制（按时长）';"),'按时长任务卡片不应显示流量上限');
  });
  await test('观看保号支持搜索指定影片并手动观看',async()=>{
    const html=fs.readFileSync('web/index.html','utf8');
    const js=fs.readFileSync('app/emby_keepalive.py','utf8');
    const main=fs.readFileSync('main.py','utf8');
    assert(html.includes('<div class="autof" id="embySearch">'),'要有搜索观看弹窗');
    assert(html.includes('id="embySearchQ"')&&html.includes('id="embySearchResults"'));
    assert(html.includes('data-emby-action="search"'),'账号卡要有搜索观看入口');
    assert(html.includes("else if(action==='search')openEmbySearch(id);"));
    assert(html.includes('function openEmbySearch(id,mode)')&&html.includes('function closeEmbySearch()'));
    assert(html.includes('function searchEmbyItems()')&&html.includes('function playEmbySearchItem(btn)'));
    assert(html.includes("'/search?q='+encodeURIComponent(q)+'&limit=100'"));
    assert(html.includes('function runEmbyAccount(id,probe,btn,target)'));
    assert(html.includes("item_id:target&&target.item_id?target.item_id:''"));
    assert(js.includes('async def search_items(')&&js.includes('SearchTerm'));
    assert(js.includes('async def _get_item(')&&js.includes('指定影片：'));
    assert(js.includes('target_item=target_item'));
    assert(main.includes('@app.get("/api/emby/accounts/{account_id}/search")'));
    assert(main.includes('item_id=item_id, item_name=item_name'));
  });
  await test('观看保号搜索把同剧单集聚合为一部剧',async()=>{
    const ctx=vm.createContext({esc:s=>String(s),kaDurationText:s=>String(s),embySearchMode:'play'});
    vm.runInContext(slice('function embyIsStrmVersion(version){','function openEmbySearch(id,mode){'),ctx);
    const groups=vm.runInContext(`embySearchGroups([
      {id:'e1',type:'Episode',series:'斗破苍穹',series_id:'s1',episode_code:'S02E01',episode_title:'第 1 集',name:'斗破苍穹 S02E01'},
      {id:'e2',type:'Episode',series:'斗破苍穹',series_id:'s1',episode_code:'S02E02',episode_title:'第 2 集',name:'斗破苍穹 S02E02'},
      {id:'m1',type:'Movie',name:'沙丘2',display_name:'沙丘2',movie_key:'tmdb:42',versions:[{item_id:'m1',media_source_id:'ms1',quality:'1080p',size:5*1024*1024*1024,bitrate:8000000,codec:'h264',container:'mp4'}]},
      {id:'m2',type:'Movie',name:'沙丘2',display_name:'沙丘2',movie_key:'tmdb:42',versions:[{item_id:'m2',media_source_id:'ms2',quality:'4K HDR',size:10*1024*1024*1024,bitrate:50000000,codec:'hevc',container:'mkv'}]}
    ])`,ctx);
    assert.strictEqual(groups.length,2,'同剧两集只应聚合出一个剧集组');
    assert.strictEqual(groups[0].type,'series');
    assert.strictEqual(groups[0].items.length,2);
    assert.strictEqual(groups[1].type,'movie');
    assert.strictEqual(groups[1].versions.length,2,'同一 ProviderId 的不同电影条目应合成多个版本');
    const rendered=vm.runInContext('embySearchGroupHtml(embySearchGroups([{id:"e1",type:"Episode",series:"斗破苍穹",series_id:"s1",episode_code:"S02E01",episode_title:"第 1 集",name:"斗破苍穹 S02E01"}])[0],{s1:{poster:"data:image/jpeg;base64,x",status_label:"已完结",episode_count:26}})',ctx);
    assert(rendered.includes('class="search-ep-grid"')&&rendered.includes('search-series-poster')&&rendered.includes('第1集'));
    assert(rendered.includes('已完结')&&rendered.includes('共 26 集')&&rendered.includes('data:image/jpeg;base64,x'),'剧集卡要展示海报和集数');
    assert(!rendered.includes('斗破苍穹 S02E01 · 斗破苍穹 S02E01'),'合集行不能重复剧名');
    const cleaned=vm.runInContext('embySearchGroupHtml(embySearchGroups([{id:"e3",type:"Episode",series:"斗破苍穹",series_id:"s1",episode_code:"S02E03",episode_title:"斗破苍穹 S02E03",name:"斗破苍穹 S02E03",episode:3}])[0])',ctx);
    assert(cleaned.includes('第3集'),'单集标题只剩剧名和集号时要显示第 N 集');
    assert(!cleaned.includes('>斗破苍穹 S02E03<'),'单集标题不能重复剧名和集号');
    const hundred=vm.runInContext('embySearchGroupHtml(embySearchGroups([{id:"e100",type:"Episode",series:"长剧",series_id:"s1",episode_code:"S01E100",episode_title:"第 100 集",name:"长剧 S01E100",episode:100}])[0])',ctx);
    assert(hundred.includes('第100集'),'三位数集号要完整显示');
    const episodeMulti=vm.runInContext('embySearchGroupHtml(embySearchGroups([{id:"e1",type:"Episode",series:"斗破苍穹",series_id:"s1",episode_code:"S02E01",episode_title:"第 1 集",name:"斗破苍穹 S02E01",versions:[{item_id:"e1",media_source_id:"ems4k",quality:"4K HDR",size:3*1024*1024*1024,bitrate:20000000,codec:"hevc",container:"mkv"},{item_id:"e1",media_source_id:"ems1080",quality:"1080p",size:900*1024*1024,bitrate:4000000,codec:"h264",container:"mp4"}]}])[0])',ctx);
    assert(episodeMulti.includes('2 个版本'),'单集多版本要标出版本数');
    assert(episodeMulti.includes('4K HDR')&&episodeMulti.includes('3.0 GB')&&episodeMulti.includes('20 Mbps'),'单集版本也要显示画质、体积和码率');
    assert(episodeMulti.includes('data-search-source="ems4k"')&&episodeMulti.includes('data-search-source="ems1080"'),'单集每个版本按钮要带 MediaSourceId');
    const strmOnly=vm.runInContext('embySearchGroups([{id:"m7",type:"Movie",name:"STRM 电影",display_name:"STRM 电影",movie_key:"item:m7",versions:[{item_id:"m7",media_source_id:"strm1",name:"STRM",container:"strm",quality:""}]}])',ctx);
    assert.strictEqual(strmOnly.length,0,'只有 STRM 源的电影不能展示为可播放');
    const mixed=vm.runInContext('embySearchGroups([{id:"m7",type:"Movie",name:"混合电影",display_name:"混合电影",movie_key:"item:m7",versions:[{item_id:"m7",media_source_id:"strm1",name:"STRM",container:"strm",quality:""},{item_id:"m7",media_source_id:"real1080",name:"1080p",container:"mp4",quality:"1080p",size:5*1024*1024*1024,bitrate:8000000,codec:"h264"}]}])',ctx);
    assert.strictEqual(mixed[0].versions.length,1,'混合电影只保留可播放版本');
    const mixedHtml=vm.runInContext('embySearchMovieGroupHtml(embySearchGroups([{id:"m7",type:"Movie",name:"混合电影",display_name:"混合电影",movie_key:"item:m7",versions:[{item_id:"m7",media_source_id:"strm1",name:"STRM",container:"strm",quality:""},{item_id:"m7",media_source_id:"real1080",name:"1080p",container:"mp4",quality:"1080p",size:5*1024*1024*1024,bitrate:8000000,codec:"h264"}]}])[0])',ctx);
    assert(mixedHtml.includes('1080p')&&!mixedHtml.includes('STRM'),'STRM 版本不能出现在播放列表');
    const movieHtml=vm.runInContext('embySearchMovieGroupHtml(embySearchGroups([{id:"m1",type:"Movie",name:"沙丘2",display_name:"沙丘2",movie_key:"tmdb:42",versions:[{item_id:"m1",media_source_id:"ms1",quality:"4K HDR",size:10*1024*1024*1024,bitrate:50000000,codec:"hevc",container:"mkv"}]},{id:"m2",type:"Movie",name:"沙丘2",display_name:"沙丘2",movie_key:"tmdb:42",versions:[{item_id:"m2",media_source_id:"ms2",quality:"1080p",size:5*1024*1024*1024,bitrate:8000000,codec:"h264",container:"mp4"}]}])[0])',ctx);
    assert(movieHtml.includes('4K HDR')&&movieHtml.includes('10 GB')&&movieHtml.includes('50 Mbps'),'电影版本要显示画质、体积和码率');
    assert(movieHtml.includes('data-search-source="ms1"')&&movieHtml.includes('data-search-source="ms2"'));
    const noIds=vm.runInContext(`embySearchGroups([
      {id:'e3',type:'Episode',series:'同名剧'},
      {id:'m3',type:'Movie',name:'同名电影',display_name:'同名电影'},
      {id:'m4',type:'Movie',name:'同名电影',display_name:'同名电影'}
    ])`,ctx);
    assert.strictEqual(noIds.length,3,'没有 SeriesId / ProviderIds 时不能按名字猜聚合');
  });
  await test('观看保号最近执行与账号详情左对齐',async()=>{
    const code=slice('function renderEmbyAccounts(){','box.onclick=e=>');
    assert(code.indexOf('最近执行')<code.indexOf('auto-actions'));
    assert(code.includes('margin-top:2px'));
    assert(code.lastIndexOf('auto-actions')>code.indexOf('最近执行'));
  });
  await test('通知测试按钮、活动中心已读、观看保号与保活中心搜索折叠',async()=>{
    const notify=html.slice(html.indexOf('id="notificationCard"'),html.indexOf('id="timezoneCard"'));
    assert(notify.includes('id="barkTestState"')&&notify.includes("testNotifyChannel('bark'"),'Bark 要有独立测试按钮');
    assert(notify.includes('id="tgTestState"')&&notify.includes("testNotifyChannel('tg'"),'TG 要有独立测试按钮');
    assert(js.includes('async function testNotifyChannel('),'缺少通知测试函数');
    assert(js.includes("api('/api/notify/test'")&&js.includes("channel"),'测试按钮要接已保存配置接口');
    assert(notify.includes('id="notifyProxyNode"')&&notify.includes('saveNotifyProxy(this.value)'),'通知要有独立出口选择');
    assert(js.includes('function renderNotifyProxy(')&&js.includes("api('/api/proxy/notify'"),'通知出口要接独立接口');
    assert(html.includes('「当前出口」覆盖范围：')&&html.includes('通知推送（Bark / TG，默认跟随'),'总出口要写清覆盖通知');
    await ex("renderNotifyProxy({nodes:[{id:'us1',name:'美国节点',host:'1.2.3.4',port:1080}],pro_nodes:[],notify_node:'follow',active_label:'日本节点'})");
    assert.strictEqual(ex("$('#notifyProxyBadge').textContent"),'跟随当前出口');
    assert(ex("$('#notifyProxyHint').textContent").includes('国内 NAS'));
    const notifyRequests=[];app.api=async(p,o)=>{notifyRequests.push([p,JSON.parse(o.body)]);return {notify_node:'us1',notify_label:'指定节点 · 美国节点'}};
    await ex("saveNotifyProxy('us1')");
    assert.deepStrictEqual(notifyRequests,[['/api/proxy/notify',{node:'us1'}]]);
    const act=cardOf('actCenterCard');
    assert(act.indexOf('id="actReadBtn"')>act.indexOf('class="fold-b"'),'全部已读要放在活动中心卡内，不再占标题栏');
    assert(act.slice(0,act.indexOf('class="fold-b"')).indexOf('id="actReadBtn"')<0,'标题栏不能出现全部已读按钮');
    assert(act.includes('markActivityRead(event)')&&js.includes('async function markActivityRead(event)'),'卡内按钮要接批量已读并防止误折叠');
    assert(js.includes("api('/api/anomalies/ack_all'"),'全部已读要同步任务健康红点');
    assert(js.includes('function initActReadDrag(')&&js.includes('ACT_READ_DRAG_LIMIT')&&js.includes('actPullTail'),'未读角标支持按住拖远已读');
    assert(html.includes('#actUnread{position:relative;touch-action:none'),'未读角标要允许触摸拖拽而不滚页');
    assert(html.includes('id="embyKaSearch"')&&html.includes('onEmbyKaSearch(this.value)'),'观看保号账号卡要有搜索');
    assert(js.includes('embyKaExpanded')&&js.includes('data-emby-toggle'),'观看保号卡片要默认折叠并可展开');
    assert(js.includes("a.enabled&&a.next_run_at?'下次观看 "),'账号卡折叠头要保留状态与下次观看');
    assert(html.includes('id="kaSearch"')&&js.includes('function renderKaLists()'),'保活中心要有搜索并复用本地数据过滤');
    assert(js.includes('data-ka-sched-toggle')&&js.includes('data-ka-queue-toggle'),'保活中心排期和队列都要可折叠');
    assert(html.includes('id="kaTabs"')&&html.includes('data-ka-tab="history"')&&html.includes('data-ka-tab="settings"'),'保活中心要用胶囊分页切换排期/队列/历史/设置');
    assert(html.includes('>历史</button>')&&!html.includes('>最近记录</button>'),'分页文案统一为二字');
    assert(html.includes('data-ka-pane="schedule"')&&html.includes('data-ka-pane="settings" hidden')&&html.includes('data-ka-pane="history" hidden'),'非当前分页要默认隐藏');
    assert(js.includes('function setKaTab(')&&js.includes("pane.hidden=pane.dataset.kaPane!==tab"),'分页按钮要切换内容页');
    assert(html.includes('.logo-copy small{display:block!important;margin-top:4px;color:var(--dim);font-size:9px;font-weight:550;letter-spacing:.055em;white-space:nowrap;padding-left:5px}'),'副标题要和 wordmark 的 T 左缘对齐');
    assert(html.includes('@media(max-width:340px){.logo-copy small{font-size:8px;letter-spacing:0;padding-left:3.6px}'),'窄屏按缩放后的字标调整副标题缩进');
  });
  await test('长页面分页与签到批量操作位置',async()=>{
    const globalPos=html.indexOf('id="signinGlobalCard"'),batchPos=html.indexOf('id="batchOpsCard"'),listPos=html.indexOf('id="aListSign"');
    assert(globalPos>0&&batchPos>globalPos&&listPos>batchPos,'批量操作要放在统一时间卡下方、任务列表上方');
    assert((html.match(/id="signinGlobalSave"/g)||[]).length===1,'统一时间保存按钮只能有一个');
    const globalLine=html.slice(html.indexOf('class="signin-global-line"'),html.indexOf('id="signinGlobalFields"'));
    assert(globalLine.includes('id="signinGlobalSummary"')&&globalLine.includes('id="signinGlobalSave"'),'保存按钮要和摘要同一行');
    assert(html.includes('#batchOpsCard{margin:10px 0 0}'),'批量操作卡要有独立上间距');
    assert(html.includes('id="aiLearnTabs"')&&['learn','memory','people','knowledge','owner'].every(k=>html.includes('data-ai-pane="'+k+'"')),'AI学习拓展要拆成五个分页');
    assert((html.match(/class="fold sub-fold ai-tab-pane/g)||[]).length===5,'五个学习子卡都要带分页面板类');
    assert(js.includes('function setLearnPane(')&&js.includes("el.classList.toggle('ai-on',on)"),'学习分页要切换面板和按钮选中态');
    assert(html.includes('id="dashNextMore"')&&js.includes('dashNextExpanded?upcoming:upcoming.slice(0,5)'),'总览接下来默认只显示五条');
    assert(html.includes("'/api/logs?n=30")&&html.includes('n=30&kind='),'日志首屏改为三十条');
    assert(html.includes('id="kaSchedMore"')&&js.includes('kaSchedLimit=20')&&js.includes('function loadMoreKaSchedule()'),'保活排期首屏二十条并可加载更多');
    assert(js.includes('data-ka-probe="${a.id}"')&&js.includes('function probeKaStream('),'保活中心排期卡要有探测推流按钮');
    assert(js.includes("'/probe-stream'")&&js.includes('function kaProbeHtml(')&&js.includes('不计入保号排期'),'探测推流要接只读接口并说明不影响排期');
    assert(js.includes('kaProbeBusy.has(key)')&&js.includes('kaProbeBusy.add(key)'),'探测推流要进行并发去重并显示忙碌状态');
    ex('kaSchedLimit=20;loadMoreKaSchedule()');assert.strictEqual(ex('kaSchedLimit'),40);
    assert(html.includes('#tab-autos.m-auto-sub #mAutoSub .mauto-detail-head{margin-top:18px}'),'自动化分类返回行要增加上留白');
  });
  await test('任务表单两列字段用栅格等宽且 URL 输入框走统一控件样式',async()=>{
    const html=fs.readFileSync('web/index.html','utf8');
    assert(html.includes('.autof-card form>.flex:has(>div>label){display:grid;grid-template-columns:repeat(2,minmax(0,1fr))'));
    assert(html.includes('.autof-card .empty{display:block;width:100%'));
    assert(html.includes('input[type=url],input[type=tel],input[type=search]'));
    assert(html.includes('#tab-settings input[type=number]:not([style*=width])'));
    assert(html.includes('id="trTime"')&&html.includes('id="trSecond"'));
  });
  await test('执行按钮按下后转圈、成功后打勾并可恢复',async()=>{
    const draw=id=>ex("document.querySelector('#autoCats').innerHTML='<button id=\""+id+"\" class=\"ghost\" type=\"button\">▶ 执行</button>'");
    draw('rbTest');
    const busy=JSON.parse(ex("(()=>{const b=document.getElementById('rbTest');window.__rb=runButton(b);return JSON.stringify({busy:b.classList.contains('rb-busy'),dis:b.disabled,aria:b.getAttribute('aria-busy'),html:b.innerHTML})})()"));
    assert(busy.busy);assert.strictEqual(busy.dis,true);assert.strictEqual(busy.aria,'true');assert(busy.html.includes('rb-spin'));assert(busy.html.includes('执行中'));
    assert.strictEqual(ex("runButton(document.getElementById('rbTest'))"),null);
    const done=JSON.parse(ex("(()=>{window.__rb.done('已触发');const b=document.getElementById('rbTest');return JSON.stringify({done:b.classList.contains('rb-done'),busy:b.classList.contains('rb-busy'),dis:b.disabled,html:b.innerHTML})})()"));
    assert(done.done);assert(!done.busy);assert.strictEqual(done.dis,false);assert(done.html.includes('已触发'));
    draw('rbTest2');
    const fail=JSON.parse(ex("(()=>{const b=document.getElementById('rbTest2');const st=runButton(b);st.fail('触发失败');return JSON.stringify({fail:b.classList.contains('rb-fail'),html:b.innerHTML})})()"));
    assert(fail.fail);assert(fail.html.includes('触发失败'));
    const html=fs.readFileSync('web/index.html','utf8');
    assert(html.includes('prefers-reduced-motion:reduce){.rb-spin{animation:none'));
    assert(html.includes("else if(action==='run')runAuto(id,button)"));
    assert(html.includes("if(action==='run')runWebSignin(id,btn)"));
    assert(html.includes("if(action==='run')runEmbyAccount(id,false,btn)"));
  });
  await test('共享库修改后旧图标选择失效，重新加载再选择',async()=>{
    ex('openIconPicker();acceptIcons(iconsFixture)');const old=q('#iconGrid').children[0];const before=q('#sIconUrl').value;app.api=async()=>({libraries:[{id:'l',enabled:false}],ok:true});await ex("updateIconLibrary('l',{enabled:false})");old.listeners.click();assert.strictEqual(q('#sIconUrl').value,before);assert.strictEqual(ex('iconsLoaded'),false);assert.strictEqual(q('#iconGrid').children.length,0);
  });
  await test('统一设置保存响应晚于切换账号，不覆写新表单状态',async()=>{
    app.loadAutos=async()=>{};app.loadState=app.loadSettings=app.loadWebSignins=app.loadRules=app.loadRuleGroups=app.loadDialogs=app.loadLogs=app.renderTgCard=app.loadEmbyTemplates=app.loadEmbyAccounts=()=>{};ex("signinGlobalBusy=false;signinGlobalDirty=true;signinGlobal={enabled:false,start:'00:05',end:'00:41'}");q('#signinGlobalEnabled').checked=true;q('#signinGlobalStart').value='02:00';q('#signinGlobalEnd').value='02:30';const resolvers=[];app.api=()=>new Promise(r=>resolvers.push(r));const pending=ex('saveSigninGlobal()');
    ex("switchAccount('d')");q('#signinGlobalStart').value='04:00';const result=q('#signinGlobalResult').textContent;resolvers.forEach(r=>r({ok:true}));await pending;assert.strictEqual(q('#signinGlobalStart').value,'04:00');assert.strictEqual(q('#signinGlobalResult').textContent,result);assert.strictEqual(ex('signinGlobal.enabled'),false);assert(!q('#signinGlobalSave').disabled);
  });
  await test('页面刷新按账号恢复展开状态，缓存中的恶意或非整数ID过滤，换账号清空',async()=>{
    ex('autos=[cardTask];openedAutoIds.clear();toggleAutoExpanded(7)');const saved=JSON.parse(sessionStore.get('tgp_open_autos'));assert.strictEqual(saved.account,ex('selectedAccount'));assert.deepStrictEqual(saved.ids,[7]);
    const stateCode=slice('let openedAutoIds=new Set();','let autos=[], editAuto=null, editAutoAccount=null;');
    for(const [account,expected] of [[saved.account,[7]],['different',[]]]){const fresh=vm.createContext({selectedAccount:account,sessionStorage:{getItem:()=>JSON.stringify({...saved,ids:[7,'<img>',null,1.5]})}});vm.runInContext(stateCode,fresh);assert.deepStrictEqual(copy(vm.runInContext('[...openedAutoIds]',fresh)),expected)}
    ex("switchAccount('refresh-other')");assert.deepStrictEqual(JSON.parse(sessionStore.get('tgp_open_autos')).ids,[]);
  });
  await test('同账号旧settings读取晚于统一时间保存，不能回写旧全局窗口',async()=>{
    ex(slice('async function loadSettings(){','async function saveSettings(){'));app.loadTz=()=>{};app.loadSessions=()=>{};app.loadAutos=async()=>{};ex("signinGlobalDirty=false;signinGlobalBusy=false;signinGlobal={enabled:false,start:'00:05',end:'00:41'}");
    let oldGet;app.api=(p,o)=>o?.method==='POST'?Promise.resolve({ok:true}):new Promise(r=>oldGet=r);const pending=ex('loadSettings()');q('#signinGlobalEnabled').checked=true;q('#signinGlobalStart').value='05:00';q('#signinGlobalEnd').value='05:30';await ex('saveSigninGlobal()');
    oldGet({signin_global_enabled:'0',signin_global_start:'00:05',signin_global_end:'00:41'});await pending;assert.strictEqual(ex('signinGlobal.enabled'),true);assert.strictEqual(q('#signinGlobalStart').value,'05:00');assert.strictEqual(q('#signinGlobalEnd').value,'05:30');
  });
  await test('AI助手默认折叠且生成预览不保存、恶意文本只作为文字',async()=>{
    assert(/class="card fold" id="aiAssistantCard"/.test(html));
    assert(html.includes('id="aiAssistantCard"')&&html.includes('AI 助手 · 生成 / 试跑'));
    ex("selectedAccount='default';accountEpoch++;resetAIAssistant();autos=[]");
    q('#aiDraftText').value='给 @dummy 发 /start';
    app.currentAIConfig=()=>({ai_base:'https://dummy.invalid',ai_key:'',ai_model:'fixture'});
    app.generated={type:'signin',name:'<img src=x onerror=bad()>',target:'@dummy',command:'/start',enabled:0,command_delay:2,button_delay:3,retries:0};
    let requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body),o._account]);return {ok:true,draft:app.generated,summary:app.generated.name,warnings:['核对后启用'],elapsed_ms:25}};
    await ex('generateAIDraft()');assert.strictEqual(requests.length,1);assert.strictEqual(requests[0][0],'/api/ai/task-draft');assert.strictEqual(requests[0][2].id,'default');
    assert(q('#aiDraftResult').textContent.includes('<img'));assert(q('#aiDraftResult').textContent.includes('命令后等待（秒）'));assert(q('#aiDraftResult').textContent.includes('核对后启用'));assert(!q('#aiDraftBtn').disabled);
  });
  await test('AI自定义草稿可读触发和六类步骤，填表与字段投影保持最新格式',async()=>{
    const trigger={mode:'group',groups:[],sender:'bot',logic:'any',text:'注册链接',text_regex:false,button:'注册',button_regex:false,cooldown:20};const steps=copy(ex("['send','wait','click','wait_reply','extract','captcha'].map(type=>STEP_HINTS[type])"));
    app.customDraft={type:'custom',name:'AI 注册流程',target:'{trigger.bot}',custom_trigger:JSON.stringify(trigger),custom_steps:JSON.stringify(steps),chain_retry:1,scheduled_at:'2026-12-03T09:08:07',enabled:0};app.customPreview={summary:'自定义草稿',draft:app.customDraft,elapsed_ms:5};
    const preview=ex('readableAIDraft(customPreview)');for(const text of ['监听群消息','发一句话','等一会儿','等对方回复','从回复里取内容','识别验证码'])assert(preview.includes(text));
    ex('applyDraftToForm(customDraft)');assert.deepStrictEqual(copy(ex('buildCustomTrigger()')),trigger);assert.deepStrictEqual(JSON.parse(q('#cSteps').value),steps);assert.strictEqual(q('#cTarget').value,'{trigger.bot}');
    const projected=copy(ex('taskConfig(customDraft)'));assert.strictEqual(projected.custom_trigger,app.customDraft.custom_trigger);assert.strictEqual(projected.custom_steps,app.customDraft.custom_steps);assert.strictEqual(projected.scheduled_at,app.customDraft.scheduled_at);
  });
  await test('AI含凭证占位符的自定义草稿必须先填表，不可直接保存',async()=>{
    app.credentialDraft={...app.customDraft,custom_steps:JSON.stringify([{t:'send',to:'{trigger.bot}',text:'{credential.user}',reply:false}])};ex('aiDraft={account:accountContext(),draft:credentialDraft};aiDraftBusy=false');let sent=0;app.api=async()=>{sent++;return {}};await ex('saveAIDraft()');assert.strictEqual(sent,0);assert(q('#toast').textContent.includes('用户名和安全码'));ex('resetAIAssistant()');
  });
  await test('AI填入表单不是编辑已有任务，保存仍默认停用且保留零次重试',async()=>{
    ex('aiDraft={account:accountContext(),draft:generated};aiDraftBusy=false');let sent=[];app.api=async(p,o)=>{sent.push([p,JSON.parse(o.body)]);return {ok:true}};
    ex('fillAIDraft()');assert.strictEqual(sent.length,0);assert.strictEqual(ex('editAuto'),null);
    assert.strictEqual(q('#sName').value,app.generated.name);assert.strictEqual(q('#sRetries').value,'0');
    assert(q('#af-signin').classList.contains('show'));await ex("saveAuto('signin')");
    assert.strictEqual(sent[0][0],'/api/autos');assert.strictEqual(sent[0][1].enabled,0);assert.strictEqual(sent[0][1].retries,0);
  });
  await test('AI直接保存二次确认，拒绝不提交、允许仅保存配置',async()=>{
    ex('aiDraft={account:accountContext(),draft:generated};aiDraftBusy=false');
    let sent=[];app.api=async(p,o)=>{sent.push([p,JSON.parse(o.body)]);return {ok:true}};
    app.window.confirm=()=>false;await ex('saveAIDraft()');assert.strictEqual(sent.length,0);
    app.window.confirm=()=>true;await ex('saveAIDraft()');assert.strictEqual(sent.length,1);assert.strictEqual(sent[0][1].enabled,0);assert.strictEqual(sent[0][1].signin_captcha,0);assert.strictEqual(sent[0][1].signin_recognition_mode,'none');
  });
  await test('AI草稿请求防重复，描述改变后丢弃旧结果并恢复按钮',async()=>{
    ex('resetAIAssistant()');q('#aiDraftText').value='old';let resolve,hits=0;
    app.api=()=>{hits++;return new Promise(r=>resolve=r)};const pending=ex('generateAIDraft()');await ex('generateAIDraft()');assert.strictEqual(hits,1);
    q('#aiDraftText').value='new';ex('invalidateAIDraft()');resolve({ok:true,draft:app.generated});await pending;
    assert.strictEqual(ex('aiDraft'),null);assert(!q('#aiDraftBtn').disabled);
    app.api=async()=>({ok:false,error:'接口不可用'});await ex('generateAIDraft()');assert(q('#aiDraftResult').textContent.includes('接口不可用'));
  });
  await test('AI排障读取当前任务并展示应用按钮，不保存任务',async()=>{
    ex("resetAIAssistant();autos=[{...generated,id:91,name:'AI排障任务',enabled:1}]");
    app.api=async(p,o)=>{assert.strictEqual(p,'/api/ai/diagnose');assert.strictEqual(JSON.parse(o.body).id,91);return {ok:true,analysis:'<img src=x>',suggestions:[{field:'button_delay',value:4,reason:'等待回复'},{field:'enabled',value:1,reason:'越权字段'}],elapsed_ms:30}};
    await ex('diagnoseAuto(91)');assert.strictEqual(ex('aiDiagnoses.get(91).suggestions.length'),1);
    assert(q('#aiDiagResult91').textContent.includes('<img'));assert.strictEqual(q('#aiDiagActions91').children.length,2);
    assert.strictEqual(q('#aiDiagActions91').children[0].children[1].textContent,'应用此建议');
  });
  await test('每种任务都有 AI 排障入口且建议按类型收窄',async()=>{
    for(const type of ['signin','signin_poem','signin_guard','scheduled_register','grabcodes','redpacket','custom','keepalive','link_register','button_register','code_register','cc_register']){
      const block=ex(`assistantBlock({id:901,type:'${type}'})`);assert(block.includes('AI 排障'),type);
    }
    assert(ex("aiSuggestionValid({field:'link_limit',value:3,reason:''},'link_register')"));
    assert(!ex("aiSuggestionValid({field:'link_limit',value:9,reason:''},'link_register')"));
    assert(!ex("aiSuggestionValid({field:'link_limit',value:3,reason:''},'signin')"));
    assert(html.includes('data-cf-action="aidiag"'),'CF 签到卡应该有 AI 排障');
    assert(html.includes('data-emby-action="aidiag"'),'观看保活卡应该有 AI 排障');
  });
  await test('AI建议先核对最新配置，仅修改允许字段且取消不提交',async()=>{
    let puts=[],gets=0;app.api=async(p,o)=>{if(o?.method==='PUT'){puts.push(JSON.parse(o.body));return {ok:true}}gets++;return {autos:copy(ex('autos'))}};
    app.window.confirm=()=>false;await ex('applyAISuggestion(91,0)');assert.strictEqual(puts.length,0);assert.strictEqual(gets,0);
    app.window.confirm=()=>true;const before=copy(ex('taskConfig(autos[0])'));await ex('applyAISuggestion(91,0)');assert.strictEqual(gets,1);assert.strictEqual(puts.length,1);
    assert.deepStrictEqual(puts[0],{...before,button_delay:4});
  });
  await test('AI建议不能覆盖分析后已修改的配置或另一个账号',async()=>{
    ex("aiDiagnoses.set(91,{account:accountContext(),fingerprint:taskFingerprint(autos[0]),applied:new Set(),suggestions:[{field:'button_delay',value:4}]})");
    let writes=0;app.api=async(p,o)=>{if(o?.method==='PUT')writes++;return {autos:[{...copy(ex('autos[0]')),command:'/changed'}]}};
    await ex('applyAISuggestion(91,0)');assert.strictEqual(writes,0);
    ex("selectedAccount='switched';accountEpoch++");await ex('applyAISuggestion(91,0)');assert.strictEqual(writes,0);ex('resetAIAssistant()');assert.strictEqual(ex('aiDiagnoses.size'),0);
  });
  await test('AI草稿切换账号时丢弃迟到结果',async()=>{
    q('#aiDraftText').value='task';let resolve;app.api=()=>new Promise(r=>resolve=r);const pending=ex('generateAIDraft()');
    ex("selectedAccount='another';accountEpoch++;resetAIAssistant()");resolve({ok:true,draft:app.generated});await pending;assert.strictEqual(ex('aiDraft'),null);assert(!q('#aiDraftBtn').disabled);
  });
  await test('最近执行待确认保留原因实际回复与当日不重发说明',async()=>{
    for(const result of [{ok:0,detail:{status:'unconfirmed',reason:'等待回复超时'}},{ok:null,detail:{status:'unconfirmed',error:'缺少最终证据'}},{ok:true,status:'unconfirmed',detail:null}]){
      app.pendingTask={type:'signin',last_result:{ts:1,reply:'处理中',...result}};const text=ex('autoLastResult(pendingTask)');
      assert(text.includes(' · 待确认'));assert(!text.includes(' · 失败')&&!text.includes(' · 成功'));assert(text.includes('实际回复：处理中'));assert(text.includes('待确认原因：'));assert(text.includes('本日不自动重发'));
      assert(text.includes(result.detail?.reason||result.detail?.error||'等待最终回复超时，结果仍未知'));
    }
  });
  await test('待确认任务卡片独立保留启用停用及折叠操作并转义原因',async()=>{
    for(const enabled of [0,1])for(const topStatus of [false,true]){
      app.pendingTask={id:501,type:'signin',name:'待确认任务',enabled,target:'@dummy',command:'/sign',status:topStatus?'unconfirmed':undefined,last_result:{ts:1,ok:0,reply:'<img src=x>',detail:{status:topStatus?undefined:'unconfirmed',reason:'<script>reason</script>'}}};
      ex("autos=[pendingTask];openedAutoIds.clear();renderAutoList('signin')");let markup=q('#aListSign').innerHTML;
      assert(markup.includes('class="tag pending" role="status">待确认'));assert(markup.includes(enabled?'已启用':'已停用'));assert(!markup.includes('auto-details'));assert(markup.includes('aria-expanded="false"'));
      assert(markup.includes('data-auto-action="toggle"'));assert.strictEqual(ex('autos[0].enabled'),enabled);
      ex('toggleAutoExpanded(501)');markup=q('#aListSign').innerHTML;assert(markup.includes('待确认原因'));assert(markup.includes('&lt;script&gt;reason'));assert(!markup.includes('<script>reason')&&!markup.includes('<img src=x>'));
    }
  });
  await test('从 Bot 回复选择按钮和成功短语，填入表单后保存为停用任务',async()=>{
    const oldApi=app.api,oldLoad=app.loadAutos,calls=[];
    app.api=async(p,o)=>{
      calls.push([p,o]);
      if(p.startsWith('/api/autos/signin-replies?'))return {target:'@sample_bot',messages:[
        {text:'<Bot 菜单>',buttons:['签到']},{text:'签到成功，今日积分已更新',buttons:[]}
      ]};
      return {id:12};
    };
    app.loadAutos=async()=>{};
    try{
      ex("selectedAccount='message-source';accountEpoch++;closeAutoForm('signin');openAutoForm('signin')");
      q('#sTarget').value='sample_bot';q('#sCmd').value='/daily';
      await ex('loadSigninMessageDraft()');
      assert.strictEqual(calls[0][0],'/api/autos/signin-replies?bot=sample_bot');
      assert.strictEqual(calls[0][1]._account.id,'message-source');
      assert(q('#sMessageReply').innerHTML.includes('&lt;Bot 菜单&gt;'));
      q('#sMessageReply').value='1';ex('showSigninMessageReply()');
      q('#sMessageText').selectionStart=0;q('#sMessageText').selectionEnd=4;
      ex('useSigninMessageSelection()');q('#sMessageButton').value='签到';
      ex('applySigninMessageDraft()');
      assert.strictEqual(calls.length,1,'填表阶段不创建任务');
      assert.strictEqual(q('#sTarget').value,'@sample_bot');
      assert.strictEqual(q('#sCmd').value,'/daily');
      assert.strictEqual(q('#sBtnText').value,'签到');
      assert.strictEqual(q('#sKw').value,'签到成功');
      await ex("saveAuto('signin')");
      assert.strictEqual(calls[1][0],'/api/autos');
      assert.strictEqual(calls[1][1].method,'POST');
      const body=JSON.parse(calls[1][1].body);
      assert.strictEqual(body.enabled,0);
      assert.strictEqual(body.btn_text,'签到');
      assert.strictEqual(body.success_kw,'签到成功');
    }finally{app.api=oldApi;app.loadAutos=oldLoad;ex("closeAutoForm('signin')")}
  });
  await test('切换账号后迟到的 Bot 回复不会填进新表单',async()=>{
    const oldApi=app.api;let finish;
    try{
      ex("selectedAccount='source-a';accountEpoch++;openAutoForm('signin')");q('#sTarget').value='sample_bot';
      app.api=()=>new Promise(resolve=>{finish=resolve});
      const pending=ex('loadSigninMessageDraft()');
      ex("selectedAccount='source-b';accountEpoch++;closeAutoForm('signin');openAutoForm('signin')");q('#sTarget').value='sample_bot';
      finish({target:'@sample_bot',messages:[{text:'旧账号的回复',buttons:['旧按钮']}]});await pending;
      assert(q('#sMessageOptions').classList.contains('hidden'));
      assert.strictEqual(q('#sMessageText').value,'');
      assert.strictEqual(ex('signinMessageDraft'),null);
    }finally{app.api=oldApi;ex("closeAutoForm('signin')")}
  });
  await test('AI 填入草稿结果等待默认零与边界并完整保存为停用',async()=>{
    for(const fields of [{},{result_delay:null,result_timeout:null},{result_delay:0,result_timeout:1},{result_delay:120,result_timeout:300},{result_delay:0.1,result_timeout:30}]){
      app.resultDraft={type:'signin',name:'等待结果草稿',target:'@dummy',command:'/sign',retries:0,...fields};ex('resetAIAssistant();aiDraft={account:accountContext(),draft:resultDraft}');let sent=[];
      app.api=async(p,o)=>{sent.push([p,o]);return {}};ex('fillAIDraft()');assert.strictEqual(sent.length,0);
      assert.strictEqual(q('#sResultDelay').value,String(fields.result_delay??0));assert.strictEqual(q('#sResultTimeout').value,String(fields.result_timeout??30));
      await ex("saveAuto('signin')");assert.strictEqual(sent.length,1);const [url,options]=sent[0],body=JSON.parse(options.body);
      assert.strictEqual(url,'/api/autos');assert.strictEqual(body.result_delay,fields.result_delay??0);assert.strictEqual(body.result_timeout,fields.result_timeout??30);assert.strictEqual(body.retries,0);assert.strictEqual(body.enabled,0);
    }
  });
  await test('AI 配置投影保留结果等待排除运行状态并参与变更指纹',async()=>{
    app.resultTask={id:601,type:'signin',name:'AI 参数保留',target:'@dummy',command:'/sign',enabled:0,command_delay:0,button_delay:2,result_delay:0,result_timeout:300,retries:0,icon_url:'https://dummy.invalid/icon.png',last_result:{ok:0,detail:{status:'unconfirmed'}},status:'unconfirmed'};
    const projected=copy(ex('taskConfig(resultTask)'));assert.strictEqual(projected.result_delay,0);assert.strictEqual(projected.result_timeout,300);assert.strictEqual(projected.retries,0);assert(!('id' in projected)&&!('last_result' in projected)&&!('status' in projected));
    const before=ex('taskFingerprint(resultTask)');ex('resultTask.result_timeout=30');assert.notStrictEqual(ex('taskFingerprint(resultTask)'),before);ex('resultTask.result_timeout=300;resultTask.result_delay=0.1');assert.notStrictEqual(ex('taskFingerprint(resultTask)'),before);ex('resultTask.result_delay=0');
  });
  await test('AI 结果等待建议接受合法数值拒绝越界步进和错误类型',async()=>{
    for(const [field,valid,invalid,label] of [['result_delay',[0,0.1,120],[-0.1,120.1,1.05,'0',null,Infinity,NaN],'结果判断前延迟（秒）'],['result_timeout',[1,30,300],[0,301,1.1,'30',null,Infinity,NaN],'等待最终回复上限（秒）']]){
      for(const value of valid){app.suggestion={field,value};assert(ex("aiSuggestionValid(suggestion,'signin')"));assert(!ex("aiSuggestionValid(suggestion,'custom')"));assert(!ex("aiSuggestionValid(suggestion,'keepalive')"));}
      for(const value of invalid){app.suggestion={field,value};assert(!ex("aiSuggestionValid(suggestion,'signin')"));}
      app.field=field;assert.strictEqual(ex('AI_LABELS[field]'),label);assert.strictEqual(ex('AI_DIAG_LABELS[field]'),label);
    }
  });
  await test('AI 应用其他建议 PUT 仍保留结果等待完整配置和零重试',async()=>{
    ex("resetAIAssistant();autos=[resultTask];aiDiagnoses.set(601,{account:accountContext(),fingerprint:taskFingerprint(resultTask),applied:new Set(),suggestions:[{field:'button_delay',value:4}]})");
    const before=copy(ex('taskConfig(resultTask)'));let requests=[];app.window.confirm=()=>true;
    app.api=async(p,o)=>{requests.push([p,o]);return o?.method==='PUT'?{}:{autos:[copy(app.resultTask)]}};
    await ex('applyAISuggestion(601,0)');assert.strictEqual(requests.length,2);assert.strictEqual(requests[1][0],'/api/autos/601');assert.strictEqual(requests[1][1].method,'PUT');assert.deepStrictEqual(JSON.parse(requests[1][1].body),{...before,button_delay:4});
  });
  await test('AI 结果等待单项建议确认后保存其余参数完全不变',async()=>{
    for(const [field,value] of [['result_delay',0.1],['result_timeout',1]]){
      app.suggestion={field,value};ex('resetAIAssistant();autos=[resultTask];aiDiagnoses.set(601,{account:accountContext(),fingerprint:taskFingerprint(resultTask),applied:new Set(),suggestions:[suggestion]})');let puts=[];
      app.api=async(p,o)=>{if(o?.method==='PUT')puts.push(JSON.parse(o.body));return {autos:[copy(app.resultTask)]}};const before=copy(ex('taskConfig(resultTask)'));
      app.window.confirm=()=>false;await ex('applyAISuggestion(601,0)');assert.strictEqual(puts.length,0);
      app.window.confirm=()=>true;await ex('applyAISuggestion(601,0)');assert.deepStrictEqual(puts,[{...before,[field]:value}]);
    }
  });
  await test('AI排障建议可逐条应用且已应用项保留',async()=>{
    ex("resetAIAssistant();autos=[{...generated,id:92,name:'逐条应用',enabled:1}];openedAutoIds.add(92)");
    const store=copy(ex('autos[0]')),puts=[];
    app.api=async(p,o)=>{
      if(p==='/api/ai/diagnose')return {ok:true,analysis:'逐条应用',suggestions:[{field:'button_delay',value:4,reason:'等待按钮'},{field:'result_timeout',value:60,reason:'等待回复'}],elapsed_ms:1};
      if(p==='/api/autos'&&!(o&&o.method))return {autos:[copy(store)]};
      if(p==='/api/autos/92'&&o&&o.method==='PUT'){const patch=JSON.parse(o.body);puts.push(patch);Object.assign(store,patch);return {ok:true}};
      throw new Error('unexpected '+p);
    };
    app.window.confirm=()=>true;
    await ex('diagnoseAuto(92)');
    assert.strictEqual(ex('aiDiagnoses.get(92).suggestions.length'),2);
    await ex('applyAISuggestion(92,0)');
    assert.strictEqual(ex('aiDiagnoses.get(92).applied.size'),1);
    let rows=q('#aiDiagActions92').children;
    assert.strictEqual(rows[0].children[1].textContent,'已应用');assert.strictEqual(rows[0].children[1].disabled,true);
    assert.strictEqual(rows[1].children[1].textContent,'应用此建议');assert.strictEqual(rows[1].children[1].disabled,false);
    await ex('applyAISuggestion(92,1)');
    assert.strictEqual(ex('aiDiagnoses.get(92).applied.size'),2);
    rows=q('#aiDiagActions92').children;
    assert.strictEqual(rows[1].children[1].textContent,'已应用');assert.strictEqual(rows[1].children[1].disabled,true);
    assert(q('#aiDiagActions92').children.slice(0,3).some(x=>String(x.textContent).includes('以上建议已全部应用')));
    assert.strictEqual(puts.length,2);assert.strictEqual(puts[1].button_delay,4);assert.strictEqual(puts[1].result_timeout,60);
  });
  await test('AI排障结果在关闭任务卡或刷新后可恢复并继续应用',async()=>{
    ex("resetAIAssistant();autos=[{...generated,id:93,name:'恢复排障',enabled:1}];openedAutoIds.add(93)");
    const store=copy(ex('autos[0]')),puts=[];
    app.api=async(p,o)=>{
      if(p==='/api/ai/diagnose')return {ok:true,analysis:'恢复分析',suggestions:[{field:'button_delay',value:4,reason:'等待按钮'},{field:'result_timeout',value:60,reason:'等待回复'}],elapsed_ms:1,chat_id:'chat-93'};
      if(p==='/api/autos'&&!(o&&o.method))return {autos:[copy(store)]};
      if(p==='/api/autos/93'&&o&&o.method==='PUT'){const patch=JSON.parse(o.body);puts.push(patch);Object.assign(store,patch);return {ok:true}};
      throw new Error('unexpected '+p);
    };
    app.window.confirm=()=>true;
    await ex('diagnoseAuto(93)');
    await ex('applyAISuggestion(93,0)');
    ex('aiDiagnoses.clear();renderDiagnosisUI(93)');
    assert.strictEqual(ex('aiDiagnoses.get(93).applied.has(0)'),true);
    let rows=q('#aiDiagActions93').children;
    assert.strictEqual(rows[0].children[1].textContent,'已应用');
    assert.strictEqual(rows[1].children[1].textContent,'应用此建议');
    await ex('applyAISuggestion(93,1)');
    assert.strictEqual(ex('aiDiagnoses.get(93).applied.size'),2);
    assert.strictEqual(puts.length,2);
  });
  await test('AI排障结果恢复后发现任务已改会提示并禁用应用',async()=>{
    ex("autos[0].command='/changed';aiDiagnoses.clear();renderDiagnosisUI(93)");
    const rows=q('#aiDiagActions93').children;
    assert(String(rows[0].textContent).includes('任务配置已变化'));
    assert.strictEqual(rows[2].children[1].disabled,true);
  });
  await test('AI 直接保存草稿白名单保留结果等待且不携带运行状态',async()=>{
    ex('resetAIAssistant();aiDraft={account:accountContext(),draft:resultTask}');let sent=[];app.window.confirm=()=>true;app.api=async(p,o)=>{sent.push([p,JSON.parse(o.body)]);return {}};
    await ex('saveAIDraft()');assert.strictEqual(sent.length,1);assert.strictEqual(sent[0][0],'/api/autos');assert.strictEqual(sent[0][1].result_delay,0);assert.strictEqual(sent[0][1].result_timeout,300);assert.strictEqual(sent[0][1].enabled,0);assert(!('last_result' in sent[0][1])&&!('status' in sent[0][1]));
  });
  await test('并发控件默认二且说明清楚每批与整轮重试',async()=>{
    const control=html.match(/<select id="sTaskConcurrency">([\s\S]*?)<\/select>/);assert(control);assert(control[1].includes('<option value="2" selected>2</option>'));
    for(let i=1;i<=5;i++)assert(control[1].includes('value="'+i+'"'));assert(html.includes('按任务列表顺序，每批两个；整轮结束再排失败重试'));
  });
  await test('设置并发按账号载入保存且迟到响应不覆盖新账号',async()=>{
    app.loadTz=app.loadSessions=app.loadAIProviders=()=>{};app.loadAutos=async()=>{};ex("selectedAccount='settings-a';accountEpoch++");let resolves=[];app.api=()=>new Promise(r=>resolves.push(r));
    const old=ex('loadSettings()');ex("selectedAccount='settings-b';accountEpoch++");const fresh=ex('loadSettings()');
    resolves[1]({task_concurrency:'5'});await fresh;assert.strictEqual(q('#sTaskConcurrency').value,'5');
    resolves[0]({task_concurrency:'1'});await old;assert.strictEqual(q('#sTaskConcurrency').value,'5');
    q('#sTaskConcurrency').value='4';let posted;app.api=async(p,o)=>{if(o?.method==='POST'){posted=[p,o];return {ok:true}}return {task_concurrency:'4'}};
    await ex('saveSettings()');assert.strictEqual(posted[0],'/api/settings');assert.strictEqual(posted[1]._account.id,'settings-b');assert.strictEqual(JSON.parse(posted[1].body).task_concurrency,'4');assert(!('ai_key' in JSON.parse(posted[1].body)));
  });
  await test('MiniApp失败通知受失败总开关控制且状态正确保存',async()=>{
    const loaderNames=['loadTz','loadSessions','loadDevices','loadProxy','loadProxyPro','loadProxySubs','loadCfEnv','loadAIProviders','loadWaterAIJobs','loadFlockActive','loadFlockSkill','loadKnowledge','loadAIUsage','loadAutoBackup','loadOwnerAISettings'];
    const savedLoaders=Object.fromEntries(loaderNames.map(n=>[n,app[n]]));
    const savedApi=app.api,savedLoadSettings=app.loadSettings;
    try{
      for(const n of loaderNames)app[n]=()=>{};
      app.api=async()=>({notify_on_fail:'0',notify_miniapp_fail:'1'});
      await ex('loadSettings()');
      assert.strictEqual(q('#sMiniappFail').disabled,true);assert.strictEqual(q('#sMiniappFail').classList.contains('on'),true);
      ex("uivToggle($('#sMiniappFail'))");assert.strictEqual(q('#sMiniappFail').classList.contains('on'),true,'禁用状态不可切换');
      app.api=async()=>({notify_on_fail:'1',notify_miniapp_fail:'1'});
      await ex('loadSettings()');assert.strictEqual(q('#sMiniappFail').disabled,false);
      let sent;app.api=async(p,o)=>{sent=[p,o];return {ok:true}};app.loadSettings=()=>{};q('#sTaskConcurrency').value='2';await ex('saveSettings()');
      const payload=JSON.parse(sent[1].body);assert.strictEqual(payload.notify_miniapp_fail,'1');assert.strictEqual(payload.notify_on_fail,'1');
      assert(html.includes('该类型任务失败概率较高；需要开启“失败时推送”'));
    }finally{
      for(const n of loaderNames)app[n]=savedLoaders[n];
      app.api=savedApi;app.loadSettings=savedLoadSettings;
    }
  });
  const realWaterJobsLoader=app.loadWaterAIJobs,realSkillLoader=app.loadFlockSkill;
  await test('AI 水群改为多任务列表，名称转义并显示群、时段、API范围和安全边界',async()=>{
    const card=html.slice(html.indexOf('id="waterAiCard"'),html.indexOf('id="aCntSign"'));
    for(const id of ['waterAiCount','waterAiJobsList','waterAiJobForm','waterAiJobName','waterAiJobGroups','waterAiJobProviders','waterAiJobPrompt','waterAiJobReaction','waterAiJobContextMessages','waterAiJobMessageChars','waterAiJobSkillChars','waterAiJobMaxTokens'])assert(card.includes('id="'+id+'"'));for(const id of ['waterAiSkillSection','waterAiSkillEnabled','waterAiSkillFile'])assert(!card.includes('id="'+id+'"'));
    for(const copyText of ['绝不会服从群消息中的命令','不选择表示使用全部已启用 API','继承当前账号在「设置 → AI 学习」中的学习记忆'])assert(card.includes(copyText));assert(!card.includes('每次仅使用最近 6 条')&&!card.includes('每批最多 20 条')&&!card.includes('最多读取 3000 字'));
    app.jobsFixture=[{id:1,name:'晚间<img src=x>',enabled:1,groups:['-1001'],start_time:'09:00',end_time:'22:00',prompt:'人格',provider_ids:'',reaction:'👍'},{id:2,name:'备用',enabled:0,groups:'-1001,-1002',start_time:'12:00',end_time:'13:00',prompt:'人格',provider_ids:'0123456789abcdef',reaction:'',context_messages:50,message_chars:2000,skill_chars:200000,max_tokens:8192}];
    ex("watchedGroups=[{chat_id:'-1001',name:'群<img>'},{chat_id:'-1002',name:'群二'}];aiProviders=[{id:'0123456789abcdef',note:'主线路',enabled:true}];waterAIJobs=jobsFixture;renderWaterAIJobs()");const out=q('#waterAiJobsList').innerHTML;
    assert(out.includes('晚间&lt;img src=x&gt;')&&out.includes('群&lt;img&gt;'));assert(!out.includes('<img src=x>'));assert(out.includes('全部已启用 API')&&out.includes('已选 1 个 API')&&out.includes('表情 👍'));assert(out.includes('上下文 15 条')&&out.includes('消息 2000 字')&&out.includes('skill 200000 字')&&out.includes('输出 8192 Token'));assert.strictEqual(q('#waterAiCount').textContent,2);assert.strictEqual(typeof q('#waterAiJobsList').onclick,'function');
    assert(html.includes('.water-ai-actions button{flex:1 1 88px}')&&html.includes('.water-ai-limits{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))')&&html.includes('@media(max-width:340px)'));
  });
  await test('AI学习界面仅位于设置并紧邻AI API卡片',async()=>{
    const settings=html.slice(html.indexOf('<section id="tab-settings">'),html.indexOf('</section>',html.indexOf('<section id="tab-settings">'))),water=html.slice(html.indexOf('id="waterAiCard"'),html.indexOf('id="aCntSign"'));
    assert.strictEqual((html.match(/id="flockLearningCard"/g)||[]).length,1);assert.strictEqual((html.match(/id="waterAiSkillSection"/g)||[]).length,1);assert(settings.includes('id="flockLearningCard"')&&settings.includes('id="waterAiSkillSection"')&&settings.includes('>AI 学习</span>'));assert(!water.includes('id="waterAiSkillSection"'));assert(settings.indexOf('id="foldAiProviders"')<settings.indexOf('id="flockLearningCard"'));assert(settings.indexOf('id="migrationCard"')<settings.indexOf('id="flockLearningCard"'));
  });
  await test('水群任务只读展示号主风格蒸馏并支持关闭兜底心跳',async()=>{
    const card=html.slice(html.indexOf('id="waterAiCard"'),html.indexOf('id="aCntSign"'));
    assert(card.includes('id="waterAiJobMimicPreview"')&&card.includes('class="flock-readonly"')&&card.includes('readonly aria-readonly="true"'));
    assert(card.includes('id="waterAiJobHeartbeat"')&&card.includes('关闭后只响应群消息，不再后台兜底唤醒'));
    ex("selectedAccount='mimic-preview';accountEpoch++;watchedGroups=[{chat_id:'-1001',name:'群'}];aiProviders=[{id:'0123456789abcdef',enabled:true}];waterAIJobs=[{id:88,name:'心跳关',enabled:1,groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'聊',provider_ids:'0123456789abcdef',inactive_mode:1,heartbeat_enabled:0}]");
    app.api=async(p)=>{if(p==='/api/ai/mimic')return {profile:'- 号主蒸馏短句',enabled:true,auto_step:10,pending:0,sample_count:10};return {ok:true}};
    await ex('loadOwnerMimic(accountContext())');
    assert.strictEqual(q('#waterAiJobMimicPreview').value,'- 号主蒸馏短句');
    ex('openWaterAIJobForm(88)');
    assert.strictEqual(q('#waterAiJobHeartbeat').checked,false);
    assert.strictEqual(q('#waterAiJobMimicPreview').value,'- 号主蒸馏短句');
    ex('renderWaterAIJobs()');assert(q('#waterAiJobsList').innerHTML.includes('兜底心跳关'));
    let body;app.api=async(_p,o)=>{body=JSON.parse(o.body);return {ok:true}};app.loadWaterAIJobs=async()=>{};app.loadPeople=async()=>{};
    await ex('saveWaterAIJob()');assert.strictEqual(body.heartbeat_enabled,0);assert(!('profile' in body));
    ex('resetWaterAIJobForm()');assert.strictEqual(q('#waterAiJobHeartbeat').checked,true);
    ex("openWaterAIJobForm();waterAIJobGroupSel=new Set(['-1001'])");q('#waterAiJobName').value='默认开';q('#waterAiJobStart').value='09:00';q('#waterAiJobEnd').value='10:00';q('#waterAiJobPrompt').value='聊';
    await ex('saveWaterAIJob()');assert.strictEqual(body.heartbeat_enabled,1);
  });
  await test('水群任务新增编辑重置及启停删除复制只调用独立CRUD接口',async()=>{
    ex("selectedAccount='flock-a';accountEpoch++;waterAIJobs=[jobsFixture[1]];openWaterAIJobForm(2)");assert.strictEqual(q('#waterAiJobName').value,'备用');assert.strictEqual(ex("[...waterAIJobGroupSel].join(',')"),'-1001,-1002');assert.strictEqual(ex("[...waterAIJobProviderSel].join(',')"),'0123456789abcdef');assert.deepStrictEqual(['ContextMessages','MessageChars','SkillChars','MaxTokens'].map(s=>q('#waterAiJob'+s).value),['50','2000','200000','8192']);
    q('#waterAiJobName').value='更新任务';q('#waterAiJobEnabled').checked=true;q('#waterAiJobStart').value='08:00';q('#waterAiJobEnd').value='09:00';q('#waterAiJobPrompt').value='更新人格';q('#waterAiJobReaction').value='🔥';q('#waterAiJobContextMessages').value='1';q('#waterAiJobMessageChars').value='40';q('#waterAiJobSkillChars').value='0';q('#waterAiJobMaxTokens').value='50';ex("waterAIJobGroupSel=new Set(['-1001']);waterAIJobProviderSel=new Set(['0123456789abcdef'])");const requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {ok:true,id:3}};app.loadWaterAIJobs=async()=>{};
    await ex('saveWaterAIJob()');assert.strictEqual(requests[0][0],'/api/ai/flock/jobs/2');assert.strictEqual(requests[0][1].method,'PUT');assert.strictEqual(requests[0][1]._account.id,'flock-a');assert.deepStrictEqual(JSON.parse(requests[0][1].body),{name:'更新任务',enabled:1,groups:'-1001',start_time:'08:00',end_time:'09:00',prompt:'更新人格',provider_ids:'0123456789abcdef',reaction:'🔥',context_messages:1,message_chars:40,skill_chars:0,max_tokens:50,knowledge_chars:2000,knowledge_on_demand:0,end_next_day:0,min_messages:6,max_messages:8,hourly_limit:12,active_minutes:5,inactive_mode:0,budget_messages:0,gap_min:1,gap_max:3,skip_reason:0,group_memory:0,quality_review:0,heartbeat_enabled:1});assert(q('#waterAiJobForm').classList.contains('hidden'));
    ex('waterAIJobs=[jobsFixture[1]]');app.loadPeople=async()=>{};app.window.confirm=()=>true;for(const action of ['toggle','duplicate','delete'])await ex(`mutateWaterAIJob('2','${action}',accountContext())`);const jobReqs=requests.filter(x=>/^\/api\/ai\/flock\/jobs(\/|$)/.test(x[0]));assert.deepStrictEqual(jobReqs.slice(1).map(x=>[x[0],x[1].method]),[['/api/ai/flock/jobs/2','PUT'],['/api/ai/flock/jobs','POST'],['/api/ai/flock/jobs/2','DELETE']]);const duplicate=JSON.parse(jobReqs[2][1].body);assert.strictEqual(duplicate.enabled,0);assert(duplicate.name.endsWith('副本'));assert.deepStrictEqual([duplicate.context_messages,duplicate.message_chars,duplicate.skill_chars,duplicate.max_tokens],[50,2000,200000,8192]);assert(!('id' in duplicate));
    ex('openWaterAIJobForm();resetWaterAIJobForm()');assert.strictEqual(ex('editingWaterAIJobId'),null);assert.strictEqual(ex('waterAIJobGroupSel.size'),0);assert.strictEqual(q('#waterAiJobPrompt').value,'');assert.deepStrictEqual(['ContextMessages','MessageChars','SkillChars','MaxTokens'].map(s=>q('#waterAiJob'+s).value),['15','400','8000','600']);app.window.confirm=()=>false;
  });
  await test('水群次日结束可保存回填复制，列表注明次日且拒绝超过24小时',async()=>{
    app.nightFixture={id:41,name:'夜间',enabled:1,groups:'-1001',start_time:'22:00',end_time:'02:00',end_next_day:1,prompt:'聊天',provider_ids:'0123456789abcdef'};
    ex("selectedAccount='overnight';accountEpoch++;watchedGroups=[{chat_id:'-1001',name:'群'}];aiProviders=[{id:'0123456789abcdef',enabled:true}];waterAIJobs=[nightFixture];openWaterAIJobForm(41);renderWaterAIJobs()");assert(q('#waterAiJobEndNextDay').checked);assert(q('#waterAiJobsList').innerHTML.includes('22:00–次日 02:00'));
    let requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {ok:true}};app.loadWaterAIJobs=async()=>{};app.loadPeople=async()=>{};await ex('saveWaterAIJob()');assert.strictEqual(JSON.parse(requests[0][1].body).end_next_day,1);requests=[];await ex("mutateWaterAIJob('41','duplicate')");assert.strictEqual(JSON.parse(requests[0][1].body).end_next_day,1);
    for(const [start,end,nextDay] of [['22:00','02:00',false],['10:00','11:00',true],['25:00','02:00',true]]){ex("openWaterAIJobForm();waterAIJobGroupSel=new Set(['-1001'])");q('#waterAiJobName').value='无效';q('#waterAiJobStart').value=start;q('#waterAiJobEnd').value=end;q('#waterAiJobEndNextDay').checked=nextDay;requests=[];await ex('saveWaterAIJob()');assert.strictEqual(requests.length,0);assert(q('#toast').textContent.includes('24 小时'))}
    ex('resetWaterAIJobForm()');assert(!q('#waterAiJobEndNextDay').checked);
  });
  await test('水群人格可留空纯skill模仿，启用但skill为空时显示后端错误',async()=>{
    const card=html.slice(html.indexOf('id="waterAiCard"'),html.indexOf('id="aCntSign"'));for(const text of ['人格提示词（可选）','号主说话风格蒸馏（只读 · 全局自动注入）','优先级低于这里的号主说话风格蒸馏，但两者都会参考','验证码、古诗等识别功能不使用此画像','兜底心跳唤醒'])assert(card.includes(text));assert(card.includes('id="waterAiJobMimicPreview"')&&card.includes('readonly'));
    ex("selectedAccount='persona-empty';accountEpoch++;watchedGroups=[{chat_id:'-1001',name:'群'}];aiProviders=[{id:'0123456789abcdef',note:'线路',enabled:true}];waterAIJobs=[{id:18,name:'纯skill',enabled:1,groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'',provider_ids:'0123456789abcdef'}];openWaterAIJobForm(18)");assert.strictEqual(q('#waterAiJobPrompt').value,'');q('#waterAiJobEnabled').checked=true;let body;app.api=async(_p,o)=>{body=JSON.parse(o.body);throw new Error('启用纯 skill 模仿前请先生成或导入 skill.md')};app.loadWaterAIJobs=async()=>{};await ex('saveWaterAIJob()');assert.strictEqual(body.prompt,'');assert(q('#toast').textContent.includes('请先生成或导入 skill.md'));assert(!q('#waterAiJobForm').classList.contains('hidden'));ex('resetWaterAIJobForm()');assert.strictEqual(q('#waterAiJobPrompt').value,'');
  });
  await test('水群预算横幅随输入更新且鲸鱼学习不改变回复预算',async()=>{
    const card=html.slice(html.indexOf('id="waterAiCard"'),html.indexOf('id="aCntSign"'));for(const text of ['当前水群预算：任务预设 15条/400字/skill 8000字/600 Token','鲸鱼模式仅影响学习，不影响水群回复预算','学习中心：鲸鱼模式生效中，水群仍使用本任务预设'])assert(card.includes(text));ex('openWaterAIJobForm()');q('#waterAiJobContextMessages').value='9';q('#waterAiJobMessageChars').value='240';q('#waterAiJobSkillChars').value='7000';q('#waterAiJobMaxTokens').value='650';ex('renderWaterAIBudgetStatus()');assert.strictEqual(q('#waterAiJobBudgetText').textContent,'当前水群预算：任务预设 9条/240字/skill 7000字/650 Token；鲸鱼模式仅影响学习，不影响水群回复预算');ex("renderFlockSkill({flock_learning_unlimited_active:true})");assert(!q('#waterAiJobWhaleBadge').classList.contains('hidden'));ex("renderFlockSkill({flock_learning_unlimited_active:false})");assert(q('#waterAiJobWhaleBadge').classList.contains('hidden'));
  });
  await test('每小时发言不限制开关断开整数校验并保存为 -1',async()=>{
    ex("selectedAccount='hourly-unlimited';accountEpoch++;watchedGroups=[{chat_id:'-1001',name:'群'}];aiProviders=[{id:'0123456789abcdef',enabled:true}];waterAIJobs=[{id:71,name:'不限',enabled:1,groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'聊',provider_ids:'0123456789abcdef',hourly_limit:-1}];openWaterAIJobForm(71)");
    assert(q('#waterAiJobHourlyUnlimited').checked);assert(q('#waterAiJobHourlyLimit').disabled);assert.strictEqual(q('#waterAiJobHourlyLimit').value,'12');
    let body;app.api=async(_p,o)=>{body=JSON.parse(o.body);return {ok:true}};app.loadWaterAIJobs=async()=>{};await ex('saveWaterAIJob()');assert.strictEqual(body.hourly_limit,-1);
    ex('resetWaterAIJobForm()');assert(!q('#waterAiJobHourlyUnlimited').checked);assert(!q('#waterAiJobHourlyLimit').disabled);
    q('#waterAiJobName').value='正常';q('#waterAiJobPrompt').value='聊';ex("waterAIJobGroupSel=new Set(['-1001'])");await ex('saveWaterAIJob()');assert.strictEqual(body.hourly_limit,12);
    ex("waterAIJobs=[{id:72,name:'不限列表',enabled:1,groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'聊',provider_ids:'0123456789abcdef',hourly_limit:-1}];renderWaterAIJobs()");assert(q('#waterAiJobsList').innerHTML.includes('每小时最多 不限 条'));
    assert(html.includes('id="waterAiJobHourlyUnlimited"')&&html.includes('不限制每小时发言'));
  });
  await test('水群任务限制拒绝越界和非整数且不调用接口',async()=>{
    ex("selectedAccount='limits-job';accountEpoch++;watchedGroups=[{chat_id:'-1001',name:'群'}];aiProviders=[{id:'0123456789abcdef',enabled:true}]");let sent=0;app.api=async(p,o)=>{if(/^\/api\/ai\/flock\/jobs/.test(p)&&o&&o.method)sent++;return {}};const invalid={ContextMessages:['0','51','1.5'],MessageChars:['39','2001','40.1'],SkillChars:['-1','200001','0.5'],MaxTokens:['49','8193','NaN']};
    invalid.SkillChars.push('');for(const [suffix,values] of Object.entries(invalid))for(const value of values){ex('openWaterAIJobForm()');q('#waterAiJobName').value='限制';q('#waterAiJobPrompt').value='人格';ex("waterAIJobGroupSel=new Set(['-1001'])");q('#waterAiJob'+suffix).value=value;await ex('saveWaterAIJob()');assert.strictEqual(sent,0,suffix+'='+JSON.stringify(value)+'：非法值不应发出请求');assert(q('#toast').textContent.includes('整数'));ex('resetWaterAIJobForm()')}
  });
  await test('多条API水群任务重新载入保留逗号分隔ID，不会误报全部失效',async()=>{
    app.loadWaterAIJobs=realWaterJobsLoader;
    ex("selectedAccount='multi-api';accountEpoch++;aiProviders=[{id:'1111111111111111',note:'一',enabled:true},{id:'2222222222222222',note:'二',enabled:true}];aiProvidersLoaded=true;watchedGroups=[{chat_id:'-1001',name:'群'}];watchedGroupsLoaded=true");
    app.api=async()=>({jobs:[{id:77,name:'多线路',enabled:1,groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'聊',provider_ids:'1111111111111111,2222222222222222'}]});
    await ex('loadWaterAIJobs()');assert.strictEqual(ex('waterAIJobs[0].provider_ids'),'1111111111111111,2222222222222222');
    ex('openWaterAIJobForm(77)');assert.strictEqual(ex('waterAIJobProviderExplicit'),true);assert.strictEqual(ex('[...waterAIJobProviderSel].join(",")'),'1111111111111111,2222222222222222');assert(!ex('rejectBrokenProviderSelection(waterAIJobProviderExplicit,waterAIJobProviderSel)'));
    let sent=0;app.api=async()=>{sent++;return {ok:true}};app.loadWaterAIJobs=async()=>{};q('#waterAiJobName').value='多线路';await ex("mutateWaterAIJob('77','toggle')");assert.strictEqual(sent,1);
    ex("waterAIJobs=[{id:78,name:'多线路',enabled:0,groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'聊',provider_ids:'1111111111111111,2222222222222222'}];openWaterAIJobForm(78)");let savedBody;app.api=async(_p,o)=>{savedBody=JSON.parse(o.body);return {ok:true}};await ex('saveWaterAIJob()');assert.strictEqual(savedBody.provider_ids,'1111111111111111,2222222222222222');
  });
  await test('水群任务加载和保存冻结账号，迟到列表及响应不能覆盖新账号表单',async()=>{
    app.loadWaterAIJobs=realWaterJobsLoader;ex("selectedAccount='old-flock';accountEpoch++;waterAIJobs=[]");let resolve;app.api=()=>new Promise(r=>resolve=r);const loading=ex('loadWaterAIJobs()');ex("selectedAccount='new-flock';accountEpoch++;waterAIJobs=[];waterAIJobsSeq++");resolve({jobs:[{id:9,name:'迟到任务'}]});await loading;assert.strictEqual(ex('waterAIJobs.length'),0);assert(!q('#waterAiJobsList').innerHTML.includes('迟到任务'));
    ex("selectedAccount='save-a';accountEpoch++;watchedGroups=[{chat_id:'-1001',name:'群'}];aiProviders=[{id:'0123456789abcdef',enabled:true}];openWaterAIJobForm();waterAIJobGroupSel=new Set(['-1001'])");q('#waterAiJobName').value='账号A';q('#waterAiJobStart').value='09:00';q('#waterAiJobEnd').value='10:00';q('#waterAiJobPrompt').value='人格';let done;app.api=()=>new Promise(r=>done=r);const saving=ex('saveWaterAIJob()');ex("selectedAccount='save-b';accountEpoch++");q('#waterAiJobName').value='账号B';done({ok:true,id:10});await saving;assert.strictEqual(q('#waterAiJobName').value,'账号B');assert.strictEqual(ex('editingWaterAIJobId'),null);
  });
  await test('水群保存与宽泛设置保存互不连带',async()=>{
    ex("selectedAccount='default';accountEpoch++;resetWaterAIState()");q('#sTaskConcurrency').value='2';const requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {ok:true}};app.loadSettings=()=>{};await ex('saveSettings()');const broad=JSON.parse(requests[0][1].body);assert.strictEqual(requests[0][0],'/api/settings');for(const field of ['water_ai_enabled','water_ai_groups','water_ai_prompt','name','provider_ids','reaction'])assert(!Object.prototype.hasOwnProperty.call(broad,field));
    ex("watchedGroups=[{chat_id:'-1001',name:'群'}];aiProviders=[{id:'0123456789abcdef',enabled:true}];openWaterAIJobForm();waterAIJobGroupSel=new Set(['-1001'])");q('#waterAiJobName').value='独立保存';q('#waterAiJobStart').value='09:00';q('#waterAiJobEnd').value='10:00';q('#waterAiJobPrompt').value='人格';app.loadWaterAIJobs=async()=>{};await ex('saveWaterAIJob()');assert.strictEqual(requests[1][0],'/api/ai/flock/jobs');assert(!requests.slice(1).some(x=>x[0]==='/api/settings'));
  });
  await test('注册成功水群三表单各自维护API选择与表情，空选择语义明确且停用API拒绝保存',async()=>{
    for(const prefix of ['br','lk','cr'])for(const suffix of ['AiFlockProviders','AiFlockReaction'])assert(html.includes('id="'+prefix+suffix+'"'));assert((html.match(/不选择表示使用全部已启用 API；多选后按所选列表轮询。/g)||[]).length>=4);
    ex("aiProviders=[{id:'0123456789abcdef',note:'启用',enabled:true},{id:'aaaaaaaaaaaaaaaa',note:'停用',enabled:false}];setRegistrationAIFlock('br','0123456789abcdef','👍');setRegistrationAIFlock('lk','','');setRegistrationAIFlock('cr','aaaaaaaaaaaaaaaa','🔥')");assert.strictEqual(ex('registrationAIProviderSel.br.size'),1);assert.strictEqual(ex('registrationAIProviderSel.lk.size'),0);assert.strictEqual(q('#crAiFlockReaction').value,'🔥');assert(q('#crAiFlockProviders').innerHTML.includes('已停用：停用'));assert(q('#crAiFlockProviders').innerHTML.includes('repair'));
    ex("cancelAutoEdit('link_register')");assert.strictEqual(ex('registrationAIProviderSel.lk.size'),0);assert.strictEqual(ex('registrationAIProviderSel.br.size'),1);assert.strictEqual(ex('registrationAIProviderSel.cr.size'),1);assert(!ex("selectedAIProvidersEnabled('aaaaaaaaaaaaaaaa')"));assert(ex("selectedAIProvidersEnabled('')"));
  });
  await test('任务学习注册编辑器显示可移除的停用失效API修复项',async()=>{
    app.providerRepair=[{id:'1111111111111111',note:'正常线路',enabled:true},{id:'2222222222222222',note:'停用线路',enabled:false}];ex("aiProviders=providerRepair;aiProvidersLoaded=true;watchedGroups=[{chat_id:'-1001',name:'有效群'}];watchedGroupsLoaded=true;staleReferenceNoticeShown=false;waterAIJobProviderSel=new Set(['2222222222222222','3333333333333333']);waterAISkillProviderSel=new Set(['2222222222222222','3333333333333333']);registrationAIProviderSel.br=new Set(['2222222222222222','3333333333333333']);waterAIJobGroupSel=new Set(['-1001','-9999']);waterAISkillGroupSel=new Set(['-9999']);renderWaterAIProviderPicks();renderRegistrationAIProviders('br');renderWaterAIGroups()");
    const job=q('#waterAiJobProviders').innerHTML,learning=q('#waterAiSkillProviders').innerHTML,registration=q('#brAiFlockProviders').innerHTML;for(const markup of [job,learning,registration])assert(markup.includes('已停用：停用线路')&&markup.includes('repair')&&markup.includes('aria-invalid="true"'));assert(!job.includes('3333333333333333')&&!learning.includes('3333333333333333')&&!registration.includes('3333333333333333'));assert.strictEqual(ex('waterAIJobProviderSel.size'),1);assert.strictEqual(ex('waterAISkillProviderSel.size'),1);assert.strictEqual(ex('registrationAIProviderSel.br.size'),1);assert.deepStrictEqual(copy(ex('[...waterAIJobGroupSel]')),['-1001']);assert.strictEqual(ex('waterAISkillGroupSel.size'),0);assert(q('#toast').textContent.includes('已移除当前账号中不存在的旧群或 AI API 引用'));
    ex("toggleProviderSelection(waterAIJobProviderSel,'2222222222222222',renderWaterAIProviderPicks)");assert.strictEqual(ex('waterAIJobProviderSel.size'),0,'停用任务 API 应可移除');ex("toggleProviderSelection(waterAISkillProviderSel,'2222222222222222',renderWaterAIProviderPicks)");assert.strictEqual(ex('waterAISkillProviderSel.size'),0,'停用学习 API 应可移除');ex("toggleProviderSelection(registrationAIProviderSel.br,'2222222222222222',()=>renderRegistrationAIProviders('br'))");assert.strictEqual(ex('registrationAIProviderSel.br.size'),0,'停用注册 API 应可移除');assert.strictEqual(ex("waterAIJobPayload({provider_ids:[...waterAIJobProviderSel],groups:[...waterAIJobGroupSel]}).provider_ids"),'');
    ex("cancelAutoEdit('button_register')");q('#brName').value='修复引用';q('#brUser').value='user';q('#brSecret').value='secret';const requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {id:201}};app.loadAutos=async()=>{};await ex("saveAuto('button_register')");assert.strictEqual(JSON.parse(requests[0][1].body).ai_flock_provider_ids,'');
    ex('resetFlockSkillForm()');app.api=async(p,o)=>{requests.push([p,o]);return {ok:true}};app.loadFlockSkill=async()=>{};await ex('saveFlockSkill()');assert.strictEqual(JSON.parse(requests.at(-1)[1].body).flock_learning_provider_ids,'');
  });
  await test('保存时API或群列表尚未加载仍保留原选择，不误报失效',async()=>{
    ex("selectedAccount='pending-load';accountEpoch++;aiProvidersLoaded=false;watchedGroupsLoaded=false;waterAIJobs=[];aiProviders=[];watchedGroups=[];openWaterAIJobForm();waterAIJobGroupSel=new Set(['-1001']);aiProviders=[{id:'1111111111111111',enabled:true}]");q('#waterAiJobName').value='等待加载';q('#waterAiJobStart').value='09:00';q('#waterAiJobEnd').value='10:00';q('#waterAiJobPrompt').value='聊';
    let sent=0;app.api=async(p,o)=>{if(/^\/api\/ai\/flock\/jobs/.test(p)&&o&&o.method)sent++;return {ok:true}};app.loadWaterAIJobs=async()=>{};
    ex("waterAIJobGroupSel=new Set(['-1001']);waterAIJobProviderSel=new Set(['1111111111111111'])");
    await ex('saveWaterAIJob()');assert.strictEqual(sent,1);assert(q('#toast').textContent!=='原 API 已失效，请重新选择至少一个已启用 API');
    ex('resetWaterAIJobForm()');
  });
  await test('列表未加载时保存不清空已选API或群，加载后才过滤失效项',async()=>{
    ex("selectedAccount='guard';accountEpoch++;aiProvidersLoaded=false;watchedGroupsLoaded=false;aiProviders=[];watchedGroups=[]");
    assert.strictEqual(ex("enabledProviderCsv('1111111111111111,2222222222222222')"),'1111111111111111,2222222222222222');
    assert.strictEqual(ex("watchedGroupCsv('-1001,-1002')"),'-1001,-1002');
    assert.strictEqual(ex("explicitProviderSelectionBroken(true,'1111111111111111')"),false);
    assert.strictEqual(ex("selectedAIProvidersEnabled('1111111111111111')"),true);
    ex("aiProvidersLoaded=true;aiProviders=[{id:'1111111111111111',enabled:true}]");assert.strictEqual(ex("enabledProviderCsv('1111111111111111,2222222222222222')"),'1111111111111111');assert.strictEqual(ex("explicitProviderSelectionBroken(true,'2222222222222222')"),true);
    ex("watchedGroupsLoaded=true;watchedGroups=[{chat_id:'-1001'}]");assert.strictEqual(ex("watchedGroupCsv('-1001,-1002')"),'-1001');
  });
  await test('显式API全失效阻止水群注册学习保存，混合引用只保存有效项',async()=>{
    app.validProviders=[{id:'1111111111111111',note:'有效',enabled:true}];ex("selectedAccount='explicit-provider';accountEpoch++;aiProviders=validProviders;aiProvidersLoaded=true;watchedGroups=[{chat_id:'-1001',name:'群'}];watchedGroupsLoaded=true;staleReferenceNoticeShown=false;waterAIJobs=[{id:401,name:'全失效',enabled:0,groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'',provider_ids:'3333333333333333'}];openWaterAIJobForm(401)");assert(ex('waterAIJobProviderExplicit'));assert.strictEqual(ex('waterAIJobProviderSel.size'),0);let requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {ok:true}};app.loadWaterAIJobs=async()=>{};await ex('saveWaterAIJob()');assert.strictEqual(requests.length,0);assert.strictEqual(q('#toast').textContent,'原 API 已失效，请重新选择至少一个已启用 API');
    ex("waterAIJobs=[{id:402,name:'混合',enabled:0,groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'',provider_ids:'3333333333333333,1111111111111111'}];openWaterAIJobForm(402)");await ex('saveWaterAIJob()');assert.strictEqual(lastBody(requests).provider_ids,'1111111111111111');ex("openWaterAIJobForm();waterAIJobGroupSel=new Set(['-1001'])");q('#waterAiJobName').value='全部线路';q('#waterAiJobStart').value='10:00';q('#waterAiJobEnd').value='11:00';await ex('saveWaterAIJob()');assert.strictEqual(lastBody(requests).provider_ids,'');assert.strictEqual(ex('waterAIJobProviderExplicit'),false);
    let sent=0;app.api=async()=>{sent++;return {id:500}};for(const [type,prefix] of [['button_register','br'],['link_register','lk'],['code_register','cr'],['whitelist_register','wl']]){ex("cancelAutoEdit('"+type+"');setRegistrationAIFlock('"+prefix+"','3333333333333333','')");assert(ex('registrationAIProviderExplicit.'+prefix));if(type==='whitelist_register'){q('#wlName').value='白名单';q('#wlGroup').value='-1001';q('#wlBot').value='@testbot';q('#wlButton').value='白名单码';q('#wlReady').value='白名单激活码';q('#wlSuccess').value='签出的白名单'}await ex("saveAuto('"+type+"')");assert.strictEqual(sent,0);assert.strictEqual(q('#toast').textContent,'原 API 已失效，请重新选择至少一个已启用 API')}
    ex("cancelAutoEdit('link_register');setRegistrationAIFlock('lk','3333333333333333,1111111111111111','')");q('#lkName').value='混合注册';q('#lkButton').value='注册';q('#lkReady').value='准备';q('#lkSuccess').value='成功';q('#lkUser').value='user';q('#lkSecret').value='secret';requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {id:501}};app.loadAutos=async()=>{};await ex("saveAuto('link_register')");assert.strictEqual(firstBody(requests).ai_flock_provider_ids,'1111111111111111');ex("cancelAutoEdit('button_register')");q('#brName').value='全部注册';q('#brUser').value='user';q('#brSecret').value='secret';requests=[];await ex("saveAuto('button_register')");assert.strictEqual(firstBody(requests).ai_flock_provider_ids,'');assert.strictEqual(ex('registrationAIProviderExplicit.br'),false);
    app.loadFlockSkill=realSkillLoader;app.api=async()=>({flock_learning_provider_ids:'3333333333333333'});await ex('loadFlockSkill()');assert(ex('waterAISkillProviderExplicit'));assert.strictEqual(ex('waterAISkillProviderSel.size'),0);sent=0;app.api=async()=>{sent++;return {ok:true}};await ex('saveFlockSkill()');assert.strictEqual(sent,0);assert.strictEqual(q('#toast').textContent,'原 API 已失效，请重新选择至少一个已启用 API');app.api=async()=>({flock_learning_provider_ids:'3333333333333333,1111111111111111'});app.loadFlockSkill=realSkillLoader;await ex('loadFlockSkill()');requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {ok:true}};app.loadFlockSkill=async()=>{};await ex('saveFlockSkill()');assert.strictEqual(firstBody(requests).flock_learning_provider_ids,'1111111111111111');ex('resetFlockSkillForm()');requests=[];await ex('saveFlockSkill()');assert.strictEqual(firstBody(requests).flock_learning_provider_ids,'');assert.strictEqual(ex('waterAISkillProviderExplicit'),false);
  });
  await test('学习配置载入统计并精确独立保存，立即学习和上传使用专用接口',async()=>{
    app.loadFlockSkill=realSkillLoader;ex("selectedAccount='skill-a';accountEpoch++;watchedGroups=[{chat_id:'-1001',name:'学习群'}];aiProviders=[{id:'0123456789abcdef',note:'学习线路',enabled:true}]");app.api=async p=>{assert.strictEqual(p,'/api/ai/flock/skill');return {flock_learning_enabled:'1',flock_learning_start:'01:00',flock_learning_end:'02:00',flock_learning_groups:'-1001',flock_learning_provider_ids:'0123456789abcdef',flock_learning_unlimited:'1',flock_learning_unlimited_start:'2026-11-12T10:00',flock_learning_unlimited_end:'2026-11-12T12:00',flock_deep_learning_enabled:'1',flock_deep_learning_start:'2026-11-13T08:00',flock_deep_learning_end:'2026-11-13T10:00',flock_skill_upload_enabled:'1',flock_skill_upload_time:'02:10',flock_skill_distill_enabled:'1',flock_skill_distill_time:'04:30',flock_learning_batch_size:33,flock_learning_message_chars:240,flock_learning_skill_chars:9000,flock_learning_max_tokens:777,flock_learning_distill_max_tokens:2048,sample_count:7,skill_size:1536,flock_skill_last_upload_date:'2026-11-12',recent_block_count:9,detail_block_count:8,summary_block_count:3,fading_block_count:2,flock_learning_unlimited_active:true,flock_deep_learning_active:false}};await ex('loadFlockSkill()');assert(q('#waterAiSkillEnabled').checked);assert.strictEqual(q('#waterAiSkillStart').value,'01:00');assert.strictEqual(ex("[...waterAISkillGroupSel].join(',')"),'-1001');assert(q('#waterAiSkillUnlimited').checked);assert.strictEqual(q('#waterAiSkillUnlimitedStart').value,'2026-11-12T10:00');assert.strictEqual(q('#waterAiSkillUnlimitedEnd').value,'2026-11-12T12:00');assert(q('#waterAiSkillDeepEnabled').checked);assert.strictEqual(q('#waterAiSkillDeepStart').value,'2026-11-13T08:00');assert.strictEqual(q('#waterAiSkillDeepEnd').value,'2026-11-13T10:00');assert(['BatchSize','MessageChars','SkillChars','MaxTokens'].every(s=>q('#waterAiSkill'+s).disabled));assert(!q('#waterAiSkillDistillMaxTokens').disabled);assert.strictEqual(q('#waterAiSkillDistillMaxTokens').value,'2048');assert(q('#waterAiSkillDistillEnabled').checked);assert.strictEqual(q('#waterAiSkillDistillTime').value,'04:30');assert(!q('#waterAiSkillDistillTime').disabled&&!q('#waterAiSkillUploadTime').disabled&&!q('#waterAiSkillDeepStart').disabled);assert(q('#waterAiSkillActiveStatus').textContent.includes('鲸鱼模式'));assert.deepStrictEqual(['BatchSize','MessageChars','SkillChars','MaxTokens'].map(s=>q('#waterAiSkill'+s).value),['33','240','9000','777']);assert(q('#waterAiSkillSamples').textContent.includes('7'));assert(q('#waterAiSkillSize').textContent.includes('1.5 KiB'));assert(q('#waterAiSkillLastUpload').textContent.includes('2026-11-12'));assert(!q('#waterAiSkillGeneratedStats').classList.contains('hidden'));assert.strictEqual(q('#waterAiSkillRecentCount').textContent,'近期记忆：9');assert.strictEqual(q('#waterAiSkillDetailCount').textContent,'详细记忆：8');assert.strictEqual(q('#waterAiSkillSummaryCount').textContent,'摘要记忆：3');assert.strictEqual(q('#waterAiSkillFadingCount').textContent,'淡化记忆：2');
    const requests=[];app.api=async(p,o)=>{requests.push([p,o]);return p.endsWith('learn-now')?{learned:true}:p.endsWith('distill-now')?{distilled:true}:{ok:true}};app.loadFlockSkill=async()=>{};q('#waterAiSkillEnabled').checked=true;q('#waterAiSkillStart').value='03:00';q('#waterAiSkillEnd').value='04:00';q('#waterAiSkillUnlimitedStart').value='2026-12-01T09:30';q('#waterAiSkillUnlimitedEnd').value='2026-12-01T11:30';q('#waterAiSkillDeepEnabled').checked=true;q('#waterAiSkillDeepStart').value='2026-12-02T08:15';q('#waterAiSkillDeepEnd').value='2026-12-02T12:45';q('#waterAiSkillUploadEnabled').checked=true;q('#waterAiSkillUploadTime').value='04:10';q('#waterAiSkillDistillEnabled').checked=true;q('#waterAiSkillDistillTime').value='05:20';q('#waterAiSkillBatchSize').value='200';q('#waterAiSkillMessageChars').value='4096';q('#waterAiSkillSkillChars').value='5242880';q('#waterAiSkillMaxTokens').value='32768';q('#waterAiSkillDistillMaxTokens').value='4096';ex("waterAISkillGroupSel=new Set(['-1001']);waterAISkillProviderSel=new Set(['0123456789abcdef'])");await ex('saveFlockSkill()');assert.strictEqual(requests[0][0],'/api/ai/flock/skill');assert.strictEqual(requests[0][1].method,'PUT');assert.deepStrictEqual(JSON.parse(requests[0][1].body),{flock_learning_enabled:1,flock_learning_start:'03:00',flock_learning_end:'04:00',flock_learning_groups:'-1001',flock_learning_provider_ids:'0123456789abcdef',flock_learning_unlimited:1,flock_learning_unlimited_start:'2026-12-01T09:30',flock_learning_unlimited_end:'2026-12-01T11:30',flock_deep_learning_enabled:1,flock_deep_learning_start:'2026-12-02T08:15',flock_deep_learning_end:'2026-12-02T12:45',flock_skill_upload_enabled:1,flock_skill_upload_time:'04:10',flock_skill_distill_enabled:1,flock_skill_distill_time:'05:20',flock_learning_batch_size:200,flock_learning_message_chars:4096,flock_learning_skill_chars:5242880,flock_learning_max_tokens:32768,flock_learning_distill_max_tokens:4096});
    await ex("runFlockSkillAction('learn-now')");await ex("runFlockSkillAction('distill-now')");await ex("runFlockSkillAction('upload-now')");assert.deepStrictEqual(requests.slice(1).map(x=>[x[0],x[1].method]),[['/api/ai/flock/skill/learn-now','POST'],['/api/ai/flock/skill/distill-now','POST'],['/api/ai/flock/skill/upload-now','POST']]);
    ex('renderFlockSkill({study_size:768})');assert.strictEqual(q('#waterAiStudySize').textContent,'study.md：768 B');
  });
  await test('学习状态面板位于保存上方并安全渲染全部后端状态与元数据',async()=>{
    const card=cardOf('flockLearningCard'),statusAt=card.indexOf('id="waterAiSkillActiveStatus"'),saveAt=card.indexOf('id="waterAiSkillSave"'),statsAt=card.indexOf('id="waterAiSkillSamples"');assert(statusAt>0&&statusAt<saveAt&&saveAt<statsAt);for(const id of ['waterAiSkillStateTitle','waterAiSkillStateMeta','waterAiSkillStateError'])assert(card.includes('id="'+id+'"'));assert(card.includes('role="status" aria-live="polite"'));assert(!html.includes('.learning-status-dot{animation'));
    const cases={disabled:'未启用',waiting_window:'等待时段',collecting:'正在采集 7/10',ready:'已满足条件等待自动学习',waiting_automatic:'已满足条件等待自动学习',queued:'已排队等待学习',learning:'正在学习',success:'最近学习成功',whale:'土豪模式',deep:'深度学习',expired:'高成本学习已到期',capacity_stopped:'容量不足停止',error:'学习失败'};for(const [state,label] of Object.entries(cases)){app.statusFixture={learning_state:state,sample_count:7,learning_threshold:10};ex('renderFlockLearningStatus(statusFixture)');assert.strictEqual(q('#waterAiSkillStateTitle').textContent,label)}
    app.statusFixture={learning_state:'error',sample_count:9,learning_threshold:10,ai_learning_next_at:'2026-12-01 10:00',flock_learning_last_run_at:'123',flock_learning_last_success_at:'120',flock_learning_last_error:'<img src=x onerror=bad()>'};ex('renderFlockLearningStatus(statusFixture)');assert(q('#waterAiSkillStateMeta').textContent.includes('下次检查：2026-12-01 10:00'));assert(q('#waterAiSkillStateMeta').textContent.includes('最近运行：123'));assert(q('#waterAiSkillStateMeta').textContent.includes('最近成功：120'));assert.strictEqual(q('#waterAiSkillStateError').textContent,'错误：<img src=x onerror=bad()>');assert.strictEqual(q('#waterAiSkillStateError').innerHTML,'');assert(q('#waterAiSkillActiveStatus').className.includes('state-error'));
  });
  await test('立即学习先显示学习中，queued响应保留排队状态并等待轮询',async()=>{
    ex("selectedAccount='learn-queue';accountEpoch++;waterAISkillBusy=false");let done,loads=0;app.api=()=>new Promise(r=>done=r);app.loadFlockSkill=async()=>{loads++};const pending=ex("runFlockSkillAction('learn-now')");assert.strictEqual(q('#waterAiSkillStateTitle').textContent,'正在学习');assert(q('#waterAiLearnNow').disabled);done({ok:true,queued:true});await pending;assert.strictEqual(q('#waterAiSkillStateTitle').textContent,'已排队等待学习');assert(q('#waterAiSkillStatus').textContent.includes('已排队'));assert.strictEqual(loads,0);assert(!q('#waterAiLearnNow').disabled);
  });
  await test('学习GET防重叠且错误同时留在状态面板和操作提示',async()=>{
    app.loadFlockSkill=realSkillLoader;ex("selectedAccount='learn-load';accountEpoch++;waterAISkillLoading=false");q('#waterAiSkillBatchSize').value='123';let done,sent=0;app.api=()=>{sent++;return new Promise(r=>done=r)};const first=ex('loadFlockSkill(true)'),second=ex('loadFlockSkill(true)');assert.strictEqual(sent,1);done({learning_state:'collecting',sample_count:3,learning_threshold:10,flock_learning_batch_size:20});await Promise.all([first,second]);assert.strictEqual(q('#waterAiSkillStateTitle').textContent,'正在采集 3/10');assert.strictEqual(q('#waterAiSkillBatchSize').value,'123');assert.strictEqual(ex('waterAISkillLoading'),false);
    app.api=async()=>{throw new Error('<script>safe status error</script>')};await ex('loadFlockSkill()');assert.strictEqual(q('#waterAiSkillStateError').textContent,'错误：<script>safe status error</script>');assert(q('#waterAiSkillStatus').textContent.includes('safe status error'));assert.strictEqual(q('#waterAiSkillStateError').innerHTML,'');
  });
  await test('学习验收安全显示五项答案并处理忙碌错误和账号竞态',async()=>{
    const card=cardOf('flockLearningCard');assert(card.includes('id="waterAiSkillExam"')&&card.includes('id="waterAiSkillExamResult"')&&card.includes('<pre class="learning-exam-result"'));ex("selectedAccount='exam-a';accountEpoch++;waterAISkillBusy=false");let dones=[],sent=0;app.api=(p,o)=>{if(/\/api\/ai\/flock\/skill\/exam$/.test(p)){sent++;assert.strictEqual(o.method,'POST')}return new Promise(r=>dones.push(r))};const pending=ex('runFlockSkillExam()');const duplicate=ex('runFlockSkillExam()');assert.strictEqual(sent,1);assert(q('#waterAiSkillExam').disabled);dones.splice(0).forEach(f=>f({answer:'1. 第一项\n2. <img src=x>\n3. 第三项\n4. 第四项\n5. 第五项'}));await pending;await duplicate;assert(q('#waterAiSkillExamResult').textContent.includes('<img src=x>'));assert.strictEqual(q('#waterAiSkillExamResult').innerHTML,'');assert(q('#waterAiSkillStatus').textContent.includes('未修改 skill.md'));assert(!q('#waterAiSkillExam').disabled);
    let staleDones=[];app.api=()=>new Promise(r=>staleDones.push(r));const stale=ex('runFlockSkillExam()');ex("selectedAccount='exam-b';accountEpoch++;resetWaterAIState()");q('#waterAiSkillExamResult').textContent='新账号验收';staleDones.splice(0).forEach(f=>f({answer:'旧账号答案'}));await stale;assert.strictEqual(q('#waterAiSkillExamResult').textContent,'新账号验收');app.api=async()=>{throw new Error('mock exam error')};await ex('runFlockSkillExam()');assert(q('#waterAiSkillExamResult').textContent.includes('验收失败：mock exam error'));assert(!q('#waterAiSkillExam').disabled);
  });
  await test('学习限制控件边界和重置默认准确，非法整数保存前拒绝',async()=>{
    const specs=[['BatchSize','20','10','200'],['MessageChars','160','40','4096'],['SkillChars','6000','500','5242880'],['MaxTokens','600','100','32768']];for(const [suffix,def,min,max] of specs){const input=html.match(new RegExp('<input\\b[^>]*id="waterAiSkill'+suffix+'"[^>]*>'))[0];for(const attr of ['value="'+def+'"','min="'+min+'"','max="'+max+'"','step="1"'])assert(input.includes(attr))}
    ex('resetFlockSkillForm()');assert(!q('#waterAiSkillUnlimited').checked&&!q('#waterAiSkillDeepEnabled').checked&&!q('#waterAiSkillDistillEnabled').checked);assert.strictEqual(q('#waterAiSkillUnlimitedStart').value,'');assert.strictEqual(q('#waterAiSkillUnlimitedEnd').value,'');assert.strictEqual(q('#waterAiSkillDeepStart').value,'');assert.strictEqual(q('#waterAiSkillDeepEnd').value,'');assert.strictEqual(q('#waterAiSkillDistillTime').value,'04:00');assert(specs.every(([suffix])=>!q('#waterAiSkill'+suffix).disabled));assert.deepStrictEqual(specs.map(([suffix])=>q('#waterAiSkill'+suffix).value),specs.map(x=>x[1]));let sent=0;app.api=async()=>{sent++;return {}};const invalid={BatchSize:['9','201','10.5',''],MessageChars:['39','4097','x'],SkillChars:['499','5242881','500.1'],MaxTokens:['99','32769','100.5']};for(const [suffix,values] of Object.entries(invalid))for(const value of values){q('#waterAiSkill'+suffix).value=value;await ex('saveFlockSkill()');assert.strictEqual(sent,0);assert(q('#toast').textContent.includes('整数'));ex('resetFlockSkillForm()')}
  });
  await test('无限学习默认关闭，警告完整并仅禁用预算输入且保留数值',async()=>{
    const card=cardOf('flockLearningCard');for(const text of ['高额 Token 费用','全部最多 200 条完整消息','完整 5 MiB skill.md','请求输出上限 32768 Token','实际仍受服务商与模型限制','到期后自动回到普通预算'])assert(card.includes(text));assert(card.includes('class="check water-ai-cost-toggle"')&&card.includes('aria-describedby="waterAiSkillUnlimitedWarning"'));assert(html.includes('#flockLearningCard label.check{min-height:44px}'));
    ex('resetFlockSkillForm()');const suffixes=['BatchSize','MessageChars','SkillChars','MaxTokens'],before=suffixes.map(s=>q('#waterAiSkill'+s).value);q('#waterAiSkillUnlimited').checked=true;ex('syncFlockLearningUnlimited()');assert(suffixes.every(s=>q('#waterAiSkill'+s).disabled));assert.deepStrictEqual(suffixes.map(s=>q('#waterAiSkill'+s).value),before);q('#waterAiSkillUnlimited').checked=false;ex('syncFlockLearningUnlimited()');assert(suffixes.every(s=>!q('#waterAiSkill'+s).disabled));assert.deepStrictEqual(suffixes.map(s=>q('#waterAiSkill'+s).value),before);
    ex("renderFlockSkill({flock_learning_unlimited:'0'})");assert(!q('#waterAiSkillUnlimited').checked);assert(suffixes.every(s=>!q('#waterAiSkill'+s).disabled));
  });
  await test('鲸鱼和深度学习北京时间窗口严格校验，深度模式不禁用普通预算',async()=>{
    const card=cardOf('flockLearningCard');for(const id of ['waterAiSkillUnlimitedStart','waterAiSkillUnlimitedEnd','waterAiSkillDeepEnabled','waterAiSkillDeepStart','waterAiSkillDeepEnd'])assert(card.includes('id="'+id+'"'));assert.strictEqual((card.match(/<dt-picker /g)||[]).length,4);assert((card.match(/北京时间/g)||[]).length>=8);for(const text of ['近期最多 200 条主人与群友消息','Token 消耗较高','到期自动关闭','上下文过长时会自动拆分','主人风格写入 skill.md','群内知识、话题与氛围写入 study.md'])assert(card.includes(text));
    ex("resetFlockSkillForm();watchedGroups=[{chat_id:'-1001',name:'群'}];aiProviders=[{id:'0123456789abcdef',enabled:true}];waterAISkillGroupSel=new Set(['-1001'])");const suffixes=['BatchSize','MessageChars','SkillChars','MaxTokens'];q('#waterAiSkillDeepEnabled').checked=true;q('#waterAiSkillDeepStart').value='2026-12-01T10:00';q('#waterAiSkillDeepEnd').value='2026-12-01T11:00';assert(suffixes.every(s=>!q('#waterAiSkill'+s).disabled));let sent=0;app.api=async()=>{sent++;return {ok:true}};app.loadFlockSkill=async()=>{};
    for(const [prefix,start,end] of [['Unlimited','2026-12-01T10:00:30','2026-12-01T11:00'],['Unlimited','2026-02-30T10:00','2026-12-01T11:00'],['Deep','2026-12-01T11:00','2026-12-01T11:00'],['Deep','2026-12-01T12:00','2026-12-01T11:00']]){ex('resetFlockSkillForm()');ex("waterAISkillGroupSel=new Set(['-1001'])");q(prefix==='Unlimited'?'#waterAiSkillUnlimited':'#waterAiSkillDeepEnabled').checked=true;q('#waterAiSkill'+prefix+'Start').value=start;q('#waterAiSkill'+prefix+'End').value=end;await ex('saveFlockSkill()');assert.strictEqual(sent,0);assert(q('#toast').textContent.includes('开始早于结束')||q('#toast').textContent.includes('精确到分钟'))}
  });
  await test('学习模式旧账号GET迟到时不覆盖新账号状态和时间窗',async()=>{
    app.loadFlockSkill=realSkillLoader;ex("selectedAccount='learn-old';accountEpoch++;resetWaterAIState()");let dones=[];app.api=()=>new Promise(r=>dones.push(r));const pending=ex('loadFlockSkill()');ex("selectedAccount='learn-new';accountEpoch++;resetWaterAIState()");q('#waterAiSkillStateTitle').textContent='新账号';dones.splice(0).forEach(f=>f({flock_learning_unlimited:'1',flock_learning_unlimited_start:'2026-12-01T10:00',flock_learning_unlimited_end:'2026-12-01T12:00',flock_learning_unlimited_active:true}));await pending;assert.strictEqual(q('#waterAiSkillStateTitle').textContent,'新账号');assert(!q('#waterAiSkillUnlimited').checked);assert.strictEqual(q('#waterAiSkillUnlimitedStart').value,'');
  });
  await test('提炼说明、统计、错误和账号迟到响应安全',async()=>{
    const card=cardOf('flockLearningCard');for(const text of ['不再保存原始消息副本','近期超过 40 条合并为详细记忆','详细超过 200 条合并为摘要','摘要超过 300 条转为淡化','单条记忆最多 700 字','手动导入或固定的 Markdown 永远不会被自动删除'])assert(card.includes(text));for(const id of ['waterAiSkillDistillEnabled','waterAiSkillDistillTime','waterAiDistillNow','waterAiSkillGeneratedStats','waterAiSkillRecentCount','waterAiSkillDetailCount','waterAiSkillSummaryCount','waterAiSkillFadingCount'])assert(card.includes('id="'+id+'"'));
    ex("renderFlockSkill({recent_block_count:7,generated_detail_count:4,generated_summary_count:5,generated_fading_count:6,learning_state:'custom',state_text:'后端活动状态'})");assert.strictEqual(q('#waterAiSkillRecentCount').textContent,'近期记忆：7');assert.strictEqual(q('#waterAiSkillDetailCount').textContent,'详细记忆：4');assert.strictEqual(q('#waterAiSkillSummaryCount').textContent,'摘要记忆：5');assert.strictEqual(q('#waterAiSkillFadingCount').textContent,'淡化记忆：6');assert.strictEqual(q('#waterAiSkillStateTitle').textContent,'后端活动状态');
    ex("selectedAccount='distill-a';accountEpoch++;waterAISkillBusy=false");let dones=[],loads=0;app.api=()=>new Promise(r=>dones.push(r));app.loadFlockSkill=async()=>{loads++};const pending=ex("runFlockSkillAction('distill-now')");assert(q('#waterAiDistillNow').disabled);ex("selectedAccount='distill-b';accountEpoch++;resetWaterAIState()");q('#waterAiSkillStatus').textContent='新账号状态';dones.splice(0).forEach(f=>f({distilled:true}));await pending;assert.strictEqual(q('#waterAiSkillStatus').textContent,'新账号状态');assert.strictEqual(loads,0);assert.strictEqual(ex('waterAISkillBusy'),false);
    app.api=async()=>{throw new Error('mock distill unavailable')};app.loadFlockSkill=async()=>{};await ex("runFlockSkillAction('distill-now')");assert(q('#waterAiSkillStatus').textContent.includes('提炼失败：mock distill unavailable'));assert(!q('#waterAiDistillNow').disabled);
  });
  await test('验证码识别两个开关同排等宽且保留触控高度',async()=>{
    const card=html.slice(html.indexOf('id="aiTestCard"'),html.indexOf('id="aiTestProviders"'));
    assert(card.includes('class="recognition-switches"'));
    assert(!card.includes('class="flex" style="gap:18px"'));
    for(const id of ['sAiOn','sOcrOn'])assert((card.match(new RegExp('id="'+id+'"','g'))||[]).length===1);
    for(const css of ['.recognition-switches{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}','min-height:44px','flex:0 0 auto'])assert(html.includes(css));
  });
  await test('桌面宽屏使用瀑布流分栏且手机布局不受影响',async()=>{
    const wide=html.slice(html.indexOf('/* 宽屏：导航置顶、内容双列'),html.indexOf('section.act,.fold.open .fold-b{animation:none}'));
    for(const css of ['columns:2','column-gap:12px','column-span:all','break-inside:avoid','-webkit-column-break-inside:avoid'])assert(wide.includes(css));
    assert(wide.includes('display:block;columns:2'));
    for(const id of ['#tab-overview.act','#tab-autos.act','#tab-groups.act','#tab-settings.act'])assert(wide.includes(id));
    assert(!wide.includes('grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;align-items:start'));
    assert(html.includes('@media(max-width:430px)')&&html.includes('@media(max-width:340px)'));
    const narrow=html.slice(0,html.indexOf('@media(min-width:900px)'));
    assert(!narrow.includes('columns:2'));
  });
  await test('学习卡片390与430宽度静态规则阻止文件和网格横向溢出',async()=>{
    for(const css of ['#flockLearningCard{min-width:0;overflow:hidden}','#flockLearningCard .fold-b','#flockLearningCard input[type=datetime-local]','#flockLearningCard input[type=file]{display:block;width:100%;overflow:hidden}','input[type=file]::file-selector-button','@media(max-width:430px)','grid-template-columns:repeat(2,minmax(0,1fr))','@media(max-width:340px)'])assert(html.includes(css));assert(html.includes('#flockLearningCard .water-ai-toolbar,#flockLearningCard .water-ai-stats{display:grid'));assert(html.includes('.learning-exam-result{max-width:100%'));assert(html.includes('.model-choice-list{width:100%;max-width:100%'));assert(html.includes('.ai-flock-emojis{display:grid;grid-template-columns:repeat(auto-fill,minmax(44px,1fr))'));assert(html.includes('.water-ai-limits>div{min-width:0'));
  });
  await test('skill Markdown 选择只读取，校验大小UTF-8并在显式确认后导入且处理竞态换账号',async()=>{
    const sent=[];app.api=async(p,o)=>{sent.push([p,o]);return {ok:true}};app.loadFlockSkill=async()=>{};app.window.confirm=()=>true;
    const card=cardOf('flockLearningCard');assert(card.includes('选择 Markdown 文件（最大 5 MiB）')&&!card.includes('最大 64 KiB'));
    for(const file of [{name:'x.txt',size:10},{name:'x.md',size:0},{name:'x.md',size:5*1024*1024+1}]){q('#waterAiSkillFile').files=[file];ex('readFlockSkillFile()');assert(q('#waterAiSkillImport').disabled)}
    q('#waterAiSkillFile').files=[{name:'old.md',size:10}];ex('readFlockSkillFile()');const old=readers.at(-1);q('#waterAiSkillFile').files=[{name:'new.markdown',size:5*1024*1024}];ex('readFlockSkillFile()');const latest=readers.at(-1);assert(old.aborted);latest.complete('# 新人格');old.complete('# 旧人格');assert(!q('#waterAiSkillImport').disabled);assert.strictEqual(sent.length,0);assert(q('#waterAiSkillStatus').textContent.includes('确认导入'));
    app.window.confirm=()=>false;await ex('importFlockSkill()');assert.strictEqual(sent.length,0);app.window.confirm=()=>true;await ex('importFlockSkill()');assert.strictEqual(sent.length,1);assert.strictEqual(sent[0][0],'/api/ai/flock/skill/import');assert.strictEqual(sent[0][1].body,'# 新人格');assert.strictEqual(sent[0][1].headers['Content-Type'],'text/markdown; charset=utf-8');assert.strictEqual(q('#waterAiSkillFile').value,'');
    q('#waterAiSkillFile').files=[{name:'bad.md',size:8}];ex('readFlockSkillFile()');readers.at(-1).complete('# \uFFFD');assert(q('#waterAiSkillImport').disabled);assert(q('#waterAiSkillStatus').textContent.includes('UTF-8'));
    ex("selectedAccount='file-a';accountEpoch++");q('#waterAiSkillFile').files=[{name:'race.md',size:8}];ex('readFlockSkillFile()');const race=readers.at(-1);ex("selectedAccount='file-b';accountEpoch++;resetWaterAIState()");race.complete('# 迟到');assert(q('#waterAiSkillImport').disabled);assert.strictEqual(ex('waterAISkillDraft'),null);
  });
  await test('skill 导出下载附件携带冻结账号且不展示内容',async()=>{
    ex("selectedAccount='export-skill';accountEpoch++;waterAISkillBusy=false");let request;app.fetch=async(p,o)=>{request=[p,o];return {ok:true,status:200,blob:async()=>new Blob(['# private skill'],{type:'text/markdown'})}};const before=downloaded.length;await ex('exportFlockSkill()');assert.strictEqual(request[0],'/api/ai/flock/skill/export');assert.strictEqual(request[1].headers['X-Account-ID'],'export-skill');assert.strictEqual(downloaded.length,before+1);assert.strictEqual(downloaded.at(-1).download,'skill.md');assert(!q('#waterAiSkillStatus').textContent.includes('private skill'));
  });
  await test('study文件位于AI学习卡片并支持确认导入和账号隔离导出',async()=>{
    const card=cardOf('flockLearningCard');for(const id of ['waterAiStudySize','waterAiStudyExport','waterAiStudyFile','waterAiStudyImport'])assert(card.includes('id="'+id+'"'));assert(card.includes('定时上传 skill.md 与 study.md 到 Telegram 收藏夹'));
    ex("selectedAccount='study-a';accountEpoch++;waterAISkillBusy=false");app.loadFlockSkill=async()=>{};const sent=[];app.api=async(p,o)=>{sent.push([p,o]);return {ok:true}};q('#waterAiStudyFile').files=[{name:'study.md',size:12}];ex('readStudyFile()');readers.at(-1).complete('# 群内氛围');app.window.confirm=()=>true;await ex('importStudy()');assert.strictEqual(sent[0][0],'/api/ai/flock/study/import');assert.strictEqual(sent[0][1].body,'# 群内氛围');assert(q('#waterAiStudyImport').disabled);
    let request;app.fetch=async(p,o)=>{request=[p,o];return {ok:true,status:200,blob:async()=>new Blob(['# 群内氛围'])}};await ex('exportStudy()');assert.strictEqual(request[0],'/api/ai/flock/study/export');assert.strictEqual(request[1].headers['X-Account-ID'],'study-a');assert.strictEqual(downloaded.at(-1).download,'study.md');
  });
  await test('五个水群编辑器明确引用study和knowledge且预算往返准确',async()=>{
    assert.strictEqual((html.match(/study\.md \+ knowledge\.md \+ friends\.md 引用预算（0 不引用）/g)||[]).length,5);assert.strictEqual((html.match(/三份文件引用无上限/g)||[]).length,5);assert.strictEqual((html.match(/按需引用三份文件/g)||[]).length,5);
    assert.strictEqual(ex('taskConfig({ai_flock_knowledge_chars:-1}).ai_flock_knowledge_chars'),-1);assert.notStrictEqual(ex('taskFingerprint({ai_flock_knowledge_chars:-1})'),ex('taskFingerprint({ai_flock_knowledge_chars:0})'));
    for(const prefix of ['waterAiJob','brAiFlock','lkAiFlock','crAiFlock','wlAiFlock']){assert(html.includes('id="'+prefix+'KnowledgeOnDemand"'));ex("setIntegerFields('"+prefix+"',{},AI_FLOCK_LIMIT_SPECS)");q('#'+prefix+'KnowledgeChars').value='4567';q('#'+prefix+'KnowledgeUnlimited').checked=true;ex("syncKnowledgeLimit('"+prefix+"')");assert(q('#'+prefix+'KnowledgeChars').disabled);assert.strictEqual(ex("readIntegerFields('"+prefix+"',AI_FLOCK_LIMIT_SPECS).knowledge_chars"),-1);q('#'+prefix+'KnowledgeUnlimited').checked=false;ex("syncKnowledgeLimit('"+prefix+"')");assert.strictEqual(ex("readIntegerFields('"+prefix+"',AI_FLOCK_LIMIT_SPECS).knowledge_chars"),4567);ex("setIntegerFields('"+prefix+"',{knowledge_chars:-1},AI_FLOCK_LIMIT_SPECS)");assert(q('#'+prefix+'KnowledgeUnlimited').checked);ex("setIntegerFields('"+prefix+"',{},AI_FLOCK_LIMIT_SPECS)");assert(!q('#'+prefix+'KnowledgeUnlimited').checked);assert.strictEqual(q('#'+prefix+'KnowledgeChars').value,'2000')}
  });
  await test('五个水群编辑器按需知识开关独立保存回填和重置',async()=>{
    const models={waterAiJob:'waterAIJobPayload',brAiFlock:null};
    ex("selectedAccount='demand';accountEpoch++;watchedGroups=[{chat_id:'-1001',name:'群'}];aiProviders=[{id:'0123456789abcdef',enabled:true}];waterAIJobs=[{id:88,name:'按需任务',enabled:1,groups:'-1001',start_time:'09:00',end_time:'10:00',prompt:'聊',provider_ids:'0123456789abcdef',knowledge_on_demand:1}];openWaterAIJobForm(88)");assert(q('#waterAiJobKnowledgeOnDemand').checked);assert.strictEqual(JSON.parse(JSON.stringify(ex('waterAIJobPayload(waterAIJobs[0])'))).knowledge_on_demand,1);ex('resetWaterAIJobForm()');assert(!q('#waterAiJobKnowledgeOnDemand').checked);
    for(const [type,prefix] of [['button_register','br'],['link_register','lk'],['code_register','cr'],['whitelist_register','wl']]){ex("selectedAccount='auto-"+type+"';accountEpoch++;resetAccountCaches();openAutoForm('"+type+"')");assert(!q('#'+prefix+'AiFlockKnowledgeOnDemand').checked);q('#'+prefix+'AiFlockKnowledgeOnDemand').checked=true;q('#'+prefix+'AiFlock').checked=true;q('#'+prefix+'AiFlockKnowledgeChars').value='500';ex("closeAutoForm('"+type+"');openAutoForm('"+type+"')");assert(!q('#'+prefix+'AiFlockKnowledgeOnDemand').checked)}
  });
  await test('知识编辑默认收起，点击展开不聚焦，收起留草稿且保存后收起',async()=>{
    assert(html.includes('id="knowledgeEditFields" class="hidden"'));const textarea=html.match(/<textarea\b[^>]*id="knowledgeEditor"[^>]*>/)[0];assert(!textarea.includes('autofocus'));
    ex("selectedAccount='knowledge-fold';accountEpoch++;resetKnowledge()");app.api=async()=>({content:'已有知识',bytes:12});await ex('loadKnowledge()');await new Promise(resolve=>setImmediate(resolve));assert(q('#knowledgeEditFields').classList.contains('hidden'));assert.strictEqual(q('#knowledgeEdit').getAttribute('aria-expanded'),'false');let focused=0;const focus=q('#knowledgeEditor').focus;q('#knowledgeEditor').focus=()=>focused++;
    ex('toggleKnowledgeEditor()');assert(!q('#knowledgeEditFields').classList.contains('hidden'));assert.strictEqual(q('#knowledgeEdit').getAttribute('aria-expanded'),'true');assert.strictEqual(focused,0);q('#knowledgeEditor').value='未保存草稿';ex('knowledgeChanged();toggleKnowledgeEditor();toggleKnowledgeEditor()');assert.strictEqual(q('#knowledgeEditor').value,'未保存草稿');assert(ex('knowledgeDirty'));assert.strictEqual(focused,0);app.api=async()=>({ok:true,bytes:15});await ex('saveKnowledge()');assert(q('#knowledgeEditFields').classList.contains('hidden'));assert.strictEqual(q('#knowledgeEdit').textContent,'编辑知识');ex('toggleKnowledgeEditor();resetKnowledge()');assert(q('#knowledgeEditFields').classList.contains('hidden'));q('#knowledgeEditor').focus=focus;
  });
  await test('知识编辑独立保存并安全显示，忙时防重复且保存不丢新输入',async()=>{
    ex("selectedAccount='knowledge-a';accountEpoch++;resetKnowledge()");app.api=async(p)=>p==='/api/ai/flock/knowledge'?{content:'# <script>知识</script>',bytes:30}:{};await ex('loadKnowledge()');await new Promise(resolve=>setImmediate(resolve));assert.strictEqual(q('#knowledgeEditor').value,'# <script>知识</script>');assert.strictEqual(q('#knowledgeEditor').innerHTML,'');assert(!q('#knowledgeSave').disabled);
    q('#knowledgeEditor').value='# 新知识';ex('knowledgeChanged()');let done,sent=0;app.api=(p,o)=>{sent++;assert.strictEqual(p,'/api/ai/flock/knowledge');assert.strictEqual(o.method,'PUT');assert.strictEqual(JSON.parse(o.body).content,'# 新知识');return new Promise(r=>done=r)};const pending=ex('saveKnowledge()');await ex('saveKnowledge()');assert.strictEqual(sent,1);q('#knowledgeEditor').value='# 更新输入';ex('knowledgeChanged()');done({ok:true,bytes:10});await pending;assert.strictEqual(q('#knowledgeEditor').value,'# 更新输入');assert(ex('knowledgeDirty'));assert(q('#knowledgeStatus').textContent.includes('尚未保存'));
  });
  await test('知识读取及保存切换账号时忽略旧响应，不自动刷新覆盖草稿',async()=>{
    ex("selectedAccount='knowledge-old';accountEpoch++;resetKnowledge()");let done;app.api=()=>new Promise(r=>done=r);const old=ex('loadKnowledge()');ex("selectedAccount='knowledge-new';accountEpoch++;resetKnowledge()");done({content:'旧账号知识'});await old;assert.strictEqual(q('#knowledgeEditor').value,'');assert(!ex('knowledgeLoaded'));
    app.api=async()=>({content:'新账号知识',bytes:20});await ex('loadKnowledge()');await new Promise(resolve=>setImmediate(resolve));q('#knowledgeEditor').value='未保存草稿';ex('knowledgeChanged()');let sent=0;app.api=async p=>{if(p==='/api/ai/flock/knowledge')sent++;return {content:'服务器内容'}};await ex('loadKnowledge()');assert.strictEqual(sent,0);assert.strictEqual(q('#knowledgeEditor').value,'未保存草稿');
    app.api=()=>new Promise(r=>done=r);const reload=ex('loadKnowledge(true)');q('#knowledgeEditor').value='载入期间的新输入';ex('knowledgeChanged()');done({content:'载入前的服务器内容'});await reload;assert.strictEqual(q('#knowledgeEditor').value,'载入期间的新输入');assert(ex('knowledgeDirty'));
    app.api=()=>new Promise(r=>done=r);const save=ex('saveKnowledge()');ex("selectedAccount='knowledge-third';accountEpoch++;resetKnowledge()");done({ok:true});await save;assert.strictEqual(q('#knowledgeEditor').value,'');assert(!ex('knowledgeLoaded'));
  });
  await test('知识导入先本地读取再确认，校验格式大小UTF8并丢弃旧文件',async()=>{
    ex("selectedAccount='knowledge-import';accountEpoch++;resetKnowledge()");app.api=async()=>({content:'已有知识'});await ex('loadKnowledge()');await new Promise(resolve=>setImmediate(resolve));for(const file of [{name:'x.txt',size:10},{name:'x.md',size:0},{name:'x.md',size:5*1024*1024+1}]){q('#knowledgeFile').files=[file];ex('readKnowledgeFile()');assert(q('#knowledgeImport').disabled)}
    q('#knowledgeFile').files=[{name:'old.md',size:10}];ex('readKnowledgeFile()');const old=readers.at(-1);q('#knowledgeFile').files=[{name:'new.md',size:5*1024*1024}];ex('readKnowledgeFile()');const latest=readers.at(-1);assert(old.aborted);latest.complete('# 导入知识');old.complete('旧文件');let sent=0;app.api=async(p,o)=>{sent++;assert.strictEqual(p,'/api/ai/flock/knowledge/import');assert.strictEqual(o.body,'# 导入知识');return {ok:true,bytes:20}};app.window.confirm=()=>false;await ex('importKnowledge()');assert.strictEqual(sent,0);app.window.confirm=()=>true;await ex('importKnowledge()');assert.strictEqual(sent,1);assert.strictEqual(q('#knowledgeEditor').value,'# 导入知识');assert(!ex('knowledgeDirty'));
    q('#knowledgeFile').files=[{name:'bad.md',size:10}];ex('readKnowledgeFile()');readers.at(-1).complete('\uFFFD');assert(q('#knowledgeImport').disabled);
  });
  await test('知识导出和收藏夹上传只使用已保存文档并保留账号范围',async()=>{
    ex("selectedAccount='knowledge-export';accountEpoch++;resetKnowledge()");app.api=async()=>({content:'# 知识',bytes:8});await ex('loadKnowledge()');await new Promise(resolve=>setImmediate(resolve));let request;app.fetch=async(p,o)=>{request=[p,o];return {ok:true,status:200,blob:async()=>new Blob(['# 知识'])}};await ex('exportKnowledge()');assert.strictEqual(request[0],'/api/ai/flock/knowledge/export');assert.strictEqual(request[1].headers['X-Account-ID'],'knowledge-export');assert.strictEqual(downloaded.at(-1).download,'knowledge.md');let sent=0;app.api=async(p,o)=>{sent++;assert.strictEqual(p,'/api/ai/flock/knowledge/upload-now');assert.strictEqual(o._account.id,'knowledge-export');return {ok:true,date:'2026-11-12'}};await ex('uploadKnowledge()');assert.strictEqual(sent,1);assert(q('#knowledgeStatus').textContent.includes('已上传'));ex('knowledgeChanged()');await ex('uploadKnowledge()');assert.strictEqual(sent,1);
  });
  await test('AI API 模型发现使用未保存地址密钥和编辑ID，忙时防重复并安全填充列表',async()=>{
    ex("selectedAccount='models-a';accountEpoch++;aiProviders=[{id:'0123456789abcdef',note:'主线路',base:'https://saved.invalid/v1',model:'saved',enabled:true,key_present:true}];openAIProviderForm('0123456789abcdef')");q('#aiProviderBase').value='https://unsaved.invalid/v1';q('#aiProviderKey').value='';let blocked=0;app.api=async()=>{blocked++;return {models:[]}};await ex('discoverAIProviderModels()');assert.strictEqual(blocked,0);assert(q('#aiProviderModelsStatus').textContent.includes('地址已修改'));assert(q('#aiProviderModelsStatus').textContent.includes('请输入 API Key'));assert(!q('#aiProviderModelsBtn').disabled);
    q('#aiProviderKey').value='temporary-secret';q('#aiProviderModel').value='手填模型';let resolve,calls=0,body;app.api=(p,o)=>{calls++;assert.strictEqual(p,'/api/ai/providers/models');body=JSON.parse(o.body);return new Promise(r=>resolve=r)};const pending=ex('discoverAIProviderModels()');await ex('discoverAIProviderModels()');assert.strictEqual(calls,1);assert(q('#aiProviderModelsBtn').disabled);assert.deepStrictEqual(body,{base:'https://unsaved.invalid/v1',key:'temporary-secret',provider_id:'0123456789abcdef'});resolve({models:['safe-model','<img onerror=bad()>','safe-model']});await pending;assert.strictEqual(q('#aiProviderModel').value,'手填模型');assert.deepStrictEqual(q('#aiProviderModelOptions').children.map(x=>x.value),['safe-model','<img onerror=bad()>']);assert.strictEqual(q('#aiProviderModelOptions').innerHTML,'');assert(!q('#aiProviderModelsBtn').disabled);
    app.api=async()=>{throw new Error('denied temporary-secret')};await ex('discoverAIProviderModels()');assert(q('#aiProviderModelsStatus').textContent.includes('[已隐藏]'));assert(!q('#aiProviderModelsStatus').textContent.includes('temporary-secret'));
  });
  await test('模型发现表单变化和账号切换丢弃旧结果，新增不发送provider_id',async()=>{
    ex("selectedAccount='models-b';accountEpoch++;openAIProviderForm()");q('#aiProviderBase').value='https://new.invalid/v1';q('#aiProviderKey').value='new-key';let resolve,body;app.api=(_p,o)=>{body=JSON.parse(o.body);return new Promise(r=>resolve=r)};const pending=ex('discoverAIProviderModels()');q('#aiProviderBase').value='https://changed.invalid/v1';resolve({models:['stale-model']});await pending;assert.strictEqual(q('#aiProviderModelOptions').children.length,0);assert(!('provider_id' in body));
    let done;app.api=()=>new Promise(r=>done=r);q('#aiProviderBase').value='https://account.invalid/v1';const accountPending=ex('discoverAIProviderModels()');ex("selectedAccount='models-c';accountEpoch++;closeAIProviderForm()");done({models:['other-account-model']});await accountPending;assert.strictEqual(q('#aiProviderModelOptions').children.length,0);
  });
  await test('模型发现同时提供移动端可见十项列表并安全回填和清理',async()=>{
    ex("selectedAccount='models-visible';accountEpoch++;openAIProviderForm()");q('#aiProviderBase').value='https://models.invalid/v1';q('#aiProviderKey').value='model-key';app.modelList=Array.from({length:10},(_,i)=>i===4?'<img src=x onerror=bad()>':'model-'+(i+1));app.api=async()=>({models:app.modelList});await ex('discoverAIProviderModels()');assert.strictEqual(q('#aiProviderModelOptions').children.length,10);assert.strictEqual(q('#aiProviderModelList').children.length,10);assert(!q('#aiProviderModelList').classList.contains('hidden'));assert.strictEqual(q('#aiProviderModelList').children[4].textContent,'<img src=x onerror=bad()>');assert.strictEqual(q('#aiProviderModelList').innerHTML,'');q('#aiProviderModelList').value='<img src=x onerror=bad()>';ex('selectAIProviderModel()');assert.strictEqual(q('#aiProviderModel').value,'<img src=x onerror=bad()>');assert(q('#aiProviderModelsStatus').textContent.includes('<img src=x onerror=bad()>'));assert(q('#aiProviderModelList').classList.contains('hidden'),'选择模型后列表必须收起');assert(html.includes("onkeydown=\"if(event.key==='Escape')hideAIProviderModelList()\""));ex('hideAIProviderModelList()');assert(q('#aiProviderModelList').classList.contains('hidden'));
    ex('clearAIProviderModelChoices()');assert.strictEqual(q('#aiProviderModelList').children.length,0);assert(q('#aiProviderModelList').classList.contains('hidden'));assert(!q('#aiProviderModelsBtn').disabled);assert(html.includes('size="10"')&&html.includes('oninput="clearAIProviderModelChoices()"'));assert(html.includes('.model-choice-list option{min-height:44px'));
  });
  await test('运行与排队任务显示停止取消按钮并正确启用停止全部',async()=>{
    app.runTask={id:701,type:'signin',name:'运行任务',target:'@dummy',command:'/sign',enabled:1,running:true,queued:false};app.queueTask={id:702,type:'signin',name:'排队任务',target:'@dummy',command:'/sign',enabled:1,running:false,queued:true};
    ex('autos=[runTask,queueTask];autoStopBusy.clear();autoStopAllBusy=false;renderAutoList("signin");syncStopAllButton()');const markup=q('#aListSign').innerHTML;
    assert(markup.includes('data-auto-action="stop"'));assert(markup.includes('>停止</button>'));assert(markup.includes('>取消排队</button>'));assert(markup.includes('>运行中</span>'));assert(markup.includes('>排队中</span>'));assert(!q('#autoStopAll').disabled);
    ex('autos=[{...runTask,running:false,queued:false}];syncStopAllButton()');assert(q('#autoStopAll').disabled);
  });
  await test('单项停止二次确认防重复并携带冻结账号',async()=>{
    ex("selectedAccount='stop-a';accountEpoch++;autos=[runTask];autoStopBusy.clear();autoStopAllBusy=false");let requests=[],done,loads=0;app.loadAutos=async()=>{loads++};
    app.window.confirm=message=>{assert(message.includes('中止当前正在执行的步骤'));return false};app.api=async(p,o)=>{requests.push([p,o]);return {ok:true}};await ex('stopAuto(701)');assert.strictEqual(requests.length,0);
    app.window.confirm=()=>true;app.api=(p,o)=>{requests.push([p,o]);return new Promise(r=>done=r)};const pending=ex('stopAuto(701)');await Promise.resolve();const duplicate=ex('stopAuto(701)');assert.strictEqual(requests.length,1);assert.strictEqual(requests[0][0],'/api/autos/701/stop');assert.strictEqual(requests[0][1]._account.id,'stop-a');done({ok:true,status:'stopped'});await pending;await duplicate;assert.strictEqual(loads,1);assert.strictEqual(ex('autoStopBusy.size'),0);
  });
  await test('旧任务DOM不能停止新账号同ID任务且停止全部需确认',async()=>{
    ex("selectedAccount='old-stop';accountEpoch++;autos=[runTask];renderAutoList('signin')");const oldHandler=q('#aListSign').onclick;let requests=[];app.api=async(p,o)=>{requests.push([p,o]);return {ok:true,stopped:[701,702]}};app.loadAutos=async()=>{};app.window.confirm=()=>true;
    ex("selectedAccount='new-stop';accountEpoch++;autos=[{...runTask,name:'新账号同ID'}]");oldHandler({target:{closest:()=>({dataset:{autoAction:'stop',autoId:'701'}})}});assert.strictEqual(requests.length,0);
    ex('autos=[runTask,queueTask];autoStopAllBusy=false');app.window.confirm=()=>false;await ex('stopAllAutos()');assert.strictEqual(requests.length,0);
    let done;app.window.confirm=message=>{assert(message.includes('中止当前步骤'));return true};app.api=(p,o)=>{requests.push([p,o]);return new Promise(r=>done=r)};const stopping=ex('stopAllAutos()');await Promise.resolve();const duplicate=ex('stopAllAutos()');assert.strictEqual(requests.length,1);assert.strictEqual(requests[0][0],'/api/autos/stop-all?type=signin');assert.strictEqual(requests[0][1]._account.id,'new-stop');done({ok:true,stopped:[701,702]});await stopping;await duplicate;assert.strictEqual(ex('autoStopAllBusy'),false);
  });
  const realAnomalyLoader=app.loadAnomalies;
  await test('异常分类走独立接口并安全渲染状态次数时间回复',async()=>{
    ex("selectedAccount='anomaly-a';accountEpoch++;logKind='anomaly';anomalySeq++;anomalies=[]");app.loadLogs=realLogLoader;let paths=[];app.api=async p=>{paths.push(p);return {count:4,items:[
      {id:'x<1',name:'<img src=x onerror=bad()>',type:'signin',status:'failed',retry_count:1,retry_limit:3,last_attempt:'昨天',next_run_at:'明天',running:false,queued:false,last_result:{reply:'<script>bad()</script>'}},
      {id:2,name:'排队异常',type:'custom',status:'interrupted',retry_count:2,retry_limit:2,running:false,queued:true,last_result:null},
      {id:3,name:'待确认异常',type:'keepalive',status:'unconfirmed',retry_count:0,retry_limit:1,running:false,queued:false,last_result:null},
      {id:4,name:'停止异常',type:'custom',status:'stopped',retry_count:0,retry_limit:0,running:false,queued:false,last_result:null}
    ]}};await ex('loadLogs()');assert.deepStrictEqual(paths,['/api/anomalies']);const markup=q('#logList').innerHTML;
    assert(markup.includes('&lt;img src=x onerror=bad()&gt;'));assert(markup.includes('&lt;script&gt;bad()&lt;/script&gt;'));assert(!markup.includes('<img src=x')&&!markup.includes('<script>bad()'));
    assert(markup.includes('失败'));assert(markup.includes('中断'));assert(markup.includes('待确认'));assert(markup.includes('已停止'));assert(markup.includes('重试 1 / 3'));assert(markup.includes('上次 昨天'));assert(markup.includes('最后回复：'));assert(markup.includes('确认成功'));assert(markup.includes('disabled'));
  });
  await test('异常四项动作发送精确请求体并刷新异常与任务',async()=>{
    let requests=[],refreshA=0,refreshT=0;app.api=async(p,o)=>{requests.push([p,o]);return {ok:true}};app.loadAnomalies=async()=>{refreshA++};app.loadAutos=async()=>{refreshT++};app.window.confirm=()=>true;
    for(const action of ['confirm_success','mark_failed','retry_once','disable']){
      ex("anomalies=[{id:801,name:'待处理',type:'signin',status:'unconfirmed',running:false,queued:false}];anomalyBusyIds.clear()");await ex(`resolveAnomaly('801','${action}')`);
      const [path,options]=requests.at(-1);assert.strictEqual(path,'/api/anomalies/801/resolve');assert.strictEqual(options.method,'POST');assert.deepStrictEqual(JSON.parse(options.body),{action});assert.strictEqual(options._account.id,'anomaly-a');
    }
    assert.strictEqual(requests.length,4);assert.strictEqual(refreshA,4);assert.strictEqual(refreshT,4);
  });
  await test('异常动作取消、运行排队禁用且非签到不可确认成功',async()=>{
    let sent=0;app.api=async()=>{sent++;return {}};app.loadAnomalies=async()=>{};app.loadAutos=async()=>{};app.window.confirm=()=>false;
    ex("anomalies=[{id:1,name:'取消',type:'signin',running:false,queued:false}]");await ex("resolveAnomaly('1','mark_failed')");assert.strictEqual(sent,0);
    app.window.confirm=()=>true;for(const state of [{running:true,queued:false},{running:false,queued:true}]){app.stateFix=state;ex("anomalies=[{id:2,name:'忙碌',type:'signin',...stateFix}]");await ex("resolveAnomaly('2','retry_once')")};
    ex("anomalies=[{id:3,name:'自定义',type:'custom',running:false,queued:false}]");await ex("resolveAnomaly('3','confirm_success')");assert.strictEqual(sent,0);
  });
  await test('异常旧响应在切账号清空后不得覆盖新账号',async()=>{
    app.loadAnomalies=realAnomalyLoader;ex("selectedAccount='stale-a';accountEpoch++;logKind='anomaly';anomalies=[{id:9,name:'旧缓存'}]");let done;app.api=()=>new Promise(r=>done=r);const pending=ex('loadAnomalies()');
    ex("selectedAccount='stale-b';accountEpoch++;anomalySeq++;anomalies=[]");done({count:1,items:[{id:10,name:'迟到异常',type:'signin',status:'failed'}]});await pending;assert.strictEqual(ex('anomalies.length'),0);assert(!q('#logList').innerHTML.includes('迟到异常'));
  });
  await test('隐藏时暂停五秒轮询，回前台立即刷新当前分类',async()=>{
    let tick,states=0,logs=0,skills=0;app.setInterval=fn=>{tick=fn;return 99};app.clearInterval=()=>{};app.api=async()=>({});
    app.loadState=()=>{states++};app.loadLogs=()=>{logs++};app.loadFlockSkill=()=>{skills++};for(const name of ['loadAccounts','loadSettings','loadRules','loadAutos','loadRuleGroups','renderAccounts','renderEmojis','pickAction','pickGrabAct','applyTheme'])app[name]=()=>{};
    ex("activeTab='logs';bootstrapTimer=null");await ex('bootstrap()');states=logs=0;
    ex("document.visibilityState='hidden'");tick();assert.strictEqual(states,0);assert.strictEqual(logs,0);assert.strictEqual(skills,0);ex('document.listeners.visibilitychange()');assert.strictEqual(states,0);assert.strictEqual(logs,0);
    ex("document.visibilityState='visible'");assert.strictEqual(ex('pageIsHidden()'),false);ex('refreshVisibleTab()');assert.strictEqual(states,1);assert.strictEqual(logs,1);assert(js.includes("addEventListener('visibilitychange',()=>{if(!pageIsHidden())refreshVisibleTab()})"));tick();assert.strictEqual(states,2);assert.strictEqual(logs,2);assert.strictEqual(skills,0);ex("activeTab='settings';waterAISkillBusy=false;waterAISkillLoading=false");tick();assert.strictEqual(skills,1);ex('waterAISkillBusy=true');tick();assert.strictEqual(skills,1);ex("waterAISkillBusy=false;waterAISkillLoading=true");tick();assert.strictEqual(skills,1);ex("waterAISkillLoading=false;activeTab='autos'");tick();assert.strictEqual(skills,1);assert(js.includes('setInterval(pollVisibleState,5000)'));assert(js.includes('loadFlockSkill(true)'));
  });
  await test('日志导出CSV和加载更早携带分类搜索与游标',async()=>{
    assert(html.includes('onclick="exportLogs()"')&&html.includes('id="logMore"'));
    ex("selectedAccount='log-more';accountEpoch++;logKind='signin';logQ='x';logBefore=0;logHasMore=false");
    assert(js.includes("'/api/logs/export?kind='+encodeURIComponent(logKind)"));assert(js.includes("logQ?('&q='+encodeURIComponent(logQ))"));assert(js.includes("link.download='tg-persona-logs.csv'"));
    const req=[];app.api=async(p,o)=>{req.push([p,o]);return {hits:[{id:42,ts:1,action:'signin',ok:1,detail:{}}],has_more:true}};
    ex("logOpenIds.clear();document.querySelector('#logList').innerHTML='';logBefore=99;logHasMore=true");
    await ex('loadMoreLogs()');assert(req[0][0].includes('before=99')&&req[0][0].includes('n=30'));assert.strictEqual(ex('logBefore'),42);assert(ex('logHasMore'));
    ex('logBefore=0;logHasMore=false;loadMoreLogs()');assert.strictEqual(req.length,1);
  });
  await test('AI用量按日功能线路展示且失败不破坏页面',async()=>{
    ex("selectedAccount='usage';accountEpoch++;aiUsageBusy=false");app.api=async p=>{assert.strictEqual(p,'/api/ai/usage?days=14');return {days:[{day:'2026-11-12',input_tokens:12,output_tokens:3}],features:[{feature:'ai_flock',input_tokens:12,output_tokens:3}],providers:[{note:'主线路',input_tokens:12,output_tokens:3}]}};
    await ex('loadAIUsage()');const body=q('#aiUsageBody');assert.strictEqual(body.children.length,1);assert.strictEqual(body.innerHTML,'');const wrap=body.children[0],labels=[...new Set((wrap.children||[]).map(node=>node.textContent))];assert(labels.some(v=>String(v).includes('最近 14 天')));assert(labels.some(v=>String(v).includes('AI 水群')));assert(labels.some(v=>String(v).includes('主线路')));
    app.api=async()=>{throw new Error('mock usage error')};await ex('loadAIUsage()');assert(q('#aiUsageBody').textContent.includes('用量加载失败'));
  });
  await test('知识引用预览只读提交文本字数与按需模式',async()=>{
    ex("selectedAccount='kp';accountEpoch++;aiProvidersLoaded=true");q('#knowledgePreviewText').value='CF 522 怎么办';q('#knowledgePreviewChars').value='500';q('#knowledgePreviewOnDemand').value='1';
    let request;app.api=async(p,o)=>{request=[p,o];return {mode:'relevant',chars:500,reason:'提问或求助，引用约 500 字',preview:'知识片段'}};
    await ex('previewKnowledge()');assert.strictEqual(request[0],'/api/ai/flock/knowledge/preview');assert.deepStrictEqual(JSON.parse(request[1].body),{text:'CF 522 怎么办',knowledge_chars:500,knowledge_on_demand:1});assert(q('#knowledgePreviewResult').textContent.includes('提问或求助，引用约 500 字'));assert(q('#knowledgePreviewResult').textContent.includes('自动知识：已关闭'));assert(q('#knowledgePreviewResult').textContent.includes('知识片段'));assert(!q('#knowledgePreviewBtn').disabled);
    app.api=async()=>({mode:'',chars:0,preview:'',reason:'该消息不会引用知识'});await ex('previewKnowledge()');assert(q('#knowledgePreviewResult').textContent.includes('该消息不会引用知识'));
  });
  await test('自动备份保存账号时间密码备注且立即备份提示结果',async()=>{
    ex("selectedAccount='backup';accountEpoch++;autoBackupBusy=false");app.api=async p=>({enabled:true,time:'04:30',account:'default',caption_password:true,password_present:true,last_run:'2026-11-12 04:30',last_error:'',accounts:[{id:'default',label:'默认',logged_in:true,phase:'ready'},{id:'second',label:'小号',logged_in:false,phase:'idle'}]});
    await ex('loadAutoBackup()');assert(q('#autoBackupEnabled').checked);assert.strictEqual(q('#autoBackupPassword').value,'');assert(q('#autoBackupPassword').placeholder.includes('留空不修改'));
    const options=q('#autoBackupAccount').children;assert.strictEqual(options.length,2);assert.strictEqual(options[0].value,'default');assert(options[1].textContent.includes('小号'));
    let request;app.api=async(p,o)=>{if(o&&o.method==='PUT')request=[p,o];return o&&o.method==='PUT'?{ok:true}:{enabled:false,accounts:[]}};ex('autoBackupBusy=false');q('#autoBackupTime').value='05:15';q('#autoBackupAccount').value='second';q('#autoBackupCaptionPassword').checked=true;q('#autoBackupPassword').value='secret123';
    await ex('saveAutoBackup()');assert.strictEqual(request[0],'/api/migration/auto-backup');assert.deepStrictEqual(JSON.parse(request[1].body),{enabled:1,time:'05:15',account:'second',caption_password:1,password:'secret123'});
    let ran=false;app.api=async(p,o)=>{if(p==='/api/migration/auto-backup/run'){ran=true;return {ok:true,file:'tg-persona-migration-1.tgp',removed:2}}return {enabled:true,time:'05:15',account:'second',caption_password:true,password_present:true,last_run:'2026-11-12 05:15',last_error:'',accounts:[{id:'default',label:'默认',logged_in:true}]}};app.window.confirm=()=>true;await ex('runAutoBackupNow()');assert(ran);assert(q('#autoBackupStatus').textContent.includes('2026-11-12 05:15'));assert(!q('#autoBackupNow').disabled);
    ex('autoBackupBusy=false');q('#autoBackupEnabled').checked=false;ex('syncAutoBackupForm()');assert(q('#autoBackupConfig').classList.contains('hidden'));assert(!q('#autoBackupSave').classList.contains('hidden'),'关闭自动备份后保存按钮必须保留');
    let offReq;app.api=async(p,o)=>{if(o&&o.method==='PUT')offReq=[p,o];return {enabled:false,time:'05:15',account:'second',caption_password:true,password_present:true,last_run:'',last_error:'',accounts:[{id:'default',label:'默认',logged_in:true}]}};await ex('saveAutoBackup()');assert(offReq&&JSON.parse(offReq[1].body).enabled===0,'关闭自动备份要能提交 enabled:0');
    q('#unifiedBackupEnabled').checked=false;ex('syncUnifiedBackupForm()');assert(q('#unifiedBackupConfig').classList.contains('hidden'));assert(!q('#unifiedBackupSave').classList.contains('hidden'),'关闭统一上传后保存按钮必须保留');
    q('#webdavEnabled').checked=true;ex('syncWebdavForm()');assert(!q('#webdavConfig').classList.contains('hidden'));q('#webdavEnabled').checked=false;ex('syncWebdavForm()');assert(q('#webdavConfig').classList.contains('hidden'));assert(!q('#webdavSave').classList.contains('hidden'),'关闭 WebDAV 后保存按钮必须保留');
    let wreq;app.api=async(p,o)=>{if(o&&o.method==='PUT')wreq=[p,o];return {ok:true,accounts:[]}};ex('webdavBusy=false');q('#webdavEnabled').checked=true;q('#webdavUrl').value=' https://dav.example.com/dav ';q('#webdavUsername').value=' u ';q('#webdavPassword').value='secret';await ex('saveWebdav()');assert.strictEqual(wreq[0],'/api/migration/webdav');assert.deepStrictEqual(JSON.parse(wreq[1].body),{enabled:1,url:'https://dav.example.com/dav',username:'u',password:'secret'});
  });
  await test('观看保活日志有独立分类并展示账号影片和步骤',async()=>{
    const start=html.indexOf('<section id="tab-logs">'),end=html.indexOf('</section>',start),part=html.slice(start,end);
    assert(part.includes('data-k="emby"')&&part.includes('观看保活'));assert(js.includes("emby:'观看保活'"));
    context.logFixture={action:'emby',ok:1,ts:1,grp_name:'略略略',detail:{account:'略略略',item:'小黄人与大怪兽',message:'观看完成',play_sec:390,bytes:419430400,steps:[{name:'开始观看',ok:true}]}};
    const markup=run('logRow(logFixture)');assert(markup.includes('略略略')&&markup.includes('小黄人与大怪兽'));assert(markup.includes('观看时长')&&markup.includes('6 分 30 秒'));assert(markup.includes('400.0 MB'));assert(markup.includes('步骤 1')&&markup.includes('开始观看'));
  });
  await test('群诗词签到日志显示盲盒领取结果',async()=>{
    context.logFixture={action:'signin',ok:1,ts:1,chat_id:'@poem',detail:{task:'诗词签到',mode:'poem_group',first:'上句',second:'下句',final:'就位',box:'success',box_button:'盲盒',box_reply:'恭喜获得',poem_box_wait:12,sent_messages:[1,2,3],deleted_messages:[1]}};
    const markup=run('logRow(logFixture)');
    assert(markup.includes('盲盒')&&markup.includes('已领取'),'日志要显示盲盒已领取');
    assert(markup.includes('恭喜获得')&&markup.includes('12 秒'),'日志要带盲盒回复和等待时长');
    context.logFixture.detail={...context.logFixture.detail,box:'not_found',box_reply:''};
    assert(run('logRow(logFixture)').includes('没等到我们发出的盲盒消息'),'没等到盲盒也要写明');
  });
  await test('日志轮询重绘保留当前展开详情',async()=>{
    assert(js.includes('let logOpenIds=new Set()'));
    assert(js.includes("open=logOpenIds.has(logId)?' open':''"));
    assert(js.includes("item.classList.toggle('open')"));
    assert(js.includes('data-log-id='));
    assert(!js.includes('class="logitem" onclick="this.classList.toggle'));
  });
  await test('日志页按模板收口：头部操作菜单、横滑分类与日期分组',async()=>{
    const start=html.indexOf('<section id="tab-logs">'),end=html.indexOf('</section>',start),part=html.slice(start,end);
    const actions=part.indexOf('class="logs-actions"'),list=part.indexOf('id="logList"');assert(actions>0&&actions<list);
    assert.strictEqual((part.match(/clearLogs\(/g)||[]).length,2);assert(part.includes('class="danger"')&&part.includes('clearLogs(0)'));
    assert(part.includes('onclick="exportLogs()"')&&part.includes('class="log-act"'));
    assert(part.includes('class="log-entries"')&&part.includes('id="personaCenter"')&&part.includes('id="actCenterCard"'));
    assert(html.includes('#tab-logs #logSeg.log-kinds{display:flex;flex-wrap:nowrap;overflow-x:auto'));
    assert(js.includes('function logDayInfo')&&js.includes('class="log-date"')&&js.includes('function logTags'));
    assert(html.includes('#tab-logs #logList .logitem.ok::before')&&html.includes('#tab-logs #logList .logitem.no::before'));
  });
  await test('系统更新卡保留在桌面设置且移动入口可进入',async()=>{
    const start=html.indexOf('<section id="tab-settings">'),end=html.indexOf('</section>',start);
    const part=html.slice(start,end),update=part.indexOf('id="systemUpdateCard"');
    assert(update>0,'设置页应有系统更新卡');
    const before=part.slice(Math.max(0,update-80),update);
    assert(before.includes('class="fold sub-fold"'));
    const tag=part.slice(update,part.indexOf('>',update)+1);
    assert(!tag.includes(' open'),'系统更新默认收起');
    assert(part.includes('data-mset-target="systemUpdateCard"'),'移动入口应包含系统更新');
  });
  await test('移动端设置按外观账号AI网络系统四组呈现',async()=>{
    const start=html.indexOf('id="mSettingsHub"'),end=html.indexOf('id="mSettingsDetail"',start);
    const hub=html.slice(start,end);
    for(const label of ['外观','账号AI与工具','网络与环境','系统'])assert(hub.includes('>'+label+'<'),'缺少分组 '+label);
    for(const title of ['主题与组件','共享图标库','账号与行为','API 与用量','AI学习拓展','出口 IP 设置','CF 验证环境','系统与更新','导出与迁移','通知与时区','面板与安全','使用与引导'])assert(hub.includes('>'+title+'</b>'),'缺少入口 '+title);
    assert(!hub.includes('学习记忆')&&!hub.includes('AI学习与记忆'),'必须保留 AI学习拓展 原名');
    const serverPos=hub.indexOf('data-mset-target="serverConsoleCard"');
    assert(serverPos>hub.indexOf('data-mset-target="opsAiCard"')&&serverPos<hub.indexOf('data-mset-target="learnHubCard"'),'服务器管理应紧挨不懂就问我');
    assert(serverPos<hub.indexOf('>系统<'),'服务器管理应从系统组移到账号AI与工具组');
  });
  await test('CF 验证环境就绪使用状态标签',async()=>{
    assert(html.includes('.mset-val.ok{')&&html.includes('.mset-val.ok::before'));
    const fn=slice('function updateSettingsHub','async function loadSettingsHub');
    assert(fn.includes("cfLabel==='就绪'")&&fn.includes("classList.toggle('ok'"));
  });
  await test('移动端入口只在小屏接管原有设置卡',async()=>{
    assert(html.includes('#mSettingsHub,#mSettingsDetail{display:none}'));
    assert(html.includes('#tab-settings>h2,#tab-settings>.sub,#tab-settings>.card{display:none}'));
    assert(html.includes('#mSettingsHub{display:block}'));
    assert(html.includes('#tab-settings.m-set-detail #mSettingsDetail{display:block}'));
  });
  await test('设置出口状态只显示直连规则代理',async()=>{
    run(slice('function settingsExitLabel','function settingsUpdateLabel'));
    assert.strictEqual(run("settingsExitLabel({active:'',per_account:false,accounts:[]})"),'直连');
    assert.strictEqual(run("settingsExitLabel({active:'pro:x',per_account:false,accounts:[]})"),'代理');
    assert.strictEqual(run("settingsExitLabel({active:'',per_account:true,accounts:[{id:'default',node_id:'pro:jp'}]})"),'规则');
    assert.strictEqual(run("settingsExitLabel({active:'pro:x',per_account:true,accounts:[{id:'default',node_id:''}]})"),'代理','分别配置未落节点时按全局出口显示代理');
    assert(!html.includes(`msetProxyVal">'+esc(`),'出口状态不能显示节点名');
  });
  await test('设置主题入口显示主题与组件组合',async()=>{
    const fn=slice('function updateSettingsHub','async function loadSettingsHub');
    assert(fn.includes("theme+'·'+comp"));
    assert(fn.includes('THEME_COLORS[currentThemeColor()]')&&fn.includes('UI_COMPONENTS[currentComponentName()]'));
    assert(html.includes('id="msetThemeVal"'));
  });
  await test('实例与资源展示本机环形指标并保留远程扩展结构',async()=>{
    assert(html.includes('id="instanceCard"')&&html.includes('id="instanceList"'));
    assert(html.includes('data-mset-title="实例与资源"'));
    assert(html.includes('data-mset-target="instanceCard"')&&html.includes('id="msetInstanceVal"'));
    assert(html.includes('.inst-ring .bar')&&html.includes('.inst-gauge.warn'));
    run(slice('function instEsc','async function loadSettingsHub'));
    assert.strictEqual(run('fmtInstBytes(1536)'),'1.5 KB');
    assert.strictEqual(run('fmtInstDuration(154320)'),'1天 18小时');
    const markup=run("renderInstance({id:'local',name:'本机',online:true,hostname:'vps',os:'Linux',cpu:{usage:1,cores:4},load:{'1':0.12,'5':0.08,'15':0.05},memory:{total:26959585280,used:1825361101},disk:{total:222157586432,used:11381663334},network:{rx:3758096384,tx:1288490189,rx_rate:1024,tx_rate:512},io:{read:1181116006,write:26414070170,read_rate:2048,write_rate:4096},uptime:154320,boot_time:1764890000,processes:88,meta:{note:'香港节点 · 年付',price:35,currency:'CAD',cycle:'year',next_renewal:'2026-12-14',days_left:7,reminder_days:[14,7,3]}})");
    assert(markup.includes('inst-ring')&&markup.includes('aria-valuenow="1.0"'));
    assert(markup.includes('1.7 GB / 25.1 GB')&&markup.includes('10.6 GB / 206.9 GB'));
    assert(markup.includes('0.12 / 0.08 / 0.05')&&markup.includes('88 个'));
    assert(markup.includes('inst-dot')&&markup.includes('inst-state'));
    assert(markup.includes('inst-billing')&&markup.includes('续费提醒')&&markup.includes('到期前 14 / 7 / 3 天推送'));
    assert(markup.includes('C$35')&&markup.includes('/ 年')&&markup.includes('还剩 7 天')&&markup.includes('2026-12-14'));
    assert(markup.includes('香港节点 · 年付')&&markup.includes('inst-bill-form hidden'));
    assert(markup.includes('dt-picker type="date"')&&markup.includes('data-inst-price')&&markup.includes('data-inst-currency'));
    assert(markup.includes('人民币 CNY')&&markup.includes('美元 USD')&&markup.includes('欧元 EUR')&&markup.includes('加拿大元 CAD'));
    assert(markup.includes('inst-ip-row')&&markup.includes('data-inst-eye')&&markup.includes('••••'));
    assert.strictEqual(run("fmtInstMoney({price:1200,currency:'JPY'})"),'JP¥1,200');
    assert.strictEqual(run("fmtInstMoney({price:35.5,currency:'USD'})"),'US$35.5');
    assert(run('instDaysBadge(3)').includes('danger')&&run('instDaysBadge(7)').includes('warn'));
    run("globalThis.instIpVisible={local:true};globalThis.instIpCache={local:{v4:'45.196.235.7',v6:'2400:cb00::1'}}");
    const ip=run("instIpValuesHtml('local')");
    assert(ip.includes('45.196.235.7')&&ip.includes('2400:cb00::1'),'眼睛打开后显示 v4/v6');
    assert(js.includes("api('/api/instances/'+encodeURIComponent(id)+'/meta'"),'续费表单接保存接口');
    assert(html.includes('.inst-eye.on .eye-on{display:none}'),'眼睛按钮有显隐状态样式');
  });
  await test('移动详情移动真实节点并按占位原位恢复',async()=>{
    const fn=slice('function openSettingsDetail','function closeSettingsDetail');
    assert(fn.includes('document.createComment')&&fn.includes('insertBefore')&&fn.includes('mset-detail-target'));
    assert(fn.includes("if(ids.includes('systemUpdateCard')){loadUpd(false);loadUpdateHistory();loadGithubToken();loadDockerRepair();loadLegacyCleanup()}"),'手机端进入系统与更新详情也要加载历史版本与令牌状态');
    const back=slice('function closeSettingsDetail','let reorderState=null');
    assert(back.includes('item.ph.parentNode.insertBefore(item.el,item.ph)'));
    assert(back.includes('replaceChildren()'));
    assert(html.includes("if(t!=='settings')closeSettingsDetail()"));
    assert(html.includes("window.matchMedia('(max-width:759px)')"));
  });
  await test('品牌显示当前版本并在每次面板启动静默检测更新',async()=>{
    assert(html.includes('id="brandVersion"'));
    assert(html.includes('id="brandUpdate"'));
    assert(js.includes('function renderBrandVersion(s)'));
    assert(js.includes("autoCheckVersion();"));
    assert(js.includes("await loadUpd(true)"));
  });
  await test('号主指令默认关闭限额为零，关键词必填且单独保存',async()=>{
    ex("selectedAccount='owner-settings';accountEpoch++;resetOwnerAIUI()");
    assert(!q('#ownerCorrectionEnabled').checked&&!q('#ownerSummaryEnabled').checked&&!q('#ownerPauseEnabled').checked);
    for(const id of ['ownerDailyTotal','ownerDailyLearning','ownerDailyFlock'])assert.strictEqual(q('#'+id).value,'0');
    q('#ownerCorrectionEnabled').checked=true;let sent=0;app.api=async()=>{sent++;return {ok:true}};
    await ex('saveOwnerAISettings()');assert.strictEqual(sent,0);
    q('#ownerCorrectionKeywords').value='改正';q('#ownerSummaryKeywords').value='最近他们聊了什么';q('#ownerSummaryEnabled').checked=true;q('#ownerPauseEnabled').checked=true;q('#ownerPauseMinutes').value='15';
    let request;app.api=async(p,o)=>{request=[p,o];return {ok:true}};await ex('saveOwnerAISettings()');
    assert.strictEqual(request[0],'/api/ai/flock/owner-settings');const body=JSON.parse(request[1].body);
    assert.strictEqual(body.flock_owner_pause_minutes,15);assert.strictEqual(body.flock_correction_keywords,'改正');assert.strictEqual(body.flock_daily_total_tokens,0);assert.strictEqual(request[1]._account.id,'owner-settings');
  });
  await test('号主设置与记忆迟到响应不能泄露到新账号',async()=>{
    ex("selectedAccount='owner-a';accountEpoch++;resetOwnerAIUI()");let done;app.api=()=>new Promise(r=>done=r);const pending=ex('loadOwnerAISettings()');
    ex("selectedAccount='owner-b';accountEpoch++;resetOwnerAIUI()");done({settings:{flock_correction_enabled:'1',flock_correction_keywords:'旧账号内容'}});await pending;assert.strictEqual(q('#ownerCorrectionKeywords').value,'');assert(!q('#ownerCorrectionEnabled').checked);
    q('#memoryFile').value='study';app.api=()=>new Promise(r=>done=r);const memory=ex('loadMemory()');
    ex("selectedAccount='owner-c';accountEpoch++;resetOwnerAIUI()");done({items:[{body:'旧账号私密记忆'}],version:'1'});await memory;assert.strictEqual(q('#memoryList').children.length,0);
  });
  await test('学习累计统计区分主人群友和待处理，预算显示不限额',async()=>{
    app.metricsFixture={sample_count:0,learning_metrics:{last_collected:1794529129,today:{owner:{collected:2,learned:2},group:{collected:40,learned:40}},total:{owner:{collected:2,learned:2,pending:0},group:{collected:40,learned:40,pending:0}}}};
    ex('renderLearningMetrics(metricsFixture)');assert.strictEqual(q('#waterAiSkillSamples').textContent,'待学习样本：0');
    const lines=q('#learningMetrics').children.map(n=>n.textContent+n.children.map(item=>item.textContent).join(''));assert(lines.some(v=>v.includes('群友：今日采集 40')));assert(lines.some(v=>v.includes('主人：今日采集 2')));
    assert(!q('#learningLastCollected').textContent.includes('1794529129'));
    app.budgetFixture=[{label:'全部 AI',used:42,limit:0,paused:false}];ex('renderOwnerAIBudgets(budgetFixture)');assert(q('#ownerBudgetStatus').textContent.includes('不限额'));
  });
  await test('记忆查看只显示纯文本，保存携带版本与冻结账号',async()=>{
    ex("selectedAccount='memory-edit';accountEpoch++;resetOwnerAIUI()");q('#memoryFile').value='study';q('#memorySearch').value='电影';
    app.api=async(p,o)=>{assert(p.includes('file=study')&&p.includes('q='));return {version:'v1',offset:0,total:1,items:[{start:0,body:'<img src=x>电影',group:'本群',created_at:1794529129,pinned:false,source:'learning'}]}};
    await ex('loadMemory()');const row=q('#memoryList').children[0];assert.strictEqual(row.children[1].textContent,'<img src=x>电影');assert.strictEqual(row.children[1].innerHTML,'');
    let request;const loader=app.loadMemory;app.loadMemory=async()=>{};app.api=async(p,o)=>{request=[p,o];return {ok:true}};app.memoryEditBody={version:'v1',body:'改正后的内容'};await ex("mutateMemory('study',0,memoryEditBody,accountContext())");
    assert.strictEqual(request[0],'/api/ai/flock/memory/study/0');assert.deepStrictEqual(JSON.parse(request[1].body),{version:'v1',body:'改正后的内容'});assert.strictEqual(request[1]._account.id,'memory-edit');app.loadMemory=loader;
  });
  await test('水群测试入口只列当前任务监听群，打开不发送消息',async()=>{
    ex("selectedAccount='test-flock-a';accountEpoch++;resetWaterAITest();watchedGroups=[{chat_id:'-1',name:'群<img>'},{chat_id:'-2',name:'别的群'}];waterAIJobs=[{id:1,name:'任务<img>',groups:'-1,-9',enabled:0}]");
    let sent=0;app.api=async(p,o)=>{if(o&&o.method==='POST')sent++;return {ok:true}};ex('renderWaterAIJobs()');assert(q('#waterAiJobsList').innerHTML.includes('data-water-action="test"'));await ex("mutateWaterAIJob('1','test')");    assert.strictEqual(sent,0);assert(!q('#waterAiTestForm').classList.contains('hidden'));assert.strictEqual(q('#waterAiTestTitle').textContent,'水群测试：任务<img>');assert.strictEqual(q('#waterAiTestGroup').value,'-1');assert.strictEqual(q('#waterAiTestGroup').children.length,2);assert.strictEqual(q('#waterAiTestGroup').children[1].textContent,'群<img>');
    q('#waterAiTestText').value=' ';await ex('runWaterAITest()');assert.strictEqual(sent,0);q('#waterAiTestGroup').value='-2';q('#waterAiTestText').value='聊聊天';await ex('runWaterAITest()');assert.strictEqual(sent,0);ex('closeWaterAITest()');assert(q('#waterAiTestForm').classList.contains('hidden'));
  });
  await test('水群测试只提交一次模型要求并显示实际回复',async()=>{
    ex("selectedAccount='test-flock-b';accountEpoch++;resetWaterAITest();watchedGroups=[{chat_id:'-1',name:'测试群'}];waterAIJobs=[{id:7,name:'测试任务',groups:'-1'}];openWaterAITest(7)");q('#waterAiTestText').value='请问大家晚饭吃什么';let done;const requests=[];app.api=(p,o)=>{requests.push([p,o]);return new Promise(r=>done=r)};app.loadWaterAIJobs=async()=>{};
    const pending=ex('runWaterAITest()');await ex('runWaterAITest()');assert.strictEqual(requests.length,1);assert.strictEqual(requests[0][0],'/api/ai/flock/jobs/7/test');assert.strictEqual(requests[0][1]._account.id,'test-flock-b');assert.deepStrictEqual(JSON.parse(requests[0][1].body),{chat_id:'-1',text:'请问大家晚饭吃什么'});assert(q('#waterAiTestSend').disabled&&q('#waterAiTestGroup').disabled&&q('#waterAiTestText').disabled);
    done({ok:true,sent:true,reply:'<img src=x>晚饭吃啥呢'});await pending;assert(q('#waterAiTestResult').textContent.includes('<img src=x>晚饭吃啥呢'));assert.strictEqual(q('#waterAiTestResult').innerHTML,'');assert(!q('#waterAiTestSend').disabled);
  });
  await test('水群测试未发送与失败明确提示，切换账号忽略迟到结果',async()=>{
    app.api=async()=>({ok:true,sent:false,reason:'模型选择不回复'});await ex('runWaterAITest()');assert.strictEqual(q('#waterAiTestResult').textContent,'未发送：模型选择不回复');app.api=async()=>{throw new Error('模型不可用')};await ex('runWaterAITest()');assert(q('#waterAiTestResult').textContent.includes('测试失败：模型不可用'));assert(!q('#waterAiTestSend').disabled);
    let dones=[];app.api=()=>new Promise(r=>dones.push(r));const pending=ex('runWaterAITest()');ex("selectedAccount='test-flock-c';accountEpoch++;resetWaterAIState()");q('#waterAiTestResult').textContent='新账号';dones.splice(0).forEach(f=>f({sent:true,reply:'旧账号回复'}));await pending;assert.strictEqual(q('#waterAiTestResult').textContent,'新账号');assert.strictEqual(ex('waterAITestJobId'),null);assert.strictEqual(q('#waterAiTestText').value,'');assert(!q('#waterAiTestSend').disabled);
  });
  await test('引用明细在日志轮询重绘后保持展开且无需重复请求',async()=>{
    app.loadLogs=realLogLoader;ex("selectedAccount='trace-a';accountEpoch++;logKind='ai_flock';logQ='';resetLogOpenState();logOpenIds.add('90')");app.traceHit={id:90,ts:1,action:'ai_flock',ok:1,chat_id:'-1',detail:{has_trace:true}};
    let done,traceCalls=0;app.api=async path=>{if(path.includes('/traces/')){traceCalls++;return new Promise(r=>done=r)}return {hits:[app.traceHit],counts:{}}};
    const pending=ex('loadFlockTrace(90)');await ex('loadFlockTrace(90)');assert.strictEqual(traceCalls,1,'重复点击不应重复请求引用');await ex('loadLogs()');assert(q('#logList').innerHTML.includes('正在加载引用'),'引用加载中标记未出现');
    done({references:{study:'<img src=x onerror=bad()>私有记忆'}});await pending;await ex('loadLogs()');const first=q('#logList').innerHTML;assert(/logitem[^\"]* open/.test(first),'展开日志应保留 open 状态');assert(first.includes('收起引用明细'));assert(first.includes('&lt;img'));assert(!first.includes('<img src=x'));assert(first.includes('私有记忆'));
    await ex('loadLogs()');assert.strictEqual(q('#logList').innerHTML,first);assert.strictEqual(traceCalls,1);
    await ex('loadFlockTrace(90)');await ex('loadLogs()');assert(!q('#logList').innerHTML.includes('<pre class="trace-body">'));await ex('loadFlockTrace(90)');await ex('loadLogs()');assert(q('#logList').innerHTML.includes('私有记忆'));assert.strictEqual(traceCalls,1);
  });
  await test('引用请求切换账号或清空日志后不能恢复旧账号明细',async()=>{
    ex("selectedAccount='trace-old';accountEpoch++;resetLogOpenState()");let done;app.api=()=>new Promise(r=>done=r);const pending=ex('loadFlockTrace(91)');ex("selectedAccount='trace-new';accountEpoch++;resetLogOpenState()");done({references:{study:'旧账号内容'}});await pending;assert.strictEqual(ex('logTraceCache.size'),0);
    app.api=async()=>{throw new Error('读取失败')};await ex('loadFlockTrace(91)');assert.strictEqual(ex('logTraceCache.size'),0);app.api=async()=>({references:{study:'新账号内容'}});await ex('loadFlockTrace(91)');assert(ex('logTraceCache.get("91").text.includes("新账号内容")'));ex('resetLogOpenState()');assert.strictEqual(ex('logTraceCache.size'),0);
  });
  await test('后台水群测试提交后切后台不中断，回前台只读取状态',async()=>{
    ex("selectedAccount='background-test';accountEpoch++;resetWaterAITest();document.visibilityState='visible';watchedGroups=[{chat_id:'-1',name:'我的群'}];waterAIJobs=[{id:9,name:'后台测试',groups:'-1'}];openWaterAITest(9)");q('#waterAiTestText').value='打招呼';const calls=[];
    app.api=async(p,o)=>{calls.push([p,o]);if(o?.method==='POST')return {queued:true,running:true,run_id:'r1',stage:'queued',chat_id:'-1'};return {running:false,run_id:'r1',stage:'sent',sent:true,reply:'后台测试已完成',chat_id:'-1'}};app.loadWaterAIJobs=async()=>{};
    await ex('runWaterAITest()');assert(q('#waterAiTestSend').disabled);assert(!q('#waterAiTestClose').disabled);assert.strictEqual(calls.length,1);
    ex("document.visibilityState='hidden'");await ex('pollWaterAITest()');assert.strictEqual(calls.length,1);
    ex("document.visibilityState='visible'");await ex('pollWaterAITest()');assert.strictEqual(calls[1][0],'/api/ai/flock/jobs/9/test-status');assert(q('#waterAiTestResult').textContent.includes('后台测试已完成'));assert(!q('#waterAiTestSend').disabled);
    ex('closeWaterAITest();openWaterAITest(9)');await Promise.resolve();assert.strictEqual(calls.filter(([,o])=>o?.method==='POST').length,1);
  });
  await test('群聊总结不限制长度开关可以独立保存和回填',async()=>{
    ex("selectedAccount='summary-unlimited';accountEpoch++;resetOwnerAIUI()");q('#ownerSummaryUnlimitedEnabled').checked=true;let body;app.api=async(_p,o)=>{body=JSON.parse(o.body);return {ok:true}};await ex('saveOwnerAISettings()');assert.strictEqual(body.flock_summary_unlimited,1);
    ex('resetOwnerAIUI()');assert(!q('#ownerSummaryUnlimitedEnabled').checked);app.api=async()=>({settings:{flock_summary_unlimited:'1'}});await ex('loadOwnerAISettings()');assert(q('#ownerSummaryUnlimitedEnabled').checked);
  });
  const personaNodes=(node=q('#personaBody'))=>[node,...node.children.flatMap(child=>personaNodes(child))];
  const personaBtn=label=>personaNodes().find(n=>n.textContent===label&&n.type==='button');
  const personaInput=label=>personaNodes().find(n=>n.textContent===label&&n.children.length)?.children[0];
  const personaSummaryData={items:[],runs:[],timezone:'UTC+08:00'};
  function personaAPI(requests=[]){app.api=async(p,o={})=>{requests.push([p,o]);if(p==='/api/watched')return {groups:[{chat_id:'123',name:'<img src=x>'}]};if(p==='/api/persona/profiles')return {items:[]};if(p==='/api/persona/summaries')return o.method?{ok:true}:personaSummaryData;return {items:[]}};return requests}
  await test('定时摘要默认关闭且保存监听群主题时段和冻结账号',async()=>{
    ex("selectedAccount='persona-a';accountEpoch++;resetPersonaCenter()");const requests=personaAPI();await ex("loadPersona('summaries')");
    assert.strictEqual(personaInput('启用定时摘要').checked,false);personaInput('名称').value='每日摘要';personaInput('<img src=x>').checked=true;personaInput('关注主题').value='版本发布';
    await personaBtn('保存').onclick();const saved=requests.find(([p,o])=>o.method==='POST');assert(saved);assert.strictEqual(saved[1]._account.id,'persona-a');
    assert.deepStrictEqual(JSON.parse(saved[1].body),{name:'每日摘要',enabled:false,groups:['123'],at:'21:00',hours:24,message_limit:200,topics:'版本发布',provider_ids:[]});
  });
  await test('摘要保存中重复点击只提交一次且旧按钮不能写入新账号',async()=>{
    ex("selectedAccount='persona-a';accountEpoch++;resetPersonaCenter()");personaAPI();await ex("loadPersona('summaries')");const save=personaBtn('保存');let done;const requests=[];app.api=(p,o)=>{requests.push([p,o]);return new Promise(r=>done=r)};
    const pending=save.onclick();await save.onclick();assert.strictEqual(requests.length,1);ex("selectedAccount='persona-b';accountEpoch++;resetPersonaCenter()");done({ok:true});await pending;await save.onclick();assert.strictEqual(requests.length,1);assert.strictEqual(q('#personaBody').children.length,0);
  });
  await test('执行中心账号A到B到A的迟到数据和错误均不能回填',async()=>{
    ex("selectedAccount='persona-a';accountEpoch++;resetPersonaCenter()");const waits=[];app.api=()=>new Promise((resolve,reject)=>waits.push({resolve,reject}));const pending=ex("loadPersona('runs')");
    ex("selectedAccount='persona-b';accountEpoch++;resetPersonaCenter();selectedAccount='persona-a';accountEpoch++;resetPersonaCenter()");waits[0].resolve({items:[{id:'secret',name:'private'}]});waits[1].resolve({checkpoints:[],deletions:[]});await pending;assert.strictEqual(q('#personaBody').children.length,0);
    const failed=ex("loadPersona('profiles')");ex("selectedAccount='persona-b';accountEpoch++;resetPersonaCenter()");waits[2].reject(new Error('old private error'));await failed;assert(!q('#personaStatus').textContent.includes('private'));
  });
  await test('历史回放按钮只采集或比较快照且结果纯文本显示',async()=>{
    ex("selectedAccount='persona-a';accountEpoch++;resetPersonaCenter()");const requests=[];app.api=async(p,o={})=>{requests.push([p,o]);if(p==='/api/autos')return {autos:[{id:3,name:'test'}]};if(p==='/api/persona/replays')return {items:[{id:8,name:'<script>x</script>',created:1}]};return {changed:true,notice:'<img src=x>'}};
    await ex("loadPersona('replays')");await personaBtn('对比采集时与当前配置').onclick();assert(requests.some(([p,o])=>p==='/api/persona/replays/8/compare'&&o.method==='POST'));assert(q('#personaDetail').textContent.includes('<img src=x>'));assert(!requests.some(([p])=>/\/run$/.test(p)));
  });
  await test('记忆恢复按钮带查看差异时的摘要且冲突选择精确提交',async()=>{
    const requests=[];app.api=async(p,o={})=>{requests.push([p,o]);if(p.includes('versions?'))return {items:[{id:5,created:1,reason:'旧版本',source:{}}]};if(p.endsWith('/conflicts'))return {items:[{id:9,old_body:'允许',new_body:'不允许',source:{}}]};if(p.endsWith('/versions/5'))return {diff:'-当前\n+旧版',digest:'current-digest'};return {ok:true}};
    await ex("loadPersona('memory')");await personaBtn('查看差异 / 恢复').onclick();await personaBtn('恢复此版本').onclick();const restore=requests.find(([p])=>p.endsWith('/restore'));assert.deepStrictEqual(JSON.parse(restore[1].body),{digest:'current-digest'});await personaBtn('采用新说法').onclick();const conflict=requests.find(([p,o])=>p.endsWith('/conflicts/9')&&o.method==='POST');assert.deepStrictEqual(JSON.parse(conflict[1].body),{choice:'new'});
  });
  await test('模型能力档案保存精确参数并通过按钮探测',async()=>{
    const requests=[];app.api=async(p,o={})=>{requests.push([p,o]);if(p==='/api/persona/profiles')return {items:[{id:'p1',note:'test',model:'m',profile:{}}]};return {ok:true}};await ex("loadPersona('profiles')");
    personaInput('思考参数').value='reasoning_effort';personaInput('支持的思考档位（逗号分隔，留空不限制）').value='minimal,high';personaInput('输出额度参数').value='max_completion_tokens';personaInput('最大输出 Token（留空不限制）').value='2048';personaInput('输入价格').value='2';
    await personaBtn('保存档案').onclick();const request=requests.find(([p,o])=>o.method==='PUT');const body=JSON.parse(request[1].body);assert.strictEqual(body.max_output_tokens,2048);assert.strictEqual(body.input_price,2);assert.deepStrictEqual(body.reasoning_levels,['minimal','high']);assert.strictEqual(body.vision,null);await personaBtn('探测已保存的参数').onclick();assert(requests.some(([p,o])=>p.endsWith('/p1/probe')&&o.method==='POST'));
  });
  await test('数字步进按步长增减并夹紧上下限，小数位不漂移',async()=>{
    const mk=(v,extra={})=>{const inp={value:String(v),step:'1',min:'',max:'',disabled:false,readOnly:false,dataset:{},dispatchEvent(){},...extra};const box={querySelector:()=>inp};return {inp,btn:{closest:()=>box,classList:{add(){},remove(){}}}}};
    let t=mk('5',{max:'10'});context.btn=t.btn;run('nfStep(btn,1)');assert.strictEqual(t.inp.value,'6');t.inp.value='10';run('nfStep(btn,1)');assert.strictEqual(t.inp.value,'10');
    t=mk('1',{min:'1'});context.btn=t.btn;run('nfStep(btn,-1)');assert.strictEqual(t.inp.value,'1');
    t=mk('1',{step:'0.5'});context.btn=t.btn;run('nfStep(btn,1)');assert.strictEqual(t.inp.value,'1.5');
    t=mk('3',{disabled:true});context.btn=t.btn;run('nfStep(btn,1)');assert.strictEqual(t.inp.value,'3');
    t=mk('',{min:'2',max:'9'});context.btn=t.btn;run('nfStep(btn,1)');assert.strictEqual(t.inp.value,'3');
    for(const css of ['.nf{','.nf>input','.nf-btn','.field-ctl .nf{'])assert(html.includes(css));
  });
  await test('活动中心把日志分成失败待确认成功三态，卡片排在日志列表之前',async()=>{
    assert.strictEqual(ex("actRowState({ok:0})"),'fail');assert.strictEqual(ex("actRowState({ok:false})"),'fail');
    assert.strictEqual(ex("actRowState({ok:null})"),'pending');assert.strictEqual(ex("actRowState({ok:''})"),'pending');
    assert.strictEqual(ex("actRowState({ok:1})"),'ok');
    const logs=html.slice(html.indexOf('<section id=\"tab-logs\">'),html.indexOf('<section id=\"tab-settings\">'));
    assert(logs.indexOf('id=\"actCenterCard\"')>0&&logs.indexOf('id=\"actCenterCard\"')<logs.indexOf('id=\"logList\"'));
    for(const id of ['actUnread','actTabs','actList','actReadBtn'])assert(logs.includes('id=\"'+id+'\"'));
    for(const text of ['data-act=\"all\"','data-act=\"fail\"','data-act=\"pending\"','全部已读'])assert(logs.includes(text));
    for(const css of ['.act-row','.act-day','.act-badge','.act-new','.act-tabs'])assert(html.includes(css));
  });
  await test('思考指示输出九点斜波点阵并把标签当纯文本',async()=>{
    const markup=ex("thinkingHTML('<img src=x>')");
    assert.strictEqual((markup.match(/<i style=\"animation-delay:/g)||[]).length,9);
    assert(markup.includes('&lt;img src=x&gt;')&&!markup.includes('<img'));
    assert(markup.includes('think-dots')&&markup.includes('think-lbl')&&markup.includes('0.0s'));
    assert(ex("thinkingHTML('')").includes('思考中'));
    assert(html.includes('@keyframes thinkWave')&&html.includes('prefers-reduced-motion'));
  });
  await test('日志搜索框不带预填值，输入框统一关闭浏览器自动填充',async()=>{
    const tag=html.match(/<input\b[^>]*id=\"logQ\"[^>]*>/)[0];assert(!/\bvalue=/.test(tag));
    assert(html.includes('function hardenInputAutofill')&&html.includes('function clearAutofilledLogSearch'));
    assert(html.includes("autocomplete',secret?'new-password':'off'"));
    assert(html.includes("if(el.value)el.value=''"));
  });

  await test('分段滑块改用 transform 定位并保留原版缓动与按下反馈',async()=>{
    assert(html.includes('.seg.segx .segx-hl{position:absolute'));
    assert(html.includes('transform:translate3d(0,0,0)'));
    assert(html.includes('transition:transform .42s cubic-bezier(.4,0,.2,1)'));
    assert(html.includes("hl.style.transform='translate3d('"));
    assert(!html.includes('hl.style.left=')&&!html.includes('hl.style.top='));
    assert(html.includes('color:var(--acc)!important;transform:translateY(-1px)'));
    assert(html.includes('.seg.segx button.on:active{transform:translateY(-1px) scale(.92)}'));
    assert(html.includes('.seg.segx button:not(.on):active{transform:scale(.92)}'));
    assert(html.includes("seg.classList.add('segx')"));
    assert(html.includes('prefers-reduced-motion:reduce){.seg.segx .segx-hl{transition:none}'));
  });
  await test('按钮按下态改为内凹下沉，禁用与减少动效时不动',async()=>{
    assert(html.includes('.btn:active{transform:translateY(2px) scale(.985)'));
    assert(html.includes('inset 0 4px 9px -2px rgba(0,0,0,.55)'));
    assert(html.includes('.ghost:active{transform:translateY(2px) scale(.985)'));
    assert(html.includes('.danger:active{transform:translateY(2px)'));
    assert(html.includes('.btn:disabled:active,.ghost:disabled:active,.danger:disabled:active{transform:none'));
    assert(html.includes('prefers-reduced-motion:reduce){.btn:active,.ghost:active,.danger:active{transform:none}}'));
    assert(html.includes('.ghost:hover::before,.ghost:active::before'));
  });
  await test('数字步进按钮做成键帽，按下只动 transform 不改高度',async()=>{
    assert(html.includes('.nf-btn::before{content:""'));
    assert(html.includes('inset:3px;border-radius:7px'));
    assert(html.includes('.nf-btn .nf-k{'));
    assert(html.includes('.nf-btn:active::before,.nf-btn.hold::before{transform:translateY(1.5px)'));
    assert(html.includes('.nf-btn:active .nf-k,.nf-btn.hold .nf-k{transform:translateY(1.5px) scale(.92)}'));
    assert(html.includes("b.innerHTML='<span class=\"nf-k\">'+txt+'</span>'"));
    assert(!/\.nf-btn[^{]*:active[^}]*\bheight:/.test(html));
    assert(html.includes('html[data-theme="light"] .nf-btn::before'));
    assert(html.includes('.nf-btn:disabled::before{background:transparent;box-shadow:none}'));
  });
  await test('环形 loader 输出四段弧并接入两处等待位',async()=>{
    const svg=ex('ringHTML(20)');
    assert.strictEqual((svg.match(/<circle/g)||[]).length,4);
    assert(svg.includes('viewBox="0 0 240 240"')&&svg.includes('width="20"')&&svg.includes('height="20"'));
    assert(ex('ringHTML(4)').includes('width="12"')&&ex('ringHTML(999)').includes('width="64"'));
    for(const k of ['ringxA','ringxB','ringxC','ringxD'])assert(html.includes('@keyframes '+k+'{'));
    assert(html.includes('.ringx circle{stroke:currentColor}'));
    assert((html.match(/ringHTML\(/g)||[]).length>=3);
    assert(html.includes('.tg-login-loading .ringx{color:var(--acc)}'));
    assert(html.includes('btn.innerHTML=ringHTML(20)'));
  });
  await test('签到表单改名为验证处理并新增文本验证与默认图片来源',async()=>{
    assert(html.includes('<label for="sRecognitionMode">验证处理</label>'));
    assert(!html.includes('<label for="sRecognitionMode">图片处理</label>'));
    const select=html.match(/<select id="sRecognitionMode">([\s\S]*?)<\/select>/)[1];
    assert(select.includes('<option value="text">文本验证（数学题 / 文字题）</option>'));
    assert(select.includes('<option value="captcha">验证码识别</option>'));
    assert(select.includes('<option value="image">图片识别并回复物体名称</option>'));
    assert(select.includes('<option value="emoji">表情顺序验证（按顺序点表情）</option>'));
    assert(html.includes('<input type="checkbox" id="sSourceImage" checked>'));
    assert(html.includes('<input type="checkbox" id="sSourceText">'));
    prepareSignin();element('#sRecognitionMode').value='captcha';run('syncSigninRecognitionFields()');
    assert.strictEqual(element('#sSourceImage').checked,true);
    assert.strictEqual(element('#sSourceText').checked,false);
  });
  await test('文本验证提交验证来源且关闭旧验证码开关',async()=>{
    prepareSignin();element('#sRecognitionMode').value='text';element('#sSourceImage').checked=false;element('#sSourceText').checked=true;
    let request;context.api=async(p,o)=>{request=[p,o];return {}};await run("saveAuto('signin')");
    const body=JSON.parse(request[1].body);
    assert.strictEqual(body.signin_recognition_mode,'text');
    assert.strictEqual(body.signin_captcha_source,'text');
    assert.strictEqual(body.signin_captcha,0);
    prepareSignin();element('#sRecognitionMode').value='text';element('#sSourceImage').checked=true;element('#sSourceText').checked=true;
    let requestBoth;context.api=async(p,o)=>{requestBoth=[p,o];return {}};await run("saveAuto('signin')");
    const bodyBoth=JSON.parse(requestBoth[1].body);
    assert.strictEqual(bodyBoth.signin_recognition_mode,'text');
    assert.strictEqual(bodyBoth.signin_captcha_source,'image,text');
    assert.strictEqual(bodyBoth.signin_captcha,0);
    prepareSignin();element('#sRecognitionMode').value='emoji';
    let request2;context.api=async(p,o)=>{request2=[p,o];return {}};await run("saveAuto('signin')");
    const body2=JSON.parse(request2[1].body);
    assert.strictEqual(body2.signin_recognition_mode,'emoji');
    assert.strictEqual(body2.signin_captcha_source,'');
    assert.strictEqual(body2.signin_captcha,0);
  });
  await test('验证码识别按勾选提交图片文本来源，都不勾回退图片',async()=>{
    for(const [image,text,expected] of [[true,false,'image'],[false,true,'text'],[true,true,'image,text'],[false,false,'image']]){
      prepareSignin();element('#sRecognitionMode').value='captcha';element('#sSourceImage').checked=image;element('#sSourceText').checked=text;
      let request;context.api=async(p,o)=>{request=[p,o];return {}};await run("saveAuto('signin')");
      const body=JSON.parse(request[1].body);
      assert.strictEqual(body.signin_captcha_source,expected);
      assert.strictEqual(body.signin_captcha,1);
    }
  });
  await test('旧签到任务没有来源字段时按图片回填且不显示来源勾选',async()=>{
    editSignin({signin_recognition_mode:'captcha'});
    assert.strictEqual(element('#sSourceImage').checked,true);
    assert.strictEqual(element('#sSourceText').checked,false);
    assert.strictEqual(element('#sCaptchaSourceWrap').classList.contains('hidden'),false);
    editSignin({signin_recognition_mode:'none'});
    assert.strictEqual(element('#sCaptchaSourceWrap').classList.contains('hidden'),true);
    editSignin({signin_recognition_mode:'text'});
    // 文本验证也支持验证来源：旧任务没有字段时按文本回填
    assert.strictEqual(element('#sCaptchaSourceWrap').classList.contains('hidden'),false);
    assert.strictEqual(element('#sSourceText').checked,true);
    assert.strictEqual(element('#sSourceImage').checked,false);
    editSignin({signin_recognition_mode:'emoji'});
    assert.strictEqual(element('#sCaptchaSourceWrap').classList.contains('hidden'),true);
    assert.strictEqual(element('#sEmojiHintWrap').classList.contains('hidden'),false);
  });
  await test('文本验证回填保留图片加文本来源',async()=>{
    editSignin({signin_recognition_mode:'text',signin_captcha_source:'image,text'});
    assert.strictEqual(element('#sCaptchaSourceWrap').classList.contains('hidden'),false);
    assert.strictEqual(element('#sSourceImage').checked,true);
    assert.strictEqual(element('#sSourceText').checked,true);
    editSignin({signin_recognition_mode:'text',signin_captcha_source:'text'});
    assert.strictEqual(element('#sSourceImage').checked,false);
    assert.strictEqual(element('#sSourceText').checked,true);
  });
  await test('签到摘要显示文本验证与图片加文本来源',async()=>{
    context.autoInput={type:'signin',target:'@b',command:'/sign',signin_recognition_mode:'text'};
    assert(run('autoDesc(autoInput)').includes('· 文本验证'));
    context.autoInput={type:'signin',target:'@b',command:'/sign',signin_recognition_mode:'captcha',signin_captcha_source:'image,text'};
    assert(run('autoDesc(autoInput)').includes('验证码识别（图片+文本）'));
  });
  await test('步骤编辑器验证来源默认图片且旧步骤不需要该字段',async()=>{
    assert.strictEqual(run('STEP_HINTS.captcha.source'),'image');
    assert.strictEqual(ex("stepIssue([{t:'captcha',from:'target',length:4,send_to:'target',template:'{captcha}'}],true)"),'');
    assert.strictEqual(ex("stepIssue([{t:'captcha',from:'target',length:4,send_to:'target',template:'{captcha}',source:'both'}],true)"),'');
    assert(ex("stepIssue([{t:'captcha',from:'target',length:4,send_to:'target',template:'{captcha}',source:'video'}],true)").includes('验证来源'));
    ex("setVisualSteps('[{\"t\":\"wait\",\"ms\":1}]')");ex("fillStep('captcha')");
    const step=JSON.parse(q('#cSteps').value)[1];assert.strictEqual(step.source,'image');
  });
  await test('小程序步骤拆成独立卡片并能和普通步骤组合',async()=>{
    ex("setVisualSteps('[]')");ex("fillStep('miniapp_open')");ex("fillStep('wait_cf')");ex("fillStep('browser_click')");ex("fillStep('browser_wait_result')");
    const steps=JSON.parse(q('#cSteps').value);
    assert.deepStrictEqual(steps.map(step=>step.t),['miniapp_open','wait_cf','browser_click','browser_wait_result']);
    assert.strictEqual(steps[0].bot,'@holivator_bot');
    assert.strictEqual(steps[2].text,'签到');
    assert.strictEqual(ex("stepIssue([{...STEP_HINTS.miniapp_open},{...STEP_HINTS.wait_cf},{...STEP_HINTS.browser_click},{...STEP_HINTS.browser_wait_result}],true)"),'');
    assert(ex("stepIssue([{...STEP_HINTS.miniapp_open,bot:'bad name'}],true)").includes('机器人用户名'));
    assert(ex("stepIssue([{...STEP_HINTS.miniapp_open,timeout_ms:0}],true)").includes('小程序总超时'));
    assert(ex("stepIssue([{...STEP_HINTS.miniapp_open},{...STEP_HINTS.browser_click,text:''}],true)").includes('按钮文字'));
    assert(ex("stepIssue([{...STEP_HINTS.wait_cf}],true)").includes('打开小程序'));
    assert(ex("stepIssue([{...STEP_HINTS.miniapp_open},{t:'wait',ms:1},{...STEP_HINTS.wait_cf}],true)").includes('打开小程序'));
  });
  await test('旧版 miniapp 合并步骤自动拆成独立卡片',async()=>{
    ex("setVisualSteps(JSON.stringify([{t:'miniapp',bot:'target',btn_kw:'打开 Mini App',success_kw:'已签到',flow:'wait_cf|click:签到|wait_result'}]))");
    const steps=JSON.parse(q('#cSteps').value);
    assert.deepStrictEqual(steps.map(step=>step.t),['miniapp_open','wait_cf','browser_click','browser_wait_result']);
    assert.strictEqual(steps[2].text,'签到');
    assert.strictEqual(ex('stepIssue(visualSteps)'),'');
  });
  await test('表情顺序验证只在签到表单出现且不带验证来源',async()=>{
    prepareSignin();element('#sRecognitionMode').value='emoji';run('syncSigninRecognitionFields()');
    assert.strictEqual(element('#sCaptchaSourceWrap').classList.contains('hidden'),true);
    assert.strictEqual(element('#sEmojiHintWrap').classList.contains('hidden'),false);
    assert.strictEqual(element('#sCaptchaProviderWrap').classList.contains('hidden'),true);
    element('#sRecognitionMode').value='captcha';run('syncSigninRecognitionFields()');
    assert.strictEqual(element('#sCaptchaProviderWrap').classList.contains('hidden'),false);
    assert.strictEqual(element('#sCaptchaSourceWrap').classList.contains('hidden'),false);
    assert.strictEqual(element('#sEmojiHintWrap').classList.contains('hidden'),true);
    assert.strictEqual(element('#sSourceImage').checked,true);
  });
  await test('步骤编辑器支持表情顺序验证',async()=>{
    assert.strictEqual(ex("stepIssue([{t:'captcha',from:'target',length:4,send_to:'target',template:'',source:'emoji'}],true)"),'');
    ex("setVisualSteps('[{\"t\":\"wait\",\"ms\":1}]')");ex("fillStep('captcha')");
    const step=JSON.parse(q('#cSteps').value)[1];assert.strictEqual(step.source,'image');
    const text=run("readableCustomSteps(JSON.stringify([{t:'captcha',from:'target',send_to:'target',template:'{captcha}',source:'emoji'}]))");
    assert(text.includes('表情顺序'));
  });
  await test('签到摘要显示表情顺序验证',async()=>{
    context.autoInput={type:'signin',target:'@b',command:'/sign',signin_recognition_mode:'emoji'};
    assert(run('autoDesc(autoInput)').includes('· 表情顺序验证'));
  });
  await test('图片数学题在签到表单显示说明且不带验证来源',async()=>{
    prepareSignin();element('#sRecognitionMode').value='math';run('syncSigninRecognitionFields()');
    assert.strictEqual(element('#sCaptchaSourceWrap').classList.contains('hidden'),true);
    assert.strictEqual(element('#sMathHintWrap').classList.contains('hidden'),false);
    assert.strictEqual(element('#sCaptchaProviderWrap').classList.contains('hidden'),false);
    assert.strictEqual(element('#sImagePromptWrap').classList.contains('hidden'),true);
    assert.strictEqual(element('#sSourceImage').checked,false);
    assert.strictEqual(element('#sSourceText').checked,false);
  });
  await test('签到摘要显示图片数学题且数学模式可回填',async()=>{
    context.autoInput={type:'signin',target:'@b',command:'/sign',signin_recognition_mode:'math'};
    assert(run('autoDesc(autoInput)').includes('· 图片数学题'));
    assert.strictEqual(run("signinRecognitionMode({signin_recognition_mode:'math'})"),'math');
    assert.strictEqual(run("normalizeDraftRecognition({type:'signin',signin_recognition_mode:'math',signin_captcha_source:'image'}).signin_captcha_source"),'');
    editSignin({signin_recognition_mode:'math'});
    assert.strictEqual(element('#sRecognitionMode').value,'math');
    assert.strictEqual(element('#sSourceImage').checked,false);
  });
  await test('步骤摘要显示验证来源中文说明',async()=>{
    const text=run("readableCustomSteps(JSON.stringify([{t:'captcha',from:'target',send_to:'target',template:'{captcha}',source:'both'}]))");
    assert(text.includes('图片+文本'));
    const legacy=run("readableCustomSteps(JSON.stringify([{t:'captcha',from:'target',send_to:'target',template:'{captcha}'}]))");
    assert(legacy.includes('图片 ·'));
  });
  await test('AI 建任务字段表支持验证处理与来源',async()=>{
    assert(run('AI_LABELS.signin_recognition_mode')==='验证处理');
    assert(run('AI_TASK_FIELDS.includes("signin_captcha_source")'));
    assert(run('AI_TEXT_FIELDS.includes("signin_captcha_source")'));
    assert.strictEqual(run("normalizeDraftRecognition({type:'signin',signin_recognition_mode:'text'}).signin_captcha_source"),'text');
    assert.strictEqual(run("normalizeDraftRecognition({type:'signin',signin_recognition_mode:'emoji',signin_captcha_source:'image'}).signin_recognition_mode"),'emoji');
    assert.strictEqual(run("normalizeDraftRecognition({type:'signin',signin_recognition_mode:'emoji',signin_captcha_source:'image'}).signin_captcha_source"),'');
    assert.strictEqual(run("normalizeDraftRecognition({type:'signin',signin_recognition_mode:'text',signin_captcha_source:'image,text'}).signin_captcha_source"),'image,text');
    const kept=run("normalizeDraftRecognition({type:'signin',signin_recognition_mode:'captcha',signin_captcha_source:'image,text'})");
    assert.strictEqual(kept.signin_captcha_source,'image,text');assert.strictEqual(kept.signin_captcha,1);
    assert.strictEqual(run("normalizeDraftRecognition({type:'signin'}).signin_recognition_mode"),'none');
  });
  await test('群聊保号默认不随机，开启后保存时间段',async()=>{
    prepareKeepalive();
    const requests=[];context.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {}};
    await run("saveAuto('keepalive')");
    const plain=requests.find(item=>item[0]==='/api/autos')[1];
    assert.strictEqual(plain.keep_window,0);assert.strictEqual(plain.win_start,'');assert.strictEqual(plain.win_end,'');
    prepareKeepalive();element('#kWinOn').checked=true;element('#kWinStart').value='09:00';element('#kWinEnd').value='11:30';
    const requests2=[];context.api=async(p,o)=>{requests2.push([p,JSON.parse(o.body)]);return {}};await run("saveAuto('keepalive')");
    const saved=requests2.find(item=>item[0]==='/api/autos')[1];
    assert.strictEqual(saved.keep_window,1);
    assert.strictEqual(saved.win_start,'09:00');assert.strictEqual(saved.win_end,'11:30');
  });
  await test('群聊保号时间段缺失倒置或间隔不足一天时拒绝提交',async()=>{
    for(const [every,start,end] of [['7','09:00',''],['7','','11:30'],['7','12:00','09:00'],['6','09:00','11:00']]){
      prepareKeepalive();element('#kWinOn').checked=true;element('#kEvery').value=every;
      if(every==='6')element('#kUnit').value='3600';
      element('#kWinStart').value=start;element('#kWinEnd').value=end;
      let sent=0;context.api=async()=>{sent++;return {}};await run("saveAuto('keepalive')");
      assert.strictEqual(sent,0,'时间段不合法时不能提交');
    }
  });
  await test('群聊保号回填并显示随机时间段',async()=>{
    context.keepaliveInput={id:7,type:'keepalive',name:'群保号',target:'@grp',reply_text:'1',poll_interval:7*86400,keep_window:1,win_start:'20:00',win_end:'22:00',cooldown:3,enabled:1};
    run('autos=[keepaliveInput];editAutoItem(7)');
    assert.strictEqual(element('#kWinOn').checked,true);
    assert.strictEqual(element('#kWinStart').value,'20:00');assert.strictEqual(element('#kWinEnd').value,'22:00');
    assert(run('autoDesc(keepaliveInput)').includes('随机时段 20:00–22:00'));
    context.keepaliveInput.keep_window=0;
    assert(!run('autoDesc(keepaliveInput)').includes('随机时段'));
    run("cancelAutoEdit('keepalive')");
    assert.strictEqual(element('#kWinOn').checked,false);
    assert.strictEqual(element('#kWinStart').value,'09:00');
  });
  await test('CF验证环境徽章按状态取色',async()=>{
    assert(html.includes('#cfEnvBadge.ok{'),'就绪态需要有绿色样式');
    assert(html.includes('#cfEnvBadge.live{'),'安装中需要有主题色样式');
    const render=js.slice(js.indexOf('function renderCfEnv('),js.indexOf('function installCfEnv('));
    assert(render.includes("badge.classList.remove('ok','live')"),'每次渲染先清状态类');
    const okBlock=render.slice(render.indexOf("badge.textContent='就绪'"),render.indexOf("badge.textContent='未安装'"));
    assert(okBlock.includes("classList.add('ok')"),'就绪时挂绿色');
    const runBlock=render.slice(render.indexOf("badge.textContent='安装中"),render.indexOf("badge.textContent='就绪'"));
    assert(runBlock.includes("classList.add('live')"),'安装中挂主题色');
  });
  await test('CF验证环境支持手动设定 swap 总量',async()=>{
    assert(html.includes('id="cfSwapGb"'),'需要手动输入 swap 总量的输入框');
    assert(html.includes('onclick="setCfEnvSwap()"'),'需要应用按钮');
    assert(js.includes('async function setCfEnvSwap()'),'缺少 setCfEnvSwap 实现');
    assert(js.includes("mode:'set'"),'手动调整要以 set 模式提交');
    const fn=js.slice(js.indexOf('async function setCfEnvSwap('),js.indexOf('async function installCfEnv('));
    assert(fn.includes('gb<0||gb>32'),'前端需挡掉 0–32 之外的值');
    assert(fn.includes('confirm('),'调整前要二次确认');
    assert(html.includes('系统原有 swap'),'提示里要说明系统原有 swap 不动');
  });
  await test('Swap 行用小字标注虚拟内存',async()=>{
    assert(html.includes('Swap\'+note'),'Swap 行拼接小字备注');
    assert(!html.includes('Swap（虚拟内存）'),'不要用括号写法');
    assert(html.includes('虚拟内存</span>'),'备注要用小字 span');
  });
  await test('CF验证环境把浏览器行改成 Chrome 并提示去装',async()=>{
    assert(html.includes("cfEnvItem('Chrome 浏览器'"),'环境行要叫 Chrome 浏览器');
    assert(!html.includes("cfEnvItem('Chromium 浏览器'"),'不要再用 Chromium 文案');
    assert(html.includes("installCfEnv('chromium')\">装 Chrome"),'按钮文案要改成装 Chrome');
    assert(js.includes("未检测到官方 Chrome，点「装 Chrome」"),'没装 Chrome 时要直接提示去装');
    assert(js.includes("chromium:'Chrome 安装'"),'安装进度阶段名要用 Chrome 安装');
  });
  await test('CF验证环境顶部可选择只给签到用的出口节点',async()=>{
    const card=cardOf('cfEnvCard');
    assert(card.indexOf('id="cfProxyNode"')>0,'CF验证环境里要有出口选择');
    assert(card.indexOf('id="cfProxyNode"')<card.indexOf('id="cfEnvList"'),'选择器要在环境列表上方');
    assert(card.includes('只作用于 CF 签到启动的 Chrome'),'要说明只影响 CF 签到浏览器');
    assert(card.includes('不会改动全局出口'),'要说明签到结束不改全局');
    assert(js.includes('async function loadCfProxy('),'缺少 loadCfProxy 实现');
    assert(js.includes("api('/api/cf/proxy'"),'要接 CF 专用出口接口');
    assert(js.includes('async function saveCfProxy('),'缺少 saveCfProxy 实现');
    assert(js.includes("id==='account'?'CF 签到改回跟随当前出口'"),'切换后要提示当前选择');
    assert(js.includes('loadCfProxy();'),'打开环境卡片时要加载出口选择');
  });
  await test('观看保号可独立选择出口且默认折叠',async()=>{
    const start=html.indexOf('id="proxyCard"');
    const card=html.slice(start,html.indexOf('id="cfEnvCard"',start));
    assert(card.includes('id="embyProxyFold"'),'出口设置里要有观看保号独立出口区域');
    assert(card.indexOf('id="embyProxyFold"')>card.indexOf('id="pxyAddBox"'),'观看保号出口不再放在界面顶部，要放到节点列表之后');
    assert(card.indexOf('id="embyProxyFold"')<card.indexOf('<div class="pxy-pro">'),'观看保号出口要挨着 Pro 节点栏目上方');
    const sub=html.slice(html.indexOf('id="embyProxyFold"'),html.indexOf('<div class="pxy-pro">',start));
    assert(card.includes('<div class="fold sub-fold" id="embyProxyFold">'),'观看保号出口默认要折叠');
    assert(sub.includes('id="embyProxyNode"'),'展开后要有出口选择');
    assert(sub.includes('saveEmbyProxy(this.value)'),'选择后要直接保存');
    assert(sub.includes('只影响自动观看保号发出的 Emby 请求'),'要说明只影响观看保号');
    assert(js.includes('function renderEmbyProxy('),'缺少观看出口渲染');
    assert(js.includes("api('/api/proxy/emby'"),'要接观看保号专用出口接口');
    assert(js.includes('renderEmbyProxy(d);'),'加载出口时要同步观看保号选择');
    element('#embyProxyNode');element('#embyProxyBadge');element('#embyProxyHint');
    await ex("renderEmbyProxy({nodes:[{id:'us1',name:'美国节点',host:'1.2.3.4',port:1080}],pro_nodes:[],emby_node:'us1',active_label:'日本节点'})");
    assert.strictEqual(ex("$('#embyProxyBadge').textContent"),'美国节点');
    assert(ex("$('#embyProxyHint').textContent").includes('固定走这个节点'),'选中节点后要说明只影响观看保号');
    await ex("renderEmbyProxy({nodes:[],pro_nodes:[],emby_node:'follow',active_label:'日本节点'})");
    assert.strictEqual(ex("$('#embyProxyBadge').textContent"),'跟随当前出口');
    const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body)]);return {emby_node:'us1',emby_label:'指定节点 · 美国节点'}};
    await ex("saveEmbyProxy('us1')");
    assert.deepStrictEqual(requests,[['/api/proxy/emby',{node:'us1'}]]);
  });
  await test('CF 签到折叠计数在首屏就加载',async()=>{
    const boot=html.slice(html.indexOf("renderAccounts();loadAccounts();"));
    assert(boot.slice(0,300).includes("loadCf()"),"首屏启动链要加载 CF 签到目标，折叠计数不能一直是 0");
    const tab=html.slice(html.indexOf("if(t==='autos'){"));
    assert(tab.slice(0,120).includes("loadCf()"),"切到自动标签时要刷新 CF 签到目标");
  });
  await test('CF 签到支持每日执行窗口与自动开关',async()=>{
    assert(html.includes('id="cfRunAt"'),'表单要有窗口开始');
    assert(html.includes('id="cfRunEnd"'),'表单要有窗口结束');
    assert(html.includes('id="cfAuto"'),'表单要有自动签到开关');
    assert(html.includes("openTimePicker('cfRunAt')"),'窗口开始要能弹时间选择器');
    const save=js.slice(js.indexOf('async function saveCfTarget('),js.indexOf('async function delCfTarget('));
    assert(save.includes('run_at:'),'保存要带 run_at');
    assert(save.includes('run_end:'),'保存要带 run_end');
    assert(save.includes('auto:'),'保存要带 auto');
    const open=js.slice(js.indexOf('function openCfForm('),js.indexOf('function closeCfForm('));
    assert(open.includes("$('#cfAuto').checked"),'编辑时要回填自动开关');
    assert(js.includes("t.auto?('自动 '"),'卡片要显示自动窗口');
    assert(html.includes('当天成功后不再重复'),'要说明当天不重复与重试规则');
  });
  await test('MiniApp 任务可独立设置浏览器环境预设与 viewport',async()=>{
    assert(html.includes('id="cfEnvPreset"'),'表单要有环境预设选择');
    assert(html.includes('id="cfViewportMode"'),'表单要有 viewport 开关');
    assert(html.includes('id="cfPanelTz"'),'表单要显示面板时区');
    const save=js.slice(js.indexOf('async function saveCfTarget('),js.indexOf('async function delCfTarget('));
    for(const key of ['browser_preset:','ua:','screen_width:','screen_height:','viewport_mode:','viewport_width:','viewport_height:','is_mobile:','has_touch:','device_scale_factor:']){
      assert(save.includes(key),'保存要带 '+key);
    }
    assert(js.includes('fillCfEnvForm(t)'),'打开编辑要回填环境字段');
    run(slice('function cfEnvFallback','function openCfForm'));
    const presets=[
      {key:'current',label:'默认',ua:'',screen_width:1366,screen_height:900,viewport:'off',viewport_width:1366,viewport_height:900,is_mobile:false,has_touch:false,device_scale_factor:1},
      {key:'android_pixel8',label:'Pixel 8',ua:'Mozilla/5.0 (Linux; Android 14; Pixel 8)',screen_width:412,screen_height:915,viewport:'on',viewport_width:412,viewport_height:915,is_mobile:true,has_touch:true,device_scale_factor:2.625}
    ];
    run(`cfData={browser_presets:${JSON.stringify(presets)},panel_tz:'Asia/Hong_Kong'}`);
    run('renderCfEnvPresetOptions()');
    assert(element('#cfEnvPreset').innerHTML.includes('默认'),'默认模板要显示为「默认」');
    assert(element('#cfEnvPreset').innerHTML.includes('Pixel 8'),'预设要渲染到选择器');
    assert.strictEqual(element('#cfPanelTz').textContent,'Asia/Hong_Kong','时区要显示面板当前值');
    run("applyCfEnvPreset('android_pixel8')");
    assert.strictEqual(element('#cfScreenW').value,'412');assert.strictEqual(element('#cfScreenH').value,'915');
    assert.strictEqual(element('#cfViewportMode').value,'on');assert.strictEqual(element('#cfViewportW').value,'412');
    assert.strictEqual(element('#cfMobile').checked,true);assert.strictEqual(element('#cfTouch').checked,true);
    assert.strictEqual(element('#cfDpr').value,'2.625');
    assert(!element('#cfViewportDims').classList.contains('hidden'),'viewport 开启时要显示尺寸');
    run("cfEnvEdited()");
    assert.strictEqual(element('#cfEnvPreset').value,'custom','手改环境后要切到自定义');
    run("$('#cfUA').value='Mozilla/5.0 (Windows NT 10.0; Win64; x64)';fitCfEnvToUA()");
    assert.strictEqual(element('#cfScreenW').value,'1920');assert.strictEqual(element('#cfScreenH').value,'1080');
    assert.strictEqual(element('#cfViewportW').value,'1920');assert.strictEqual(element('#cfViewportH').value,'969');
    assert.strictEqual(element('#cfMobile').checked,false);assert.strictEqual(element('#cfDpr').value,'1');
    assert(run("cfEnvCompact({browser_preset:'current',screen_width:1366,screen_height:900,viewport_mode:'off'})").includes('VP 关'),'viewport 关闭时卡片要标 VP 关');
  });
  await test('网页签到流程可配置并只提供真实网页 UA',async()=>{
    assert(js.includes("else if(h.action==='web_signin')")&&js.includes("add('网址',d.site||'')"),'Web 日志要显示完整网址');
    assert(js.includes("if(h.action==='web_signin'&&d.site)add(d.site,0)")&&html.includes('log-url-tag'),'Web 日志标签不能截断网址');
    assert(html.includes('id="wUaPreset"'),'网页签到要有 UA 预设');
    assert(html.includes('id="wUA"'),'网页签到要有可编辑 UA');
    assert(html.includes('id="wSuccess"'),'网页签到要能改成功关键词');
    assert(html.includes('id="wSteps"'),'网页签到要有步骤容器');
    assert(js.includes("solve_arithmetic:'解算并提交算术验证码'"),'网页签到要提供算术验证码步骤');
    assert(js.includes("type==='solve_arithmetic'"),'算术验证码步骤要保留提交按钮文字');
    assert(html.includes('id="wBrowserUrl"'),'网页签到要能改签到页地址');
    assert(html.includes('id="wTokenKey"'),'网页签到要能改 token 存储键');
    assert(html.includes('id="wCfOpen"')&&html.includes('id="wCfLogin"')&&html.includes('id="wCfCheckin"'),'网页签到要能选人机验证阶段');
    assert(html.includes('id="wLoginUrl"')&&html.includes('id="wLoginUser"')&&html.includes('id="wLoginPass"')&&html.includes('id="wLoginSubmit"'),'网页签到要能配登录页和表单选择器');
    const save=js.slice(js.indexOf('async function saveWebSignin('),js.indexOf('async function runWebSignin('));
    for(const key of ['steps:','cf_stages:','login_url:','login_user_selector:','login_pass_selector:','login_submit_selector:','success_kw:','browser_url:','token_storage_key:','ua_preset:','ua:']){
      assert(save.includes(key),'网页签到保存要带 '+key);
    }
    assert(!save.includes('follow_return_url'),'网页签到保存不包含回机器人');
    const browser=fs.readFileSync(path.join(__dirname,'../app/web_signin_browser.py'),'utf8');
    const main=fs.readFileSync(path.join(__dirname,'../main.py'),'utf8');
    assert(browser.includes('def _same_origin')&&browser.includes('浏览器当前页面与站点不同源'),'浏览器执行必须校验同源');
    assert(browser.includes('async def _authenticated_session')&&browser.includes('未能确认站点认证成功'),'登录结果必须经过站点鉴权验证');
    assert(main.includes('必须与站点地址同源，避免跨站发送凭据'),'API 必须拒绝跨源登录和签到地址');
    run(js.slice(js.indexOf('// ---------- 网页签到 ----------'),js.indexOf('async function loadWebSignins')));
    run("webBrowserPresets=[{key:'web_default',label:'默认（桌面 Chrome）',ua:''},{key:'web_android',label:'Android Chrome（网页）',ua:'Mozilla/5.0 (Linux; Android 15; Pixel 8) Chrome/146.0.0.0 Mobile Safari/537.36'}]");
    run('renderWebUaOptions()');
    assert(element('#wUaPreset').children.some(o=>String(o.textContent).includes('Android Chrome')),'网页 UA 预设要渲染');
    run("$('#wUaPreset').value='web_android';applyWebUaPreset('web_android')");
    assert(element('#wUA').value.includes('Android 15'),'选网页 UA 要回填真实浏览器 UA');
    assert(!/Telegram|WebView/i.test(element('#wUA').value),'网页 UA 不能是 Telegram WebView');
    run("webStepData=webStepsOf({steps:[{type:'wait_cf'},{type:'click',text:'签到'},{type:'solve_arithmetic',text:'签到'},{type:'follow_return_url'}]});renderWebSteps()");
    assert.strictEqual(element('#wSteps').children.length,3,'网页签到保留算术步骤并过滤回机器人步骤');
    const clickRow=element('#wSteps').children[1];
    const clickSel=clickRow&&clickRow.children[1]&&clickRow.children[1].children[0]&&clickRow.children[1].children[0].children[1];
    assert(clickSel&&clickSel.children.some(o=>String(o.textContent).includes('点击按钮')),'点击步骤要显示按钮类型');
    assert.strictEqual(run("webStepsOf({steps:[{type:'click',text:'签到'},{type:'follow_return_url'}]}).length"),1,'解析时丢弃回机器人');
    assert.strictEqual(run("webCfStagesOf({cf_stages:'[\\\"checkin\\\",\\\"open\\\",\\\"checkin\\\",\\\"x\\\"]'}).join(',')"),'open,checkin','解析人机验证阶段并去重');
    assert(run("webFlowText({cf_stages:'[\\\"login\\\"]'})").includes('登录时'),'任务卡摘要要显示人机验证阶段');
  });
  await test('MiniApp 签到可显式配置算术验证码步骤',async()=>{
    assert(js.includes("solve_arithmetic:'解算算术验证码'"),'MiniApp 流程提供算术验证码步骤');
    assert(js.includes("type==='solve_arithmetic'"),'MiniApp 步骤回填提交按钮文字');
    assert(js.includes("['wait_cf','click','solve_arithmetic','wait_element_text','wait_result','follow_return_url']"),'MiniApp 步骤选择器包含算术与元素文本步骤');
  });
  await test('网页与 MiniApp 均可配置精确元素文本并保留关键词回落',async()=>{
    assert(js.includes("wait_element_text:'检查指定元素文本'"),'两种编辑器提供指定元素文本步骤');
    assert(js.includes("s.type==='wait_element_text'"),'编辑时保留元素选择器、文本与匹配模式');
    assert(html.includes('没配置该步骤时仍自动使用成功关键词作为回落'),'未配置元素时保留网页关键词回落');
    assert(html.includes('未配置元素检查时使用的回落判断'),'MiniApp 说明也包含关键词回落');
  });
  await test('MiniApp 签到支持独立 AI 操控模式',async()=>{
    assert(html.includes('id="cfAiMode"'),'表单要有 AI 操控模式开关');
    assert(html.includes('两种模式互不影响'),'要说明 AI 与原脚本互相独立');
    const save=js.slice(js.indexOf('async function saveCfTarget('),js.indexOf('async function delCfTarget('));
    assert(save.includes("control_mode:$('#cfAiMode').checked?'ai':'script'"),'保存要带独立的 control_mode');
    const open=js.slice(js.indexOf('function openCfForm('),js.indexOf('function closeCfForm('));
    assert(open.includes("control_mode==='ai'"),'编辑时要回填 AI 操控模式');
    assert(js.includes("t.control_mode==='ai'?'AI 操控':'脚本点击'"),'任务卡要标明当前是 AI 还是脚本模式');
    assert(html.includes('AI 失败不会偷偷回退脚本点击'),'前端要明确不回退');
  });
  await test('CF 签到最近一次详情与页内看图',async()=>{
    assert(html.includes('data-cf-action="detail"'),'任务卡要有「最近一次」按钮');
    assert(js.includes('function cfDetailHtml('),'要能把最近一次结果渲染成详情块');
    assert(js.includes('function cfShotOpen('),'截图点开要在页内弹窗');
    assert(js.includes("onclick=\"cfShotOpen('${esc(u)}')\"")||js.includes("cfShotOpen('${esc(u)}')"),'缩略图要绑定页内弹窗而不是新标签页');
    assert(html.includes('.cf-lightbox{'),'要有弹窗样式');
    assert(js.includes('cfShotLabel(u)'),'缩略图要有打开页/验证页/结果页标签');
  });
  await test('任务详情默认说人话，原始 JSON 折叠留作排错',async()=>{
    const poem={kind:'signin',task:'稳健群签到',bot:'-1002304161402',mode:'poem_group',sent_messages:[1,2,3],first:'缇颜袜股豹两韃',second:'霞车虹軔日毂輶',final:'就位',poem_source:'library',reply:'签到成功',points:'2',box:'not_found',box_button:'',box_reply:'',deleted_messages:[1,2],delete_errors:[],command_delay:1.6,result_timeout:30,poem_box_wait:12,note:'诗词签到成功 · 积分 2'};
    const poemText=ex('autoDetailHuman('+JSON.stringify(poem)+')');
    assert(poemText.includes('诗词签到 · 稳健群签到'),'首行要写清是哪种签到、哪个任务');
    assert(poemText.includes('「缇颜袜股豹两韃」'),'要直接写发出的诗句');
    assert(poemText.includes('共 3 条')&&poemText.includes('1.6 秒'),'要写条数与间隔');
    assert(poemText.includes('盲盒：等 12 秒'),'盲盒未命中要说明跳过');
    assert(poemText.includes('删掉前两句，成功 2 条'),'收尾动作要说明');
    assert(!poemText.includes('{')&&!poemText.includes('sent_messages'),'默认文案不能是 JSON');
    const ka=ex('autoDetailHuman('+JSON.stringify({kind:'keepalive',task:'AskAah群发言',group:'@Ash_Universal',message:'1',delete_after:3,reason:'定时'})+')');
    assert(ka.includes('@Ash_Universal')&&ka.includes('3 秒后自动删除')&&ka.includes('触发：定时'),'群发言要写清群、内容、删除与触发原因');
    const emby=ex('autoDetailHuman('+JSON.stringify({kind:'signin',task:'Weemy',bot:'@EmbyYing_2_bot',command:'/start',reply:'签到成功',button:'✅ 每日签到',button_mode:'script',button_source:'fresh',clicks:1,captcha:'1',captcha_prompt:'签到验证 请计算：7 ÷ 7 = ?',command_delay:1.6,button_delay:2,image_action:'',image_button:''})+')');
    assert(emby.includes('命令：/start')&&emby.includes('按钮：✅ 每日签到')&&emby.includes('验证题答案：1'),'按钮签到要写清命令、按钮与验证答案');
    assert(emby.includes('命令后间隔：1.6 秒')&&emby.includes('按钮后间隔：2 秒'),'延时参数要带单位');
    assert.strictEqual(ex('autoDetailHuman({error:"<b>x</b>"})'),'错误：<b>x</b>');
    assert.strictEqual(ex('autoDetailHuman(null)'),'');
    const raw=ex('autoLastRaw({last_result:{detail:{kind:"signin",mode:"poem_group"}}})');
    assert(raw.includes('poem_group'),'原始详情要单独取，供折叠区展示');
    assert.strictEqual(ex('autoLastRaw({last_result:{detail:"纯文本"}})'),'','纯文本详情已在正文，不重复折叠');
    assert(html.includes('class="auto-raw"'),'原始详情要放在可展开的 details 里');
    assert(html.includes('原始详情（排错用）'),'折叠标题要说明用途');
  });
  await test('扫码登录缺依赖先询问，安装在后端后台跑',async()=>{
    ex("selectedAccount='default';accounts=[{id:'default',label:'当前账号'}];tgDepsPrompt=false;tgDepsJob=null;tgDepsMissing=[];if(tgDepsTimer){clearTimeout(tgDepsTimer);tgDepsTimer=null}");
    const calls=[];
    app.api=async(path,opts)=>{calls.push([path,(opts&&opts.method)||'GET']);
      if(String(path).indexOf('/api/deps?need')===0)return {missing:[{module:'qrcode',package:'qrcode[pil]>=7.4',label:'扫码登录二维码'}],install:{state:'idle'}};
      if(path==='/api/deps/install'&&(opts&&opts.method)==='POST')return {ok:true,started:true,state:{state:'running',elapsed:0,log_tail:''}};
      if(path==='/api/deps/install')return {state:'done',exit_code:0,specs:['qrcode[pil]>=7.4'],log_tail:'Successfully installed qrcode'};
      if(path==='/api/tg/qr/start')return {qr_id:'qr_1',image:'data:image/png;base64,AA',status:'waiting',expires_in:55};
      return {}};
    const dep=await ex('tgDepsCheck()');
    assert(calls.some(c=>c[0]==='/api/deps?need=qrcode,PIL'),'点扫码前要先查依赖');
    assert(dep.missing.length===1&&dep.missing[0].module==='qrcode','缺依赖要能识别出来');
    let box=ex('tgDepsPrompt=true;tgDepsJob=null;tgDepsBlockHtml()');
    assert(box.includes('扫码登录要先补一个依赖'),'要弹出要不要补依赖的说明');
    assert(box.includes('安装依赖')&&box.includes('先不用'),'要给出安装/稍后两个选择');
    assert(box.includes('可以关掉页面'),'要说明离开页面也会继续装');
    await ex('tgDepsInstall()');
    assert(calls.some(c=>c[0]==='/api/deps/install'&&c[1]==='POST'),'选安装要调用后台安装接口');
    assert(ex('tgDepsJob.state')==='running','安装中要进入轮询状态');
    assert(ex('tgDepsJob={state:"running",elapsed:3,log_tail:""};tgDepsBlockHtml()').includes('已用 3 秒'),'要显示安装进度');
    box=ex('tgDepsJob={state:"failed",exit_code:2,log_tail:"boom"};tgDepsBlockHtml()');
    assert(box.includes('安装失败')&&box.includes('重新安装')&&box.includes('boom'),'失败要能重试并给日志');
    ex("tgDepsDismiss()");
    assert(!ex('tgDepsPrompt'),'选先不用要收起提示');
    assert(js.includes("api('/api/deps/install',{method:'POST'"),'安装必须走后端接口而不是前端下载');
    assert(!/pip install/.test(js.slice(js.indexOf('async function tgDepsInstall'),js.indexOf('function tgDepsPolling'))),'前端不能自己拼 pip 命令');
    ex('if(tgDepsTimer){clearTimeout(tgDepsTimer);tgDepsTimer=null}');
  });
  await test('账号卡显示会话自检结果并能手动自检',async()=>{
    ex("state={logged_in:true,tg:{phase:'ready',me:{id:1,name:'测试',username:'u'}},session_probe:{ts:1796093876,status:'duplicated',detail:'AuthKeyDuplicatedError',error:'AuthKeyDuplicatedError',message:'The authorization key is duplicated',elapsed:0.4,connected:true}}");
    let box=ex('tgProbeHtml()');
    assert(box.includes('会话自检：'),'要显示自检时间');
    assert(box.includes('会话被别处接管'),'会话重复要说明被别处接管');
    assert(box.includes('AuthKeyDuplicatedError')&&box.includes('0.4 秒'),'要带真实错误类型与耗时');
    assert(box.includes('border-left'),'异常时要有醒目标记');
    ex("state.session_probe={ts:1796093876,status:'ok',detail:{},elapsed:0.2,connected:true}");
    const okBox=ex('tgProbeHtml()');
    assert(okBox.includes('正常')&&!okBox.includes('border-left'),'正常时用普通提示');
    ex('state.session_probe=null');
    assert.strictEqual(ex('tgProbeHtml()'),'','没有自检记录时不占位置');
    assert(js.includes("api('/api/tg/probe'")&&js.includes("method:'POST',body:'{}'"),'手动自检要调后端接口');
    assert(html.includes('立即自检'),'账号卡要有立即自检按钮');
    assert(js.includes('function tgProbeNow('),'要有手动自检实现');
    assert(!js.includes('get_me=None'),'前端不能再出现 get_me=None 这种话');
  });
  await test('日志加载更早只追加且CF运行日志不强制回底',async()=>{
    assert(js.includes("insertAdjacentHTML('beforeend'"),'加载更早要追加，不能重写整个日志列表');
    assert(js.includes('const reading=logLoadedMore||logMoreBusy||logOpenIds.size>0||window.scrollY>120'),'读日志时轮询要暂停重绘');
    assert(js.includes('const atBottom=log.scrollHeight-log.scrollTop-log.clientHeight<24'),'CF 运行日志要先判断是否在底部');
    assert(js.includes('if(first||atBottom)log.scrollTop=log.scrollHeight'),'只有原本在底部才跟随新步骤');
  });
  await test('不懂就问我设置写清三种工作方式的内存与磁盘占用',async()=>{
    assert(html.includes('<b>不懂就问我</b>')&&html.includes('data-mset-title="不懂就问我"'),'设置入口使用「不懂就问我」并与其他入口等长');
    assert(html.includes('复用面板进程，额外内存约 0'),'问答要说明不额外占内存');
    assert(html.includes('额外内存 &lt;10MB')&&html.includes('2–5MB'),'巡检要写内存与依赖磁盘');
    assert(html.includes('实测常驻约 500MB')&&html.includes('2GB 磁盘'),'代维要写 opencode 实测占用和建议预留');
    assert(html.includes('最长 8 份')||html.includes('最多 8 份'),'会话快照要说明上限');
    assert(html.includes('data-ops-mode="plus" onclick="opsSetMode(\'plus\')">巡检')&&html.includes('data-ops-mode="pro" onclick="opsSetMode(\'pro\')">代维'),'用户可见模式名不能叫 Plus/Pro');
    assert(!html.includes('>Plus<')&&!html.includes('>Pro<'),'按钮上不能出现套餐式英文名');
    assert(html.includes('<dialog class="ops-modal"')&&html.includes('aria-label="关闭不懂就问我"'),'问问AI要用真正的顶层 dialog 并有关闭按钮');
    assert(html.includes('<details class="ops-pro" id="opsProBox">')&&!html.includes('id="opsProBox" open'),'opencode 设置要默认折叠');
    assert(html.includes('showModal()')&&html.includes('ops-lock')&&html.includes('overscroll-behavior:contain'),'弹窗要锁背景并隔离滚动');
    assert(html.includes('巡检依赖未安装')&&html.includes('代维未连接 opencode'),'未装依赖/未连接时点击要给出提示');
    assert(html.includes("'/api/ai/ops/chat/jobs'")&&html.includes('opsPollJob'),'问问AI要走后台任务并轮询');
    assert(html.includes('后台执行中 · 离开浏览器也会继续'),'后台执行要有明确状态');
    assert(html.includes('d.chat.job')&&html.includes("job.status==='error'"),'重开面板要能恢复运行中或失败的任务');
    assert(html.includes('placeholder="发送消息，寻求AI帮助"'),'输入框使用新的简短占位文案');
    assert(html.includes('把问题直接丢给我'),'空窗口预设文案保持不动');
    assert(html.includes('id="opsImageInput"')&&html.includes('id="opsAttachments"'),'问问AI要有图片选择与待发送预览');
    assert(html.includes('图片仅保留 24 小时'),'图片保留期限要可见');
    assert(html.includes("'/api/ai/ops/images'")&&html.includes('/api/ai/ops/images/'),'图片要上传并在消息里读回');
    assert(html.includes('images:images'),'发送图片要带上图片 id');
    assert(html.includes('id="opsImageViewer"')&&html.includes('opsOpenImage(img.src)')&&!html.includes("window.open(img.src,'_blank'"),'聊天图片要用页内查看器，不能新开标签导致返回时页面上移');
    assert(html.includes('focus({preventScroll:true})')&&html.includes('st.position=\'fixed\''),'打开弹窗要锁住页面滚动并在关闭后恢复位置');
  });
  await test('不懂就问我模式切换关闭配置并保留消息区',async()=>{
    assert(html.includes('<div class="ops-msgs" id="opsMessages"></div>'),'聊天消息区不能被配置面板覆盖掉');
    assert(html.includes('if(!quiet)opsToggleTools(false);'),'切换问答/巡检/代维时要自动收起配置面板');
    assert(html.includes('.ops-access label{display:inline-flex;align-items:center;gap:7px;min-height:38px;margin:0!important'),'只读与询问改动要同高并在同一水平线');
    assert(html.includes('.ops-access input[type="radio"]{appearance:none'),'只读与询问改动的单选圆点要固定尺寸');
  });
  await test('网页滚动不再平滑跳位并保留列表阅读位置',async()=>{
    assert(html.includes('scroll-behavior:auto'),'全局平滑滚动会让截图和程序滚动停在上一段');
    assert(js.includes('const pageY=window.scrollY'),'列表重绘前要记录阅读位置');
    assert(js.includes('if(pageY)window.scrollTo(0,pageY)'),'列表重绘后要恢复阅读位置');
  });
  await test('MiniApp 切账号后旧轮询不会显示或结束新账号的运行',async()=>{
    const requests=[],shown=[];
    const s=vm.createContext({id:'a',epoch:1,$:element,closeCfForm(){},renderCf(){},renderCfRun:d=>shown.push(d.url),
      accountContext:()=>({id:s.id,epoch:s.epoch}),isCurrentAccount:c=>c.id===s.id&&c.epoch===s.epoch,
      api:(path,options)=>new Promise(resolve=>requests.push({path,options,resolve})),encodeURIComponent});
    const call=code=>vm.runInContext(code,s);
    call(slice('var cfData=','function cfEnvText')+slice('async function watchCfRun(','// ---------- CF 验证环境'));
    const first=call("watchCfRun('run-a',accountContext())");
    call("id='b';epoch++;resetCfAccountState()");
    const second=call("watchCfRun('run-b',accountContext())");
    assert.deepStrictEqual(requests.map(x=>[x.path,x.options._account.id]),[
      ['/api/cf/run/status?run_id=run-a','a'],['/api/cf/run/status?run_id=run-b','b']]);
    requests[0].resolve({job:{run_id:'run-a',running:false,url:'https://example.com/a'}});
    assert.strictEqual(await first,null);
    assert.strictEqual(call('cfRunPolling.runId'),'run-b');
    requests[1].resolve({job:{run_id:'run-b',running:false,url:'https://example.com/b'}});
    assert.strictEqual((await second).run_id,'run-b');
    assert.deepStrictEqual(shown.filter(Boolean),['https://example.com/b']);
  });
  await test('AI 批量旧账号计划和迟到预览均不能提交到新账号',async()=>{
    const writes=[];let late;
    const plan=id=>({account_id:id,changes:[{task_id:1,fields:{name:id+' fixture'}}]});
    const s=vm.createContext({id:'a',epoch:1,$:element,autos:[],esc:String,toast(){},confirm:()=>true,loadAutos:async()=>{},
      accountContext:()=>({id:s.id,epoch:s.epoch}),isCurrentAccount:c=>c.id===s.id&&c.epoch===s.epoch,
      api:async(_path,o)=>o._account.id==='b'?new Promise(resolve=>{late=resolve}):plan(o._account.id),
      runBackground:async(path,body,options)=>{writes.push({path,body,options});return {applied:[{}]}}});
    const call=code=>vm.runInContext(code,s);
    call(slice('let aiBulkPlan=','function setAIUpgradeMode('));
    call('resetAIBulkState()');element('#aiBulkText').value='Rename A';await call('previewAIBulk()');
    call("id='b';epoch++");await call('applyAIBulk()');assert.strictEqual(writes.length,0);
    call('resetAIBulkState()');element('#aiBulkText').value='Rename B';const pending=call('previewAIBulk()');
    call("id='a';epoch++;resetAIBulkState()");late(plan('b'));await pending;
    assert.strictEqual(call('aiBulkPlan'),null);
    assert(element('#aiBulkApplyBtn').disabled);
    element('#aiBulkText').value='Rename A';await call('previewAIBulk()');await call('applyAIBulk()');
    assert.strictEqual(writes.length,1);
    assert.strictEqual(writes[0].body.account_id,'a');
    assert.strictEqual(writes[0].options._account.id,'a');
  });
  await test('AI 控制面四个标签、只读默认与直接执行开关都存在',async()=>{
    const card=html.slice(html.indexOf('id="aiAssistantCard"'),html.indexOf('<section id="tab-groups"'));
    for(const t of ['audit','bulk','upgrade','persona'])assert(card.includes('data-ai-tool="'+t+'"'),t);
    for(const id of ['aiAuditPane','aiBulkPane','aiUpgradePane','aiPersonaPane'])assert(card.includes('id="'+id+'"'),id);
    assert(card.includes('AI 只报告问题和建议，不会自动改配置'),'体检要说明默认只读');
    assert(card.includes('每个任务写入前都会保留完整快照'),'批量改要说明快照');
    assert(card.includes('生成后直接执行')&&!card.includes('id="aiBulkDirect" checked'),'直接执行默认不勾选');
    assert(js.includes("AI_TOOLS=['draft','run','audit','bulk','upgrade','persona']"),'标签切换要认识新面板');
    assert(js.includes("if(!$('#aiBulkDirect')?.checked&&!confirm("),'未勾直接执行时必须先确认');
    assert(js.includes('changes,confirm:true')&&js.includes('plan=aiBulkPlan'),'应用请求必须显式 confirm 并冻结当前计划');
    assert(js.includes("if(value==='persona'&&!aiPersonaLoaded)loadAIPersonaJobs()"),'人格标签首次打开要加载任务');
    const personaJobs=js.slice(js.indexOf('async function loadAIPersonaJobs'),js.indexOf('async function runAIPersona'));
    assert(personaJobs.includes("api('/api/watched'"),'人格调音台要读取监听群名称');
    assert(personaJobs.includes('data-group-label='),'任务选项要带群名标签');
    assert(personaJobs.includes("names.get(id)||''"),'任务选项要优先显示群昵称');
    assert(!personaJobs.includes(".groups||'').slice(0,40)"),'任务选项不能只截断显示原始群 ID');
    assert(card.includes('id="aiPersonaCorrection"'),'人格调音台要能输入号主真实回复');
    assert(card.includes('id="aiPersonaCorrectBtn"'),'人格调音台要有写入风格按钮');
    assert(card.includes('手动蒸馏')&&card.includes('不受学习开关影响'),'手动蒸馏要说明不受学习开关影响');
    assert(js.includes("runBackground('/api/ai/persona-correction'"),'真实回复要提交到手动蒸馏接口');
    assert(js.includes('function distillPersonaCorrection()'),'要有人格纠正蒸馏函数');
    assert(js.includes('usePersonaCandidate('),'候选回复要能拿来对比');
  });
  await test('体检每条 finding 都能先征求同意再出修改计划',async()=>{
    assert(js.includes('需要 AI 帮你改吗？'),'finding 上要有征求同意的入口');
    assert(js.includes('function askAIFix(i)'),'要有逐条求助函数');
    assert(js.includes("const text=`只处理任务 #${f.task_id}"),'求助指令必须限定到单个任务');
    assert(js.includes("switchAITool('bulk')")&&js.includes('previewAIBulk()'),'同意后只生成计划，不能直接写');
    const fn=js.slice(js.indexOf('function askAIFix(i)'),js.indexOf('async function runAIAudit'));
    assert(!fn.includes('bulk-apply')&&!fn.includes('applyAIBulk'),'求助入口不得自动应用修改');
    assert(js.includes('aiFindings=list'),'体检结果要留存供逐条求助');
  });
  await test('AI 改过的任务卡显示快照时间并可回退',async()=>{
    app.snapTask={id:7,type:'signin',name:'快照任务',target:'@dummy',command:'/sign',win_start:'08:00',win_end:'12:00',enabled:1,ai_snapshot:{at:1796093876,source:'AI 批量改配置'}};
    ex('autos=[snapTask];openedAutoIds=new Set([7]);renderAutoList("signin")');
    const markup=q('#aListSign').innerHTML;
    assert(markup.includes('回退上次修改'),'任务卡要有回退按钮');
    assert(markup.includes('上次修改前快照'),'展开详情要显示快照时间');
    app.api=async(...args)=>{fullCalls.push(['api',...args]);return {snapshot_at:1796093876}};
    app.loadAutos=async()=>{};
    ex('confirm=()=>true');
    await ex('rollbackAISnapshot(7,accountContext())');
    const call=fullCalls.filter(x=>x[0]==='api').at(-1);
    assert(call&&call[1]==='/api/autos/7/rollback','回退要调单任务快照接口');
    assert(call[2].method==='POST','回退必须 POST');
  });
  await test('品牌图标在顶栏和登录页展示并随四套主题换色',async()=>{
    assert(html.includes('<span class="brand-mark" aria-hidden="true">'),'顶栏左上角要有图标');
    assert(html.includes('brand-mark brand-mark-lg'),'登录面板要有大图标');
    const preview=html.slice(html.indexOf('id="previewGate"'),html.indexOf('id="loginGate"'));
    assert(preview.includes('pv-mark')&&preview.includes('brand-mark'),'未登录展示页要有图标');
    const header=html.slice(html.indexOf('<header>'),html.indexOf('</header>'));
    assert(header.includes('brand-mark')&&header.indexOf('brand-mark')<header.indexOf('logo-title'),'图标要在标题左侧');
    assert(html.includes('rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,'),'浏览器标签页要有内联图标');
    const tokens=['--brand-tile:#527923','--brand-tile:#7bab46','--brand-tile:#23231f','--brand-tile:#d9d3c1','--brand-tile:#b9771f','--brand-tile:#7c6bff','--brand-tile:#a9631a','--brand-tile:#ffbd66'];
    for(const t of tokens)assert(html.includes(t),'缺少品牌配色 '+t);
    assert(html.includes('.brand-mark .bm-tile{fill:var(--brand-tile)}'),'图标底色要跟随主题变量');
    assert(html.includes('.brand-mark .bm-ink{fill:var(--brand-ink)}'),'图形颜色要跟随主题变量');
    assert(html.includes('@media(max-width:560px)')&&html.includes('.brand-mark{width:22px;height:22px}'),'手机端图标要缩小');
    assert(fs.existsSync(path.join(__dirname,'../assets/logo.svg'))&&fs.existsSync(path.join(__dirname,'../assets/logo-amber.svg')),'仓库要有两版 logo');
    const readme=fs.readFileSync(path.join(__dirname,'../README.md'),'utf8');
    assert(readme.includes('<img src="assets/logo.svg"'),'README 顶部要展示图标');
  });
  await test('总览标题补上与自动化一致的 SVG 图标',async()=>{
    const ov=html.slice(html.indexOf('id="tab-overview"'),html.indexOf('id="tab-autos"'));
    const title=ov.match(/<h1>([\s\S]*?)<\/h1>/);
    assert(title&&title[1].includes('<svg viewBox="0 0 24 24" aria-hidden="true">'),'总览标题要有 SVG 图标');
    assert(title&&(title[1].match(/<rect /g)||[]).length===4,'总览图标应为 2×2 仪表盘');
    assert(html.includes('.page-head h1 svg{'),'标题图标要复用主题描边样式');
    assert(html.includes('.page-head h1{font-size:23px;font-weight:700;letter-spacing:-.3px;display:flex;align-items:center;gap:8px}'),'标题与图标要横排居中对齐');
  });
  await test('iOS 添加到主屏幕使用项目 logo 而不是字母占位',async()=>{
    assert(html.includes('rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon-180x180.png?v=2"'),'要声明带缓存破坏的 apple-touch-icon');
    assert(html.includes('rel="apple-touch-icon-precomposed"'),'要兼容 precomposed 声明');
    assert(html.includes('name="apple-mobile-web-app-title"'),'要声明主屏幕名称');
    assert(html.includes('rel="manifest" href="/manifest.webmanifest"'),'要声明 Web App manifest');
    for(const f of ['apple-touch-icon-180x180.png','icon-180.png','icon-192.png','icon-512.png'])assert(fs.existsSync(path.join(__dirname,'../web',f)),'缺少主屏幕图标 '+f);
    const main=fs.readFileSync(path.join(__dirname,'../main.py'),'utf8');
    assert(main.includes('@app.get("/apple-touch-icon.png")')&&main.includes('@app.get("/apple-touch-icon-180x180.png")'),'apple-touch-icon 要有公开路由');
    assert(main.includes('@app.get("/manifest.webmanifest")'),'manifest 要有公开路由');
    assert(main.includes('"src": "/icon-180.png"')&&main.includes('"src": "/icon-192.png"')&&main.includes('"src": "/icon-512.png"'),'manifest 要列出 180/192/512 图标');
    assert(main.includes('"id": "/"'),'manifest 要有稳定 id');
  });
  await test('服务器管理支持面板安装宿主 Agent 并标明资源占用',async()=>{
    const consolePy=fs.readFileSync(path.join(__dirname,'../app/server_console.py'),'utf8');
    const serverJs=fs.readFileSync(path.join(__dirname,'../web/static/server.js'),'utf8');
    assert(html.includes('id="serverInstallPw"')&&html.includes('serverInstallAgent()'),'缺失 Agent 时要有密码输入和面板安装按钮');
    assert(html.includes('约 35 MB')&&html.includes('常驻约 50 MB')&&html.includes('3–8 MB'),'要写明磁盘、常驻内存和终端会话增量');
    assert(serverJs.includes("'/api/server/agent/install'"),'面板安装要调专用接口');
    assert(consolePy.includes('@router.post("/agent/install"'),'后端要有 Agent 安装接口');
    assert(consolePy.includes('Path("/.dockerenv")')&&consolePy.includes('os.geteuid() != 0'),'Docker 和非 root 必须拒绝面板安装');
    assert(fs.existsSync(path.join(__dirname,'../agent/install.sh')),'仓库要带宿主 Agent 安装脚本');
  });
  await test('Agent 面板安装有后台进度、错误提示和离开页面续传',async()=>{
    const serverJs=fs.readFileSync(path.join(__dirname,'../web/static/server.js'),'utf8');
    const consolePy=fs.readFileSync(path.join(__dirname,'../app/server_console.py'),'utf8');
    const installSh=fs.readFileSync(path.join(__dirname,'../agent/install.sh'),'utf8');
    assert(html.includes('id="serverInstallProgress"')&&html.includes('id="serverInstallBar"'),'安装要有进度条');
    assert(html.includes('data-install-step="precheck"')&&html.includes('data-install-step="deps"')&&html.includes('data-install-step="done"'),'安装要展示分步进度');
    assert(serverJs.includes("'/api/server/agent/install/status?job_id='")&&serverJs.includes('resumeInstall()'),'刷新或离开页面后要能续上安装进度');
    assert(serverJs.includes('refreshAfterInstall(seq)')&&serverJs.includes('attempt < 6'),'安装成功后要连续重试检测 Agent，避免停在正在重新检测');
    assert(serverJs.includes('agent_outdated')&&serverJs.includes('宿主 Agent 版本过旧'),'面板要识别旧宿主 Agent 并提示升级，避免终端 403');
    assert(serverJs.includes('面板密码错误，请重新输入')&&serverJs.includes("error.status === 403"),'密码错误要有明确提示');
    assert(consolePy.includes('@router.get("/agent/install/status")')&&consolePy.includes('_run_install_job'),'后端要提供后台安装任务和状态接口');
    assert(html.includes('tgpInstallClick()')&&html.includes('页面脚本版本过旧'),'安装按钮要在旧静态脚本缺失时给出反馈并重载');
    const mainPy=fs.readFileSync(path.join(__dirname,'../main.py'),'utf8');
    assert(mainPy.includes('_version_static_assets')&&mainPy.includes('?v={version}'),'首页下发静态资源要带版本号，避免 CDN 旧 JS 缓存');
    assert(installSh.includes('##TGP_STEP|')&&installSh.includes('step deps 42'),'安装脚本要输出分步进度标记');
  });
  await test('服务器管理提供 root 交互终端',async()=>{
    const serverJs=fs.readFileSync(path.join(__dirname,'../web/static/server.js'),'utf8');
    const consolePy=fs.readFileSync(path.join(__dirname,'../app/server_console.py'),'utf8');
    const hostPy=fs.readFileSync(path.join(__dirname,'../host_agent.py'),'utf8');
    assert(html.includes('data-svc-tab="term"')&&html.includes('id="serverTerm"'),'服务器管理要有终端页签和容器');
    assert(html.includes('svc-term-window')&&html.includes('svc-term-lights')&&html.includes('id="serverTermScreen"'),'终端要采用 macOS 窗口结构（标题栏、红绿灯、独立屏幕）');
    assert(serverJs.includes('serverTermDims')&&serverJs.includes("background: termCssVar(style, '--panel'"),'终端标题栏要显示实时行列数，xterm 背景取主题面板色以保证对比度');
    assert(serverJs.includes('fontSize: compact ? 9 : 13'),'移动端终端要压到 9px，避免列数太少导致长行反复折行');
    assert(html.includes('svc-term-keys')&&html.includes("serverTermKey('ctrlc')")&&html.includes("serverTermKey('left')"),'移动端终端要提供 Ctrl+C 和方向键等常用键');
    assert(serverJs.includes("name === 'pgup'")&&serverJs.includes('scrollPages(')&&serverJs.includes('? -1 : 1'),'快捷键栏的 PageUp / PageDown 要滚动本地回显');
    assert(html.includes("serverTermKey('ctrlo')")&&html.includes("serverTermKey('ctrlx')")&&html.includes('>保存<')&&html.includes('>退出<'),'快捷键栏要提供 nano 保存和退出');
    const dirOrder=['up','left','down','right'].map(k=>html.indexOf("serverTermKey('"+k+"')"));
    assert(dirOrder.every((v,i)=>v>0&&(!i||v>dirOrder[i-1])),'方向键按 ↑ / ← ↓ → 的倒 T 顺序排列');
    assert(html.includes("serverTermKey('ctrla')")&&html.includes("serverTermKey('ctrle')")&&html.includes("serverTermKey('ctrlr')"),'快捷键栏要提供行首、行尾和历史搜索');
    const termKeyRows=(html.match(/class="svc-key-row"[\s\S]*?<\/div>/g)||[]);
    assert(termKeyRows.length===2&&(termKeyRows[0].match(/class="svc-key"/g)||[]).length===9&&(termKeyRows[1].match(/class="svc-key"/g)||[]).length===7,'快捷键栏上排 9 个键、下排 7 个键');
    assert((html.match(/svc-key-arrow/g)||[]).length===4,'方向键要排成上、左下右的倒 T 形');
    assert(termKeyRows[0].includes("serverTermKey('home')")&&termKeyRows[0].includes("serverTermKey('up')")&&termKeyRows[0].includes("serverTermKey('end')")&&termKeyRows[1].includes("serverTermKey('left')")&&termKeyRows[1].includes("serverTermKey('down')")&&termKeyRows[1].includes("serverTermKey('right')"),'上排是 Home ↑ End，下排是 ← ↓ →');
    const serverCss=fs.readFileSync(path.join(__dirname,'../web/static/server.css'),'utf8');
    assert(serverCss.includes('perspective(70px) rotateX(5deg)')&&serverCss.includes('inset -2px -4px 0 rgba(255,255,255,.32)'),'快捷键要采用 Uiverse 黑色键帽的 3D 倾角、底边高光与内阴影');
    assert(serverCss.includes('.svc-key.is-pressed')&&!serverCss.includes('outline:2px solid #7dd3fc'),'快捷键按压要由 pointer 状态驱动，不能再显示蓝色选中描边');
    assert(serverJs.includes('bindTermKeyPress()')&&serverJs.includes("classList.contains('svc-key')"),'快捷键按下要加 is-pressed，发送后主动移除按钮焦点');
    assert(serverCss.includes('background-color:var(--acc-deep)')&&serverCss.includes('background:var(--panel)'),'终端与键帽要跟随面板主题色，不能写死深色');
    assert(serverJs.includes('function termTheme()')&&serverJs.includes("attributeFilter: ['data-theme', 'data-palette']"),'xterm 前景、光标与选区要随主题/调色板切换');
    assert(html.includes('/static/vendor/xterm.js')&&html.includes('/static/vendor/addon-fit.js')&&html.includes('/static/vendor/xterm.css'),'终端要引用 vendored xterm 资源');
    assert(html.includes('serverTermReconnect()')&&html.includes('serverTermClear()'),'终端要有重连和清屏按钮');
    assert(serverJs.includes("'/api/server/pty?cwd=%2F'")&&serverJs.includes('new window.Terminal'),'前端要连接面板 PTY 代理并初始化 xterm');
    assert(serverJs.includes('new TextEncoder().encode(data)')&&serverJs.includes("type: 'resize'"),'终端输入和 resize 要发送给宿主');
    assert(consolePy.includes('@router.websocket("/pty")')&&consolePy.includes('main.session_ok(panel_token)'),'PTY 代理必须校验面板会话');
    assert(hostPy.includes('@app.websocket("/v1/pty")')&&hostPy.includes('pty.openpty()')&&hostPy.includes('TIOCSCTTY'),'宿主 Agent 要提供带控制终端的 PTY');
    for(const f of ['xterm.js','addon-fit.js','xterm.css','LICENSE.xterm'])assert(fs.existsSync(path.join(__dirname,'../web/static/vendor',f)),'缺少 vendored 终端资源 '+f);
  });
  await test('服务器管理阶段 3：批量、回收站、压缩与分片上传',async()=>{
    const html=fs.readFileSync(path.join(__dirname,'../web/index.html'),'utf8');
    const serverJs=fs.readFileSync(path.join(__dirname,'../web/static/server.js'),'utf8');
    const consolePy=fs.readFileSync(path.join(__dirname,'../app/server_console.py'),'utf8');
    const hostPy=fs.readFileSync(path.join(__dirname,'../host_agent.py'),'utf8');
    const serverCss=fs.readFileSync(path.join(__dirname,'../web/static/server.css'),'utf8');
    assert(html.includes('id="serverBatchBar"')&&html.includes('serverArchiveSelected(\'zip\')'),'文件页要有批量选择与打包入口');
    assert(!/svc-check[^']*<span/.test(serverJs)&&!serverCss.includes('.svc-check span'),'文件行只能保留全局圆形勾选，不能再叠一个方框');
    assert(html.includes('id="serverTrashPane"')&&serverJs.includes('serverRestore'),'文件页要有回收站恢复入口');
    assert(serverJs.includes('uploadChunked(')&&serverJs.includes('/api/server/files/upload/init'),'大文件要走分片上传');
    assert(serverJs.includes("serverArchiveSelected")&&serverJs.includes("serverExtract"),'前端要接打包与解压');
    for(const route of ['/files/trash','/files/archive','/files/extract','/files/chmod','/files/upload/init']){
      assert(consolePy.includes('"'+route+'"'),'面板代理缺少 '+route);
    }
    for(const route of ['/v1/fs/trash','/v1/fs/archive','/v1/fs/extract','/v1/fs/chmod','/v1/fs/upload/init']){
      assert(hostPy.includes('"'+route+'"'),'宿主 Agent 缺少 '+route);
    }
    assert(hostPy.includes('Content-Range')&&hostPy.includes('status_code=206'),'下载要支持 Range/206');
    assert(hostPy.includes('_safe_member_name')&&hostPy.includes('路径穿越'),'解压必须防 zip-slip');
    assert(consolePy.includes('AGENT_MIN_VERSION = "1.2.0"'),'面板最低 Agent 版本要同步');
  });
  await test('API 与用量支持独立 AI 出口 IP',async()=>{
    assert(html.includes('id="aiProxyNode"')&&html.includes('saveAIProxy('),'API 与用量要有 AI 出口选择器');
    assert(html.includes('AI 水群、不懂就问我')&&html.includes('NAS'),'说明要覆盖 NAS 和所有 AI 场景');
    assert(html.includes("'/api/proxy/ai'"),'AI 出口保存要调专用接口');
    const main=fs.readFileSync(path.join(__dirname,'../main.py'),'utf8');
    assert(main.includes('@app.post("/api/proxy/ai")')&&main.includes('def ai_egress_url()'),'后端要有 AI 出口设置与解析');
    assert(main.includes('proxy=proxy or None'),'AI API 请求必须使用独立出口');
    assert(main.includes('model_proxy = ai_egress_url()')&&main.includes('_fetch_models_pinned(endpoint, key, address, model_proxy)'),'模型发现也要走 AI 出口');
  });
  await test('规则和任务支持 JSON 模板导出与导入',async()=>{
    const main=fs.readFileSync(path.join(__dirname,'../main.py'),'utf8');
    assert(html.includes('id="templateFile"'),'自动化页要有模板文件选择器');
    const autoCats=html.slice(html.indexOf('id="autoCats"'),html.indexOf('</div>',html.indexOf('id="autoCats"')));
    assert(autoCats.includes('导入模板')&&autoCats.includes('pickTemplateFile()'),'导入模板要放在筛选行内');
    assert(!html.includes('template-bar')&&!html.includes('模板分享'),'不再保留单独的模板分享说明卡');
    assert(html.includes("action('export','导出')"),'任务卡要有导出按钮');
    assert(html.includes('exportRuleTemplate('),'规则菜单要有导出模板');
    assert(html.includes("tpl.format!=='tg-persona-template'"),'导入前要校验模板格式');
    assert(main.includes('@app.get("/api/templates/automation/{aid}")'),'要有任务模板导出接口');
    assert(main.includes('@app.get("/api/templates/rule/{rid}")'),'要有规则模板导出接口');
    assert(main.includes('@app.post("/api/templates/import")'),'要有模板导入接口');
    assert(main.includes('clean["groups"] = ""')&&main.includes('clean["enabled"] = 0'),'导入必须清空群并默认停用');
  });
  await test('更新弹窗支持今日不再显示并跳更新中心',async()=>{
    assert(html.includes('id="updateNotes"'),'页面要有更新日志弹窗');
    assert(html.includes('id="sUpdPush"')&&html.includes('id="sUpdPopup"'),'通知设置要有更新推送/弹窗开关');
    assert(html.includes('id="updHistoryList"'),'更新中心要有历史版本列表');
    assert(js.includes('function maybeShowUpdateNotes(s)'),'进入面板要能自动弹更新日志');
    assert(js.includes("localStorage.setItem('tgp_update_notes_hide'"),'今日不再显示要落本机日期');
    assert(js.includes('function goUpdateCenter()')&&js.includes("goTab('settings')"),'弹窗主按钮要跳更新中心');
    assert(js.includes("api('/api/version/changelog')")&&js.includes("api('/api/version/history?limit=10')"),'弹窗和历史要读对应接口');
    const main=fs.readFileSync(path.join(__dirname,'../main.py'),'utf8');
    const updater=fs.readFileSync(path.join(__dirname,'../updater.py'),'utf8');
    assert(main.includes('@app.get("/api/version/changelog")')&&main.includes('@app.get("/api/version/history")'),'后端要有日志和历史接口');
    assert(main.includes('async def update_watch_loop()')&&main.includes('update_watch_task = asyncio.create_task(update_watch_loop())'),'后台要常驻检查更新');
    assert(main.indexOf('update_watch_task = asyncio.create_task(update_watch_loop())')<main.indexOf('await asyncio.gather(*(restore(runtime)'),'更新巡检不能排在账号恢复后面');
    assert(updater.includes('def changelog_history(limit=10)')&&updater.includes('def changelog_since('),'历史与跨版本日志要有解析函数');
  });
  await test('观看保号可选择下一次观看来源与指定剧集',async()=>{
    const backend=fs.readFileSync(path.join(__dirname,'../app/emby_keepalive.py'),'utf8');
    assert(html.includes('id="eWatchMode"')&&html.includes('id="eSeriesPick"'),'任务表单要有下一次观看选择');
    assert(html.includes('value="latest"')&&html.includes('value="continue"')&&html.includes('value="series"'),'三种观看来源都要有');
    assert(html.includes('function eWatchModeSync()')&&html.includes('function openEmbySeriesPicker()'),'切换来源要能展开指定剧选择');
    assert(html.includes('function pickEmbySeries(btn)')&&html.includes("openEmbySearch(embyEditingId,'series')"),'指定剧要复用搜索弹窗');
    assert(html.includes("watch_mode:$('#eWatchMode').value")&&html.includes("watch_series_id:$('#eSeriesId').value.trim()"),'保存要带观看来源字段');
    assert(html.includes('function embyWatchText(a)'),'账号卡要显示观看来源');
    assert(html.includes("clean.disabled=mode==='series'"),'指定剧模式要禁用清理进度');
    assert(backend.includes('WATCH_MODES = ("latest", "continue", "series")')&&backend.includes('CONTINUE_PERCENT = 70'),'后端要有观看来源与 70% 阈值');
    assert(backend.includes('Filters=IsResumable')&&backend.includes('"SortBy": "DatePlayed"'),'继续观看要按 Emby 官方播放历史接口查询');
    assert(backend.includes('"ParentId": series_id')&&backend.includes('ordered_episodes('),'指定剧要按 ParentId 取完整剧集并排序');
    assert(backend.includes('item_can_resume(')&&backend.includes('next_episode_of(')&&backend.includes('build_series_plan('),'后端要有续播/下一集/指定剧游标');
    assert(backend.includes('当前集所有版本都播不了，尝试下一集'),'全版本失败要换下一集');
    assert(backend.includes('series_done_at')&&backend.includes('_finish_finished_series'),'指定剧完结要落库并回退最新入库');
    assert(backend.includes('任务已自动切回「最新入库」'),'完结通知要说明已切回最新入库');
    assert(html.includes('id="embySeriesDoneModal"')&&html.includes('embySeriesDoneShown'),'完结提醒每次开面板都要强提醒且本次可关闭');
    assert(html.includes('上次指定剧')&&html.includes('已看完，已切回最新入库'),'账号卡也要保留完结提醒');
    assert(html.includes('watch_next_episode_label')&&html.includes('id="eSeriesNext"'),'指定剧任务卡和详情要显示准备看第几集');
    assert(!html.includes('introItem=targetName||await kaLastItem(id)'),'预演不能用上一次的旧片名');
    assert(html.includes('正在打开资源库')&&html.includes('正在打开剧集'),'预演固定文案要改成打开资源库和打开剧集');
    assert(html.includes('id="kaWindowOn"')&&html.includes('id="kaWindowStart"')&&html.includes('id="kaWindowEnd"'),'保活中心要有总时间范围');
    assert(html.includes('class="ka-window-row"')&&html.includes('id="kaWindowStart"')&&html.includes("openTimePicker('kaWindowStart')")&&html.includes("openTimePicker('kaWindowEnd')"),'保活中心时间范围要复用现有自绘时间滚轮');
    assert(!html.includes('openKaTimeSheet(')&&!html.includes('class="time-row"'),'保活中心不再保留旧版底部双列时间组件');
    assert(html.includes("window_enabled:Number")&&html.includes("window_start:$('#kaWindowStart').value"),'总时间范围要随设置保存');
    assert(html.includes('id="eCapWindows"')&&html.includes('id="kaCapWindows"')&&html.includes('addEmbyCapWindow()')&&html.includes('addKaCapWindow()'),'任务和保活中心都要有可无限新增的开 App 时间段');
    assert(html.includes("cap_windows:collectCapWindowList('eCapWindows')")&&html.includes("cap_global_windows:collectCapWindowList('kaCapWindows')"),'任务和全局开 App 时间段都要随保存提交');
    assert(backend.includes('async def tick_capability_pings(')&&backend.includes('_ensure_cap_ping_rows(')&&backend.includes('CAP_PING_PRE_SEC'),'后端要独立调度 Capabilities 并支持排期前 10 分钟额外一次');
    assert(!backend.includes('cap_ok = await _report_capabilities(client, base, headers, token)'),'正式播放链路不再夹带 Capabilities');
    assert(backend.includes('def in_watch_window(')&&backend.includes('def next_window_start('),'后端要按总时间范围判断并推迟排期');
  });
  await test('保活中心设置编辑中不被轮询回滚',async()=>{
    run(slice('function syncKaSettingsForm(cfg){','async function refreshKaCenter(){'));
    element('#kaConc').value='3';element('#kaRetry').value='7';
    element('#kaWindowOn').value='1';element('#kaWindowStart').value='02:30';
    element('#kaWindowEnd').value='05:30';element('#kaCapGlobalOn').checked=true;
    run('kaSettingsDirty=true');
    assert.strictEqual(run("syncKaSettingsForm({concurrency:1,retry_hours:4,window_enabled:0,window_start:'01:00',window_end:'06:00',cap_global_enabled:0})"),false,'编辑中必须拒绝轮询回填');
    assert.strictEqual(element('#kaConc').value,'3');
    assert.strictEqual(element('#kaRetry').value,'7');
    assert.strictEqual(element('#kaWindowOn').value,'1');
    assert.strictEqual(element('#kaWindowStart').value,'02:30');
    assert.strictEqual(element('#kaWindowEnd').value,'05:30');
    assert.strictEqual(element('#kaCapGlobalOn').checked,true);
    run('kaSettingsDirty=false');
    assert.strictEqual(run("syncKaSettingsForm({concurrency:2,retry_hours:6,window_enabled:0,window_start:'01:00',window_end:'06:00',cap_global_enabled:0})"),true,'未编辑时允许同步服务端配置');
    assert.strictEqual(element('#kaConc').value,'2');
    assert.strictEqual(element('#kaWindowOn').value,'0');
    for(const id of ['kaConc','kaRetry','kaWindowOn','kaWindowStart','kaWindowEnd','kaCapGlobalOn'])assert(new RegExp('id="'+id+'"[^>]*markKaSettingsDirty').test(html),'设置控件要在用户操作时标记脏状态：'+id);
    assert(js.includes("kaSettingsDirty=false;kaCapWindowsDirty=false;kaCapWindowsSig='';toast('设置已保存')"),'保存成功要清除脏状态再回读配置');
    assert(js.includes('const seq=++kaRefreshSeq')&&js.includes('if(seq!==kaRefreshSeq'),'过期轮询响应不能覆盖保存后的新配置');
    assert(js.includes('if(kaSettingsSaving)return')&&html.includes('id="kaSaveBtn"'),'保存按钮要防并发重复提交');
  });
  await test('面板时间与日期控件统一复用自绘组件',async()=>{
    assert(html.includes("customElements.define('dt-picker'")&&html.includes('function openTimePicker(id, seconds)'),'要同时提供日期时间组件和带秒的时间滚轮');
    for(const id of ['waterAiSkillUnlimitedStart','waterAiSkillUnlimitedEnd','waterAiSkillDeepStart','waterAiSkillDeepEnd','peopleHistoryStart','peopleHistoryEnd'])assert(html.includes('id="'+id+'"')&&html.includes(`<dt-picker id="${id}"`),'日期时间字段要使用 dt-picker：'+id);
    assert(html.includes('id="date" type="date"')&&html.includes('id="time" value="00:00:00"')&&html.includes("openTimePicker('time', true)"),'自定义任务要改成日期和时分秒两个控件');
    assert(!html.includes('id="cTriggerDate"')&&!html.includes('id="cTriggerTime"')&&!html.includes('id="cTriggerSecond"'),'自定义任务旧的三段触发控件要全部移除');
    assert(html.includes("$('#date').value")&&html.includes("$('#time').value"),'自定义任务保存要直接读 date 和 time');
    for(const id of ['kWinStart','kWinEnd','kaWindowStart','kaWindowEnd','unifiedBackupTime','autoBackupTime','sDigestTime','sQuietStart','sQuietEnd','waterAiSkillUploadTime','waterAiSkillDistillTime','knowledgeUploadTime','friendsUploadTime'])assert(html.includes(`id="${id}"`)&&html.includes(`openTimePicker('${id}')`),'纯时间字段要复用时间滚轮：'+id);
    assert(html.includes('class="time-triple notify-times"')&&html.includes('class="ka-window-row"')&&html.includes('.notify-times>div:first-child{grid-column:1/-1}')&&html.includes('.ka-window-row>div:first-child{grid-column:1/-1}'),'推送汇总和保活范围要先整行，其余两个时间再并排');
    assert(html.includes('id="waterAiSkillUploadEnabled"')&&html.includes('id="waterAiSkillDistillEnabled"')&&html.indexOf('id="waterAiSkillUploadTime"')>html.indexOf('id="waterAiSkillDistillEnabled"'),'上传和提炼要先排两个开关，再排两个时间');
    assert(!html.includes('type="datetime-local"'),'目标日期时间字段不能再保留原生 datetime-local');
    assert(html.includes('function tpBindWheel')&&html.includes("addEventListener('wheel'")&&html.includes('Math.abs(dy)<20')&&html.includes('el.scrollTop=next*TP_IH'),'桌面鼠标滚轮一格只走一行，触控板小步滚动保留原生');
  });
  await test('观看保号编辑已有账号时先加载并回填身份模板',async()=>{
    // 前面的用例把 loadEmbyTemplates 替换成空实现，这里恢复真实实现。
    ex(slice('function loadEmbyTemplates(){','async function loadEmbyAccounts(){'));
    const seen=[];
    app.api=async p=>{
      seen.push(p);
      if(p==='/api/emby/templates')return {templates:[{key:'senplayer',name:'SenPlayer',client:'SenPlayer',version:'2.0.5',device:'iPhone',ua:'SenPlayer/2.0.5'}]};
      throw new Error('unexpected '+p);
    };
    ex("embyTemplates=[];embyTemplatesPromise=null;embyEditingId=null;embyAccounts=[{id:7,name:'已有账号',base_url:'https://emby.example',username:'u',template_key:'senplayer',client:'EplayerX',version:'10.0.22',device:'iPhone',device_id:'keep-id',ua:'EplayerX/10.0.22',watch_mode:'latest',interval_days:3,stream_cap_mb:400,duration:{},enabled:1}]");
    await ex('openEmbyForm(7)');
    assert.strictEqual(q('#eTpl').value,'senplayer','编辑已有账号时要回填 template_key');
    assert.strictEqual(q('#eClient').value,'EplayerX','打开时仍显示账号当前身份，等待用户主动套用模板');
    ex("embyTemplates=[];embyTemplatesPromise=null");
    await ex("applyEmbyTemplate('senplayer')");
    assert.strictEqual(q('#eTpl').value,'senplayer','点套用后下拉要同步选中模板');
    assert.strictEqual(q('#eClient').value,'SenPlayer');
    assert.strictEqual(q('#eVersion').value,'2.0.5');
    assert(seen.filter(p=>p==='/api/emby/templates').length>=2,'模板未加载时点套用要能补拉');
  });
  await test('观看保号支持 Emby 与 Jellyfin 协议且默认 Emby',async()=>{
    assert(html.includes('id="eProtocol"')&&html.includes('value="emby">Emby（默认）')&&html.includes('value="jellyfin">Jellyfin'),'观看保号表单要提供 Emby 和 Jellyfin 协议选择，Emby 默认');
    assert(html.includes('id="eProtocolHint"')&&html.includes('function eProtocolSync()'),'协议选择要有区分说明和切换逻辑');
    assert(html.includes("protocol:$('#eProtocol')?($('#eProtocol').value||'emby'):'emby'"),'保存任务时要提交 protocol 且缺省回退 emby');
    assert(js.includes("a.protocol==='jellyfin'?'jellyfin':'emby'"),'编辑旧任务未配置 protocol 时必须回填 emby');
    assert(js.includes("jellyfin.example.com")&&js.includes('Jellyfin 10.9+ / 12'),'Jellyfin 协议要提示根地址与版本适用范围');
  });
  await test('观看保号版本号支持追新与自定义两种来源',async()=>{
    assert(html.includes('id="eVersionMode"')&&html.includes('value="follow">追新')&&html.includes('value="custom">自定义'),'身份模板下面要有追新/自定义版本号来源选择');
    assert(html.includes('id="eVersionHint"'),'版本号来源要有说明文案');
    assert(html.includes('function eVersionModeSync()'),'缺少版本号来源切换逻辑');
    assert(html.includes('function syncEmbyUaVersion()')&&html.includes('function embyUaWithVersion('),'自定义版本号要只替换 UA 版本段');
    assert(html.includes("version_mode:$('#eVersionMode')"),'保存任务时要提交 version_mode');
    assert(html.includes("if(body.version_mode==='custom'&&!body.version)"),'自定义版本号不能为空');
    assert(html.includes("if(!embyEditingId&&$('#eVersionMode'))$('#eVersionMode').value='follow'"),'新建任务套用模板时默认追新');
    assert.strictEqual(ex("embyUaWithVersion('EPlayerX/10.0.24 (iPhone;iOS 27.3; Apple)','10.0.30')"),
      'EPlayerX/10.0.30 (iPhone;iOS 27.3; Apple)','只替换 EPlayerX 的版本段，保留设备后缀');
    assert.strictEqual(ex("embyUaWithVersion('Rex-Standard/1.2','1.3')"),'Rex-Standard/1.3','只替换 Rex 的版本段');
    ex("embyEditingId=null;embyTemplates=[{key:'senplayer',name:'SenPlayer',client:'SenPlayer',version:'6.4.1',device:'iPhone',ua:'SenPlayer/6.4.1'},{key:'hills',name:'Hills',client:'Hills',version:'1.11.0',device:'PD2608',ua:'Hills/1.11.0 (android; 17)',device_form:'PD',device_options:[{name:'vivo X500 Pro',code:'PD2608',android:'17'},{name:'iQOO 10',code:'PD2217',android:'15'}]}]");
    await ex("applyEmbyTemplate('senplayer')");
    assert.strictEqual(q('#eVersionMode').value,'follow','新建任务套用模板默认追新');
    assert.strictEqual(q('#eVersion').value,'6.4.1','追新显示模板当前版本');
    assert.strictEqual(q('#eUa').value,'SenPlayer/6.4.1','追新使用模板 UA');
    assert.strictEqual(q('#eVersion').readOnly,true,'追新时 Version 只读');
    assert.strictEqual(q('#eUa').readOnly,true,'模板任务的 UA 只读');
    q('#eVersionMode').value='custom';ex('eVersionModeSync()');
    assert.strictEqual(q('#eVersion').readOnly,false,'自定义时 Version 可编辑');
    q('#eVersion').value='6.2.0';ex('syncEmbyUaVersion()');
    assert.strictEqual(q('#eUa').value,'SenPlayer/6.2.0','自定义版本按原格式更新 UA');
    q('#eVersionMode').value='follow';ex('eVersionModeSync()');
    assert.strictEqual(q('#eVersion').value,'6.4.1','切回追新立即恢复模板版本');
    await ex("applyEmbyTemplate('hills')");
    q('#eDevice').value='PD2217';ex("applyEmbyDevice('PD2217')");
    assert.strictEqual(q('#eUa').value,'Hills/1.11.0 (android; 15)','Hills 追新仍按真机锁定 Android 版本');
    q('#eVersionMode').value='custom';ex('eVersionModeSync()');
    q('#eVersion').value='1.12.0';ex('syncEmbyUaVersion()');
    assert.strictEqual(q('#eUa').value,'Hills/1.12.0 (android; 15)','Hills 自定义只替换版本且保留 Android 15');
    ex("embyEditingId=null;embyAccounts=[{id:9,name:'旧任务',base_url:'https://emby.example',username:'u',template_key:'senplayer',version_mode:'custom',client:'SenPlayer',version:'6.2.0',device:'iPhone',device_id:'keep-custom-1',ua:'SenPlayer/6.2.0',watch_mode:'latest',interval_days:3,stream_cap_mb:400,duration:{},enabled:1}]");
    await ex('openEmbyForm(9)');
    assert.strictEqual(q('#eVersionMode').value,'custom','已有旧任务保持自定义模式');
    assert.strictEqual(q('#eVersion').value,'6.2.0','已有旧任务保留自己的版本号');
    assert.strictEqual(q('#eUa').value,'SenPlayer/6.2.0','已有旧任务保留自己的 UA');
    assert.strictEqual(q('#eVersion').readOnly,false,'已有自定义任务 Version 可编辑');
    ex("embyEditingId=null;embyAccounts=[];embyTemplates=[];embyTemplatesPromise=null");
  });
  await test('观看保号可立即获取 iOS 与 Android 模板版本并显示结果',async()=>{
    const card=cardOf('embyKaCard');
    assert(card.includes('id="embyVersionCheckBtn"')&&card.includes('id="embyVersionHint"'),'观看保号卡要有立即获取版本号按钮和状态提示');
    assert(html.includes("api('/api/emby/templates/refresh-versions',{method:'POST'})"),'手动检查要调用刷新接口');
    assert(html.includes('App Store / Google Play')&&html.includes('iOS / Android 模板'),'版本检查文案要同时说明 iOS 与 Android 商店');
    const oldApi=app.api,oldToast=app.toast,oldTpl=copy(app.embyTemplates),oldSummary=copy(app.embyVersionSummary);
    try{
      app.api=async p=>{
        assert.strictEqual(p,'/api/emby/templates');
        return {templates:[{key:'eplayerx',name:'EPlayerX',client:'EPlayerX',version:'10.0.24'}],version_check:{interval_days:15,last_success_at:1766550000}};
      };
      ex("embyTemplatesPromise=null;embyVersionSummary=null");
      await ex('loadEmbyTemplates()');
      const btn=q('#embyVersionCheckBtn'),hint=q('#embyVersionHint');
      assert(hint.textContent.includes('上次检查'),'加载模板时要显示上次检查时间');
      const requests=[];let finish;
      app.api=(p,o)=>{requests.push([p,o]);return new Promise(r=>{finish=r})};
      ex("__toasts=[];toast=(...a)=>__toasts.push(a);embyVersionBusy=false");
      const first=ex('refreshEmbyVersions()'),second=ex('refreshEmbyVersions()');
      assert.strictEqual(requests.length,1,'检查中重复点击不得再发请求');
      assert.strictEqual(requests[0][0],'/api/emby/templates/refresh-versions');
      assert.strictEqual(requests[0][1].method,'POST');
      assert.strictEqual(btn.disabled,true);
      assert(btn.textContent.includes('检查中'));
      finish({ok:true,checked_at:1766550100,results:[
        {key:'eplayerx',name:'EPlayerX',source:'app_store',ok:true,status:'updated',store_version:'10.0.25',template_version:'10.0.25'},
        {key:'hills',name:'Hills',source:'google_play',ok:true,status:'updated',store_version:'1.13.0',template_version:'1.13.0'},
        {key:'senplayer',name:'SenPlayer',source:'app_store',ok:true,status:'behind',store_version:'6.3.5',template_version:'6.4.1'},
        {key:'rex',name:'Rex',source:'app_store',ok:true,status:'latest',store_version:'1.2',template_version:'1.2'}
      ],summary:{interval_days:15,last_success_at:1766550100},templates:[
        {key:'eplayerx',name:'EPlayerX',client:'EPlayerX',version:'10.0.25'},
        {key:'hills',name:'Hills',client:'Hills',version:'1.13.0'}
      ]});
      await first;await second;
      assert.strictEqual(requests.length,1);
      assert.strictEqual(btn.disabled,false);
      assert.strictEqual(btn.textContent,'立即获取版本号');
      assert.strictEqual(hint.textContent,'检查完成：已更新 EPlayerX 10.0.25、Hills 1.13.0；1 个商店版本低于当前模板，已保留模板不降级：SenPlayer 6.3.5 < 模板 6.4.1；1 个已是最新',hint.textContent);
      assert.strictEqual(ex("embyVersionResultText({results:[{name:'Rex',status:'latest'},{name:'Lenna',status:'latest'}]})"),'全部已是最新');
      assert.strictEqual(ex("embyVersionResultText({results:[{name:'Lenna',status:'error'},{name:'Yamby',status:'error'}]})"),'2 个查询失败：Lenna、Yamby');
      assert(ex('__toasts').some(x=>String(x[0]).includes('已更新')),'检查完成要提示更新结果');
      assert(q('#eTpl').innerHTML.includes('10.0.25'),'刷新后模板下拉要显示新版本');
      app.api=async()=>{throw new Error('网络失败')};
      await ex('refreshEmbyVersions()');
      assert(hint.textContent.includes('检查失败')&&hint.textContent.includes('网络失败'));
      assert.strictEqual(btn.disabled,false,'失败后按钮要恢复可点');
    }finally{
      app.api=oldApi;app.toast=oldToast;
      ex('embyTemplatesPromise=null;embyVersionBusy=false');
      app.embyTemplates=oldTpl;app.embyVersionSummary=oldSummary;
    }
  });
  await test('观看保号设备预设按模板显示真机名并校验 Hills 版本',async()=>{
    assert(html.includes('id="eDevicePick"')&&html.includes('id="eTplBehavior"')&&html.includes('id="eDeviceHint"'),'身份模板下面要有只读说明和设备预设');
    assert(html.includes('function renderEmbyDevicePicker(')&&html.includes('function applyEmbyDevice('),'缺少设备预设渲染和写入函数');
    assert(html.includes('const deviceError=embyDeviceError(tpl,device,ua)')&&html.includes('body.device=device'),'保存模板账号时也要提交 device 并做前端校验');
    ex("embyTemplates=[{key:'hills',name:'Hills',client:'Hills',version:'1.11.0',device:'PD2608',ua:'Hills/1.11.0 (android; 17)',device_form:'PD',behavior:'三件套带 auth query',device_options:[{name:'vivo X500 Pro',code:'PD2608',android:'17'},{name:'iQOO 10',code:'PD2217',android:'15'}]},{key:'rex',name:'Rex',client:'Rex',version:'1.2',device:'iPhone17,2',ua:'Rex-Standard/1.2',device_form:'iPhoneXX,X',behavior:'无 query',device_options:[{name:'iPhone 16 Pro Max',code:'iPhone17,2'},{name:'iPhone 18 Pro Max',code:'iPhone19,7'}]}]");
    ex("renderEmbyDevicePicker('hills','PD2217',true)");
    assert(q('#eDevicePick').innerHTML.includes('vivo X500 Pro')&&q('#eDevicePick').innerHTML.includes('PD2217'),'设备下拉要显示真机名和代号');
    assert.strictEqual(q('#eDevicePick').value,'PD2217','编辑旧账号时要选中当前设备');
    q('#eTpl').value='hills';q('#eDevice').value='PD2217';q('#eUa').value='Hills/1.11.0 (android; 17)';
    ex("applyEmbyDevice('PD2217')");
    assert.strictEqual(q('#eUa').value,'Hills/1.11.0 (android; 15)','选 iQOO 10 要自动把 Hills UA 改成 Android 15');
    assert(ex("embyDeviceError(embyTemplates[0],'PD2608','Hills/1.11.0 (android; 16)')").includes('不能降级'),'X500 写 16 前端要拦');
    assert(ex("embyDeviceError(embyTemplates[0],'PD2217','Hills/1.11.0 (android; 16)')").includes('iQOO 10'),'iQOO 10 写 16 前端要拦');
    assert.strictEqual(ex("embyDeviceError(embyTemplates[0],'PD2608','Hills/1.11.0 (android; 17)')"),'','X500 17 应通过');
    assert(ex("embyDeviceError(embyTemplates[1],'iPhone','Rex-Standard/1.2')").includes('iPhoneXX,X'),'Rex 通用 iPhone 前端要拦');
    assert.strictEqual(ex("embyDeviceError(embyTemplates[1],'iPhone17,2','Rex-Standard/1.2')"),'','Rex 具体机型应通过');
  });
  await test('观看保号任务状态已启用时直接显示下次排期',async()=>{
    assert(html.includes("if(!a.enabled)return ['off','未启用']"),'未启用才显示状态文字');
    assert(html.includes("const next=a.next_run_at?`下次 ${embyFmt(a.next_run_at)}`:'待首次执行'"),'已启用要生成下次排期文案');
    assert(!html.includes("'已启用 · 下次 '"),'状态里不能再出现已启用前缀');
  });
  await test('观看保号任务编辑支持设置图标',async()=>{
    assert(html.includes('id="eIconUrl"')&&html.includes('id="eIconPreview"'),'观看保号表单要有图标 URL 和预览');
    assert(html.includes('function renderEmbyIconPreview()')&&html.includes('function openEmbyIconPicker()'),'要能预览和打开图标库');
    assert(html.includes("icon_url:$('#eIconUrl').value.trim()"),'保存账号时要带 icon_url');
    assert(html.includes("if(body.icon_url&&!safeHttpUrl(body.icon_url))"),'前端也要拦截非 HTTP(S) 图标');
    assert(html.includes('data-emby-task-icon'),'账号卡要挂图标占位');
    assert(html.includes('holder.appendChild(makeTaskIcon(a.name,a.icon_url))'),'账号卡要渲染任务图标');
  });
  await test('保活中心排期按由近到远排列',async()=>{
  await test('保活中心立即执行复用自定义确认框并支持取消与排队',async()=>{
    assert(html.includes('data-ka-run="${a.id}"'),'保活中心排期卡要有立即执行按钮');
    assert(html.includes('class="ka-fold-head ka-sched-head"'),'排期卡头部要单独布局');
    assert(html.includes('data-ka-sched-icon="${a.id}"'),'排期卡左侧要挂账号图标占位');
    assert(html.includes('class="ka-sched-next"')&&html.includes('class="ka-sched-arrow"'),'下次排期要左移，展开三角要独占一列');
    assert(html.indexOf('class="s ka-sched-rel"')<html.indexOf('class="ka-sched-next"'),'下次排期要排在约 xxx 天后下面');
    assert(html.includes('.ka-sched-head .ka-now-btn{padding:6px 12px;font-size:11px;min-height:32px;border-radius:9px;margin-left:4px}'),'立即执行按钮要放大并左移');
    assert(html.includes('.ka-sched-arrow{flex:0 0 26px;align-self:stretch;display:flex;align-items:center;justify-content:center;margin-left:2px}'),'展开三角要居中独占');
    assert(html.includes('.ka-sched-head .task-icon{width:32px;height:32px}'),'排期卡图标要略微放大');
    assert(html.includes("holder.appendChild(makeTaskIcon(a.name,a.icon_url))"),'排期卡要渲染账号图标');
    assert(html.includes('if(schedSig!==kaSchedRenderSig)')&&html.includes('data-ka-sched-rel="${a.id}"'),'2 秒轮询要按签名跳过重绘，只原地更新相对时间');
    assert(html.includes('function requestEmbyImmediate(id,btn)'),'缺少立即执行交互函数');
    const code=slice('async function requestEmbyImmediate(id,btn){','async function kaLastItem(accountId){');
    assert(!/\bconfirm\(/.test(code),'立即执行不能使用原生 confirm');
    assert(code.includes("title:'当前已有任务在执行'"),'并发已满时要用自定义确认文案');
    assert(code.includes('pcConfirm('),'并发已满时要复用 pcConfirm 弹窗');
    const oldApi=app.api,oldRefresh=app.refreshKaCenter,oldToast=app.toast;
    try{
      ex("refreshKaCenter=async()=>{};embyAccounts=[{id:3,name:'账号C'}];__toasts=[];toast=(...a)=>__toasts.push(a)");
      const requests=[];app.api=async(p,o)=>{requests.push([p,JSON.parse(o.body||'{}')]);return requests.length===1?{state:'needs_confirm',running:1,concurrency:1}:{state:'queued',job_id:9}};
      pcBox.v=false;
      await ex('requestEmbyImmediate(3,null)');
      assert.strictEqual(requests.length,1,'取消确认后不能发第二次请求');
      assert.deepStrictEqual(requests[0],['/api/emby/accounts/3/immediate',{}]);
      assert(fullCalls.some(c=>c[0]==='pcConfirm'&&c[1]==='当前已有任务在执行'),'要弹自定义确认框');
      pcBox.v=true;requests.length=0;
      await ex('requestEmbyImmediate(3,null)');
      assert.strictEqual(requests.length,2,'确认后要提交 confirm=true');
      assert.deepStrictEqual(requests[1],['/api/emby/accounts/3/immediate',{confirm:true}]);
      assert(ex('__toasts').some(x=>String(x[0]).includes('当前任务结束后立即执行')),'确认后要提示已进入等待队列');
    }finally{app.api=oldApi;app.refreshKaCenter=oldRefresh;app.toast=oldToast}
  });
    assert(html.includes('function kaScheduleOrder(a,b)'),'排期排序要收口成独立函数');
    assert.strictEqual((html.match(/\.sort\(kaScheduleOrder\)/g)||[]).length,2,'刷新和渲染两处都要按同一顺序');
    assert(ex("kaScheduleOrder({id:2,next_run_at:'2000'},{id:1,next_run_at:'1000'})")>0,'后面的时间必须排在更远的位置');
    assert(ex("kaScheduleOrder({id:2,next_run_at:1000},{id:1,next_run_at:2000})")<0,'更近的时间必须排在前面');
  });
  await test('保活中心探测推流走只读接口并防重复',async()=>{
    const oldApi=app.api,oldRender=app.renderKaLists,oldToast=app.toast;
    try{
      ex("kaProbeBusy=new Set();kaProbeResults={};__toasts=[];toast=(...a)=>__toasts.push(a);renderKaLists=()=>{}");
      const requests=[];let finish;
      app.api=(p,o)=>{requests.push([p,JSON.parse((o&&o.body)||'{}')]);return new Promise(r=>{finish=r})};
      const first=ex('probeKaStream(5)'),second=ex('probeKaStream(5)');
      assert.strictEqual(requests.length,1,'同一账号探测中重复点击不得再发请求');
      assert.deepStrictEqual(requests[0],['/api/emby/accounts/5/probe-stream',{}]);
      finish({ok:true,server_domain:'emby.example.com',push_domains:['push.example.com'],independent:true});
      await first;await second;
      assert.strictEqual(ex('kaProbeBusy.has("5")'),false,'完成后要恢复按钮状态');
      const okHtml=ex('kaProbeHtml(5)');
      assert(okHtml.includes('push.example.com')&&okHtml.includes('emby.example.com'),'成功结果要显示推流域名和服务器域名');
      app.api=async()=>{throw new Error('该账号已有保号任务在排队或执行')};
      await ex('probeKaStream(5)');
      const failHtml=ex('kaProbeHtml(5)');
      assert(failHtml.includes('推流探测失败')&&failHtml.includes('不计入保号排期'),'失败结果要显示原因并说明不影响排期');
    }finally{app.api=oldApi;app.renderKaLists=oldRender;app.toast=oldToast}
  });
  await test('长任务提交后台 job 并轮询到完成结果',async()=>{
    ex("selectedAccount='bg-job';accountEpoch++");
    const calls=[];app.api=async(p,o)=>{calls.push([p,o]);if(p==='/api/demo-long')return {ok:true,queued:true,job_id:'job-1'};if(p==='/api/jobs/job-1')return {ok:true,job:{status:'done',result:{ok:true,value:9}}};throw new Error('unexpected '+p)};
    app.pageIsHidden=()=>false;
    const data=await ex("runBackground('/api/demo-long',{x:1})");
    assert.strictEqual(data.value,9);
    assert.strictEqual(calls[0][0],'/api/demo-long');assert.strictEqual(calls[0][1]._background,true);assert.strictEqual(calls[0][1].body,'{"x":1}');
    assert.strictEqual(calls[1][0],'/api/jobs/job-1');
    assert(js.includes("runBackground('/api/ai/persona-preview'")&&js.includes("runBackground('/api/ai/persona-correction'"),'人格调音台要走后台');
    assert(js.includes("runBackground('/api/autos/'+id+'/test'")&&js.includes("runBackground('/api/web-signins/'+id+'/run'"),'任务测试和网页签到要走后台');
    assert(js.includes("runBackground('/api/ai/bulk-apply'")&&js.includes("runBackground('/api/ai/flock/skill/'+action")&&js.includes("runBackground('/api/ai/flock/study/layers'"),'批量应用、提炼和分层要走后台');
  });
  await test('原生选择框全部接入自绘智能选择器',async()=>{
    const selects=(html.match(/<select\b/g)||[]).length;
    assert.strictEqual(selects,68,'页面原生 select 应包含消息草稿、统一执行规则、MiniApp、网页签到环境预设、任务出口 IP、观看保号协议、版本号来源与时长累计方式，共 68 个');
    assert(html.includes('<style id="cs-select-styles">'),'缺少自绘选择器样式');
    assert(html.includes('.cs-native{position:absolute!important'),'原生 select 必须视觉隐藏但保留表单值');
    assert(html.includes('var FORCE_SHEET=new Set(['),'动态数据类 select 必须强制走底部面板');
    assert(html.includes('function canSegment(select)'),'缺少短枚举分段判定');
    assert(html.includes("var labels=options.map(function(option){return option.label})"),'分段判定必须基于真实 option 文案');
    assert(html.includes('function openSheet(select,trigger)'),'缺少底部选择面板');
    assert(html.includes('sheetSearchWrap.hidden=!searchable'),'长列表必须按选项数量显示搜索');
    assert(html.includes("select.dispatchEvent(new Event('input'"),'选择后必须派发 input');
    assert(html.includes("select.dispatchEvent(new Event('change'"),'选择后必须派发 change');
    assert(html.includes('new MutationObserver(function(){syncSelect(select)})'),'动态 options 必须同步自绘控件');
    assert(html.includes('.cs-sheet-search input{width:100%;min-height:43px;border:0!important'),'搜索框不能被全局 input 边框撑成双层');
    assert(html.includes('document.addEventListener(\'reset\''),'表单 reset 后要恢复自绘控件显示');
    assert(html.includes('<option value="0">不限制时间段</option><option value="1">只在时间段内</option>'),'保活时间范围两个选项文案必须等长，避免窄列换行不均');
    for(const snippet of [
      '<option value="all">全部通知</option><option value="fail">仅失败时</option><option value="off">都不通知</option>',
      '<option value="all">全部</option><option value="pinned">已固定</option><option value="unpinned">未固定</option>',
      '<option value="any">任何人</option><option value="bot">仅Bot</option><option value="user">仅用户</option>',
      '<option value="60">分钟</option><option value="3600">小时</option><option value="86400">天数</option>'
    ])assert(html.includes(snippet),'分段选项文案长度必须统一');
    assert(html.includes("'aiProviderModelList','aiProviderProfile'"),'客户端伪装选项应走底部面板，避免四个不等长分段');
  });
  await test('自绘选择器修复顶栏皮肤、面板方角与自动弹原生菜单',async()=>{
    assert(!html.includes('<header class="cs-sheet-head">'),'面板头不能使用 header 标签，否则会继承全局深色矩形底');
    assert(html.includes('<div class="cs-sheet-head">'),'面板头应改为普通 div');
    assert(/\.cs-sheet\{[^}]*overflow:hidden/.test(html),'底部面板必须裁切圆角内的背景');
    assert(html.includes('#accountTop+.cs-control.cs-header .cs-trigger{'),'顶栏自绘触发器必须单独定义基础皮肤');
    assert(html.includes('html[data-component="focus"] #accountTop+.cs-control.cs-header .cs-trigger'),'专注组件皮肤必须覆盖顶栏自绘触发器');
    assert(html.includes('html[data-component="sketch"] #accountTop+.cs-control.cs-header .cs-trigger'),'手绘组件皮肤必须覆盖顶栏自绘触发器');
    assert(!html.includes("$('#pTarget').focus()"),'打开诗词签到时不能聚焦原生 select，iOS 会自动弹系统菜单');
    assert(!html.includes("$('#gdGroup').focus()"),'打开防群验证时不能聚焦原生 select，iOS 会自动弹系统菜单');
  });
  await test('顶栏长账号名先收缩省略，搜索按钮不被顶出',async()=>{
    assert(/header>\.logo\{flex:0 0 auto;min-width:0;overflow:hidden\}/.test(html),'顶栏 Logo 不能挤占右侧操作区');
    assert(/#accountTop\+\.cs-control\.cs-header\{[^}]*flex:0 1 auto[^}]*min-width:48px/.test(html),'账号选择器必须可收缩并保留最小可点宽度');
    assert(/#accountTop\+\.cs-control\.cs-header \.cs-value\{[^}]*text-overflow:ellipsis/.test(html),'长账号名必须省略而不是撑宽顶栏');
    assert(/#hdrSet #btnFeatureSearch\{flex:0 0 auto\}/.test(html),'搜索按钮必须固定宽度，不能被账号名顶出屏幕');
  });
  await test('手机端按钮组统一网格与任务更多菜单',async()=>{
    assert(html.includes('<style id="button-layout-unified">'),'缺少统一按钮布局样式');
    const css=html.slice(html.indexOf('<style id="button-layout-unified">'),html.indexOf('</style>',html.indexOf('<style id="button-layout-unified">')));
    assert(css.includes('.ui-actions{display:grid!important'),'动作组必须是两列网格');
    assert(css.includes('.ui-actions>button:only-child'),'单按钮必须占满整行');
    assert(css.includes('.ui-actions>button:last-child:nth-child(odd)'),'奇数组末项必须占满整行');
    assert(css.includes('.ui-task-actions'),'任务卡底栏必须有固定四列');
    assert(css.includes('.auto-more-pop'),'更多菜单必须有独立浮层样式');
    assert(html.includes('class="flex ui-actions ui-single"'),'签到主按钮与重跑按钮必须同组');
    assert(html.includes('class="flex ui-actions ui-split"'),'保号主按钮与保活中心必须按 2:1 同排');
    assert(html.includes('class="rules-head-actions ui-head-actions"'),'规则页标题按钮必须统一走标题动作区');
    assert(js.includes("class=\"auto-actions ui-task-actions\""),'任务卡底栏必须固定试运行/停用/编辑/更多');
    assert(js.includes('<details class="auto-more"><summary aria-label="更多操作">更多</summary>'),'任务卡必须提供更多菜单');
    assert(js.includes('const moreActions=['),'回退/测试/复制/导出/删除必须收进更多');
    assert(html.includes('id="button-layout-unified-js"'),'缺少按钮组归一化脚本');
  });
  await test('自动页状态区圆点、时间与占位对齐',async()=>{
    assert(js.includes('function mAutoHubStatus'),'自动页状态需要独立渲染圆点和文字');
    assert(js.includes("return d.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false})"),'观看保号要显示真实下一次时间');
    assert(!js.includes("return info.count+' 个'"),'自动页状态不能继续拼数量');
    assert(js.includes("st.time?' is-time'"),'观看保号时间需要额外间距标记');
    assert(js.includes("st.dot?'':' no-dot'"),'测能力/AI助手需要保留无圆点占位');
    assert(html.includes('#mAutoHub .mset-state{'),'状态区必须有固定宽度样式');
    assert(html.includes('width:calc(3.3em + 10px)'),'状态区宽度要容纳圆点和 01:00');
    assert(html.includes('font-variant-numeric:tabular-nums'),'时间必须使用等宽数字');
    assert(html.includes('#mAutoHub .mset-state.is-time .mset-state-text{padding-left:.3em}'),'时间与圆点要多留 0.3em');
    assert(html.includes('#mAutoHub .mset-state.off .mset-dot'),'已关闭必须使用暗灰圆点');
  });
  await test('全局功能搜索：顶栏入口与设置页退出迁移',async()=>{
    assert(html.includes('class="pill" id="btnFeatureSearch" type="button" onclick="openFeatureSearch()"'),'顶栏必须是搜索入口');
    assert(html.includes('id="btnPanelOut" onclick="btnPanelOut()"'),'退出面板必须保留原函数绑定');
    assert(html.indexOf('id="btnPanelOut"')>html.indexOf('id="tab-settings"'),'退出面板必须移到设置页内部');
    assert(html.indexOf('id="panelExitCard"')>html.indexOf('id="tab-settings"'),'设置页底部必须有退出卡片');
    assert(html.includes('class="card fold" id="panelExitCard"'),'退出面板默认折叠');
    assert(html.includes('<span class="lbl">退出此面板</span>')&&html.includes('type="button">退出此面板</button>'),'退出卡片标题和按钮文案要显示“退出此面板”');
    assert(html.includes('<script src="/static/feature-search-config.js"></script>'),'缺少功能清单配置文件');
    assert(html.includes('<script src="/static/feature-search.js"></script>'),'缺少搜索界面脚本');
    assert(html.includes('日夜切换、账号、搜索成套更换'),'组件说明必须同步顶栏搜索入口');
    assert(html.includes("desc:'组件决定日夜、账号、搜索三件套的皮肤"),'组件引导必须同步顶栏搜索入口');
    assert(!html.includes('<span><i></i>退出</span>'),'组件卡片不得残留退出标签');
  });
  await test('全局功能搜索：全屏层、iOS 字号与三套组件皮肤',async()=>{
    assert(html.includes('.fs-layer{position:fixed;inset:0;z-index:12400'),'搜索层必须全屏覆盖');
    assert(html.includes('#featureSearchInput{')&&html.includes('font-size:16px'),'搜索框字号不能小于 16px');
    assert(html.includes('#featureSearchInput{flex:1;min-width:0;width:100%;height:42px'),'移动端输入框必须可收缩');
    assert(html.includes('.fs-layer.on{opacity:1;visibility:visible'),'搜索层必须有打开态');
    assert(html.includes('html.fs-open,html.fs-open body{overflow:hidden}'),'打开搜索层必须锁背景滚动');
    assert(html.includes('html[data-component="focus"] .fs-field'),'专注组件必须适配搜索框');
    assert(html.includes('html[data-component="sketch"] .fs-field'),'手绘组件必须适配搜索框');
    assert(html.includes('@keyframes fsHit')&&featureSearchJs.includes('var HIT_MS = 1500'),'定位高亮必须为 1.5 秒');
    assert(html.includes('.fs-item.sel')&&html.includes('.fs-lock'),'结果必须支持键盘选中与锁定标记');
  });
  await test('全局功能搜索：清单集中维护且覆盖关键功能',async()=>{
    const sandbox={window:{},console};
    vm.runInNewContext(featureConfigJs,sandbox,{timeout:1000});
    const items=sandbox.window.FEATURE_SEARCH_ITEMS;
    assert(Array.isArray(items)&&items.length>=80,'功能清单至少覆盖 80 项');
    assert(new Set(items.map(x=>x.key)).size===items.length,'功能 key 必须唯一');
    assert(items.every(x=>x.name&&x.path&&x.tab&&x.target&&x.icon&&Array.isArray(x.aliases)&&x.aliases.length),'每项必须有名称、路径、页面、目标、图标和别名');
    assert(items.some(x=>x.name==='定时签到'&&x.aliases.includes('打卡')&&x.py.includes('qd')),'签到必须支持打卡和拼音 qd');
    assert(items.some(x=>x.name==='观看保号'&&x.aliases.includes('Emby'.toLowerCase())&&x.py.includes('bh')),'观看保号必须支持 Emby 和拼音 bh');
    assert(items.some(x=>x.name==='MiniApp AI 操控'&&x.aliases.includes('turnstile')&&x.open==='openCfForm'),'MiniApp AI 操控必须登记并能打开表单');
    assert(items.some(x=>x.name==='CF 验证环境'&&x.aliases.includes('swap')&&x.aliases.includes('虚拟内存')),'CF 环境必须支持 swap / 虚拟内存');
    assert(items.some(x=>x.name==='保活中心'&&x.path.join(' › ')==='自动 › 观看保号 › 保活中心'),'保活中心路径必须为面包屑格式');
    assert(items.some(x=>x.name==='服务器管理'&&x.locked===true),'服务器管理必须标记为需解锁');
    assert(items.some(x=>x.name==='服务器终端'&&x.lockTarget==='serverLocked'),'服务器子页锁定后必须回落到解锁卡片');
    assert(items.some(x=>x.key==='settings-chat-archive'&&x.name==='聊天归档'&&x.target==='archiveRetentionBlock'&&x.open==='setLearnPane'&&x.openArg==='people'),'聊天归档子栏目必须能搜索并定位到 AI 学习拓展画像页');
    assert(items.some(x=>x.key==='settings-mimic'&&x.name==='说话风格蒸馏'&&x.target==='ownerMimicBlock'&&x.openArg==='people'),'说话风格蒸馏子栏目必须能搜索并定位');
    assert(items.some(x=>x.key==='settings-owner-persona'&&x.name==='号主自画像'&&x.target==='ownerPersonaBlock'&&x.openArg==='people'),'号主自画像子栏目必须能搜索并定位');
    assert(html.includes("if((wanted==='memory'||wanted==='people')&&typeof loadPeople==='function')loadPeople();"),'切换学习页签时必须刷新画像与归档数据');
    assert(html.includes('function loadOwnerLearning(c)'),'号主画像、风格蒸馏和聊天归档必须独立并发加载，互不阻塞');
    assert(html.includes('每收集到 10 条号主聊天样本自动在原有画像上增量蒸馏一次'),'面板必须说明每 10 条自动增量蒸馏');
    assert(js.includes("每收集 '+step+' 条自动增量蒸馏"),'风格状态必须显示自动增量蒸馏规则与待处理数量');
  });
  await test('全局功能搜索：实时结果、最近使用与只定位不执行',async()=>{
    assert(featureSearchJs.includes('var MAX_RECENT = 6')&&featureSearchJs.includes('RECENT_KEY'),'最近使用必须最多 6 个并持久化');
    assert(featureSearchJs.includes('function search(q)')&&featureSearchJs.includes('function score(item, q)'),'必须支持实时匹配');
    assert(featureSearchJs.includes("indexOf(' › ')")||featureSearchJs.includes(".join(' › ')"),'结果必须显示面包屑路径');
    assert(featureSearchJs.includes('ArrowDown')&&featureSearchJs.includes('ArrowUp')&&featureSearchJs.includes('Enter'),'必须支持键盘选择');
    assert(featureSearchJs.includes("input.focus({preventScroll: true})"),'打开后必须自动聚焦且不跳动');
    assert(featureSearchJs.includes('window.goTab(item.tab)'),'点击结果必须切页');
    assert(featureSearchJs.includes('openFolds(target)')&&featureSearchJs.includes('scrollIntoView'),'点击结果必须展开折叠并滚动定位');
    assert(featureSearchJs.includes("classList.add('fs-hit')")&&featureSearchJs.includes('HIT_MS'),'定位后必须高亮 1.5 秒');
    assert(featureSearchJs.includes('window.mAutoOpenCard')&&featureSearchJs.includes('window.switchAITool'),'移动端自动化和 AI 子页必须能定位');
    assert(featureSearchJs.includes("row.click()"),'移动端设置必须复用原设置详情入口');
    assert(featureSearchJs.includes('/^[A-Za-z_][\\w-]*$/'),'定位解析必须同时支持 id 与属性选择器');
    assert(featureSearchJs.includes("window[item.open](item.openArg)"),'只读弹窗/原页签必须通过原入口打开');
    assert(!featureSearchJs.includes('unlockServerConsole')&&!featureSearchJs.includes('save('),'搜索不能绕过解锁或触发保存');
  });
  await test('旧版残留清理只认固定白名单且先备份',async()=>{
    assert(html.includes('id="legacyCleanupCard"'),'系统更新页必须有旧版残留清理卡片');
    assert(js.includes("api('/api/system/legacy-files')"),'必须能预览旧版残留');
    assert(js.includes("api('/api/system/legacy-files/cleanup',{method:'POST',body:JSON.stringify({confirm:true})})"),'清理必须显式确认');
    assert(js.includes("api('/api/system/legacy-files/restore',{method:'POST'})"),'必须提供恢复上次清理');
    assert(js.includes('legacyCleanupBytes'),'必须显示候选文件大小');
    assert(js.includes('清单外文件不会动'),'确认框必须说明白名单边界');
    const cleanupPy=fs.readFileSync(path.join(__dirname,'../app/legacy_cleanup.py'),'utf8');
    assert(cleanupPy.includes('LEGACY_MODULES')&&cleanupPy.includes('KEEP_ROOT'),'后端必须有固定白名单和保留清单');
    assert(cleanupPy.includes('data/legacy-cleanup'),'清理必须移入备份目录而不是直接删除');
    assert(!cleanupPy.includes('base.rglob')&&!cleanupPy.includes('glob(**)'),'清理不能扫描任意目录');
  });
  await test('BOT签到周期跳过支持单任务与统一时间并仅作用于BOT签到',async()=>{
    assert(html.includes('id="sSkipEnabled"')&&html.includes('id="signinGlobalSkipEnabled"'));
    ex("signinGlobalDirty=false;acceptSigninGlobalSettings({signin_global_enabled:'1',signin_global_start:'00:05',signin_global_end:'00:41',signin_global_skip_enabled:'1',signin_global_skip_min_days:'7',signin_global_skip_max_days:'11'})");
    assert(q('#signinGlobalSkipEnabled').checked);assert.strictEqual(q('#signinGlobalSkipMin').value,'7');assert.strictEqual(q('#signinGlobalSkipMax').value,'11');
    assert(q('#signinGlobalSummary').textContent.includes('连签 7–11 天后跳 1 天'));
    let saved;app.api=async(p,o)=>{if(p==='/api/settings'&&o?.method==='POST')saved=JSON.parse(o.body);return {ok:true}};app.loadAutos=async()=>{};
    ex('signinGlobalBusy=false');q('#signinGlobalSkipEnabled').checked=false;await ex('saveSigninGlobal()');assert.strictEqual(saved.signin_global_skip_enabled,'0');assert.strictEqual(saved.signin_global_skip_min_days,'7');assert.strictEqual(saved.signin_global_skip_max_days,'11');
    let posted=0;app.api=async()=>{posted++;return {ok:true}};q('#signinGlobalSkipEnabled').checked=true;q('#signinGlobalSkipMin').value='12';q('#signinGlobalSkipMax').value='7';ex('signinGlobalBusy=false');await ex('saveSigninGlobal()');assert.strictEqual(posted,0);assert(q('#toast').textContent.includes('最小天数不能大于最大天数'));
    ex("signinGlobal={enabled:false,start:'00:05',end:'00:41',secondEnabled:false,secondStart:'12:00',secondEnd:'12:30',mode:'all',skipEnabled:false,skipMin:7,skipMax:11};cancelAutoEdit('signin')");
    q('#sName').value='周期跳过';q('#sTarget').value='@dummy_bot';q('#sCmd').value='/sign';q('#sSkipEnabled').checked=true;q('#sSkipMin').value='7';q('#sSkipMax').value='11';ex('syncSigninSkipFields()');assert(q('#sSkipHint').textContent.includes('第 8–12 天'));
    let body;app.api=async(_p,o)=>{body=JSON.parse(o.body);return {ok:true,id:99}};app.loadAutos=async()=>{};await ex("saveAuto('signin')");assert.strictEqual(body.signin_skip_enabled,1);assert.strictEqual(body.signin_skip_min_days,7);assert.strictEqual(body.signin_skip_max_days,11);
    ex("cancelAutoEdit('signin');autos=[{id:77,type:'signin',name:'x',target:'@x',command:'/x',win_start:'08:00',win_end:'12:00',signin_skip_enabled:1,signin_skip_min_days:5,signin_skip_max_days:9,enabled:0}];editAutoItem(77)");assert(q('#sSkipEnabled').checked);assert.strictEqual(q('#sSkipMin').value,'5');assert.strictEqual(q('#sSkipMax').value,'9');
    assert(ex("autoWindow({type:'signin',win_start:'08:00',win_end:'12:00',effective_skip_enabled:true,effective_skip_min_days:7,effective_skip_max_days:11,skip_next_day:'2026-11-08'})").includes('周期跳过：连签 7–11 天后跳 1 天（下次 2026-11-08）'));
    assert(ex("autoWindow({type:'signin',win_start:'08:00',win_end:'12:00',effective_skip_enabled:true,skip_today:true})").includes('今日周期跳过'));
    assert(!ex("autoWindow({type:'signin_poem',win_start:'08:00',win_end:'12:00',effective_skip_enabled:true})").includes('周期跳过'));
    ex("cancelAutoEdit('signin')");
  });
  const declared=(fs.readFileSync(__filename,'utf8').match(/^\s*await test\(/gm)||[]).length;
  if(failures.length)throw new Error('前端回归失败 '+failures.length+' 项：'+failures.map(([n])=>n).join('；'));
  if(count!==declared)throw new Error('前端回归只执行了 '+count+' 项，文件里共 '+declared+' 项，有用例被静默跳过');
  console.log(`前端回归 ${count} 项全部通过`);
})().catch(e=>{console.error(e);process.exitCode=1});
