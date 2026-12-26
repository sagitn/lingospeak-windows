'use strict';
const $ = id => document.getElementById(id);
const all = selector => [...document.querySelectorAll(selector)];
const paths = {
  grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  devices:'M15 5V3H2v15h8m-5 3h5m4-13h8v13h-8zM18 18h.1',
  phone:'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2Zm4 17h2',
  tablet:'M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2Zm6 15h2',
  calendar:'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2ZM7 3v4m10-4v4M3 10h18M8 14h1m3 0h1m3 0h.2M8 17h1m3 0h1',
  chart:'M3 3v18h18M8 16v-5m5 5V5m5 11V8',
  log:'M6 2h8l5 5v13q0 2-2 2H6q-2 0-2-2V4q0-2 2-2Zm8 0v6h5M8 12h7m-7 4h6',
  refresh:'M20 10a8 8 0 0 0-14-4L3 9m0-5v5h5m-4 5a8 8 0 0 0 14 4l3-3m0 5v-5h-5',
  globe:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM2 12h20M12 2C6 7 6 17 12 22 18 17 18 7 12 2Z',
  moon:'M21 14.5A9.5 9.5 0 0 1 9.5 3 9.5 9.5 0 1 0 21 14.5Z',
  sun:'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
  bolt:'M14 2 4 14h7l-1 8 10-12h-7z',
  activity:'M2 12h5l3-9 5 18 3-9h4',
  playCircle:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM10 8l6 4-6 4z',
  play:'M6 4q0-2 2-1l13 8q1.5 1 0 2L8 21q-2 1-2-1Z',
  stop:'M5 5h14v14H5z', pause:'M8 5v14m8-14v14',
  tune:'M3 6h4m4 0h10M3 12h10m4 0h4M3 18h5m4 0h9M11 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm6 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm-5 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z',
  book:'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1Zm0 0v14',
  repeat:'M3 11V9q0-4 4-4h13m-3-3 3 3-3 3M21 13v2q0 4-4 4H4m3 3-3-3 3-3',
  infinity:'M12 12C8 4 2 6 2 12s6 8 10 0 10-6 10 0-6 8-10 0Z',
  right:'m9 6 6 6-6 6', up:'m6 15 6-6 6 6', down:'m6 9 6 6 6-6',
  edit:'M14 5 19 10M3 21l5-1L21 7q1-1 0-2l-2-2q-1-1-2 0L4 16Z',
  history:'M3 12a9 9 0 1 0 2.6-6.4L3 8m0-5v5h5m4-1v5l3 2',
  plus:'M12 4v16M4 12h16', x:'M6 6l12 12M6 18 18 6',
  cast:'M2 9V5q0-2 2-2h16q2 0 2 2v13q0 2-2 2h-6M2 13a8 8 0 0 1 8 8M2 17a4 4 0 0 1 4 4M2 21h.2',
  chip:'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3m-6 14v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',
  users:'M12 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM2 20v-1a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v1m2-16a4 4 0 0 1 0 8m2 3q4 1 4 5'
};
function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('class','ico');
  svg.setAttribute('viewBox','0 0 24 24');
  svg.setAttribute('aria-hidden','true');
  const path = document.createElementNS(svg.namespaceURI,'path');
  path.setAttribute('d',paths[name]);
  svg.append(path);
  return svg;
}
function node(tag, cls, ...children) {
  const el = document.createElement(tag);
  el.className = cls;
  el.append(...children);
  return el;
}
function action(label, fn, cls='text', glyph) {
  const el = node('button', cls, label);
  el.type = 'button';
  if (glyph) {
    el.replaceChildren(icon(glyph));
    el.title = label;
    el.setAttribute('aria-label',label);
  }
  el.onclick = fn;
  return el;
}
const empty = message => node('div','empty',message);
const format = n => n == null ? '—' : n.toLocaleString('en-US');
const plus = n => n == null ? '—' : (n > 0 ? '+' : '') + format(n);
const types = {
  reading:['读课','book','开始读课'],
  reading_farm:['高分读课','book'],
  reading_verification:['读课验证','book'],
  chapter_sync:['同步章节','book'],
  playback:['刷分','repeat'],
  playback_forever:['无限刷分','infinity','开始无限刷分']
};
function modeLabel(mode) {
  const [title, glyph] = types[mode] || [mode || '读课','book'];
  return node('span','mode-label',node('span','mode-icon '+mode,icon(glyph)),title);
}
let toastTimer;
function notify(text,error=false) {
  const toast = $('toast');
  (document.querySelector('dialog[open]') || document.body).append(toast);
  toast.className = error ? 'error' : '';
  toast.textContent = text;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.hidden = true, error ? 5800 : 3000);
}
async function api(path,body) {
  const res = await fetch('/api/'+path, body === undefined ? {cache:'no-store'} : {
    method:'POST', headers:{'Content-Type':'application/json'},body:JSON.stringify(body),keepalive:path==='preferences'
  });
  if (!res.ok) throw Error('服务请求失败 · '+res.status);
  const data = await res.json();
  if (data.ok === false && !data.results) throw Error(data.error || data.message || data.output || '操作失败');
  return data;
}
// Keep status refreshes from overwriting edits or applying an older response after a mutation.
let revision=0, writing=false, pendingPreferences=Promise.resolve(), preferenceWrites=0;
function remember(patch) {
  revision++;
  preferenceWrites++;
  pendingPreferences=pendingPreferences.then(()=>api('preferences',patch)).catch(err=>{
    notify('设置未保存：'+err.message,true);
  }).finally(()=>{
    preferenceWrites--;
    if (!preferenceWrites) loadStatus();
  });
}
async function change(fn) {
  if (writing) return;
  writing=true;
  revision++;
  document.body.setAttribute('aria-busy','true');
  try { await fn() }
  catch (err) { queueKey=''; notify(err.message,true) }
  finally {
    writing=false;
    document.body.removeAttribute('aria-busy');
    await loadStatus();
  }
}
function openDialog(id) {
  const dlg=$(id);
  if (!dlg.open) dlg.showModal();
}
all('[data-i]').forEach(el=>el.prepend(icon(el.dataset.i)));
all('[data-close]').forEach(el=>el.onclick=()=>el.closest('dialog').close());
all('[data-open]').forEach(el=>el.onclick=()=>openDialog(el.dataset.open));
all('dialog').forEach(dlg=>{
  dlg.onclose=()=>{
    if (dlg.contains($('toast'))) $('toast').hidden=true;
  };
});
// Clear a value for replacement, but keep it if the field is left empty.
all('input:not([type=checkbox]):not([type=time])').forEach(el=>{
  el.onfocus=()=>{ el.dataset.old=el.value; el.value='' };
  el.onblur=()=>{ if (!el.value && !el.validity.badInput) el.value=el.dataset.old || '' };
});
function themeIcon() {
  const dark=document.documentElement.dataset.theme==='dark';
  document.querySelector('meta[name="theme-color"]').content=dark?'#000000':'#ffffff';
  $('theme').replaceChildren(icon(dark?'sun':'moon'));
  $('theme').title=dark?'切换至浅色':'切换至深色';
}
function applyTheme(theme) {
  document.documentElement.dataset.theme=theme;
  try { localStorage.setItem('lingo_theme',theme) } catch {}
  themeIcon();
}
$('theme').onclick=()=>{
  const theme=document.documentElement.dataset.theme==='dark'?'light':'dark';
  applyTheme(theme);
  remember({theme});
};
themeIcon();

let page='home', statusData=null, groups=[], mode='reading', chosen=null, report=null;
let multiple=null;
const forever=()=>mode==='playback_forever';
const byAddress=serial=>groups.find(g=>g.links.some(d=>d.serial===serial));
const displayName=serial=>byAddress(serial)?.name || statusData?.remarks?.[serial] ||
  statusData?.device_names?.[serial]?.label || serial || '未选定';
function devicesFor(s) {
  const grouped=new Map();
  for (const device of s.devices) {
    const id=device.identity || device.serial;
    if (!grouped.has(id)) grouped.set(id,[]);
    grouped.get(id).push(device);
  }
  return Array.from(grouped,([id,links])=>{
    const connected=links.filter(d=>(s.adb_pending?d.last_state:d.state)==='device');
    const best=connected.find(d=>d.serial===s.device) || connected.find(d=>d.usb) || connected[0] || links[0];
    const name=links.map(d=>s.remarks[d.serial]).find(Boolean) || s.device_names?.[best.serial]?.label || best.model || best.serial;
    const tablet=/平板|tablet|SM[- ]?[TX]\d|OPD\d/i.test(name+' '+best.model);
    return {id,links,name,online:!s.adb_pending && connected.length>0,recent:s.adb_pending && connected.length>0,
      serial:best.serial,usb:best.usb,model:best.model,glyph:tablet?'tablet':'phone'};
  });
}
function selected(g) {
  return multiple?.includes(g.id) || g.links.some(d=>multiple?.includes(d.serial));
}
function targets() {
  return groups.filter(g=>g.online && (forever()?selected(g):g.id===chosen));
}
function selectDevice(g) {
  if (forever()) {
    const set=new Set((multiple || []).map(id=>byAddress(id)?.id || id));
    if (set.has(g.id)) set.delete(g.id); else set.add(g.id);
    multiple=[...set];
    rememberDevices();
  } else {
    chosen=g.id;
    remember({device:g.serial});
  }
  syncSelection();
}
function rememberDevices() {
  remember({multiple:multiple.map(id=>groups.find(g=>g.id===id)?.serial || 'hw:'+id)});
}
const targetInput=$('targetxp');
function targetControls() {
  $('clearTarget').hidden=!forever() || !(targetInput.value || targetInput.validity.badInput);
}
let targetEdited=false;
targetInput.addEventListener('input',()=>{
  targetEdited=true;
  targetControls();
});
targetInput.addEventListener('blur',targetControls);
function saveTarget() {
  if (!targetEdited || !targetInput.value || !targetInput.reportValidity()) return;
  targetEdited=false;
  remember({target_xp:targetInput.valueAsNumber});
}
targetInput.onchange=saveTarget;
window.addEventListener('pagehide',saveTarget);
$('clearTarget').onclick=()=>{
  targetEdited=false;
  targetInput.value='';
  delete targetInput.dataset.old;
  remember({target_xp:null});
  targetControls();
  notify('已取消经验上限');
};
function syncSelection() {
  const picked=targets();
  all('#picks .pick').forEach(el=>{
    const group=groups.find(g=>g.id===el.dataset.id);
    el.setAttribute('aria-pressed',!!group && (forever()?selected(group):group.id===chosen));
  });
  $('selectAll').disabled=!!statusData?.adb_pending;
  $('selectAll').textContent=picked.length && picked.length===groups.filter(g=>g.online).length?'清空':'全选';
  const busy = statusData?.running && (!forever() || !statusData.tasks.length ||
    statusData.tasks.some(t=>t.mode!=='playback_forever' || picked.some(g=>g.id===t.identity || g===byAddress(t.device))));
  $('start').disabled=!statusData || statusData.adb_pending || busy || !picked.length || writing;
  const hint=$('launchHint');
  const count=groups.filter(g=>g.online).length;
  hint.textContent=busy?'所选设备或任务正在运行，请先停止对应任务。':
    count && !picked.length?'请选择执行设备。':forever()?'各账号达标即停，定时读课优先。':'';
  hint.parentElement.hidden=!hint.textContent;
  targetControls();
}
let pickKey='';
function renderPicks() {
  const online=groups.filter(g=>g.online || g.recent);
  const key=JSON.stringify([online,statusData.adb_pending]);
  if (key!==pickKey) {
    pickKey=key;
    $('picks').replaceChildren(...online.map(g=>{
      const el=action(g.name,()=>selectDevice(g),'pick');
      el.disabled=!g.online;
      el.dataset.id=g.id;
      el.title=[g.name,g.model,g.serial].join(' · ');
      el.replaceChildren(icon(g.glyph),node('span','cut',node('b','',g.name),node('small','',g.recent?'待确认':g.usb?'USB 有线':'Wi-Fi 无线')));
      return el;
    }));
    if (!online.length) $('picks').append(statusData.adb_pending?empty('正在读取设备…'):
      action('连接第一台设备',()=>showConnection(),'secondary'));
  }
  syncSelection();
}
function selectMode(next) {
  mode=next;
  all('[data-mode]').forEach(el=>el.setAttribute('aria-pressed',el.dataset.mode===mode));
  const reading=mode==='reading';
  $('configure').replaceChildren(icon('tune'),reading?'读课设置':'刷分间隔');
  $('readingOptions').hidden=!reading;
  $('target').hidden=!forever();
  $('selectAll').hidden=!forever();
  $('manage').hidden=forever();
  $('pickLabel').textContent=forever()?'选择设备 · 可多选':'选择设备';
  $('start').replaceChildren(icon('play'),types[mode][2]);
  syncSelection();
}
all('[data-mode]').forEach(el=>el.onclick=()=>{
  selectMode(el.dataset.mode);
  remember({mode});
});
$('selectAll').onclick=()=>{
  multiple=$('selectAll').textContent==='清空'?[]:groups.filter(g=>g.online).map(g=>g.id);
  rememberDevices();
  syncSelection();
};
$('configure').onclick=()=>openDialog(mode==='reading'?'reading':'speed');
$('rstchk').onchange=()=>{
  $('resetNote').hidden=!$('rstchk').checked;
  remember({reset_once:$('rstchk').checked});
};

// Timing is one atomic setting; a preset never resets the independent entry wait.
const timing=$('timing'), fields=timing.elements, keys=['play','next','entry'];
let timingDirty=false, pendingSave=Promise.resolve(true), saving=false;
function timingStyle() {
  const pair=fields.play.value+'/'+fields.next.value;
  all('[data-pair]').forEach(btn=>btn.setAttribute('aria-pressed',btn.dataset.pair===pair));
}
function showTiming(ms) {
  if (timingDirty || saving || timing.contains(document.activeElement)) return;
  for (const k of keys) fields[k].value=ms[k];
  timing.querySelector('fieldset').disabled=false;
  timingStyle();
}
timing.oninput=()=>{
  timingDirty=true;
  $('timingmsg').textContent='尚未保存';
  timingStyle();
};
function saveTiming() {
  if (!timingDirty) return pendingSave;
  if (!timing.checkValidity()) {
    openDialog('speed');
    timing.reportValidity();
    return false;
  }
  const ms=Object.fromEntries(keys.map(k=>[k,fields[k].valueAsNumber]));
  saving=true;
  timingDirty=false;
  $('timingmsg').textContent='保存中…';
  const request=pendingSave.then(async()=>{
    let success=false;
    try { success=(await api('playback_timing',ms)).ok } catch {}
    if (request===pendingSave) {
      saving=false;
      revision++;
      if (!timingDirty) {
        timingDirty=!success;
        $('timingmsg').textContent=success?'已保存，下一句生效':'保存失败，请重试';
        if (success) showTiming(ms);
        else if (!$('speed').open) openDialog('speed');
      }
    }
    return success;
  });
  pendingSave=request;
  return request;
}
timing.onsubmit=async e=>{
  e.preventDefault();
  if (await saveTiming() && !timingDirty && !saving) {
    $('speed').close();
    notify('刷分间隔已保存');
  }
};
all('[data-pair]').forEach(btn=>btn.onclick=()=>{
  [fields.play.value,fields.next.value]=btn.dataset.pair.split('/');
  timingDirty=true;
  timingStyle();
  saveTiming();
});

$('start').onclick=()=>{
  const devices=targets().map(g=>g.serial);
  if (!devices.length || (forever() && !$('targetxp').reportValidity())) return;
  const body=forever()?{mode,devices,target_xp:$('targetxp').value}:
    {mode,device:devices[0],reset:mode==='reading' && $('rstchk').checked};
  $('start').disabled=true;
  change(async()=>{
    await pendingPreferences;
    if (body.mode!=='reading' && !await saveTiming()) return;
    const result=await api('start',body);
    if (result.ok && body.reset) {
      $('rstchk').checked=false;
      $('resetNote').hidden=true;
    }
    if (result.results) {
      notify(result.results.map(x=>`${displayName(x.device)}：${x.ok?'已启动':x.error}`).join('；'),!result.ok);
    } else notify(`${displayName(result.device)} · ${types[body.mode][0]}已启动`);
    followLatest=true;
    requestedLog=null;
  });
};
function stopTask(device) {
  change(async()=>{
    const r=await api('stop',device?{device}:{});
    notify(r.message || r.output?.find(x=>/失败|错误|error/i.test(x)) || '停止指令已发送');
    loadStats();
  });
}
$('stop').onclick=()=>stopTask();
function renderLive(s) {
  $('live').hidden=!s.running;
  if (!s.running) return;
  $('stop').hidden=s.tasks.length===1 && s.pids.length===1;
  const jobs=s.tasks.length?s.tasks:[{device:s.device,mode:s.run_mode,pid:s.pids.join(', ')}];
  $('tasklist').replaceChildren(...jobs.map(t=>{
    const label=node('div','',node('b','',displayName(t.device)),node('span','line-detail',`PID ${t.pid}`));
    const row=node('div','live-row',modeLabel(t.mode),label);
    if (t.mode!=='chapter_sync') row.append(action('查看日志',()=>goLog(t.log)));
    if (s.tasks.length) row.append(action('停止此设备',()=>stopTask(t.device),'danger'));
    if (t.log && page==='home') api('log?name='+encodeURIComponent(t.log)+'&n=20').then(data=>{
      if (data.name!==t.log || !label.isConnected) return;
      const line=data.lines.filter(l=>l.startsWith('[')).at(-1);
      if (line) label.lastChild.textContent=`PID ${t.pid} · ${line.replace(/^\[.*?\]\s*(?:\p{Extended_Pictographic}\uFE0F?\s*)?/u,'')}`;
    }).catch(()=>{});
    return row;
  }));
}

// Device management: choose one transport per physical device, retain all under details.
let devicesKey='', remarkAddress='';
function showConnection(pair=false) {
  $('connectForm').hidden=pair;
  $('pairForm').hidden=!pair;
  $('chooseConnect').setAttribute('aria-pressed',!pair);
  $('choosePair').setAttribute('aria-pressed',pair);
  openDialog('connection');
}
$('add').onclick=() => showConnection();
$('chooseConnect').onclick=()=>showConnection();
$('choosePair').onclick=()=>showConnection(true);
function connect(addr) {
  if (!addr.trim()) return notify('请填写设备地址',true);
  change(async()=>{
    const result=await api('connect',{addr,remember:true});
    chosen=null;
    $('connection').close();
    notify('已选定 '+displayName(result.addr));
  });
}
function disconnect(addr) {
  if (!addr.trim()) return notify('请填写设备地址',true);
  change(async()=>{
    const result=await api('disconnect',{addr});
    $('connection').close();
    notify(result.output || '已断开连接');
  });
}
$('disconnect').onclick=()=>disconnect($('addr').value);
$('connectForm').onsubmit=e=>{ e.preventDefault(); connect($('addr').value) };
$('pairForm').onsubmit=e=>{
  e.preventDefault();
  change(async()=>{
    await api('pair',{addr:$('paddr').value,code:$('pcode').value});
    $('pcode').value='';
    showConnection();
    notify('配对成功，请填写连接地址');
  });
};
function rename(g) {
  remarkAddress=g.serial;
  $('remarkDevice').textContent=g.model || g.serial;
  $('remark').value=statusData.remarks[g.serial] || '';
  openDialog('rename');
}
function saveRemark(name) {
  change(async()=>{
    await api('remark',{addr:remarkAddress,name});
    $('rename').close();
    notify(name?'已更新设备备注':'已清除备注');
  });
}
$('clearRemark').onclick=()=>saveRemark('');
$('renameForm').onsubmit=e=>{ e.preventDefault(); saveRemark($('remark').value) };
let editingWireless=null;
function editWireless(record) {
  editingWireless=record;
  $('wirelessName').textContent=record.name;
  $('previousAddress').textContent='原地址：'+record.addr;
  const address=record.endpoint || '', split=address.lastIndexOf(':');
  $('wirelessHost').value=address.slice(0,split).replace(/^\[|\]$/g,'');
  $('wirelessPort').value=address.slice(split+1);
  openDialog('wirelessDialog');
}
function saveWireless(record,addr) {
  change(async()=>{
    const submit=$('wirelessSubmit');
    submit.disabled=true;
    submit.textContent='正在连接…';
    try {
      await api('connect',{key:record.key,previous:record.addr,addr,remember:false});
      $('wirelessDialog').close();
      notify(`${record.name} 已连接 · ${addr}`);
    } finally {
      submit.disabled=false;
      submit.textContent='连接并保存';
    }
  });
}
$('wirelessForm').onsubmit=e=>{
  e.preventDefault();
  const host=$('wirelessHost').value.trim().replace(/^\[|\]$/g,'');
  const addr=(host.includes(':')?`[${host}]`:host)+':'+$('wirelessPort').value;
  saveWireless(editingWireless,addr);
};
function wirelessAddress(record,g,s) {
  const info=node('small','',record.endpoint?'Wi-Fi · '+record.endpoint:'无线调试 · 自动发现');
  const area=node('div','wireless-address',info);
  const hint=record.failures>=3?'连续 3 次连接失败，端口可能已变更。已暂停自动重连。':
    record.paused?'已暂停自动连接':record.failures?`连接失败 ${record.failures}/3 次`:'';
  if (hint) info.append(node('span','hint',hint));
  const actions=node('div','wireless-actions',action('修改地址',()=>editWireless(record),'link'));
  if (record.endpoint && !s.adb_pending && (record.paused || !g.links.some(d=>d.serial===record.addr && d.state==='device'))) {
    actions.append(action('重新连接',()=>saveWireless(record,record.endpoint),'link'));
  }
  area.append(actions);
  return area;
}
function renderDevices(s) {
  renderCast();
  const records=s.wireless || [];
  const key=JSON.stringify([groups,s.device,s.adb_pending,records]);
  if (devicesKey===key) return;
  devicesKey=key;
  const devices=groups.slice();
  for (const r of records) {
    if (!groups.some(g=>g.id===r.identity)) devices.push({
      id:r.identity,serial:r.addr,model:'已保存的无线设备',name:r.name,online:false,links:[],glyph:'phone'
    });
  }
  $('devs').replaceChildren(...devices.map(g=>{
    const record=records.find(r=>r.identity===g.id);
    const current=g.links.some(d=>d.serial===s.device);
    const edit=action('修改备注',()=>rename(g),'icon-btn','edit');
    edit.disabled=!!s.adb_pending;
    const title=node('div','device-title',node('b','',g.name),edit,
      node('span','status '+(g.online?'good':''),s.adb_pending?'待确认':g.online?'在线':'离线'));
    const head=node('div','row',node('span','device-icon',icon(g.glyph)),
      node('div','device-label',title,node('small','',g.model || g.id)));
    if (current && (g.online || s.adb_pending)) head.append(node('span','chip active','已选定'));
    else if (!s.adb_pending && (g.online || !record)) head.append(action(g.online?'选定':'重连',()=>connect(g.serial),'secondary'));
    const item=node('div','device-row',head);
    if (record) item.append(wirelessAddress(record,g,s));
    if (!g.links.length) return item;
    const detail=node('details','',node('summary','',`连接方式 · ${g.links.length}`));
    for (const d of g.links) {
      const route=node('div','route row',node('span','',`${d.usb?'USB':'Wi-Fi'} · ${d.serial}`),
        node('span','',s.adb_pending?'待确认':d.state==='device'?'在线':d.state));
      if (!s.adb_pending) {
        if (d.state==='device' && d.serial!==s.device) route.append(action('使用此连接',()=>connect(d.serial),'link'));
        else if (d.state!=='device' && !record) route.append(action('重连',()=>connect(d.serial),'link'));
        if (!d.usb) route.append(action('断开',()=>disconnect(d.serial)));
      }
      detail.append(route);
    }
    item.append(detail);
    return item;
  }));
  if (!devices.length) $('devs').append(empty(s.adb_pending?'正在读取设备…':'未发现设备，请连接 USB 或添加无线设备。'));
}
let casting=null, castKey='', castRequest=0, gpuRequest=false;
function castDevices() {
  const devices=groups.slice();
  for (const w of casting || []) {
    if (!devices.some(g=>g.id===w.identity)) devices.push({
      id:w.identity,serial:w.serial,name:displayName(w.serial),online:false,glyph:'phone'
    });
  }
  return devices.map(g=>({...g,window:casting?.find(w=>w.identity===g.id)}));
}
function renderCast() {
  const devices=castDevices();
  const key=JSON.stringify([devices,casting]);
  if (key===castKey) return;
  castKey=key;
  const count=casting?.length || 0;
  $('scrbadge').textContent=casting ? (count?`${count} 台投屏中`:'未投屏') : '检测中';
  $('scrbadge').className='status'+(count?' good':'');
  $('cast').disabled=!casting || !devices.some(g=>g.online && !g.window);
  $('tileCast').disabled=count<2;
  $('stopCasts').disabled=!count;
  $('castList').replaceChildren(...devices.map(g=>{
    const open=!!g.window;
    const label=open?'关闭投屏':'启动投屏';
    const button=action(label,()=>runCast(open?'stop':'start',[g]),open?'secondary on':'secondary');
    button.disabled=!casting || (!open && !g.online);
    button.setAttribute('aria-label',`${label}：${g.name}`);
    const info=open ? `投屏中 · PID ${g.window.pid}` : statusData?.adb_pending?'待确认':g.online?'未投屏':'离线';
    return node('div','row cast-row',node('div','inline',icon(g.glyph),
      node('div','',node('b','',g.name),node('small',open?'good':'',info))),button);
  }));
}
async function loadCast() {
  const request=++castRequest;
  try {
    const data=await api('scrcpy');
    if (request!==castRequest) return;
    if (!Array.isArray(data.windows)) throw Error('请更新投屏服务');
    casting=data.windows;
    renderCast();
  } catch (err) {
    if (request!==castRequest) return;
    casting=null;
    renderCast();
    $('scrbadge').textContent='读取失败';
    $('scrbadge').title=err.message;
  }
}
function runCast(op,devices) {
  if (!devices.length) return;
  change(async()=>{
    castRequest++;
    const failed=[];
    for (const [i,g] of devices.entries()) {
      $('scrbadge').textContent=`${op==='start'?'正在启动':'正在关闭'} ${i+1}/${devices.length}`;
      try { await api('scrcpy/'+op,{device:g.serial,identity:g.id}) }
      catch (err) { failed.push(`${g.name}：${err.message}`) }
    }
    castKey='';
    await loadCast();
    notify(failed.join('；') || `${op==='start'?'已启动':'已关闭'} ${devices.length} 台设备投屏`,!!failed.length);
  });
}
$('cast').onclick=()=>runCast('start',castDevices().filter(g=>g.online && !g.window));
$('stopCasts').onclick=()=>runCast('stop',castDevices().filter(g=>g.window));
$('tileCast').onclick=()=>change(async()=>{
  const r=await api('scrcpy/arrange',{});
  notify(r.message);
});
async function loadGpu(force=false) {
  if (gpuRequest) return;
  gpuRequest=true;
  $('probe').disabled=true;
  $('gpubadge').textContent='检测中';
  try {
    const g=await api('gpu?refresh='+(force?1:0)), probe=g.probe || {};
    $('gpubadge').textContent=g.gpu_ok?'GPU 可用':g.error?'检测失败':'使用 CPU';
    $('gpubadge').className='status'+(g.gpu_ok?' good':'');
    $('gpuBrief').textContent=[g.gpu_ok?g.gpu_ep_name:'CPU','ONNX Runtime '+(g.ort_version || '—')].join(' · ');
    $('gpudetail').textContent=[`可用后端：${g.providers?.join(', ') || '—'}`,
      `OCR 会话：${probe.attached?.join(', ') || '—'}`,`推理：${probe.infer===true?'正常':probe.infer || '未确认'}`,probe.error,g.error].filter(Boolean).join('\n');
  } catch(err) { $('gpubadge').textContent='检测失败'; $('gpudetail').textContent=err.message }
  finally { gpuRequest=false; $('probe').disabled=false }
}
$('probe').onclick=()=>loadGpu(true);

// Both the dashboard and plan page edit the same persisted options.
function setting(selector, endpoint, label) {
  all(selector).forEach(el=>el.onchange=()=>change(async()=>{
    const on=el.checked;
    await api(endpoint,{on});
    notify(label+(on?'已开启':'已关闭'));
  }));
}
setting('#farmchk,#farmExtra','farm','高分模式');
setting('#flchk','force_landscape','强制横屏');
setting('.after','daily_playback','读课后无限刷分');
let timeDirty=false, queueKey='';
function saveSchedule(on,time) {
  change(async()=>{
    const r=await api('daily',{on,time});
    timeDirty=false;
    notify(r.daily_enabled?`每天 ${r.daily_time} 自动读课`:`定时已关闭 · ${r.daily_time}`);
  });
}
all('.daily').forEach(el=>el.onchange=()=>saveSchedule(el.checked,statusData.daily_time));
$('editTime').onclick=()=>{
  window.addEventListener('hashchange',()=>$('dlytime').focus(),{once:true});
  location.hash='schedule';
};
$('dlytime').oninput=()=>timeDirty=true;
$('dailyForm').onsubmit=e=>{ e.preventDefault(); saveSchedule(statusData.daily_enabled,$('dlytime').value) };
function saveQueue(devices) {
  if (writing) {
    queueKey='';
    renderSchedule(statusData);
    notify('正在保存设备顺序，请稍后再试',true);
    return;
  }
  change(async()=>{
    await api('daily_devices',{devices});
    notify('已更新执行顺序');
  });
}
const reasons={idle_rounds:'连续无评分',round_cap:'轮数上限',quota_full:'额度用尽',speaker_offline:'扬声器离线',
  score_pending:'等待评分超时，结果未确认',account_changed:'账号已变化',account_unconfirmed:'未能确认原账号，已保留进度',
  user_terminated:'手动终止',process_died:'进程异常终止',device_gone:'设备失联',quota_before_start:'启动时额度已用尽',not_logged_in:'企微未登录'};
function dailyResult(s,addr) {
  if (s.daily_last_fired!==s.today) return '';
  const d=s.daily_deltas[addr], r=s.daily_playback_results[addr], parts=[];
  if (s.daily_tried.includes(addr)) {
    parts.push('今日已执行');
    if (d?.xp_gained!=null) parts.push(`${plus(d.xp_gained)} XP`);
    if (d?.xp_before!=null && d?.xp_after!=null) parts.push(`${d.xp_before} → ${d.xp_after}`);
    if (d?.stop_reason) parts.push(reasons[d.stop_reason] || d.stop_reason);
  }
  if (r) {
    parts.push(r.running?'无限刷分中':`无限刷分：${r.reason || '已结束'}`);
    if (r.plays!=null) parts.push(`${r.plays} 句`);
    if (r.gained!=null) parts.push(`${plus(r.gained)} XP`);
  }
  return parts.join(' · ');
}
function renderSchedule(s) {
  const queue=s.daily_devices, enabled=s.daily_enabled, fired=s.today===s.daily_last_fired;
  $('clock').textContent=s.daily_time;
  $('nextRun').textContent=!enabled?'定时已关闭':fired?'每天 · 今日已触发':'每天 · 今日待执行';
  $('queueSummary').textContent=queue.length>1?`${queue.length} 台设备`:
    displayName(queue[0] || s.device);
  $('queueSummary').className='truncate';
  all('.daily').forEach(el=>el.checked=enabled);
  all('.after').forEach(el=>el.checked=s.daily_playback);
  if (!timeDirty && document.activeElement!==$('dlytime')) $('dlytime').value=s.daily_time;
  $('dlyinfo').textContent='上次触发：'+(s.daily_last_fired || '暂无记录');
  $('queueCount').textContent=queue.length?`${queue.length} 台`:'跟随选定设备';
  $('queueHint').textContent=queue.length?'按勾选顺序逐台读课，可用箭头调整先后。':
    `未勾选时，使用当前选定设备：${displayName(s.device)}。`;
  const key=JSON.stringify([groups,queue,fired,s.daily_tried,s.daily_deltas,s.daily_playback_results,s.adb_pending]);
  if (queueKey===key) return;
  queueKey=key;
  const ordered=[...queue];
  for (const g of groups) if (!queue.some(addr=>byAddress(addr)===g)) ordered.push(g.serial);
  $('dlydevlist').replaceChildren(...ordered.map(addr=>{
    const idx=queue.indexOf(addr), info=byAddress(addr);
    const checkbox=document.createElement('input');
    checkbox.type='checkbox';
    checkbox.checked=idx!==-1;
    checkbox.onchange=()=>saveQueue(checkbox.checked?[...queue,addr]:queue.filter(d=>d!==addr));
    const label=node('span','',node('b','',(idx===-1?'':`${idx+1}. `)+displayName(addr)),
      node('small','',[s.adb_pending?'待确认':info?.online?'在线':'离线',dailyResult(s,addr)].filter(Boolean).join(' · ')));
    const row=node('div','queue-row row',node('label','',checkbox,label));
    for (const dir of [-1,1]) {
      const target=idx+dir;
      if (idx===-1 || target<0 || target>=queue.length) continue;
      row.append(action((dir<0?'上移':'下移')+displayName(addr),()=>{
        const next=queue.slice();
        [next[idx],next[target]]=[next[target],next[idx]];
        saveQueue(next);
      },'icon-btn',dir<0?'up':'down'));
    }
    return row;
  }));
  if (!ordered.length) $('dlydevlist').append(empty('暂无可选设备'));
}

// Recent tasks and statistics come from the same observed XP ledger.
const states={active:['运行中','active'],finished:['已完成','good'],incomplete:['未完成','bad'],interrupted:['已中断','bad']};
const stateOf=r=>r.status==='incomplete' && r.reason?.includes('异常')?['异常中止','bad']:states[r.status] || ['未确认',''];
function showRun(r) {
  const stamp=v=>v?.slice(0,19).replace('T',' ') || '—';
  const data=[
    ['任务',types[r.mode]?.[0] || r.mode],['状态',stateOf(r)[0]],['设备',displayName(r.device)],
    ['账号',r.userid],['开始',stamp(r.started_at)],['结束',stamp(r.finished_at)],
    ['经验',`${format(r.baseline_xp)} → ${format(r.last_xp)}`],['已记录',`${plus(r.observed_gain)} XP`],
    ['说明',reasons[r.reason] || r.reason || (r.status==='active'?'正在运行':'无结束记录')]
  ];
  $('facts').replaceChildren(...data.flatMap(([k,v])=>[node('dt','',k),node('dd','',v)]));
  $('infoLog').onclick=()=>{ $('info').close(); goLog() };
  openDialog('info');
}
let syncingChapters='';
function chapterControls() {
  const busy=statusData?.running;
  $('syncChapters').disabled=!!syncingChapters || !statusData || statusData.adb_pending;
  $('syncChapters').lastChild.textContent=syncingChapters?'同步中…':'同步章节';
  const online=statusData?.devices.some(d=>d.serial===$('chapterDevice').value && d.state==='device');
  $('chapterSubmit').disabled=!!syncingChapters || busy || !online;
  $('chapterDevice').disabled=!!syncingChapters;
  $('chapterSubmit').textContent=syncingChapters?'同步中…':'开始同步';
}
function chapterResult(r) {
  if (!syncingChapters || syncingChapters==='starting') return;
  if (r?.run_token!==syncingChapters) r={ok:false,error:'同步状态已变化，请刷新统计查看结果。'};
  if (r.ok==null) return;
  syncingChapters='';
  if (r.ok) {
    $('chapterDialog').close();
    const label=r.full?`共 ${r.count} 章`:`仅核对了 ${r.count} 章`;
    notify(`UI ${r.userid} · ${label}，未评分 ${r.unrated} 句`);
  } else {
    $('chapterMessage').className='bad';
    $('chapterMessage').textContent=r.error;
    if (!$('chapterDialog').open) notify(r.error,true);
  }
  loadStats();
}
$('syncChapters').onclick=()=>{
  const online=groups.filter(g=>g.online);
  const select=$('chapterDevice');
  select.replaceChildren(...online.map(g=>new Option(g.name,g.serial,false,g.id===chosen)));
  $('chapterMessage').className='';
  $('chapterMessage').textContent=statusData.running?'请等当前任务结束后再同步。':
    online.length?'同步时会滚动练习列表，请暂时不要操作设备。':'请先在设备管理中连接设备。';
  chapterControls();
  openDialog('chapterDialog');
};
$('chapterForm').onsubmit=async event=>{
  event.preventDefault();
  if ($('chapterSubmit').disabled) return;
  syncingChapters='starting';
  chapterControls();
  const message=$('chapterMessage');
  message.className='';
  message.textContent='正在核对账号和章节，请稍候…';
  try {
    const r=await api('chapters/sync',{device:$('chapterDevice').value});
    syncingChapters=r.run_token;
    revision++;
  } catch (err) {
    syncingChapters='';
    message.className='bad';
    message.textContent=err.message;
    if (!$('chapterDialog').open) notify(err.message,true);
  } finally {
    chapterControls();
    await loadStatus();
  }
};
function chapterProgress(id,c,expanded) {
  if (!c) return node('div','chapter-wait',icon('book'),'章节进度待同步');
  const done=c.full_at && !c.pending.length;
  const count=c.full_at?`已完成 ${c.completed}/${c.count} 章`:`部分数据 · 已核对 ${c.count} 章`;
  const stamp=v=>v.slice(0,16).replace('T',' ');
  const when=c.full_at && c.full_at.slice(0,16)!==c.updated_at.slice(0,16)?
    `全表 ${stamp(c.full_at)} · 更新 ${stamp(c.updated_at)}`:`更新 ${stamp(c.updated_at)}`;
  const meta=node('span','chapter-meta',node('span','',`已评分 ${c.total-c.unrated}/${c.total} 句`),node('time','',when));
  const missing=done?'全部完成':`${c.full_at?'':'其中 '}${c.pending.length} 章未完成`;
  const summary=node(c.pending.length?'summary':'div','chapter-summary',
    node('span','chapter-count',icon(c.pending.length?'right':'book'),count),
    node('b',done?'good':'accent',`${missing} · 未评分 ${c.unrated} 句`),meta);
  if (!c.pending.length) return node('div','chapter-box',summary);
  const list=node('ul','chapter-list',...c.pending.map(row=>node('li','',
    node('span','',row.title),node('small','',`已评分 ${row.scored}/${row.total}`),
    node('b','',`未评分 ${row.unrated} 句`))));
  list.setAttribute('aria-label',`UI ${id} 未完成章节`);
  const box=node('details','chapter-box',summary,list);
  box.dataset.user=id;
  box.open=expanded;
  return box;
}
function renderReport() {
  if (!report) return;
  const today=report.generated_at.slice(0,10);
  const accounts=Object.entries(report.users);
  const runs=accounts.flatMap(([,u])=>u.runs).sort((a,b)=>b.started_at.localeCompare(a.started_at));
  const dailyGain=day=>accounts.reduce((n,[,u])=>n+(u.days[day]?.observed_gain || 0),0);
  $('gain').textContent=plus(dailyGain(today));
  $('gain').parentElement.toggleAttribute('data-long',$('gain').textContent.length>7);
  $('recent').replaceChildren(...runs.slice(0,5).map(r=>{
    const when=(r.started_at.startsWith(today)?'今天':r.started_at.slice(5,10))+' '+r.started_at.slice(11,16);
    const device=node('span','truncate',displayName(r.device));
    device.dataset.time=when;
    const [state,color]=stateOf(r);
    const row=action('',()=>showRun(r),'run');
    row.replaceChildren(modeLabel(r.mode),device,node('span','user',r.userid),node('time','',when),
      node('strong','',plus(r.observed_gain)+' XP'),node('span','chip '+color,state),icon('right'));
    row.title=r.reason || state;
    return row;
  }));
  if (!runs.length) $('recent').append(empty('暂无任务记录'));
  const week=Array.from({length:7},(_,i)=>{
    const date=new Date(Date.parse(today)+(i-6)*86400000).toISOString().slice(0,10);
    return {date,points:dailyGain(date)};
  });
  const max=Math.max(1,...week.map(d=>d.points));
  $('weekTotal').textContent=plus(week.reduce((sum,d)=>sum+d.points,0))+' XP';
  $('chart').replaceChildren(...week.map(d=>{
    const column=node('span','column');
    column.style.height=Math.max(3,145*d.points/max)+'px';
    return node('div','day',format(d.points),column,node('small','',d.date===today?'今天':d.date.slice(5).replace('-','/')));
  }));
  const latest=new Map();
  const observed=r=>r?.last_observed_at || r?.started_at || '';
  for (const r of runs) {
    if (r.last_xp!=null && observed(r)>observed(latest.get(r.userid))) latest.set(r.userid,r);
  }
  const activity=([id,u])=>[observed(latest.get(id)),u.chapters?.updated_at || ''].sort()[1];
  accounts.sort((a,b)=>activity(b).localeCompare(activity(a)));
  const assigned=accounts.filter(([,u])=>!u.unassigned);
  const expanded=new Set(all('#statistics details[open]').map(el=>el.dataset.user));
  const focused=document.activeElement?.closest('#statistics details')?.dataset.user;
  $('statistics').replaceChildren(...assigned.map(([id,u])=>{
    const last=latest.get(id);
    const first=node('span','',node('b','',format(u.first_xp)),node('small','','首次经验'));
    first.title=u.first_observed_at?.slice(0,19).replace('T',' ') || '未读取';
    return node('div','account',
      node('span','account-id',node('b','truncate','UI '+id),node('small','truncate',last?displayName(last.device):'未读取')),
      first,
      node('span','',node('b','',format(u.current_xp ?? last?.last_xp)),node('small','','当前经验')),
      node('span','',node('b','',plus(u.days[today]?.observed_gain || 0)),node('small','','今日新增')),
      node('span','',node('b','accent',plus(u.cumulative_change)),node('small','','累计变化')),
      chapterProgress(id,u.chapters,expanded.has(id)));
  }));
  if (focused) all('#statistics details').find(el=>el.dataset.user===focused)?.querySelector('summary').focus({preventScroll:true});
  if (!assigned.length) $('statistics').append(empty('暂无账号记录'));
  if (assigned.length<accounts.length) $('statistics').append(node('small','','旧记录中有未识别 UI 的任务，保留在运行历史中。'));
}
let statsRevision=0;
async function loadStats() {
  const rev=++statsRevision;
  try {
    const data=await api('statistics');
    if (rev!==statsRevision) return;
    report=data;
    renderReport();
  } catch {
    if (!report) $('recent').replaceChildren(empty('未能读取统计，请刷新重试'));
    if (page==='stats') notify('统计读取失败，请刷新重试',true);
  }
}
$('reloadStats').onclick=loadStats;

// Keep a manually chosen log selected even if a new job starts.
let logAuto=true, followLatest=true, logLines=[], currentLog=null, requestedLog=null, logRevision=0;
function isTechnical(line) {
  return !line.startsWith('[') && /^(Traceback|\s+File |\s{2,}|[A-Za-z]+Error:|.*site-packages.*Warning:)/.test(line);
}
function renderLog(reset=false) {
  const output=$('log'),filter=$('logfilter').value,top=output.scrollTop;
  const follow=reset || output.scrollHeight-output.clientHeight-top<35;
  const lines=logLines.filter(line=>!isTechnical(line) && (filter==='all' ||
    (filter==='errors'?/🛑|⚠️|❌|💥|♻️|🔓|失败|中止|异常|断开/.test(line):!/^\[.*\] 🔊/.test(line))));
  output.textContent=lines.join('\n') || '暂无符合条件的日志';
  $('logdetails').textContent=logLines.filter(isTechnical).join('\n') || '暂无技术警告。异常堆栈保存在任务目录的 error_details.txt。';
  $('logcount').textContent=`显示 ${lines.length} / ${logLines.length} 行 · 最多 2000 行`;
  output.scrollTop=follow?output.scrollHeight:top;
}
async function loadLog(reload=false) {
  const rev=++logRevision, sel=$('logsel');
  try {
    if (reload) {
      const {names,devs}=await api('logs');
      if (rev!==logRevision) return;
      const want=requestedLog || (followLatest?statusData?.log:sel.value);
      sel.replaceChildren(...names.map(name=>{
        const d=devs[name] || {}, date=name.match(/_(\d{2})(\d{2})_(\d{2})(\d{2})/);
        const label=d.remark || d.label || d.tag;
        const opt=new Option(date && label?`${date[1]}/${date[2]} ${date[3]}:${date[4]} · ${label}`:name,name);
        opt.title=name;
        return opt;
      }));
      if (names.includes(want)) sel.value=want;
      else if (requestedLog) notify('该日志已不在最近文件中，显示最新日志');
      requestedLog=null;
    }
    const file=sel.value;
    const data=file?await api('log?name='+encodeURIComponent(file)+'&n=2000'):{lines:[]};
    if (rev!==logRevision || file!==sel.value) return;
    if (data.error) throw Error(data.error);
    if (data.name && data.name!==file) {
      if (!reload) return loadLog(true);
      throw Error('日志列表已变化，请重载');
    }
    logLines=data.lines;
    $('logdev').textContent=[data.dev?.remark,data.dev?.label].filter(Boolean).join(' · ') || file || '暂无日志文件';
    $('logdev').title=file;
    renderLog(currentLog!==file);
    currentLog=file;
  } catch(err) { notify('日志读取失败：'+err.message,true) }
}
function goLog(name) {
  followLatest=!name;
  requestedLog=name;
  location.hash='logs';
}
$('logsel').onchange=()=>{ followLatest=false; loadLog() };
$('logfilter').onchange=()=>{ renderLog(true); remember({log_filter:$('logfilter').value}) };
$('reloadLogs').onclick=()=>loadLog(true);
function setLogAuto(on) {
  logAuto=on;
  $('autorefbtn').replaceChildren(icon(logAuto?'pause':'play'),logAuto?'暂停自动刷新':'开启自动刷新');
  if (logAuto) loadLog(true);
}
$('autorefbtn').onclick=()=>{
  setLogAuto(!logAuto);
  remember({log_auto:logAuto});
};

function restoreControls(s,previous) {
  const prefs=s.preferences || {}, old=previous?.preferences || {};
  const active=s.running && s.run_mode!=='chapter_sync' && (!previous?.running || String(previous.pids)!==String(s.pids));
  const idle=!s.running;
  const task=s.tasks[0];
  const next=active?(task?.mode || s.run_mode):prefs.mode || s.run_mode;
  if (active || idle || prefs.mode!==old.mode) {
    const m=next==='playback_forever'?'playback_forever':'reading';
    if (m!==mode) selectMode(m);
  }
  if (active || idle || chosen===null || previous?.device!==s.device) {
    const addr=active && !forever()?task?.device:null;
    chosen=byAddress(addr || s.device)?.id || (!s.device && groups.length===1?groups[0].id:null);
  }
  if (active && forever() && task) {
    multiple=s.tasks.map(t=>byAddress(t.device)?.id || t.identity || t.device);
  } else if (idle || multiple===null || JSON.stringify(prefs.multiple)!==JSON.stringify(old.multiple)) {
    multiple=prefs.multiple ?? (chosen?[chosen]:[]);
  }
  if (document.activeElement!==targetInput && (idle || active || prefs.target_xp!==old.target_xp)) {
    targetEdited=false;
    targetInput.value=(active && forever() && task && 'target_xp' in task?task.target_xp:prefs.target_xp) ?? '';
  }
  $('rstchk').checked=!!prefs.reset_once;
  $('resetNote').hidden=!$('rstchk').checked;
  if (idle || active || s.farm_mode!==previous?.farm_mode) {
    const farm=active && task?.mode==='reading'?(task.farm ?? s.farm_mode):s.farm_mode;
    $('farmchk').checked=$('farmExtra').checked=farm;
  }
  if (idle || active || s.force_landscape!==previous?.force_landscape) {
    $('flchk').checked=active && task?.mode==='reading'?(task.landscape ?? s.force_landscape):s.force_landscape;
  }
  if (prefs.theme && prefs.theme!==document.documentElement.dataset.theme) applyTheme(prefs.theme);
  if (prefs.log_filter && prefs.log_filter!==$('logfilter').value) {
    $('logfilter').value=prefs.log_filter;
    renderLog(true);
  }
  if (typeof prefs.log_auto==='boolean' && prefs.log_auto!==logAuto) setLogAuto(prefs.log_auto);
}
let editingProxy='', proxySnapshot='';
const proxyInput=$('proxyDomain');
function proxyResult(message='',error=false) {
  $('proxyResult').hidden=!message;
  $('proxyResult').textContent=message;
  $('proxyResult').className=error?'bad':'good';
  proxyInput.setAttribute('aria-invalid',String(error));
}
function editProxy(origin='') {
  editingProxy=origin;
  proxyResult();
  $('proxyLabel').textContent=origin?'修改 '+origin.slice(8):'添加域名';
  $('saveProxy').textContent=origin?'保存修改':'添加域名';
  $('cancelProxy').textContent=origin?'取消修改':'取消';
  proxyInput.dataset.old=proxyInput.value=origin.slice(8);
  if (origin) proxyInput.focus();
}
function renderProxy(config) {
  $('proxyButton').hidden=!config;
  if (!config || proxySnapshot===JSON.stringify(config)) return;
  proxySnapshot=JSON.stringify(config);
  const list=$('proxyList'), hint=$('proxyHint');
  list.replaceChildren();
  if (!config.origins.length) list.append(node('li','empty','尚未添加代理域名'));
  for (const origin of config.origins) {
    const name=origin.slice(8), row=node('li','',node('span','',name));
    if (origin===location.origin) {
      row.append(node('small','good','当前访问'));
    } else {
      const edit=action('修改',()=>editProxy(origin),'link');
      const remove=action('移除',()=>{
        if (confirm(`移除 ${name}？此地址将立即停止访问工作台。`)) saveProxy('remove',origin);
      },'text bad');
      edit.setAttribute('aria-label','修改 '+name);
      remove.setAttribute('aria-label','移除 '+name);
      row.append(edit,remove);
    }
    list.append(row);
  }
  hint.hidden=false;
  if (!config.lan) hint.textContent='当前仅限本机访问。保存后，请在可信网络中带 --lan 参数重新启动。';
  else if (config.origins.includes(location.origin)) hint.textContent='更换当前域名时，先添加新地址。用新地址打开工作台后，即可移除旧地址。';
  else hint.hidden=true;
}
function saveProxy(action,old) {
  const domain=proxyInput.value;
  change(async()=>{
    proxyResult();
    try {
      const result=await api('proxy',{action,old,domain});
      renderProxy(result.proxy);
      editProxy();
      proxyResult(result.proxy.lan?'已保存，立即生效。':'已保存，启用局域网访问后生效。');
    } catch(err) { proxyResult(err.message,true) }
  });
}
$('proxyButton').onclick=()=>{ editProxy(); openDialog('proxy') };
$('cancelProxy').onclick=()=>editingProxy?editProxy():$('proxy').close();
proxyInput.oninput=()=>proxyResult();
$('proxyForm').onsubmit=e=>{
  e.preventDefault();
  saveProxy(editingProxy?'edit':'add',editingProxy);
};
function renderUpdates(u) {
  $('version').hidden=!u;
  if (!u) return;
  $('version').textContent=`v${u.version} · ${u.pending?'等待更新':'版本与更新'}`;
  const message=u.automatic || u.busy ? u.message : `${u.message} · 自动检查已关闭`;
  if ($('updateMessage').textContent!==message) $('updateMessage').textContent=message;
  $('localVersion').textContent='v'+u.version;
  $('remoteVersion').textContent=u.latest?'v'+u.latest:'尚未获取';
  $('lastCheck').textContent=u.last_check || '尚未检查';
  $('checkUpdate').disabled=$('rollbackUpdate').disabled=u.busy;
  $('applyUpdate').disabled=u.busy || !u.available;
  $('rollbackUpdate').hidden=!u.previous || !['127.0.0.1','localhost'].includes(location.hostname);
  $('rollbackUpdate').textContent='回退到 v'+u.previous;
}
for (const [id,action] of [['checkUpdate','check'],['applyUpdate','apply'],['rollbackUpdate','rollback']]) {
  $(id).onclick=()=>change(async()=>{
    await api('updates',{action});
    notify(action==='rollback'?'请在本机确认回退':action==='check'?'已开始检查更新':'已请求更新');
  });
}
function render(s) {
  const previous=statusData;
  statusData=s;
  all('.daily,.after,#farmchk,#flchk,#farmExtra,#dailyForm button').forEach(el=>el.disabled=false);
  groups=devicesFor(s);
  restoreControls(s,previous);
  $('online').textContent=s.adb_pending?'—':groups.filter(g=>g.online).length;
  $('running').textContent=s.pids.length;
  $('warning').hidden=true;
  const notice=$('adbNotice');
  notice.hidden=!s.adb_pending;
  if (s.adb_pending) {
    const stamp=s.adb_checked_at;
    const last=stamp?' · 上次确认 '+(stamp.startsWith(s.today)?stamp.slice(11):stamp):'';
    const text=(s.adb_error?'ADB 暂时不可用，正在重试':'正在确认 ADB 设备')+last;
    if (notice.textContent!==text) notice.textContent=text;
  }
  $('server').textContent='服务在线';
  $('server').className='status good';
  $('synced').textContent='更新于 '+new Date().toLocaleTimeString('zh-CN',{hour12:false});
  renderUpdates(s.updates);
  renderProxy(s.proxy);
  showTiming(s.playback_ms);
  renderPicks();
  renderLive(s);
  chapterResult(s.chapter_sync);
  chapterControls();
  renderDevices(s);
  renderSchedule(s);
  if (!previous || JSON.stringify(previous.remarks)!==JSON.stringify(s.remarks)) renderReport();
  if (previous?.running && !s.running && previous.run_mode!=='chapter_sync') loadStats();
  if (page==='logs' && logAuto && followLatest && previous?.log!==s.log) loadLog(true);
}
let statusBusy=false;
async function loadStatus() {
  if (writing || preferenceWrites) return;
  const rev=++revision;
  statusBusy=true;
  try {
    const s=await api('status');
    if (rev===revision) render(s);
  } catch(err) {
    if (rev!==revision) return;
    $('server').textContent='连接异常';
    $('server').className='status bad';
    $('start').disabled=true;
    $('adbNotice').hidden=true;
    $('warning').hidden=false;
    $('warning').textContent='未能更新状态，请检查服务后刷新。';
    console.error(err);
  } finally { statusBusy=false }
}
function navigate() {
  const active=all('nav a').find(a=>a.hash===location.hash) || document.querySelector('nav a');
  page=active.hash.slice(1);
  for (const a of all('nav a')) {
    if (a===active) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  }
  all('.page').forEach(el=>el.hidden=el.id!==page);
  document.title=`${active.textContent} · LingoSpeak`;
  window.scrollTo(0,0);
  if (page==='devices') { loadCast(); loadGpu() }
  if (page==='logs' && (requestedLog || !currentLog || logAuto)) loadLog(true);
  if (page==='stats' && report) loadStats();
}
async function refresh() {
  $('refresh').disabled=true;
  await Promise.all([loadStatus(),loadStats(),page==='logs' && loadLog(true),page==='devices' && loadCast()]);
  $('refresh').disabled=false;
}
$('host').textContent=location.host;
all('.daily,.after,#farmchk,#flchk,#farmExtra,#dailyForm button').forEach(el=>el.disabled=true);
$('server').title=location.host;
$('refresh').onclick=refresh;
$('reloadDevices').onclick=refresh;
window.addEventListener('hashchange',navigate);
document.addEventListener('visibilitychange',()=>{ if (!document.hidden) refresh() });
navigate();
loadStatus();
loadStats();
setInterval(()=>{
  if (document.hidden) return;
  if (!statusBusy && !writing) loadStatus();
  if (page==='logs' && logAuto) loadLog();
},5000);
setInterval(()=>{ if (!document.hidden && page==='devices' && !writing) loadCast() },10000);
setInterval(()=>{ if (!document.hidden && (page==='stats' || page==='home')) loadStats() },15000);
