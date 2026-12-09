(() => {
  'use strict';

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const state = { token: localStorage.getItem('flowops_token') || '', user: null, workflows: [], executions: [], events: [], activeView: 'dashboard', refreshTimer: null };

  const sampleSteps = [
    { action: 'set', key: 'customer_name', value: 'Acme Industries' },
    { action: 'set', key: 'monthly_fee', value: 125 },
    { action: 'set', key: 'seats', value: 8 },
    { action: 'math', key: 'invoice_total', operation: 'multiply', left: '{{monthly_fee}}', right: '{{seats}}' },
    { action: 'assert', key: 'invoice_total', equals: 1000 },
    { action: 'log', message: 'Invoice validated for {{customer_name}}. Total: {{invoice_total}}.' }
  ];

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  }
  function formatDate(value, withTime = true) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '—';
    return new Intl.DateTimeFormat(undefined, withTime ? { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' } : { month: 'short', day: 'numeric', year: 'numeric' }).format(date);
  }
  function relativeTime(value) {
    if (!value) return 'Not scheduled';
    const seconds = Math.round((new Date(value).getTime() - Date.now()) / 1000);
    if (seconds < 0) return 'Due now';
    if (seconds < 60) return `In ${seconds}s`;
    if (seconds < 3600) return `In ${Math.round(seconds / 60)}m`;
    if (seconds < 86400) return `In ${Math.round(seconds / 3600)}h`;
    return formatDate(value);
  }
  function statusBadge(status) {
    const normalized = ['queued', 'running', 'succeeded', 'failed'].includes(status) ? status : 'disabled';
    return `<span class="status-badge status-${normalized}">${escapeHtml(normalized)}</span>`;
  }
  function showToast(message, type = 'success') {
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.textContent = message;
    $('#toast-region').appendChild(toast);
    window.setTimeout(() => toast.remove(), 3600);
  }
  async function api(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    const response = await fetch(path, { ...options, headers });
    if (response.status === 401 && !path.startsWith('/api/auth/login')) {
      logout(false);
      throw new Error('Your session expired. Please sign in again.');
    }
    if (response.status === 204) return null;
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
    return body;
  }
  function setLoginError(message = '') { $('#login-error').textContent = message; }
  function showApp(user) {
    state.user = user;
    $('#login-screen').classList.add('hidden');
    $('#app-shell').classList.remove('hidden');
    $('#user-name').textContent = user.username || 'Admin';
    $('#user-avatar');
    loadAll();
    if (state.refreshTimer) clearInterval(state.refreshTimer);
    state.refreshTimer = window.setInterval(() => {
      if (state.token && !document.hidden) refreshCurrentView();
    }, 7000);
  }
  function logout(showMessage = true) {
    state.token = '';
    localStorage.removeItem('flowops_token');
    if (state.refreshTimer) clearInterval(state.refreshTimer);
    $('#app-shell').classList.add('hidden');
    $('#login-screen').classList.remove('hidden');
    $('#login-password').value = '';
    setLoginError(showMessage ? 'You have been signed out.' : '');
    $('#sidebar').classList.remove('open');
  }
  async function handleLogin(event) {
    event.preventDefault();
    const button = $('button[type="submit"]', $('#login-form'));
    button.disabled = true;
    button.textContent = 'Signing in…';
    setLoginError('');
    try {
      const result = await api('/api/auth/login', {
        method: 'POST', body: JSON.stringify({ username: $('#login-username').value.trim(), password: $('#login-password').value })
      });
      state.token = result.access_token;
      localStorage.setItem('flowops_token', state.token);
      showApp(result.user);
    } catch (error) {
      setLoginError(error.message || 'Unable to sign in.');
    } finally {
      button.disabled = false;
      button.innerHTML = 'Sign in <span aria-hidden="true">→</span>';
    }
  }

  async function loadAll() {
    try {
      const [dashboard, workflows, executions, events] = await Promise.all([
        api('/api/dashboard'), api('/api/workflows'), api('/api/executions?limit=100'), api('/api/events?limit=100')
      ]);
      state.workflows = workflows;
      state.executions = executions;
      state.events = events;
      renderDashboard(dashboard);
      renderWorkflows();
      renderExecutions();
      renderActivity();
      $('#nav-workflow-count').textContent = workflows.length;
    } catch (error) {
      showToast(error.message, 'error');
    }
  }
  async function refreshCurrentView() {
    try {
      const [dashboard, workflows, executions, events] = await Promise.all([
        api('/api/dashboard'), api('/api/workflows'), api('/api/executions?limit=100'), api('/api/events?limit=100')
      ]);
      state.workflows = workflows;
      state.executions = executions;
      state.events = events;
      renderDashboard(dashboard);
      renderWorkflows();
      renderExecutions();
      renderActivity();
      $('#nav-workflow-count').textContent = workflows.length;
    } catch (error) {
      if (state.token) console.warn('Refresh failed:', error.message);
    }
  }
  function renderDashboard(data) {
    $('#metric-workflows').textContent = data.total_workflows;
    $('#metric-active').textContent = data.active_workflows;
    $('#metric-today').textContent = data.executions_today;
    $('#metric-success').innerHTML = `${Number(data.success_rate).toFixed(1)}<small>%</small>`;
    $('#sidebar-worker').textContent = data.worker_online ? 'Online' : 'Offline';
    $('#sidebar-worker').className = `service-state ${data.worker_online ? '' : 'offline'}`;
    $('#sidebar-scheduler').textContent = data.scheduler_online ? 'Online' : 'Offline';
    $('#sidebar-scheduler').className = `service-state ${data.scheduler_online ? '' : 'offline'}`;
    setHealthPill('worker-health-pill', data.worker_online);
    setHealthPill('scheduler-health-pill', data.scheduler_online);
    $('#queue-depth').textContent = data.queue_depth < 0 ? 'Unavailable' : `${data.queue_depth} pending`;
    const rows = data.recent_executions || [];
    $('#dashboard-recent').innerHTML = rows.length ? executionTable(rows, true) : '<div class="empty-state">No executions yet. Run a workflow to see activity here.</div>';
  }
  function setHealthPill(id, online) {
    const element = $(`#${id}`);
    element.textContent = online ? 'Healthy' : 'Offline';
    element.className = `health-pill ${online ? 'healthy' : 'offline'}`;
  }
  function executionTable(rows, compact = false) {
    const columns = compact
      ? `<thead><tr><th>Workflow</th><th>Started</th><th>Status</th></tr></thead>`
      : `<thead><tr><th>Execution</th><th>Workflow</th><th>Trigger</th><th>Progress</th><th>Created</th><th>Status</th></tr></thead>`;
    const body = rows.map(item => compact
      ? `<tr data-execution="${item.id}"><td><div class="table-primary">${escapeHtml(item.workflow_name)}</div><div class="table-secondary">#${item.id}</div></td><td>${escapeHtml(formatDate(item.created_at))}</td><td>${statusBadge(item.status)}</td></tr>`
      : `<tr data-execution="${item.id}"><td class="table-primary">#${item.id}</td><td><div class="table-primary">${escapeHtml(item.workflow_name)}</div></td><td>${escapeHtml(item.trigger_type)}</td><td>${item.completed_steps}/${item.total_steps} steps</td><td>${escapeHtml(formatDate(item.created_at))}</td><td>${statusBadge(item.status)}</td></tr>`
    ).join('');
    return `<table class="data-table">${columns}<tbody>${body}</tbody></table>`;
  }

  function renderWorkflows() {
    const query = ($('#workflow-search')?.value || '').trim().toLowerCase();
    const filter = $('#workflow-filter')?.value || 'all';
    const filtered = state.workflows.filter(item => {
      const matchesQuery = `${item.name} ${item.description}`.toLowerCase().includes(query);
      const matchesFilter = filter === 'all' || (filter === 'enabled' ? item.enabled : !item.enabled);
      return matchesQuery && matchesFilter;
    });
    $('#workflow-result-count').textContent = `${filtered.length} workflow${filtered.length === 1 ? '' : 's'}`;
    if (!filtered.length) {
      $('#workflow-grid').innerHTML = `<div class="empty-state">${state.workflows.length ? 'No workflows match your filters.' : 'No workflows yet. Create one to get started.'}</div>`;
      return;
    }
    $('#workflow-grid').innerHTML = filtered.map(item => `
      <article class="workflow-card">
        <div class="workflow-card-top">
          <div class="workflow-symbol">◇</div>
          <div class="workflow-title-wrap"><h3>${escapeHtml(item.name)}</h3><p>${escapeHtml(item.description || 'No description provided.')}</p></div>
          <div class="workflow-toggle"><button class="mini-switch ${item.enabled ? 'on' : ''}" data-toggle-workflow="${item.id}" aria-label="Toggle ${escapeHtml(item.name)}" aria-pressed="${item.enabled}"></button></div>
        </div>
        <div class="workflow-meta">
          <div class="workflow-meta-item"><span>TRIGGER</span><strong>${item.interval_seconds ? `Every ${formatInterval(item.interval_seconds)}` : 'Manual'}</strong></div>
          <div class="workflow-meta-item"><span>STEPS</span><strong>${item.steps.length} actions</strong></div>
          <div class="workflow-meta-item"><span>MAX RETRIES</span><strong>${item.max_retries}</strong></div>
          <div class="workflow-meta-item"><span>STATUS</span><strong>${item.enabled ? 'Enabled' : 'Disabled'}</strong></div>
        </div>
        <div class="workflow-card-footer"><span class="step-count">${item.interval_seconds ? `Next run ${escapeHtml(relativeTime(item.next_run_at))}` : 'On-demand workflow'}</span><div class="card-actions"><button class="small-action" data-edit-workflow="${item.id}">Edit</button><button class="small-action danger" data-delete-workflow="${item.id}">Delete</button><button class="small-action run-action" data-run-workflow="${item.id}" ${item.enabled ? '' : 'disabled'}>▶ Run</button></div></div>
      </article>`).join('');
  }
  function formatInterval(seconds) {
    if (seconds % 86400 === 0) return `${seconds / 86400} day${seconds / 86400 === 1 ? '' : 's'}`;
    if (seconds % 3600 === 0) return `${seconds / 3600} hour${seconds / 3600 === 1 ? '' : 's'}`;
    if (seconds % 60 === 0) return `${seconds / 60} min`;
    return `${seconds}s`;
  }
  function renderExecutions() {
    const query = ($('#execution-search')?.value || '').trim().toLowerCase();
    const filter = $('#execution-filter')?.value || 'all';
    const rows = state.executions.filter(item => {
      const matches = `${item.id} ${item.workflow_name}`.toLowerCase().includes(query);
      return matches && (filter === 'all' || item.status === filter);
    });
    $('#execution-table').innerHTML = rows.length ? executionTable(rows) : '<div class="empty-state">No executions found. Run a workflow to create your first execution.</div>';
  }
  function renderActivity() {
    const iconFor = type => type.includes('failed') ? '!' : type.includes('succeeded') ? '✓' : type.includes('queued') ? '↗' : type.includes('deleted') ? '−' : '◇';
    const toneFor = type => type.includes('failed') ? 'error' : type.includes('succeeded') ? 'success' : type.includes('queued') ? 'queue' : '';
    $('#activity-list').innerHTML = state.events.length ? state.events.map(item => `
      <div class="activity-item"><div class="activity-mark ${toneFor(item.event_type)}">${iconFor(item.event_type)}</div><div class="activity-copy"><strong>${escapeHtml(item.message)}</strong><small>${escapeHtml(item.event_type)} · Event #${item.id}</small></div><div class="activity-time">${escapeHtml(formatDate(item.created_at))}</div></div>`).join('') : '<div class="empty-state">No activity has been recorded yet.</div>';
  }

  function switchView(name) {
    if (!['dashboard', 'workflows', 'executions', 'activity'].includes(name)) return;
    state.activeView = name;
    $$('.view').forEach(view => view.classList.toggle('active-view', view.id === `view-${name}`));
    $$('.nav-link').forEach(link => link.classList.toggle('active', link.dataset.view === name));
    const titles = { dashboard: 'Overview', workflows: 'Workflows', executions: 'Executions', activity: 'Activity log' };
    $('#breadcrumb-current').textContent = titles[name];
    $('#sidebar').classList.remove('open');
  }
  function openModal(id) { $(`#${id}`).classList.remove('hidden'); document.body.style.overflow = 'hidden'; }
  function closeModals() { $$('.modal-backdrop').forEach(modal => modal.classList.add('hidden')); document.body.style.overflow = ''; }
  function openWorkflowModal(workflow = null) {
    $('#workflow-form').reset();
    $('#workflow-id').value = workflow ? workflow.id : '';
    $('#workflow-modal-title').textContent = workflow ? 'Edit workflow' : 'Create workflow';
    $('#workflow-name').value = workflow?.name || '';
    $('#workflow-description').value = workflow?.description || '';
    $('#workflow-interval').value = workflow?.interval_seconds ? String(workflow.interval_seconds) : '';
    $('#workflow-retries').value = String(workflow?.max_retries ?? 1);
    $('#workflow-enabled').checked = workflow?.enabled ?? true;
    $('#workflow-steps').value = JSON.stringify(workflow?.steps || sampleSteps, null, 2);
    $('#workflow-form-error').textContent = '';
    $('#workflow-save').disabled = false;
    openModal('workflow-modal');
    setTimeout(() => $('#workflow-name').focus(), 50);
  }
  async function saveWorkflow(event) {
    event.preventDefault();
    const errorBox = $('#workflow-form-error');
    errorBox.textContent = '';
    let steps;
    try { steps = JSON.parse($('#workflow-steps').value); }
    catch (error) { errorBox.textContent = `Steps JSON is invalid: ${error.message}`; return; }
    if (!Array.isArray(steps)) { errorBox.textContent = 'Execution steps must be a JSON array.'; return; }
    const payload = {
      name: $('#workflow-name').value.trim(), description: $('#workflow-description').value.trim(),
      enabled: $('#workflow-enabled').checked, interval_seconds: $('#workflow-interval').value ? Number($('#workflow-interval').value) : null,
      max_retries: Number($('#workflow-retries').value), steps
    };
    const id = $('#workflow-id').value;
    const button = $('#workflow-save');
    button.disabled = true; button.textContent = 'Saving…';
    try {
      await api(id ? `/api/workflows/${id}` : '/api/workflows', { method: id ? 'PUT' : 'POST', body: JSON.stringify(payload) });
      closeModals(); showToast(id ? 'Workflow updated successfully.' : 'Workflow created successfully.'); await refreshCurrentView();
    } catch (error) { errorBox.textContent = error.message; }
    finally { button.disabled = false; button.innerHTML = 'Save workflow <span>→</span>'; }
  }
  async function toggleWorkflow(id) {
    const workflow = state.workflows.find(item => item.id === id);
    if (!workflow) return;
    const payload = { name: workflow.name, description: workflow.description, enabled: !workflow.enabled,
      interval_seconds: workflow.interval_seconds, max_retries: workflow.max_retries, steps: workflow.steps };
    try { await api(`/api/workflows/${id}`, { method: 'PUT', body: JSON.stringify(payload) }); showToast(`Workflow ${payload.enabled ? 'enabled' : 'disabled'}.`); await refreshCurrentView(); }
    catch (error) { showToast(error.message, 'error'); }
  }
  async function runWorkflow(id) {
    const workflow = state.workflows.find(item => item.id === id);
    if (!workflow) return;
    try {
      const execution = await api(`/api/workflows/${id}/run`, { method: 'POST', body: JSON.stringify({ input_data: {} }) });
      showToast(`Execution #${execution.id} added to the queue.`);
      switchView('executions');
      await refreshCurrentView();
    } catch (error) { showToast(error.message, 'error'); }
  }
  async function deleteWorkflow(id) {
    const workflow = state.workflows.find(item => item.id === id);
    if (!workflow || !window.confirm(`Delete "${workflow.name}"? Execution history will be retained.`)) return;
    try { await api(`/api/workflows/${id}`, { method: 'DELETE' }); showToast('Workflow deleted.'); await refreshCurrentView(); }
    catch (error) { showToast(error.message, 'error'); }
  }
  async function openExecutionDetail(id) {
    openModal('detail-modal');
    $('#detail-title').textContent = `Execution #${id}`;
    $('#detail-subtitle').textContent = 'Run information and step output.';
    $('#detail-content').innerHTML = '<div class="loading-state">Loading execution…</div>';
    try {
      const item = await api(`/api/executions/${id}`);
      $('#detail-subtitle').textContent = `${item.workflow_name} · ${formatDate(item.created_at)}`;
      const logMarkup = (item.logs || []).length ? item.logs.map((log, index) => `
        <div class="log-entry"><span class="log-step">${log.step ? `STEP ${log.step}` : log.level.toUpperCase()}</span><span class="log-message">${escapeHtml(log.message)}</span><span class="log-time">${escapeHtml(formatDate(log.at))}</span></div>`).join('') : '<div class="empty-state">No log entries yet. The worker may not have started.</div>';
      const resultMarkup = item.result ? `<h3 class="detail-section-title">Final context</h3><pre class="result-json">${escapeHtml(JSON.stringify(item.result, null, 2))}</pre>` : '';
      $('#detail-content').innerHTML = `
        <div class="detail-summary"><div class="detail-stat"><span>STATUS</span><strong>${statusBadge(item.status)}</strong></div><div class="detail-stat"><span>PROGRESS</span><strong>${item.completed_steps}/${item.total_steps} steps</strong></div><div class="detail-stat"><span>ATTEMPTS</span><strong>${item.attempts}</strong></div><div class="detail-stat"><span>TRIGGER</span><strong>${escapeHtml(item.trigger_type)}</strong></div><div class="detail-stat"><span>STARTED</span><strong>${escapeHtml(formatDate(item.started_at))}</strong></div><div class="detail-stat"><span>FINISHED</span><strong>${escapeHtml(formatDate(item.finished_at))}</strong></div></div>
        ${item.error_message ? `<div class="form-error">${escapeHtml(item.error_message)}</div>` : ''}
        <h3 class="detail-section-title">Execution log</h3><div class="log-list">${logMarkup}</div>${resultMarkup}`;
    } catch (error) { $('#detail-content').innerHTML = `<div class="form-error">${escapeHtml(error.message)}</div>`; }
  }

  function bindEvents() {
    $('#login-form').addEventListener('submit', handleLogin);
    $('#logout-button').addEventListener('click', () => logout(true));
    $('#refresh-button').addEventListener('click', refreshCurrentView);
    $('#execution-refresh').addEventListener('click', refreshCurrentView);
    $('#activity-refresh').addEventListener('click', refreshCurrentView);
    $('#mobile-menu').addEventListener('click', () => $('#sidebar').classList.toggle('open'));
    $$('.nav-link').forEach(link => link.addEventListener('click', () => switchView(link.dataset.view)));
    $$('[data-nav]').forEach(button => button.addEventListener('click', () => switchView(button.dataset.nav)));
    $$('[data-action="create-workflow"]').forEach(button => button.addEventListener('click', () => openWorkflowModal()));
    $$('[data-close-modal]').forEach(button => button.addEventListener('click', closeModals));
    $$('.modal-backdrop').forEach(backdrop => backdrop.addEventListener('click', event => { if (event.target === backdrop) closeModals(); }));
    $('#workflow-form').addEventListener('submit', saveWorkflow);
    $('#load-template').addEventListener('click', () => { $('#workflow-steps').value = JSON.stringify(sampleSteps, null, 2); });
    $('#workflow-search').addEventListener('input', renderWorkflows);
    $('#workflow-filter').addEventListener('change', renderWorkflows);
    $('#execution-search').addEventListener('input', renderExecutions);
    $('#execution-filter').addEventListener('change', renderExecutions);
    document.addEventListener('click', event => {
      const target = event.target.closest('[data-run-workflow],[data-edit-workflow],[data-delete-workflow],[data-toggle-workflow],[data-execution]');
      if (!target) return;
      if (target.dataset.runWorkflow) runWorkflow(Number(target.dataset.runWorkflow));
      else if (target.dataset.editWorkflow) openWorkflowModal(state.workflows.find(item => item.id === Number(target.dataset.editWorkflow)));
      else if (target.dataset.deleteWorkflow) deleteWorkflow(Number(target.dataset.deleteWorkflow));
      else if (target.dataset.toggleWorkflow) toggleWorkflow(Number(target.dataset.toggleWorkflow));
      else if (target.dataset.execution) openExecutionDetail(Number(target.dataset.execution));
    });
    document.addEventListener('keydown', event => { if (event.key === 'Escape') closeModals(); });
  }

  async function init() {
    bindEvents();
    if (!state.token) return;
    try {
      const user = await api('/api/auth/me');
      showApp(user);
    } catch (error) {
      logout(false);
    }
  }

  init();
})();
