'use strict';
const q = (s) => document.querySelector(s);
const view = q('#view');
const dialog = q('#editor');
let state, page = 'today';
function el(tag, text, cls) {
  const x = document.createElement(tag);
  if (text !== undefined) x.textContent = text;
  if (cls) x.className = cls;
  return x;
}
function notify(message='') {
  q('#notice').textContent = message;
  q('#notice').hidden = !message;
}
async function api(path, data) {
  const request = data ? {method:'POST', headers:{'Content-Type':'application/json','X-ActionHub-CSRF':state.csrf},body:JSON.stringify(data)} : {};
  const response = await fetch(path,request);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}
async function load() {
  state = await api('/api/state');
  render();
}
function timing(f) {
  if (f.delta_days == null) {
    return ({done:'已完成', paused:'已暂停', blocked:'有阻塞', inactive:'已归档',
      dependency:'等依赖', no_due:'未设截止日', no_steps:'没有未完成步骤',
      beyond_horizon:'超出预测范围'})[f.status] || '暂无可计算项目';
  }
  return f.delta_days === 0 ? '预计按期' : '预计' + (f.delta_days > 0 ? '滞后 ' : '提前 ') + Math.abs(f.delta_days) + ' 天';
}
async function change(p,t,delta) {
  try {
    await api('/api/tasks',{id:p.id,line:t.line,expected:t.source_line,...delta});
    await load();
    notify(delta.operation === 'toggle' ? '完成状态已保存' : '计划日期已保存');
  } catch (err) {
    try { await load(); } catch (_) { /* keep the original diagnostic */ }
    notify(err.message);
  }
}
function task(p,t,showProject) {
  const row = el('li');
  const label = el('label',undefined,'task');
  const box = el('input');
  box.type = 'checkbox';
  box.checked = t.done;
  box.addEventListener('change', () => {
    box.disabled = true;
    change(p,t,{operation:'toggle',done:box.checked});
  });
  const txt = el('span');
  txt.append(el('strong',t.text,t.done ? 'done' : ''),el('span',
    [showProject ? p.title : t.section,t.est_minutes + ' 分钟'].filter(Boolean).join(' · '),'muted'));
  label.append(box, txt);
  const date = el('input',undefined,'date');
  date.type = 'date';
  date.value = t.scheduled_date;
  date.setAttribute('aria-label','计划日期：'+t.text);
  date.addEventListener('change', () => {date.disabled=true; change(p,t,{operation:'schedule',date:date.value});});
  row.append(label,date);
  if (t.study_tip || t.quiz || t.resources || t.study_topic) {
    const extra=el('details');
    extra.append(el('summary','资料与自测'));
    if (t.study_topic) extra.append(el('p',[t.study_topic,t.study_tools].filter(Boolean).join(' · ')));
    if (t.study_tip) extra.append(el('p',t.study_tip));
    for (const source of t.resources || []) {
      try {
        const url=new URL(source.url);
        if (url.protocol !== 'https:') continue;
        const a=el('a',source.label);
        a.href=url.href; a.target='_blank'; a.rel='noopener noreferrer';
        extra.append(a,el('br'));
      } catch (_) { /* skip malformed URLs */ }
    }
    if (t.quiz) {
      extra.append(el('p',t.quiz.question));
      const answers=el('div',undefined,'answers'), note=el('p');
      t.quiz.options.forEach((answer,i)=>{
        const b=el('button',answer);
        b.onclick=()=>{note.textContent=(i===t.quiz.answer?'答对了：':'再想想：')+t.quiz.reason;};
        answers.append(b);
      });
      extra.append(answers,note);
    }
    row.append(extra);
  }
  return row;
}
function titleCard(p) {
  const card=el('article',undefined,'card');
  card.append(el('span',p.priority+' · '+p.category,'tag'),
    el('span',timing(p.forecast),p.forecast.delta_days>0?'tag late':'tag early'),el('h2',p.title));
  if(p.summary) card.append(el('p',p.summary));
  return card;
}
function render() {
  q('#today-date').textContent=state.today;
  const active=state.plans.filter(p=>p.status==='active');
  const today=active.flatMap(p=>p.tasks.filter(t=>t.scheduled_date===state.today).map(t=>[p,t]));
  q('#today-count').textContent=today.filter(([,t])=>t.done).length+' / '+today.length+' 完成';
  q('#forecast').textContent=timing(state.forecast);
  q('#coverage').textContent=(state.forecast.worst_project ? '最紧：'+state.forecast.worst_project+' · ' : '')+
    '覆盖 '+state.forecast.covered+'/'+state.forecast.total+' 项';
  for(const button of document.querySelectorAll('nav button')) {
    if(button.dataset.view===page) button.setAttribute('aria-current','page');
    else button.removeAttribute('aria-current');
  }
  view.replaceChildren();
  if(page==='today'){
    const card=el('article',undefined,'card');card.append(el('h2','安排在今天'));
    if(!today.length) card.append(el('p','今天还没排任务。到「全部项目」为下一步选择日期。'));
    else {const list=el('ul');today.forEach(([p,t])=>list.append(task(p,t,true)));card.append(list);}
    view.append(card);return;
  }
  const grid=el('div',undefined,'grid');
  const plans=[...state.plans].sort((a,b)=>a.priority.localeCompare(b.priority)||a.title.localeCompare(b.title));
  for(const p of plans){
    if(page==='links'){
      const card=titleCard(p), deps=p.depends_on||[];
      card.append(el('p',deps.length ? deps.map(id=>state.plans.find(x=>x.id===id)?.title||id+'（未找到）').join('、')+' → '+p.title:'没有上游依赖'));
      grid.append(card);continue;
    }
    const card=titleCard(p), progress=el('progress');
    progress.max=100;progress.value=p.progress;progress.setAttribute('aria-label','项目完成率');
    card.append(progress,el('p',p.done_tasks+'/'+p.total_tasks+' 已完成 · 截止 '+(p.due||'未设置')+' · 预计 '+(p.forecast.finish||'待定'),'muted'));
    const list=el('ul');p.tasks.forEach(t=>list.append(task(p,t,false)));card.append(list);grid.append(card);
  }
  if(!plans.length) grid.append(el('p','还没有项目。点「新建项目」开始。'));
  view.append(grid);
}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{page=b.dataset.view;if(state)render();});
q('#new').onclick=()=>{
  if(!state) return;
  const m=q('textarea');
  if(!m.value) m.value='---\ntitle: 我的项目\npriority: P2\nstatus: active\ndue: \ndepends_on: []\n---\n\n## 第一步\n- [ ] 明确交付物 (30m)\n';
  dialog.showModal();
};
q('#cancel').onclick=()=>dialog.close();
q('#create').onsubmit=async event=>{
  event.preventDefault();
  const form=event.currentTarget, submit=form.querySelector('button.primary');
  submit.disabled=true;
  try{
    await api('/api/projects',Object.fromEntries(new FormData(form)));
    dialog.close();form.reset();page='projects';await load();notify('项目已创建');
  }catch(err){dialog.close();notify(err.message);}
  finally{submit.disabled=false;}
};
load().catch(err=>notify(err.message));
