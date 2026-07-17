/* ═══════════════════════════════════════════════
   StockLens — Frontend Application Logic
   ═══════════════════════════════════════════════ */

const API = '';  // Same origin

// ─────────────────────────────────────────────
// State
// ─────────────────────────────────────────────
let allRecommendations = [];
let allVideos = [];
let pollingIntervals = {};
let logPollingIntervals = {};  // video log polling

// ─────────────────────────────────────────────
// Init
// ─────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  initTabs();
  await checkSettings();
  await loadStats();
  await loadRecentRecs();
  
  const providerSelect = document.getElementById('api-provider-select');
  if (providerSelect) {
    providerSelect.addEventListener('change', updateProviderLink);
  }

  setInterval(loadStats, 15000);
});

function updateProviderLink() {
  const provider = document.getElementById('api-provider-select').value;
  const link = document.getElementById('get-key-link');
  if (provider === 'groq') {
    link.href = 'https://console.groq.com/keys';
    link.innerHTML = 'Get Free Groq Key ↗';
  } else {
    link.href = 'https://aistudio.google.com/app/apikey';
    link.innerHTML = 'Get Free Gemini Key ↗';
  }
}

// ─────────────────────────────────────────────
// Tab Navigation
// ─────────────────────────────────────────────
function initTabs() {
  document.querySelectorAll('.nav-tab').forEach(tab => {
    tab.addEventListener('click', () => switchTab(tab.dataset.tab));
  });
}

function switchTab(tabName) {
  document.querySelectorAll('.nav-tab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));

  const tab = document.querySelector(`[data-tab="${tabName}"]`);
  const panel = document.getElementById(`panel-${tabName}`);
  if (tab) tab.classList.add('active');
  if (panel) panel.classList.add('active');

  if (tabName === 'videos')          loadVideos();
  if (tabName === 'recommendations') loadRecommendations();
  if (tabName === 'settings')        loadSystemStatus();
  if (tabName === 'dashboard')       { loadStats(); loadRecentRecs(); }
}

// ─────────────────────────────────────────────
// Settings & Provider Management
// ─────────────────────────────────────────────
async function checkSettings() {
  try {
    const res  = await fetch(`${API}/api/settings`);
    const data = await res.json();
    const banner = document.getElementById('api-banner');
    if (!data.has_api_key) {
      banner.style.display = 'flex';
      banner.querySelector('span').textContent = `⚠️ No API key configured. Go to Settings to add one.`;
    } else {
      banner.style.display = 'none';
    }
  } catch (e) { console.warn('Settings check failed:', e); }
}

async function loadSystemStatus() {
  try {
    const res  = await fetch(`${API}/api/settings`);
    const data = await res.json();
    const active   = data.active_provider || data.provider || 'gemini';
    const providers = data.providers || {};

    // Active provider bar
    const pinfo = providers[active] || {};
    setText('active-provider-display', pinfo.name || active);
    setText('active-provider-model',   pinfo.model ? `• ${pinfo.model}` : '');

    // Update each provider card
    for (const [pid, info] of Object.entries(providers)) {
      const badge    = document.getElementById(`pbadge-${pid}`);
      const status   = document.getElementById(`pstatus-${pid}`);
      const card     = document.getElementById(`pcard-${pid}`);
      const activBtn = document.getElementById(`pactivate-${pid}`);
      const setBtn   = document.getElementById(`pbtn-${pid}`);
      if (!badge) continue;

      if (info.is_active) {
        badge.textContent  = '✅ ACTIVE';
        badge.className    = 'provider-badge badge-active';
        card.classList.add('provider-card-active');
        activBtn.style.display = 'none';
        setBtn.textContent = info.has_key ? 'Change Key' : 'Set Key';
      } else if (info.has_key) {
        badge.textContent  = '✓ Ready';
        badge.className    = 'provider-badge badge-ready';
        card.classList.remove('provider-card-active');
        activBtn.style.display = 'inline-flex';
        setBtn.textContent = 'Change Key';
      } else {
        badge.textContent  = 'No Key';
        badge.className    = 'provider-badge badge-none';
        card.classList.remove('provider-card-active');
        activBtn.style.display = 'none';
        setBtn.textContent = 'Set Key';
      }

      if (status) {
        status.textContent = info.has_key
          ? (info.is_active ? `✅ Active • ${info.key_preview}` : `✓ Key set • ${info.key_preview}`)
          : 'No API key set';
      }
    }
  } catch (e) { console.warn('System status failed:', e); }
}

function toggleProviderForm(provider) {
  const form = document.getElementById(`pform-${provider}`);
  if (!form) return;
  const isOpen = form.style.display !== 'none';
  // Close all other forms first
  ['gemini','groq','openai','nvidia'].forEach(p => {
    const f = document.getElementById(`pform-${p}`);
    if (f && p !== provider) f.style.display = 'none';
  });
  form.style.display = isOpen ? 'none' : 'block';
}

function togglePKeyVis(provider) {
  const input = document.getElementById(`pinput-${provider}`);
  if (!input) return;
  input.type = input.type === 'password' ? 'text' : 'password';
}

async function saveProviderKey(provider) {
  const input    = document.getElementById(`pinput-${provider}`);
  const feedback = document.getElementById(`pfeedback-${provider}`);
  const key = input?.value.trim();

  if (!key) { feedback.textContent = 'Please enter an API key.'; feedback.style.color = 'var(--accent-red)'; return; }

  feedback.textContent = '⏳ Validating...';
  feedback.style.color = 'var(--text-secondary)';

  try {
    const res  = await fetch(`${API}/api/settings/api-key`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({provider, api_key: key}),
    });
    const data = await res.json();
    if (res.ok) {
      input.value = '';
      document.getElementById(`pform-${provider}`).style.display = 'none';
      await checkSettings();
      await loadSystemStatus();
      if (data.warning) {
        feedback.textContent = `⚠ ${data.warning}`;
        feedback.style.color = 'var(--accent-amber)';
        toast(`Key saved with warning: ${data.warning}`, 'info');
      } else {
        feedback.textContent = '✓ Saved & activated!';
        feedback.style.color = 'var(--accent-green)';
        toast(`${data.message}`, 'success');
      }
    } else {
      feedback.textContent = `✗ ${data.error}`;
      feedback.style.color = 'var(--accent-red)';
    }
  } catch (e) {
    feedback.textContent = `✗ Network error: ${e.message}`;
    feedback.style.color = 'var(--accent-red)';
  }
}

async function activateProvider(provider) {
  try {
    const res  = await fetch(`${API}/api/settings/activate`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({provider}),
    });
    const data = await res.json();
    if (res.ok) {
      await checkSettings();
      await loadSystemStatus();
      toast(data.message, 'success');
    } else {
      toast(data.error, 'error');
    }
  } catch (e) {
    toast(`Error: ${e.message}`, 'error');
  }
}

// ─────────────────────────────────────────────
// Stats
// ─────────────────────────────────────────────
async function loadStats() {
  try {
    const res = await fetch(`${API}/api/stats`);
    const data = await res.json();

    setText('stat-videos-total', data.videos.total);
    setText('stat-videos-done',  data.videos.done);
    setText('stat-stocks-total', data.recommendations.total);
    setText('stat-buy',          data.recommendations.buy);
    setText('stat-sell',         data.recommendations.sell);
    setText('stat-hold',         data.recommendations.hold + data.recommendations.watch);
  } catch (e) {
    console.warn('Stats load failed:', e);
  }
}

// ─────────────────────────────────────────────
// Videos — Dashboard quick add
// ─────────────────────────────────────────────
async function addVideosFromDash() {
  const input = document.getElementById('dash-url-input');
  const btn = document.getElementById('dash-add-btn');
  const urls = parseUrls(input.value);
  if (!urls.length) { toast('Please paste at least one YouTube URL.', 'error'); return; }

  btn.disabled = true;
  btn.textContent = '⏳ Adding...';

  const result = await addVideoUrls(urls);
  input.value = '';
  btn.disabled = false;
  btn.innerHTML = '<span class="btn-icon">➕</span> Add & Analyze';

  if (result.added.length > 0) {
    toast(`Added ${result.added.length} video(s). Analysis started!`, 'success');
    // Auto-analyze each added video
    for (const v of result.added) {
      analyzeVideo(v.id, false);
    }
  }
  if (result.errors.length > 0) {
    result.errors.forEach(e => toast(`${e.url}: ${e.error}`, 'error'));
  }

  await loadStats();
  await loadRecentRecs();
}

// ─────────────────────────────────────────────
// Videos — Video Library Tab
// ─────────────────────────────────────────────
async function addVideos() {
  const input = document.getElementById('video-url-input');
  const feedback = document.getElementById('add-video-feedback');
  const urls = parseUrls(input.value);

  if (!urls.length) {
    feedback.textContent = 'Please enter at least one YouTube URL.';
    feedback.style.color = 'var(--accent-red)';
    return;
  }

  feedback.textContent = '⏳ Adding videos...';
  feedback.style.color = 'var(--text-secondary)';

  const result = await addVideoUrls(urls);
  input.value = '';

  const msgs = [];
  if (result.added.length > 0) msgs.push(`✓ Added ${result.added.length} video(s)`);
  if (result.errors.length > 0) msgs.push(`✗ ${result.errors.length} error(s)`);
  feedback.textContent = msgs.join(' · ');
  feedback.style.color = result.added.length > 0 ? 'var(--accent-green)' : 'var(--accent-red)';

  await loadVideos();
}

async function addVideoUrls(urls) {
  try {
    const res = await fetch(`${API}/api/videos`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({urls}),
    });
    return await res.json();
  } catch (e) {
    return {added: [], errors: [{url: '(all)', error: e.message}]};
  }
}

async function loadVideos() {
  try {
    const res = await fetch(`${API}/api/videos`);
    allVideos = await res.json();

    const list = document.getElementById('video-list');
    const empty = document.getElementById('video-empty');
    const badge = document.getElementById('video-count-badge');

    badge.textContent = allVideos.length;

    if (allVideos.length === 0) {
      empty.style.display = 'block';
      list.innerHTML = '';
      return;
    }

    empty.style.display = 'none';
    list.innerHTML = '';

    allVideos.forEach(video => {
      list.appendChild(buildVideoCard(video));
      // Poll processing videos
      if (video.status.startsWith('processing')) {
        startPollingVideo(video.id);
      }
    });
  } catch (e) {
    console.warn('Load videos failed:', e);
  }
}

function buildVideoCard(video) {
  const tpl = document.getElementById('video-card-tpl');
  const clone = tpl.content.cloneNode(true);
  const card = clone.querySelector('.video-card');

  card.dataset.videoId = video.id;
  card.id = `video-card-${video.id}`;

  const img = card.querySelector('.video-thumb');
  img.src = video.thumbnail || 'https://img.youtube.com/vi/default/hqdefault.jpg';
  img.alt = video.title || 'Video thumbnail';

  card.querySelector('.video-title').textContent = video.title || video.url;
  card.querySelector('.video-channel').textContent = video.channel || '—';

  const methodBadge = card.querySelector('.video-method-badge');
  if (video.processing_method === 'transcript') methodBadge.textContent = '📝 Transcript';
  else if (video.processing_method === 'audio')  methodBadge.textContent = '🎵 Audio';

  updateVideoCardStatus(card, video);

  // Analyze button
  const analyzeBtn = card.querySelector('.btn-analyze');
  analyzeBtn.onclick = () => analyzeVideo(video.id, true);
  if (video.status.startsWith('processing')) analyzeBtn.disabled = true;

  // Logs button
  const logsBtn = card.querySelector('.btn-logs');
  logsBtn.onclick = () => toggleLogPanel(video.id);

  // Close log panel button
  card.querySelector('.log-clear-btn').onclick = () => toggleLogPanel(video.id, false);

  // Delete button
  card.querySelector('.btn-delete').onclick = () => deleteVideo(video.id);

  return card;
}

function updateVideoCardStatus(card, video) {
  const badge = card.querySelector('.video-status-badge');
  const recsCount = card.querySelector('.video-recs-count');
  const errorMsg = card.querySelector('.video-error-msg');
  const analyzeBtn = card.querySelector('.btn-analyze');

  // Status badge
  badge.className = `video-status-badge status-${video.status.split(':')[0]}`;
  badge.textContent = getStatusLabel(video.status);

  // Recs count
  if (video.recommendations_count > 0) {
    recsCount.textContent = `${video.recommendations_count} stock${video.recommendations_count > 1 ? 's' : ''} found`;
  } else {
    recsCount.textContent = '';
  }

  // Error
  if (video.status === 'error' && video.error_message) {
    errorMsg.style.display = 'block';
    errorMsg.textContent = '⚠ ' + video.error_message;
  } else {
    errorMsg.style.display = 'none';
  }

  // Analyze button state
  if (analyzeBtn) {
    analyzeBtn.disabled = video.status.startsWith('processing');
    analyzeBtn.textContent = video.status === 'done' ? '↻ Re-analyze' : '⚡ Analyze';
  }
}

function getStatusLabel(status) {
  const labels = {
    'pending': '⏸ Pending',
    'processing': '⚙ Processing...',
    'processing:transcript': '📝 Fetching transcript...',
    'processing:audio_download': '⬇ Downloading audio...',
    'processing:audio_analysis': '🎵 Analyzing audio...',
    'processing:analyzing': '🤖 AI extracting stocks...',
    'done': '✓ Done',
    'error': '✗ Error',
  };
  return labels[status] || status;
}

async function analyzeVideo(videoDbId, reload = true) {
  try {
    const res = await fetch(`${API}/api/videos/${videoDbId}/analyze`, {method: 'POST'});
    const data = await res.json();
    if (!res.ok) {
      toast(data.error || 'Failed to start analysis', 'error');
      return;
    }
    toast('Analysis started! Checking for transcript first...', 'info');
    startPollingVideo(videoDbId);
    startLogPolling(videoDbId);   // ← start log polling
    // Auto-open log panel
    setTimeout(() => toggleLogPanel(videoDbId, true), 500);
    if (reload) loadVideos();
  } catch (e) {
    toast(`Error: ${e.message}`, 'error');
  }
}

async function deleteVideo(videoDbId) {
  if (!confirm('Delete this video and all its recommendations?')) return;
  try {
    await fetch(`${API}/api/videos/${videoDbId}`, {method: 'DELETE'});
    stopPollingVideo(videoDbId);
    stopLogPolling(videoDbId);
    toast('Video deleted.', 'info');
    await loadVideos();
    await loadStats();
    await loadRecentRecs();
  } catch (e) {
    toast(`Delete failed: ${e.message}`, 'error');
  }
}

// Polling for live status updates
function startPollingVideo(videoDbId) {
  if (pollingIntervals[videoDbId]) return;
  pollingIntervals[videoDbId] = setInterval(async () => {
    try {
      const res = await fetch(`${API}/api/videos/${videoDbId}`);
      const video = await res.json();

      const card = document.getElementById(`video-card-${videoDbId}`);
      if (card) updateVideoCardStatus(card, video);

      if (!video.status.startsWith('processing')) {
        stopPollingVideo(videoDbId);
        stopLogPolling(videoDbId);   // ← stop log polling on completion
        await loadStats();
        await loadRecentRecs();

        if (video.status === 'done') {
          toast(`✓ "${truncate(video.title, 40)}" — ${video.recommendations_count} stocks extracted!`, 'success');
        } else if (video.status === 'error') {
          toast(`✗ "${truncate(video.title, 40)}" — ${video.error_message}`, 'error');
        }
      }
    } catch (e) {
      stopPollingVideo(videoDbId);
    }
  }, 3000);
}

function stopPollingVideo(videoDbId) {
  if (pollingIntervals[videoDbId]) {
    clearInterval(pollingIntervals[videoDbId]);
    delete pollingIntervals[videoDbId];
  }
}

// ─────────────────────────────────────────────
// Live Log Panel
// ─────────────────────────────────────────────
function toggleLogPanel(videoDbId, forceOpen) {
  const card = document.getElementById(`video-card-${videoDbId}`);
  if (!card) return;
  const panel = card.querySelector('.video-log-panel');
  if (!panel) return;
  const isOpen = panel.style.display !== 'none';
  const open = forceOpen !== undefined ? forceOpen : !isOpen;
  panel.style.display = open ? 'block' : 'none';
  if (open) {
    startLogPolling(videoDbId);
    refreshLogs(videoDbId);
  }
}

async function refreshLogs(videoDbId) {
  try {
    const res = await fetch(`${API}/api/videos/${videoDbId}/logs`);
    const data = await res.json();
    const card = document.getElementById(`video-card-${videoDbId}`);
    if (!card) return;
    const pre = card.querySelector('.log-output');
    if (!pre) return;
    if (data.logs && data.logs.length > 0) {
      pre.textContent = data.logs.join('\n');
    } else {
      pre.textContent = 'No logs yet. Start analysis to see live progress...';
    }
    // Auto-scroll to bottom
    pre.scrollTop = pre.scrollHeight;
  } catch (e) { /* ignore */ }
}

function startLogPolling(videoDbId) {
  if (logPollingIntervals[videoDbId]) return;
  logPollingIntervals[videoDbId] = setInterval(() => refreshLogs(videoDbId), 2000);
}

function stopLogPolling(videoDbId) {
  if (logPollingIntervals[videoDbId]) {
    clearInterval(logPollingIntervals[videoDbId]);
    delete logPollingIntervals[videoDbId];
    // Do one final refresh to capture the last log line
    refreshLogs(videoDbId);
  }
}

// ─────────────────────────────────────────────
// Recommendations
// ─────────────────────────────────────────────
async function loadRecommendations() {
  await filterRecommendations();
}

async function filterRecommendations() {
  const action  = document.getElementById('filter-action')?.value || 'ALL';
  const cap     = document.getElementById('filter-cap')?.value    || 'ALL';
  const sector  = document.getElementById('filter-sector')?.value || 'ALL';
  const horizon = document.getElementById('filter-horizon')?.value || 'ALL';
  const search  = document.getElementById('search-input')?.value  || '';

  const params = new URLSearchParams();
  if (action !== 'ALL')  params.set('action',  action);
  if (cap !== 'ALL')     params.set('cap',     cap);
  if (sector !== 'ALL')  params.set('sector',  sector);
  if (horizon !== 'ALL') params.set('horizon', horizon);
  if (search)            params.set('search',  search);

  try {
    const res = await fetch(`${API}/api/recommendations?${params}`);
    allRecommendations = await res.json();
    renderRecommendations(allRecommendations);
  } catch (e) {
    console.warn('Load recommendations failed:', e);
  }
}

function renderRecommendations(recs) {
  const tbody  = document.getElementById('recs-tbody');
  const empty  = document.getElementById('recs-empty');
  const countEl = document.getElementById('recs-count-label');

  if (!tbody) return;

  countEl.textContent = `${recs.length} recommendation${recs.length !== 1 ? 's' : ''} found`;

  if (recs.length === 0) {
    tbody.innerHTML = '';
    empty.style.display = 'block';
    return;
  }
  empty.style.display = 'none';

  tbody.innerHTML = recs.map(r => `
    <tr>
      <td>
        <div class="stock-name">${esc(r.stock_name)}</div>
        ${r.ticker ? `<span class="stock-ticker">${esc(r.ticker)}</span>` : ''}
      </td>
      <td><span class="action-badge action-${r.action || 'WATCH'}">${r.action || '—'}</span></td>
      <td><span class="price-val">${r.target_price ? '₹' + esc(r.target_price) : '—'}</span></td>
      <td><span class="sl-val">${r.stop_loss ? '₹' + esc(r.stop_loss) : '—'}</span></td>
      <td><span class="muted-val">${esc(r.time_horizon || '—')}</span></td>
      <td><span class="muted-val">${esc(r.cap_category || '—')}</span></td>
      <td><span class="muted-val">${esc(r.sector || '—')}</span></td>
      <td><span class="confidence-${r.confidence || 'Medium'}">${r.confidence || '—'}</span></td>
      <td>
        ${r.video_url
          ? `<a href="${esc(r.video_url)}" target="_blank" class="source-link" title="${esc(r.video_title || '')}">${esc(truncate(r.video_title || r.video_url, 30))}</a>`
          : '<span class="muted-val">—</span>'}
      </td>
      <td class="rationale-cell">${esc(r.rationale || '—')}</td>
    </tr>
  `).join('');
}

function clearFilters() {
  document.getElementById('filter-action').value  = 'ALL';
  document.getElementById('filter-cap').value     = 'ALL';
  document.getElementById('filter-sector').value  = 'ALL';
  document.getElementById('filter-horizon').value = 'ALL';
  document.getElementById('search-input').value   = '';
  filterRecommendations();
}

// ─────────────────────────────────────────────
// Recent Recommendations (Dashboard)
// ─────────────────────────────────────────────
async function loadRecentRecs() {
  try {
    const res = await fetch(`${API}/api/recommendations?`);
    const recs = await res.json();

    const container = document.getElementById('recent-recs-grid');
    const empty = document.getElementById('recent-empty');

    if (!recs.length) {
      empty.style.display = 'block';
      container.style.display = 'none';
      return;
    }

    empty.style.display = 'none';
    container.style.display = 'grid';

    const recent = recs.slice(0, 12);
    container.innerHTML = recent.map(r => `
      <div class="rec-mini-card ${(r.action || 'watch').toLowerCase()}">
        <div class="rec-mini-header">
          <div>
            <div class="rec-mini-name">${esc(r.stock_name)}</div>
            ${r.ticker ? `<span class="rec-mini-ticker">${esc(r.ticker)}</span>` : ''}
          </div>
          <span class="action-badge action-${r.action || 'WATCH'}">${r.action || '—'}</span>
        </div>
        <div class="rec-mini-prices">
          ${r.target_price ? `<div class="rec-mini-price-item"><div class="rec-mini-price-label">Target</div><div class="price-val">₹${esc(r.target_price)}</div></div>` : ''}
          ${r.stop_loss    ? `<div class="rec-mini-price-item"><div class="rec-mini-price-label">SL</div><div class="sl-val">₹${esc(r.stop_loss)}</div></div>` : ''}
          ${r.time_horizon ? `<div class="rec-mini-price-item"><div class="rec-mini-price-label">Horizon</div><div style="font-size:0.8rem;color:var(--text-secondary)">${esc(r.time_horizon)}</div></div>` : ''}
        </div>
        ${r.video_title ? `<div class="rec-mini-source">📺 ${esc(truncate(r.video_title, 45))}</div>` : ''}
      </div>
    `).join('');
  } catch (e) {
    console.warn('Recent recs failed:', e);
  }
}

// ─────────────────────────────────────────────
// Utilities
// ─────────────────────────────────────────────
function parseUrls(text) {
  return text.split('\n').map(s => s.trim()).filter(s => s.length > 5 && s.includes('youtu'));
}

function setText(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val ?? '—';
}

function showStatus(el, type, msg) {
  el.className = `status-msg${type ? ' ' + type : ''}`;
  el.textContent = msg;
}

function esc(str) {
  if (!str) return '';
  return String(str).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function truncate(str, len) {
  if (!str) return '';
  return str.length > len ? str.slice(0, len) + '…' : str;
}

function toast(msg, type = 'info') {
  const icons = {success: '✅', error: '❌', info: 'ℹ️'};
  const container = document.getElementById('toast-container');
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.innerHTML = `<span>${icons[type] || ''}</span><span class="toast-text">${esc(msg)}</span>`;
  container.appendChild(el);
  setTimeout(() => {
    el.style.animation = 'toastOut 0.3s ease forwards';
    setTimeout(() => el.remove(), 300);
  }, 4000);
}
