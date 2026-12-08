/* 老师编辑器：纯前端维护卡片 JSON，保存/核查/发卡均由服务端校验。 */
(function () {
  'use strict';

  const card = window.INITIAL_CARD;
  const SLUG = window.SLUG;
  const LIMITS = window.LIMITS;
  const SAMPLE = window.SAMPLE_CARD;
  // 本页面持有的草稿修订号；保存成功后更新，核查/发卡必须回传它
  let baseRevision = window.INITIAL_REVISION;

  const $ = (sel) => document.querySelector(sel);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));

  let seq = Date.now() % 100000;
  const genId = (p) => `${p}${(seq++).toString(36)}`;

  function setStatus(text, kind) {
    const el = $('#save-status');
    el.textContent = text;
    el.className = 'save-status ' + (kind || '');
  }

  /* ---------------- 渲染 ---------------- */
  function renderChecks() {
    const box = $('#checks-box');
    box.innerHTML = '';
    card.checks.forEach((c, idx) => {
      const div = document.createElement('div');
      div.className = 'check-item';
      div.innerHTML = `
        <div class="row">
          <input type="text" data-k="id" value="${esc(c.id)}" placeholder="标识 c1" style="width:110px">
          <input type="text" data-k="label" value="${esc(c.label)}" placeholder="检查名称" style="flex:1">
          <label class="row" style="flex-direction:row;gap:4px;font-size:13px">
            <input type="checkbox" data-k="required" ${c.required ? 'checked' : ''}> 交卷必检
          </label>
          <button class="btn danger" data-act="del-check" title="删除检查项">删</button>
        </div>
        <div class="small muted">序号 #${idx + 1} · 标识在选项的前置/记下/作废中被引用</div>`;
      div.querySelectorAll('[data-k]').forEach((inp) => {
        inp.addEventListener('change', () => {
          const k = inp.dataset.k;
          c[k] = inp.type === 'checkbox' ? inp.checked : inp.value.trim();
          if (k === 'id') renderAll();
        });
      });
      div.querySelector('[data-act=del-check]').addEventListener('click', () => {
        card.checks.splice(idx, 1);
        renderAll();
      });
      box.appendChild(div);
    });
    const n = card.checks.length;
    $('#check-limits').innerHTML =
      `已建 <b class="${n > LIMITS.max_checks ? 'over' : ''}">${n}</b> / ${LIMITS.max_checks} 项`;
    $('#btn-add-check').disabled = n >= LIMITS.max_checks;
  }

  function checkPickers(selected) {
    return `<div class="check-grid">${card.checks.map((c) => `
      <label><input type="checkbox" data-cid="${esc(c.id)}"
        ${selected.includes(c.id) ? 'checked' : ''}>
        ${esc(c.id)} ${esc(c.label)}${c.required ? ' *' : ''}</label>`).join('')}</div>`;
  }

  function renderSteps() {
    const box = $('#steps-box');
    box.innerHTML = '';
    card.steps.forEach((st, sIdx) => {
      const div = document.createElement('div');
      div.className = 'step-block';
      const optsHtml = st.options.map((op, oIdx) => `
        <div class="opt-block ${op.submit ? 'is-submit' : ''}" data-oidx="${oIdx}">
          <div class="opt-head">
            <input type="text" data-ok="id" value="${esc(op.id)}" placeholder="选项标识" style="width:120px">
            <input type="text" data-ok="label" value="${esc(op.label)}" placeholder="给学生看的操作文案" style="flex:1">
            <label class="row" style="flex-direction:row;gap:4px;font-size:13px">
              <input type="checkbox" data-ok="submit" ${op.submit ? 'checked' : ''}> 交卷选项
            </label>
            <button class="btn danger" data-act="del-opt">删选项</button>
          </div>
          <div class="inline-fields" style="margin-top:8px">
            <label>去向步骤（交卷选项留空）
              <select data-ok="goto" ${op.submit ? 'disabled' : ''}>
                <option value="">—</option>
                ${card.steps.map((s) => `<option value="${esc(s.id)}"
                  ${op.goto === s.id ? 'selected' : ''}>${esc(s.id)} ${esc(s.title)}</option>`).join('')}
              </select>
            </label>
          </div>
          <h3>选择前必须先通过（前置检查，未通过时学生端不可点）</h3>
          <div data-ok="requires">${checkPickers(op.requires)}</div>
          <h3>选择后记为有效</h3>
          <div data-ok="records">${checkPickers(op.records)}</div>
          <h3>选择后作废</h3>
          <div data-ok="invalidates">${checkPickers(op.invalidates)}</div>
        </div>`).join('');

      div.innerHTML = `
        <div class="row">
          <input type="text" data-sk="id" value="${esc(st.id)}" placeholder="步骤标识 s1" style="width:120px">
          <input type="text" data-sk="title" value="${esc(st.title)}" placeholder="步骤标题" style="flex:1">
          <button class="btn danger" data-act="del-step">删步骤</button>
        </div>
        <label style="margin-top:8px">步骤说明
          <textarea data-sk="body" placeholder="给学生的操作提示">${esc(st.body)}</textarea>
        </label>
        <h3>选项（${st.options.length}）</h3>
        ${optsHtml}
        <button class="btn" data-act="add-opt">增加选项</button>`;

      // 步骤字段
      div.querySelectorAll('[data-sk]').forEach((inp) => {
        inp.addEventListener('change', () => {
          const k = inp.dataset.sk;
          st[k] = inp.value.trim();
          if (k === 'id' || k === 'title') renderAll();
        });
      });
      div.querySelector('[data-act=del-step]').addEventListener('click', () => {
        card.steps.splice(sIdx, 1);
        renderAll();
      });
      div.querySelector('[data-act=add-opt]').addEventListener('click', () => {
        st.options.push({
          id: genId('o'), label: '新操作', goto: card.steps[0]?.id || '',
          requires: [], records: [], invalidates: [], submit: false,
        });
        renderAll();
      });

      // 选项字段
      div.querySelectorAll('.opt-block').forEach((blk) => {
        const op = st.options[Number(blk.dataset.oidx)];
        blk.querySelectorAll('[data-ok]').forEach((inp) => {
          const k = inp.dataset.ok;
          if (inp.tagName === 'SELECT') {
            inp.addEventListener('change', () => { op[k] = inp.value || null; renderAll(); });
          } else if (inp.type === 'checkbox') {
            inp.addEventListener('change', () => { op[k] = inp.checked; renderAll(); });
          } else {
            inp.addEventListener('change', () => {
              op[k] = inp.value.trim();
              if (k === 'id') renderAll();
            });
          }
        });
        blk.querySelectorAll('.check-grid input[type=checkbox]').forEach((cb) => {
          cb.addEventListener('change', () => {
            const k = cb.closest('[data-ok]').dataset.ok;
            const cid = cb.dataset.cid;
            const set = new Set(op[k]);
            cb.checked ? set.add(cid) : set.delete(cid);
            op[k] = [...set];
          });
        });
        blk.querySelector('[data-act=del-opt]').addEventListener('click', () => {
          st.options.splice(Number(blk.dataset.oidx), 1);
          renderAll();
        });
      });
      box.appendChild(div);
    });

    const n = card.steps.length;
    $('#step-limits').innerHTML =
      `已建 <b class="${n > LIMITS.max_steps ? 'over' : ''}">${n}</b> / ${LIMITS.max_steps} 步`;
    $('#btn-add-step').disabled = n >= LIMITS.max_steps;

    const startSel = $('#f-start');
    startSel.innerHTML = card.steps
      .map((s) => `<option value="${esc(s.id)}" ${card.start === s.id ? 'selected' : ''}>${esc(s.id)} ${esc(s.title)}</option>`)
      .join('');
  }

  function renderAll() {
    renderChecks();
    renderSteps();
  }

  /* ---------------- 数据收集（输入框即时值 -> JSON） ---------------- */
  function collect() {
    card.title = $('#f-title').value.trim();
    card.description = $('#f-desc').value.trim();
    card.start = $('#f-start').value;
    return {
      title: card.title,
      description: card.description,
      start: card.start,
      checks: card.checks.map((c) => ({
        id: c.id, label: c.label, required: !!c.required,
      })),
      steps: card.steps.map((s) => ({
        id: s.id, title: s.title, body: s.body,
        options: s.options.map((o) => ({
          id: o.id, label: o.label,
          goto: o.submit ? null : (o.goto || null),
          requires: o.requires || [],
          records: o.records || [],
          invalidates: o.invalidates || [],
          submit: !!o.submit,
        })),
      })),
    };
  }

  /* ---------------- 服务端交互 ---------------- */
  async function callApi(url, payload) {
    const r = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return { status: r.status, data: await r.json() };
  }

  // 另一页面已保存更新的草稿：本页的核查/发卡结果作废，提示后整页刷新
  function handleStale(data) {
    setStatus('草稿已被另一页面更新，本页结果未生效', 'bad');
    alert((data && data.errors ? data.errors.join('\n') :
      '草稿已被另一页面更新，本次核查/发卡针对的是旧稿，结果未生效。') +
      '\n\n新草稿与学生页已发卡均保持不变。\n点击确定后刷新页面查看最新草稿。');
    location.reload();
  }

  // 草稿已不存在（通常是另一页面已抢先发卡）：本页不再持有可提交的稿
  function handleDraftGone(data) {
    setStatus('草稿已被另一页面发卡，本页内容已过期', 'bad');
    alert((data && data.errors ? data.errors.join('\n') : '草稿不存在，可能已被另一页面发卡。') +
      '\n\n点击确定后刷新页面。');
    location.reload();
  }

  async function saveDraft() {
    setStatus('保存中…');
    const { status, data } = await callApi(`/api/cards/${SLUG}/draft`, { card: collect() });
    if (data.ok) {
      baseRevision = data.revision;
      setStatus(`草稿已保存（修订 ${baseRevision}，${new Date().toLocaleTimeString()}）`, 'ok');
      return true;
    }
    setStatus('保存被拒：' + (data.errors || []).join('；'), 'bad');
    alert('结构校验未通过：\n\n' + (data.errors || []).join('\n'));
    return false;
  }

  // 核查/发卡都带上「本次提交的稿 + 保存时拿到的修订号」
  function submission() {
    return { card: collect(), base_revision: baseRevision };
  }

  async function verifyCard() {
    if (!(await saveDraft())) return null;
    setStatus('核查中：正在从开头遍历所有可达情况…');
    const { status, data } = await callApi(`/api/cards/${SLUG}/verify`, submission());
    if (status === 409) {
      handleStale(data);
      return null;
    }
    if (status === 404) {
      handleDraftGone(data);
      return null;
    }
    return data;
  }

  $('#btn-save').addEventListener('click', saveDraft);

  $('#btn-verify').addEventListener('click', async () => {
    const report = await verifyCard();
    if (report) location.reload();
  });

  $('#btn-publish').addEventListener('click', async () => {
    const report = await verifyCard();
    if (!report) return;
    if (!report.ok) {
      alert('核查未通过，不能发卡。\n页面下方已给出可在网页复走的问题路线。\n草稿已退回，学生页继续使用原卡。');
      location.reload();
      return;
    }
    setStatus('核查通过，正在发卡…');
    const { status, data } = await callApi(`/api/cards/${SLUG}/publish`, submission());
    if (status === 409) {
      handleStale(data);
      return;
    }
    if (status === 404) {
      handleDraftGone(data);
      return;
    }
    if (data.ok) {
      setStatus(`已发卡 v${data.version}，学生页已更新`, 'ok');
      if (confirm('发卡成功，是否打开学生页？')) location.href = data.redirect;
      else location.reload();
    } else {
      alert('发卡被拒：\n' + ((data.errors || []).join('\n')));
      location.reload();
    }
  });

  $('#btn-add-check').addEventListener('click', () => {
    if (card.checks.length >= LIMITS.max_checks) return;
    card.checks.push({ id: genId('c'), label: '新检查项', required: false });
    renderAll();
  });
  $('#btn-add-step').addEventListener('click', () => {
    if (card.steps.length >= LIMITS.max_steps) return;
    card.steps.push({
      id: genId('s'), title: `第 ${card.steps.length + 1} 步`, body: '',
      options: [{
        id: genId('o'), label: '新操作',
        goto: card.steps[0]?.id || null,
        requires: [], records: [], invalidates: [], submit: false,
      }],
    });
    renderAll();
  });
  $('#btn-reset').addEventListener('click', () => {
    if (!confirm('确定用换机样卡覆盖当前编辑内容？已保存的草稿不受影响，需再点保存才会落库。')) return;
    Object.keys(card).forEach((k) => delete card[k]);
    Object.assign(card, JSON.parse(JSON.stringify(SAMPLE)));
    $('#f-title').value = card.title;
    $('#f-desc').value = card.description;
    renderAll();
  });

  /* ---------------- 初始化 ---------------- */
  $('#f-title').value = card.title;
  $('#f-desc').value = card.description;
  $('#f-start').addEventListener('change', () => { card.start = $('#f-start').value; });
  renderAll();
})();
