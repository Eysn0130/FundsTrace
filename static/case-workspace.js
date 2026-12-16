/* Case operations own their request and binding, independently of modal visibility. */
(function (root) {
  'use strict';
  function create(options) {
    const doc = options.document, $ = id => doc.getElementById(id);
    const dialog = $('caseActions');
    let view = 'home', phase = 'idle', context = null, summary = {}, pending = null;
    let result = null, trigger = null, file = null, feedback = '', error = '', refreshError = '', reconcileScope = 'case', savedNote = '';
    // A finished background import the user has not seen yet (its rail mark stays until the dialog shows it).
    let unseen = null;
    const indicator = $('railCaseImport');
    const titles = { new: '新建案件', import: '导入案件包', export: '导出案件包', delete: '删除当前案件' };
    const labels = { new: '创建案件', import: '导入案件包', export: '导出案件包', delete: '确认删除' };
    const count = value => new Intl.NumberFormat('zh-CN').format(value || 0);
    const active = binding => !!binding && options.isCurrent(binding);
    const deletionLocked = () => pending?.view === 'delete' && !pending.committed;
    const capture = () => { context = { ...options.context() }; summary = { ...options.readSummary() }; };
    // A large package can take tens of minutes in one request. Show the time spent so it never reads as stalled.
    const now = options.now || (() => Date.now());
    let elapsedTimer = null;
    const elapsed = ms => {
      const s = Math.floor(ms / 1000), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, pad = n => String(n).padStart(2, '0');
      return h ? `${h} 小时 ${pad(m)} 分` : m ? `${m} 分 ${pad(s % 60)} 秒` : `${s} 秒`;
    };
    const STAGES = { uploading: '正在上传', queued: '正在排队', validating: '第 1/3 步 · 校验案件包',
      writing: '第 2/3 步 · 写入案件数据', rebuilding: '第 3/3 步 · 重建资金关系' };
    const running = () => pending?.view === 'import' && pending.startedAt != null;
    const progressText = () => [STAGES[pending.stage], `已用 ${elapsed(now() - pending.startedAt)}`].filter(Boolean).join(' · ');
    function tick() {
      clearTimeout(elapsedTimer); elapsedTimer = null;
      if (!running()) return;
      $('caseBusy').querySelector('span').textContent = progressText();
      mark();
      elapsedTimer = setTimeout(tick, 1000);
    }
    // The server's stage and elapsed time replace the local estimate at each report.
    const progressFor = job => report => {
      if (pending !== job || !report) return;
      if (report.job_id) job.jobId = report.job_id;
      if (STAGES[report.stage]) job.stage = report.stage;
      // The upload counts too: a later report never moves the start forward.
      if (Number.isFinite(report.elapsed_seconds)) job.startedAt = Math.min(job.startedAt ?? Infinity, now() - report.elapsed_seconds * 1000);
      tick();
    };
    // The rail mark: an import in progress, or a finished one not yet seen. It reopens this dialog.
    let reported = false;
    function mark() {
      if (running() !== reported) { reported = running(); options.importRunning?.(reported); }
      if (!indicator) return;
      const outcome = !running() && unseen ? (phase === 'done' ? 'done' : 'failed') : null;
      indicator.hidden = !running() && !outcome;
      indicator.dataset.state = outcome || 'running';
      // A stable name for assistive technology; the changing progress is only in the tooltip.
      const label = outcome === 'done' ? '案件包已导入，查看结果' : phase === 'unknown' ? '案件包导入结果待核对，查看'
        : outcome ? '案件包导入未完成，查看原因' : running() ? '正在导入案件包，查看进度' : '';
      indicator.setAttribute('aria-label', label);
      indicator.title = running() ? ['正在导入案件包', STAGES[pending.stage]].filter(Boolean).join(' · ') : label;
    }
    // An outcome counts as seen when the user leaves it: closing the dialog, 返回 or 打开案件.
    function seen() {
      if (!unseen) return;
      // An unknown outcome is only forgotten here: the service may still hold its real one.
      const id = unseen; unseen = null; if (phase !== 'unknown') options.dismissImport?.(id); mark();
    }
    function refresh() {
      if (view === 'home' && !pending) capture();
      dialog.dataset.phase = phase;
      dialog.setAttribute('aria-busy', String(!!pending));
      if (deletionLocked()) dialog.setAttribute('data-capture-locked', '');
      else dialog.removeAttribute('data-capture-locked');
      $('caseClose').disabled = $('caseCloseFooter').disabled = deletionLocked();
      $('caseContext').textContent = `当前案件：${summary.name || '未选择案件'} · 画布：${summary.canvasName || '默认画布'}`;
      const flows = summary.flows == null ? '流水笔数待定' : `流水 ${count(summary.flows)} 笔`;
      $('caseCounts').textContent = `${flows} · 账户 ${count(summary.accounts)} 个`;
      $('caseHome').hidden = view !== 'home';
      $('caseHomeFooter').hidden = view !== 'home';
      $('caseDetail').hidden = view === 'home';
      $('caseDetailFooter').hidden = view === 'home';
      $('caseDetailTitle').textContent = titles[view] || '';
      $('caseDetailHelp').textContent = ({
        new: '创建独立案件，现有案件的数据和画布继续保留。',
        import: '案件包会导入为新案件；同名案件自动编号。',
        export: '导出整个案件的已保存数据与命名画布。原始上传文件不包含在案件包内。',
        delete: `将永久删除「${summary.name}」及其全部数据，无法恢复。`,
      })[view] || '';
      $('caseNameGroup').hidden = view !== 'new' || phase === 'done';
      $('caseFileGroup').hidden = view !== 'import' || phase === 'done';
      $('caseExportGroup').hidden = view !== 'export' || phase === 'done';
      $('caseDeleteGroup').hidden = view !== 'delete' || phase === 'done';
      $('caseFileName').textContent = file?.name || '尚未选择案件包';
      $('caseCanvasNameGroup').hidden = !($('caseSaveCanvas').checked && !context?.canvasId);
      $('caseDeleteScope').textContent = `${flows}、导入批次、账户资料与照片、全部画布及追踪记录。`;
      $('caseResult').hidden = phase !== 'done';
      $('caseResultText').textContent = result ? `「${result.name}」${view === 'new' ? '已创建' : '已导入'}${result.flows != null ? ` · ${count(result.flows)} 笔流水` : ''}` : '';
      $('caseOpenResult').hidden = !result || phase !== 'done';
      $('caseFeedback').textContent = feedback;
      $('caseError').textContent = error;
      $('caseError').hidden = !error;
      $('caseBusy').hidden = !pending;
      if (!running()) {
        if (elapsedTimer) { clearTimeout(elapsedTimer); elapsedTimer = null; }
        $('caseBusy').querySelector('span').textContent = '正在处理…';
      }
      mark();
      for (const id of ['btnNewCase', 'btnImportCase', 'btnExportCase', 'btnDelCase', 'caseChooseFile',
        'caseName', 'caseSaveCanvas', 'caseCanvasName', 'caseOpenResult', 'caseBack']) $(id).disabled = !!pending;
      $('btnDelCase').disabled = !!pending || !!summary.defaultCase;
      $('btnDelCase').title = summary.defaultCase ? '默认案件不可删除' : '删除当前案件及全部数据';
      $('caseSubmit').disabled = !!pending || phase === 'done';
      $('caseSubmit').classList.toggle('danger', view === 'delete' && phase !== 'unknown');
      $('caseSubmitLabel').textContent = phase === 'unknown' ? (reconcileScope === 'canvas' ? '核对画布列表' : '核对案件列表') : labels[view] || '';
      options.onState?.();
    }
    function home() {
      if (pending) return;
      seen();
      view = 'home'; phase = 'idle'; result = null; feedback = ''; error = ''; refreshError = ''; file = null; savedNote = '';
      $('casePkgFile').value = ''; capture(); refresh();
      $('btnNewCase').focus();
    }
    function choose(action) {
      // An unseen outcome stays in view until the user leaves it (返回 or closing).
      if (pending || unseen) return;
      capture();
      if (action === 'delete' && summary.defaultCase) return;
      view = action; phase = 'idle'; result = null; error = ''; refreshError = ''; feedback = ''; file = null; savedNote = '';
      $('caseName').value = ''; $('caseCanvasName').value = '';
      $('caseSaveCanvas').checked = false; $('casePkgFile').value = '';
      refresh();
      (action === 'new' ? $('caseName') : action === 'delete' ? $('caseBack') : $('caseSubmit')).focus();
    }
    function open(button) {
      trigger = button || trigger;
      if (!pending && phase === 'done' && !result) home();
      // An import makes a new case: its view follows the current binding, whatever it was when the import began.
      if (!context || view === 'home' || view === 'import' && !pending) capture();
      // A running import keeps its own binding; the heading still shows the current case.
      else if (view === 'import') summary = { ...options.readSummary() };
      refresh();
      if (!dialog.open) dialog.showModal();
    }
    function close() { if (!deletionLocked() && dialog.open) dialog.close(); }
    function revoke() {
      // A closed dialog does not cancel a request which may already be committed.
      close();
      if (!pending && !unseen && phase !== 'done' && phase !== 'unknown') {
        view = 'home'; context = null; phase = 'idle'; file = null; error = ''; feedback = '';
      }
    }
    async function submit() {
      if (pending || view === 'home' || phase === 'done') return;
      if (phase === 'unknown') {
        pending = { reconcile: true }; refresh();
        try {
          const items = reconcileScope === 'canvas' ? await options.listCanvases(context) : await options.listCases();
          feedback = `${reconcileScope === 'canvas' ? '已保存画布' : '当前案件'}：${items.map(item => item.name).join('、') || '无'}。请核对后再返回；系统不会重复提交。`;
        } catch (_) { feedback = '列表暂时无法读取，请恢复连接后再次核对。'; }
        finally { pending = null; refresh(); }
        return;
      }
      if (!active(context)) { error = '当前案件或画布已变化，请返回后重新选择操作。'; phase = 'error'; refresh(); return; }
      const name = $('caseName').value.trim();
      if (view === 'new' && !name) { error = '请输入案件名称'; phase = 'error'; refresh(); $('caseName').focus(); return; }
      if (view === 'import' && (!file || !/\.(fundcase|zip)$/i.test(file.name))) {
        error = '请选择 .fundcase 或 .zip 案件包'; phase = 'error'; refresh(); return;
      }
      const save = view === 'export' && $('caseSaveCanvas').checked;
      const canvasName = $('caseCanvasName').value.trim();
      if (save && !context.canvasId && !canvasName) {
        error = '请为当前画布填写名称'; phase = 'error'; refresh(); $('caseCanvasName').focus(); return;
      }
      const job = { view, context: { ...context }, file, name, mutationSent: false, committed: false, saving: false };
      pending = job; phase = 'pending'; error = ''; refreshError = '';
      feedback = ({ new: '正在创建案件…', import: '正在导入案件包。大案件可能需要数十分钟，请勿关闭软件。', export: '正在生成案件包…', delete: '正在删除案件…' })[view];
      if (view === 'import') { job.startedAt = now(); job.stage = 'uploading'; }
      await run(job, { save, canvasName });
    }
    async function run(job, { save = false, canvasName = '' } = {}) {
      tick(); refresh();
      try {
        if (job.view === 'delete') {
          if (!await options.canLeave(job.context) || !active(job.context)) {
            phase = 'idle'; feedback = ''; return;
          }
          job.mutationSent = true;
          refresh();
          const deleted = await options.deleteCase(job.context.caseId);
          job.committed = true;
          phase = 'done'; feedback = `案件已删除 · ${count(deleted.deleted_flows)} 笔流水`;
          try { await options.listCases(); } catch (_) { refreshError = '案件列表刷新失败'; feedback += '。案件列表刷新失败，请重新打开软件后核对。'; }
          if (active(job.context)) await options.openCase(1, job.context, { discardApproved: true });
        } else if (job.view === 'new' || job.view === 'import') {
          job.mutationSent = true;
          refresh();
          const value = job.view === 'new' ? await options.createCase(job.name)
            : job.jobId ? await options.watchImport(job.jobId, progressFor(job)) : await options.importCase(job.file, progressFor(job));
          job.committed = true;
          result = { id: value.id ?? value.case_id, name: value.name, ...(value.flows != null ? { flows: value.flows } : {}) };
          phase = 'done'; feedback = '打开案件后开始工作。当前编辑内容继续保留。';
          try { await options.listCases(); } catch (_) { refreshError = '案件列表刷新失败'; feedback = '案件已保存；案件列表刷新失败，可稍后重新打开软件查看。'; }
          if (job.view === 'new' && options.autoOpenCreated && active(job.context)) {
            if (await options.openCase(result.id, job.context)) close();
          }
        } else {
          if (save) {
            feedback = '正在保存当前画布…'; refresh();
            job.saving = true;
            await options.saveCanvas(job.context, canvasName || summary.canvasName);
            job.saving = false;
            savedNote = '当前画布形态已保存。';
            // Export retries must not repeat an already committed default-canvas clone.
            $('caseSaveCanvas').checked = false;
          }
          if (!active(job.context)) { phase = 'error'; error = '案件或画布已变化，导出已停止。'; feedback = ''; return; }
          feedback = savedNote + '正在生成案件包…'; refresh();
          const value = await options.exportCase(job.context.caseId);
          if (!active(job.context)) { phase = 'error'; error = '案件或画布已变化，未下载旧案件包。'; feedback = ''; return; }
          await options.download(value.blob, value.filename);
          phase = 'done'; feedback = '案件包已生成并交给浏览器下载。';
        }
      } catch (failure) {
        // Transport/5xx after a write is not proof that the transaction failed.
        if (job.committed) { phase = 'done'; refreshError = '界面刷新失败'; error = '操作已完成，界面刷新失败。请重新打开案件。'; return; }
        const unknown = (job.mutationSent || job.saving && failure?.writeSent) && !(failure?.status >= 400 && failure.status < 500);
        phase = unknown ? 'unknown' : 'error'; feedback = savedNote;
        reconcileScope = job.saving ? 'canvas' : 'case';
        error = unknown ? (job.saving ? '画布保存结果尚未确认，未继续导出。请先核对画布列表。' : '操作结果尚未确认。请先核对案件列表，避免重复提交。')
          : String(failure?.message || '操作失败，请重试').slice(0, 300);
      } finally {
        pending = null;
        // A definite outcome of a background import is shown once: now if the dialog is open, else from the rail.
        if (job.view === 'import' && job.jobId && ['done', 'error', 'unknown'].includes(phase)) {
          unseen = job.jobId;
          if (!dialog.open) options.notify?.(...({ done: ['案件包已导入，可从左侧导航查看结果', 'ok'],
            unknown: ['案件包导入结果待核对，可从左侧导航查看', 'warn'] })[phase] || ['案件包导入未完成，可从左侧导航查看原因', 'err']);
        }
        refresh();
      }
    }
    // After a reload: attach to the import still running, or show the last one's outcome once.
    function resumeImport(jobs) {
      if (pending || unseen || !jobs) return;
      const current = jobs.active, last = jobs.last;
      if (current?.job_id) {
        capture(); view = 'import'; phase = 'pending'; result = null; error = ''; refreshError = ''; file = null;
        feedback = '正在导入案件包。大案件可能需要数十分钟，请勿关闭软件。';
        const job = { view: 'import', context: { ...context }, file: null, mutationSent: true, committed: false, saving: false,
          jobId: current.job_id, stage: current.stage, startedAt: now() - (current.elapsed_seconds || 0) * 1000 };
        pending = job;
        return run(job);
      }
      if (last?.job_id && (last.stage === 'done' || last.stage === 'failed')) {
        capture(); view = 'import'; file = null; refreshError = ''; unseen = last.job_id;
        if (last.stage === 'done') {
          result = { id: last.case_id, name: last.name, ...(last.flows != null ? { flows: last.flows } : {}) };
          phase = 'done'; error = ''; feedback = '打开案件后开始工作。当前编辑内容继续保留。';
        } else { result = null; phase = 'error'; feedback = ''; error = String(last.error || '案件包导入未完成').slice(0, 300); }
        refresh();
      }
    }
    for (const [id, action] of [['btnNewCase', 'new'], ['btnImportCase', 'import'], ['btnExportCase', 'export'], ['btnDelCase', 'delete']]) {
      $(id).onclick = () => choose(action);
    }
    $('caseChooseFile').onclick = () => { if (!pending) $('casePkgFile').click(); };
    $('casePkgFile').onchange = () => {
      if (pending || view !== 'import') return;
      file = $('casePkgFile').files?.[0] || null; phase = 'idle'; error = ''; refresh();
    };
    $('caseSaveCanvas').onchange = () => { if (!pending) refresh(); };
    $('caseSubmit').onclick = () => submit();
    $('caseBack').onclick = home;
    $('caseClose').onclick = $('caseCloseFooter').onclick = close;
    $('caseOpenResult').onclick = async () => {
      if (pending || !result) return;
      // Opening a completed operation is a new, explicit user action in the current binding.
      const binding = { ...options.context() };
      pending = { opening: true }; refresh();
      seen();
      try {
        if (await options.openCase(result.id, binding)) { close(); pending = null; home(); }
      } catch (failure) { error = String(failure?.message || '打开案件失败'); }
      finally { pending = null; refresh(); }
    };
    for (const id of ['caseName', 'caseCanvasName']) $(id).addEventListener('keydown', event => {
      if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); submit(); }
    });
    dialog.addEventListener('close', () => {
      seen();
      if (doc.querySelector('dialog[open]')) return;
      // The rail mark hides once its outcome is seen; focus then returns to the cases entry.
      const target = trigger?.isConnected && !trigger.hidden ? trigger : doc.querySelector('[data-nav-page="cases"]') || trigger;
      target?.focus?.();
    });
    dialog.addEventListener('cancel', event => { if (deletionLocked()) event.preventDefault(); });
    indicator?.addEventListener('click', () => open(indicator));
    return { open, refresh, revoke, submit, resumeImport, importing: () => running(),
      status: () => ({ view, phase, pending: !!pending, sent: !!pending?.mutationSent, refreshError,
      context: context ? { ...context } : null, result: result ? { ...result } : null, dialogOpen: dialog.open }) };
  }
  root.FundsCaseWorkspace = { create };
})(typeof window === 'undefined' ? globalThis : window);
