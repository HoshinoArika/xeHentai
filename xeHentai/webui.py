"""Small same-origin RPC client included in the source package and wheel."""

PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>xeHentai</title>
<style>
*{box-sizing:border-box}body{font:16px/1.55 system-ui,sans-serif;color:#18313a;background:#f4f7f8;margin:auto;padding:5vh 5vw;max-width:960px}
h1{letter-spacing:-.04em;margin:0}form,article{display:flex;flex-wrap:wrap;gap:.65rem;align-items:center;background:white;border:1px solid #dbe4e6;border-radius:.7rem;padding:1rem;margin:1rem 0}
input,button{font:inherit;padding:.48rem .8rem;border:1px solid #bbcdd2;border-radius:.45rem;min-width:0}
input[type=url],strong{flex:1 1 16rem;overflow-wrap:anywhere}input[type=password]{width:10rem}
button{cursor:pointer;background:#07665f;color:white;border-color:#07665f}button:hover{background:#054c49}
small{color:#415c64}#message{color:#9c331a}a{color:#07665f}label{display:grid;gap:.35rem}
</style>
<main><h1>xeHentai</h1><small id="status" role="status"></small>
<form id="connect"><input type="password" id="secret" autocomplete="off"><button id="refresh"></button></form>
<form id="add"><input type="url" id="url" required><button id="submit"></button></form>
<div id="message" role="alert"></div><section id="tasks"></section></main>
<script src="/ui/app.js"></script></html>""".encode('utf8')

SCRIPT = """'use strict';
const el = id => document.getElementById(id);
const cn = navigator.language.toLowerCase().startsWith('zh');
const t = (en, zh) => cn ? zh : en;
document.documentElement.lang = cn ? 'zh' : 'en';
el('secret').placeholder = t('RPC secret', 'RPC 密钥');
el('secret').ariaLabel = el('secret').placeholder;
el('url').ariaLabel = el('url').placeholder = t('Gallery URL', '画廊链接');
el('refresh').textContent = t('Refresh', '刷新');
el('submit').textContent = t('Add gallery', '添加画廊');
const states = {'-1':t('Failed','失败'),0:t('Paused','暂停'),1:t('Queued','等待'),
  2:t('Reading metadata','读取信息'),3:t('Scanning','扫描页面'),4:t('Checking','检查图片'),
  5:t('Checking ZIP','检查压缩包'),10:t('Downloading','下载中'),
  19:t('Archiving','打包中'),20:t('Finished','已完成')};
let busy = false, polling = true;
async function rpc(method, ...args) {
  if (el('secret').value) args.unshift('token:' + el('secret').value);
  const response = await fetch('/jsonrpc', {method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({jsonrpc:'2.0',id:1,method:'xeH.' + method,params:[args,{}]})});
  if (response.status === 403) throw Error(t('Check the RPC secret.', '请检查 RPC 密钥。'));
  const data = await response.json();
  if (data.error) throw Error(data.error.message || String(data.error.code));
  return data.result;
}
function row(task) {
  const article = document.createElement('article');
  const title = document.createElement('strong');
  title.textContent = task.title || task.gid || task.guid;
  const progress = document.createElement('span');
  progress.textContent = task.skipped ? t('Skipped (pending deletion)','待删除，已跳过') : (states[task.state] || task.state) + ' · ' + task.finished + '/' + (task.total || '?');
  article.append(title, progress);
  function action(name, method) {
    const button = document.createElement('button');
    button.textContent = name;
    button.onclick = () => run(() => rpc(method,task.guid));
    article.append(button);
  }
  if (task.state === 0 || task.state === -1) action(t('Resume','继续'),'resumeTask');
  else if (task.state > 0 && task.state < 20) action(t('Pause','暂停'),'pauseTask');
  return article;
}
async function run(action) {
  if (busy) return;
  busy = true;
  try {
    if (action) await action();
    const info = await rpc('getInfo');
    const tasks = await rpc('taskSummary');
    el('status').textContent = info.version + ' · ' + tasks.length + t(' tasks',' 个任务');
    el('tasks').replaceChildren(...tasks.map(row));
    el('message').textContent = '';
    polling = true;
  } catch (error) {
    el('message').textContent = error.message;
    polling = false;
  } finally { busy = false; }
}
el('connect').onsubmit = e => {e.preventDefault();run();};
el('add').onsubmit = e => {e.preventDefault();run(async () => {
  await rpc('addTask',el('url').value.trim());
  el('url').value = '';
});};
run();
setInterval(() => {if (polling && !document.hidden) run();}, 5000);
""".encode('utf8')
