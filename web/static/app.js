/* 小说推文生成器 · Web 前端 */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

const state = {
  cfg: {},
  presets: {},
  styles: [],
  shots: [],
  sel: -1,
  since: 0,
  running: false,
  vision: "",
  autoRun: false,
};

/* ---------------------------------------------------------------- 工具 */
async function api(path, opt = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opt,
    body: opt.body ? JSON.stringify(opt.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || data.error || `请求失败 ${res.status}`);
  return data;
}

function toast(msg, cls = '') {
  const bar = $('#statusBar');
  bar.textContent = msg;
  bar.className = cls;
}

/* ---------------------------------------------------------------- 启动 */
async function boot() {
  bindTabs();
  bindButtons();
  try {
    const d = await api('/api/bootstrap');
    state.cfg = d.config;
    state.presets = d.presets;
    state.styles = d.styles;
    fillSettings();
    renderTable();
    refreshJobState();
  } catch (e) {
    toast('初始化失败：' + e.message);
  }
}

function bindTabs() {
  $$('.tab-btn').forEach((b) => {
    b.onclick = () => {
      $$('.tab-btn').forEach((x) => x.classList.toggle('active', x === b));
      $$('.tab').forEach((t) => t.classList.toggle('active', t.id === 'tab-' + b.dataset.tab));
    };
  });
}

/* ---------------------------------------------------------------- 设置 */
function fillSettings() {
  const c = state.cfg;
  const sel = $('#llmPreset');
  sel.innerHTML = '';
  Object.keys(state.presets).forEach((k) => {
    const o = document.createElement('option');
    o.value = k;
    o.textContent = k;
    sel.appendChild(o);
  });
  sel.value = c.llm_preset || 'DeepSeek';
  $('#llmBase').value = c.llm_base || '';
  $('#llmKey').value = c.llm_key_set ? c.llm_key : '';
  $('#llmModel').value = c.llm_model || '';

  const st = $('#styleTpl');
  st.innerHTML = '';
  state.styles.forEach((s, i) => {
    const o = document.createElement('option');
    o.value = i;
    o.textContent = s.name;
    st.appendChild(o);
  });
  $('#styleText').value = c.style || '';
  // 让模板下拉定位到与当前风格文本一致的那一项，避免显示成"不使用风格"
  const hit = state.styles.findIndex((s) => (s.text || '').trim() === (c.style || '').trim());
  if (hit >= 0) st.value = String(hit);

  $('#comfyServer').value = c.server || 'http://127.0.0.1:8188';
  $('#outDir').value = c.out_dir || '';
  $('#cfgWidth').value = c.width || 1920;
  $('#cfgHeight').value = c.height || 1080;
  $('#cfgFps').value = c.fps || 25;
  $('#cfgMotion').value = c.motion || 'alternate';
  $('#cfgTail').value = c.tail_silence ?? 1.0;

  $('#llmPreset').onchange = () => {
    const p = state.presets[$('#llmPreset').value] || {};
    if (p.base_url) $('#llmBase').value = p.base_url;
    if (p.model) $('#llmModel').value = p.model;
  };
  $('#styleTpl').onchange = () => {
    const s = state.styles[Number($('#styleTpl').value)];
    if (s) $('#styleText').value = s.text;
  };
}

async function saveSettings() {
  const data = {
    llm_preset: $('#llmPreset').value,
    llm_base: $('#llmBase').value.trim(),
    llm_key: $('#llmKey').value,
    llm_model: $('#llmModel').value.trim(),
    style: $('#styleText').value.trim(),
    server: $('#comfyServer').value.trim(),
    out_dir: $('#outDir').value.trim(),
    width: Number($('#cfgWidth').value) || 1920,
    height: Number($('#cfgHeight').value) || 1080,
    fps: Number($('#cfgFps').value) || 25,
    motion: $('#cfgMotion').value,
    tail_silence: Number($('#cfgTail').value) || 0,
  };
  try {
    const r = await api('/api/config', { method: 'POST', body: { data } });
    state.cfg = r.config;
    $('#llmKey').value = r.config.llm_key_set ? r.config.llm_key : '';
    flash('#saveMsg', '已保存', 'ok');
    toast('设置已保存');
  } catch (e) {
    flash('#saveMsg', e.message, 'err');
  }
}

function flash(sel, text, cls) {
  const el = $(sel);
  el.textContent = text;
  el.className = 'msg ' + (cls || '');
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.textContent = ''; }, 4000);
}

/* ---------------------------------------------------------------- 分镜 */
function renderTable() {
  const tb = $('#shotTable tbody');
  tb.innerHTML = '';
  state.shots.forEach((s, i) => {
    const tr = document.createElement('tr');
    tr.className = i === state.sel ? 'sel' : '';
    // 只切换选中态，不重建表格——否则点进单元格时输入框会被销毁
    tr.onclick = () => {
      if (state.sel === i) return;
      state.sel = i;
      $$('#shotTable tbody tr').forEach((row, idx) =>
        row.classList.toggle('sel', idx === state.sel));
    };
    tr.innerHTML = `
      <td class="num">${i + 1}</td>
      <td contenteditable data-f="text">${esc(s.text)}</td>
      <td contenteditable data-f="prompt">${esc(s.prompt)}</td>`;
    $$('td[contenteditable]', tr).forEach((td) => {
      const save = () => {
        const v = td.innerText.trim();
        if (state.shots[i][td.dataset.f] !== v) state.shots[i][td.dataset.f] = v;
      };
      td.oninput = save;
      td.onblur = save;
      td.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); td.blur(); } };
    });
    tb.appendChild(tr);
  });
  $('#shotCount').textContent = `共 ${state.shots.length} 个镜头`;
}

function esc(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

async function doSplit() {
  const text = $('#article').value.trim();
  if (!text) return toast('请先粘贴文案');
  try {
    const r = await api('/api/split', {
      method: 'POST',
      body: {
        text,
        mode: $('#splitMode').value,
        min_len: Number($('#splitMin').value) || 15,
        max_len: Number($('#splitMax').value) || 80,
      },
    });
    state.shots = r.shots;
    state.sel = -1;
    renderTable();
    toast(`切分完成，共 ${r.shots.length} 个镜头`);
  } catch (e) {
    toast('切分失败：' + e.message);
  }
}

/* ---------------------------------------------------------------- 任务 */
async function startPrompts(thenRun = false) {
  if (!state.shots.length) return toast('还没有分镜，先切割一下');
  const article = $('#article').value.trim() || state.shots.map((s) => s.text).join('');
  try {
    await api('/api/job/prompts', {
      method: 'POST',
      body: { article, shots: state.shots, style: $('#styleText').value },
    });
    openLog();
    attachStream();
    if (thenRun) state.autoRun = true;
  } catch (e) {
    toast('启动失败：' + e.message);
  }
}

async function startRun() {
  if (!state.shots.length) return toast('没有镜头');
  try {
    await api('/api/job/run', { method: 'POST', body: { shots: state.shots } });
    openLog();
    attachStream();
  } catch (e) {
    toast('启动失败：' + e.message);
  }
}

async function stopJob() {
  try {
    await api('/api/job/stop', { method: 'POST' });
    toast('已发送停止信号，正在收尾…');
    const b = $('#runBadge');
    b.textContent = '停止中…';
    b.className = 'badge';
    setTimeout(refreshJobState, 1500);
    setTimeout(refreshJobState, 4000);
  } catch (e) {
    toast(e.message);
  }
}

function openLog() {
  const btn = $$('.tab-btn').find((b) => b.dataset.tab === 'log');
  btn.click();
}

function appendLog(items) {
  const box = $('#logBox');
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  items.forEach((l) => {
    const line = document.createElement('div');
    line.className = /\[错误\]|错误|失败/.test(l.m) ? 'err' : '';
    line.innerHTML = `<span class="t">${l.t}</span>${esc(l.m)}`;
    box.appendChild(line);
  });
  while (box.childNodes.length > 3000) box.removeChild(box.firstChild);
  if (atBottom) box.scrollTop = box.scrollHeight;
}

let es = null;
function attachStream() {
  if (es) es.close();
  es = new EventSource(`/api/job/stream?since=${state.since}`);
  es.onmessage = (ev) => {
    const d = JSON.parse(ev.data);
    if (d.done) {
      es.close();
      es = null;
      finishJob();
      return;
    }
    if (d.logs) {
      appendLog(d.logs);
      state.since += d.logs.length;
    }
    if (typeof d.progress === 'number') {
      $('#progFill').style.width = (d.progress * 100).toFixed(1) + '%';
      $('#progPct').textContent = Math.round(d.progress * 100) + '%';
    }
    if (d.stage) $('#stageTxt').textContent = d.stage;
    setRunning(d.running);
  };
  es.onerror = () => { if (es) { es.close(); es = null; } };
}

function setRunning(run) {
  state.running = run;
  const b = $('#runBadge');
  b.textContent = run ? '运行中' : '空闲';
  b.className = 'badge' + (run ? ' run' : '');
  $('#btnRun').disabled = run;
  $('#btnPrompts').disabled = run;
  $('#btnPromptsRun').disabled = run;
}

async function finishJob() {
  setRunning(false);
  const st = await api('/api/job/state');
  if (st.error) {
    const b = $('#runBadge');
    b.textContent = '出错';
    b.className = 'badge err';
    toast('任务出错：' + st.error);
    return;
  }
  if (st.result && st.result.prompts) {
    state.vision = st.result.vision || '';
    const ps = st.result.prompts;
    state.shots.forEach((s, i) => { if (ps[i]) s.prompt = ps[i]; });
    renderTable();
    toast('提示词已生成，可直接编辑或开始生成');
    if (state.autoRun) {
      state.autoRun = false;
      startRun();
      return;
    }
  }
  if (st.result && (st.result.path || st.result.out)) {
    toast('出片完成：' + (st.result.path || st.result.out));
    loadOutputs();
  }
  await refreshJobState();
}

async function refreshJobState() {
  try {
    const st = await api('/api/job/state?since=' + state.since);
    if (st.logs && st.logs.length) { appendLog(st.logs); state.since += st.logs.length; }
    setRunning(st.running);
    $('#progFill').style.width = (st.progress * 100).toFixed(1) + '%';
    $('#progPct').textContent = Math.round(st.progress * 100) + '%';
    if (st.stage) $('#stageTxt').textContent = st.stage;
    if (st.running) attachStream();
  } catch (e) { /* 忽略 */ }
}

/* ---------------------------------------------------------------- 成片 */
async function loadOutputs() {
  const wrap = $('#outputs');
  try {
    const d = await api('/api/outputs');
    if (!d.files.length) {
      wrap.innerHTML = `<span class="muted">输出目录里还没有成片：${esc(d.dir)}</span>`;
      return;
    }
    wrap.innerHTML = d.files.map((f) => `
      <div class="item">
        <a href="/api/download?path=${encodeURIComponent(f.path)}">${esc(f.name)}</a>
        <span class="muted">${f.mtime} · ${(f.size / 1048576).toFixed(1)} MB</span>
      </div>`).join('');
  } catch (e) {
    wrap.innerHTML = `<span class="msg err">${esc(e.message)}</span>`;
  }
}

/* ---------------------------------------------------------------- 绑定 */
function bindButtons() {
  $('#btnSplit').onclick = doSplit;
  $('#btnPrompts').onclick = () => startPrompts(false);
  $('#btnPromptsRun').onclick = () => startPrompts(true);
  $('#btnRun').onclick = startRun;
  $('#btnStop').onclick = stopJob;
  $('#btnSaveCfg').onclick = saveSettings;
  $('#btnOutputs').onclick = () => { openLog(); loadOutputs(); };
  $('#btnVision').onclick = () => {
    if (!state.vision) return toast('还没有基调说明，先生成提示词');
    openLog();
    appendLog([{ t: '--:--:--', m: '===== 全片基调说明 =====' }]);
    appendLog(state.vision.split('\n').map((m) => ({ t: '', m })));
  };

  $('#btnAddShot').onclick = () => { state.shots.push({ text: '', prompt: '' }); state.sel = state.shots.length - 1; renderTable(); };
  $('#btnDelShot').onclick = () => {
    if (state.sel < 0) return toast('先点一行选中');
    state.shots.splice(state.sel, 1); state.sel = -1; renderTable();
  };
  $('#btnClearShots').onclick = () => { state.shots = []; state.sel = -1; renderTable(); };
  $('#btnExportCsv').onclick = exportCsv;

  $('#btnTestLlm').onclick = async () => {
    flash('#llmTestMsg', '测试中…', '');
    try {
      const r = await api('/api/llm/test', {
        method: 'POST',
        body: { base_url: $('#llmBase').value, api_key: $('#llmKey').value, model: $('#llmModel').value },
      });
      if (r.ok) flash('#llmTestMsg', '连通：' + (r.reply || 'ok'), 'ok');
      else flash('#llmTestMsg', r.error, 'err');
    } catch (e) { flash('#llmTestMsg', e.message, 'err'); }
  };

  $('#btnTestComfy').onclick = async () => {
    flash('#comfyTestMsg', '测试中…', '');
    const base = $('#comfyServer').value.replace(/\/+$/, '');
    try {
      const res = await fetch(base + '/system_stats', { signal: AbortSignal.timeout(6000) });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const d = await res.json();
      const dev = (d.devices && d.devices[0]) || {};
      flash('#comfyTestMsg', `连通 · ${dev.name || 'ComfyUI'}`, 'ok');
    } catch (e) {
      flash('#comfyTestMsg', '连不上：' + e.message, 'err');
    }
  };

  $$('input[name=src]').forEach((r) => {
    r.onchange = () => {
      const csv = $('input[name=src]:checked').value === 'csv';
      $('#csvBox').classList.toggle('hidden', !csv);
      $('#articleBox').classList.toggle('hidden', csv);
    };
  });
  $('#btnLoadCsv').onclick = loadCsv;
}

async function loadCsv() {
  const f = $('#csvFile').files[0];
  if (!f) return toast('先选一个 CSV 文件');
  const text = await f.text();
  const rows = parseCsv(text);
  state.shots = rows.map((r) => ({ text: r[0] || '', prompt: r[1] || '' })).filter((s) => s.text);
  state.sel = -1;
  renderTable();
  toast(`载入 ${state.shots.length} 行`);
}

function parseCsv(text) {
  const rows = [];
  let row = [], cell = '', q = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (q) {
      if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; }
      else if (ch === '"') q = false;
      else cell += ch;
    } else if (ch === '"') q = true;
    else if (ch === ',') { row.push(cell); cell = ''; }
    else if (ch === '\n') { row.push(cell); rows.push(row); row = []; cell = ''; }
    else if (ch !== '\r') cell += ch;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return rows.filter((r) => r.some((c) => c.trim()));
}

function exportCsv() {
  const q = (s) => '"' + String(s ?? '').replace(/"/g, '""') + '"';
  const body = state.shots.map((s) => [q(s.text), q(s.prompt)].join(',')).join('\r\n');
  const blob = new Blob(['\ufeff' + body], { type: 'text/csv;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'storyreel-shots.csv';
  a.click();
  URL.revokeObjectURL(a.href);
}

boot();