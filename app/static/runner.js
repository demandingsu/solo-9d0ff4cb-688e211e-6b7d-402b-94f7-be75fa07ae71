/* 学生端 / 复走端：每次选择都把完整路线提交服务端重放，前端只负责展示。 */
(function () {
  'use strict';
  const { slug, mode, card, initialRoute } = window.RUN;
  const chooseUrl = mode === 'replay'
    ? `/api/replay/${slug}/choose`
    : `/api/run/${slug}/choose`;
  const startUrl = mode === 'replay'
    ? `/api/replay/${slug}/start`
    : `/api/run/${slug}/start`;

  let route = initialRoute
    ? initialRoute.split(',').map((s) => s.trim()).filter(Boolean)
    : [];

  const $ = (sel) => document.querySelector(sel);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
  const checkLabel = Object.fromEntries(card.checks.map((c) => [c.id, c.label]));
  const fmtChecks = (ids) => ids.map((id) => `${id} ${checkLabel[id] || ''}`.trim()).join('、');

  function banner(html, kind) {
    $('#banner-slot').innerHTML = html ? `<div class="banner ${kind}">${html}</div>` : '';
  }

  function render(state) {
    // 检查项
    $('#check-list').innerHTML = state.checks.map((c) => `
      <li>
        <span><span class="dot ${c.valid ? 'on' : 'off'}"></span>
          ${esc(c.id)} ${esc(c.label)}${c.required ? ' *' : ''}</span>
        <span class="tag ${c.valid ? 'ok' : ''}">${c.valid ? '有效' : '未达成'}</span>
      </li>`).join('');

    // 历史
    $('#history').innerHTML = state.events.map((ev) => {
      const notes = [];
      if (ev.recorded.length) notes.push('记下 ' + fmtChecks(ev.recorded));
      if (ev.invalidated.length) notes.push('作废 ' + fmtChecks(ev.invalidated));
      if (ev.submit) notes.push('交卷');
      return `<li>${ev.seq}. 【${esc(ev.step_title)}】「${esc(ev.option_label)}」
        <div class="muted">${esc(notes.join('；'))}</div></li>`;
    }).join('');
    $('#route-pill').textContent = route.length ? route.join(' → ') : '（起点）';

    // 终局
    if (state.finished) {
      if (state.submitted_ok) {
        banner(`<b>✅ 交卷成功。</b>交卷时必检项全部有效：${fmtChecks(state.valid)}`, 'ok');
      } else {
        banner(`<b>⛔ 交卷被拦下：必检项未全部有效。</b><br>
          缺失：<b>${fmtChecks(state.required_missing)}</b><br>
          <span class="small">这正是核查器要防止的漏检交卷；请回退或重新走核查通过的路线。</span>`, 'bad');
      }
      $('#step-card').innerHTML = `<h2>本卡已结束</h2>
        <p class="muted">点右上角「从头开始」重走。</p>`;
      return;
    }

    banner('', '');
    const step = state.step;
    const opts = state.options.map((op) => `
      <button class="option-btn ${op.submit ? 'submit' : ''}"
              data-oid="${esc(op.id)}" ${op.available ? '' : 'disabled'}>
        <span><b>${esc(op.label)}</b>${op.submit ? ' <span class="tag warn">交卷</span>' : ''}</span>
        <span class="option-meta">
          ${op.requires.length ? '前置：' + fmtChecks(op.requires) : '无前置检查'}
          ${op.available ? '' : '（未满足，缺 ' + fmtChecks(op.missing) + '，不可选）'}<br>
          ${op.records.length ? '记下：' + fmtChecks(op.records) : ''}
          ${op.invalidates.length ? '｜作废：' + fmtChecks(op.invalidates) : ''}
        </span>
      </button>`).join('');

    $('#step-card').innerHTML = `
      <div class="small muted">${esc(step.id)}</div>
      <h2>${esc(step.title)}</h2>
      <p>${esc(step.body || '（本步骤无额外说明）')}</p>
      <div style="margin-top:14px">${opts}</div>`;

    document.querySelectorAll('.option-btn').forEach((btn) => {
      btn.addEventListener('click', () => choose(btn.dataset.oid));
    });
  }

  async function choose(optionId) {
    const r = await fetch(chooseUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ route, option_id: optionId }),
    });
    const data = await r.json();
    if (!data.ok) {
      alert('该操作无法执行：\n' + (data.errors || []).join('\n'));
      return;
    }
    route.push(optionId);
    render(data.state);
  }

  async function start() {
    if (mode === 'replay' && route.length) {
      // 逐选项重放核查报告给出的路线，逐步渲染
      let cur = [];
      for (const oid of route) {
        const r = await fetch(chooseUrl, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ route: cur, option_id: oid }),
        });
        const data = await r.json();
        if (!data.ok) {
          alert('复走路线在服务端被拒：\n' + (data.errors || []).join('\n') +
                '\n路线：' + route.join(' → '));
          route = [];
          await bootStart();
          return;
        }
        cur.push(oid);
        render(data.state);
      }
      return;
    }
    await bootStart();
  }

  async function bootStart() {
    const r = await fetch(startUrl, { method: 'POST' });
    const data = await r.json();
    if (!data.ok) {
      $('#step-card').innerHTML = `<div class="banner bad">${esc((data.errors || []).join('；'))}</div>`;
      return;
    }
    render(data.state);
  }

  $('#btn-restart').addEventListener('click', () => {
    route = [];
    if (mode === 'replay') {
      location.href = location.pathname;
    } else {
      bootStart();
    }
  });

  if (mode === 'replay' && initialRoute) {
    $('#replay-route').innerHTML = '报告路线：<span class="pill-route">' +
      esc(initialRoute.split(',').join(' → ')) + '</span>';
  }
  start();
})();
