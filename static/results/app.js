(() => {
  const input = document.getElementById('workbook-file');
  const zone = document.getElementById('drop-zone');
  const selected = document.getElementById('selected-file');
  const filename = document.getElementById('file-name');
  const clear = document.getElementById('clear-file');
  const form = document.getElementById('upload-form');
  const overlay = document.getElementById('loading-overlay');
  const button = document.getElementById('analyze-button');

  function showFile(file) {
    if (!file) {
      selected.hidden = true;
      filename.textContent = '';
      return;
    }
    filename.textContent = file.name;
    selected.hidden = false;
  }

  input?.addEventListener('change', () => showFile(input.files[0]));
  clear?.addEventListener('click', () => {
    input.value = '';
    showFile(null);
  });

  ['dragenter', 'dragover'].forEach(type => zone?.addEventListener(type, event => {
    event.preventDefault();
    zone.classList.add('dragover');
  }));
  ['dragleave', 'drop'].forEach(type => zone?.addEventListener(type, event => {
    event.preventDefault();
    zone.classList.remove('dragover');
  }));
  zone?.addEventListener('drop', event => {
    const file = event.dataTransfer?.files?.[0];
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.xlsx')) {
      alert('Please choose an .xlsx Excel workbook.');
      return;
    }
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    showFile(file);
  });

  form?.addEventListener('submit', event => {
    if (!input.files.length) {
      event.preventDefault();
      alert('Please choose an Excel workbook first.');
      return;
    }
    overlay.hidden = false;
    button.disabled = true;
    button.innerHTML = 'Analyzing workbook…';
  });

  // Poll the local Flask backend for live automation progress.
  const monitor = document.getElementById('automation-monitor');
  if (monitor) {
    const statusUrl = monitor.dataset.statusUrl;
    const stateLabel = document.getElementById('automation-state');
    const message = document.getElementById('automation-message');
    const progress = document.getElementById('automation-progress');
    const completed = document.getElementById('completed-weeks');
    const timestamp = document.getElementById('run-timestamp');
    const eventsBox = document.getElementById('automation-events');
    let seenEvents = 0;

    async function refreshAutomationStatus() {
      try {
        const response = await fetch(statusUrl, { cache: 'no-store' });
        if (!response.ok) return;
        const state = await response.json();
        message.textContent = state.message || 'Waiting for an automation run.';
        const done = state.completed_weeks || [];
        completed.textContent = `Completed weeks: ${done.length ? done.join(', ') : 'none'}`;
        timestamp.textContent = state.finished_at ? `Finished: ${state.finished_at}` : (state.started_at ? `Started: ${state.started_at}` : '');
        stateLabel.textContent = state.running ? 'Running' : (state.finished ? (state.success ? 'Completed' : 'Stopped') : 'Not started');
        stateLabel.className = 'status-badge ' + (state.running ? 'status-running' : (state.finished ? (state.success ? 'status-finished' : 'status-failed') : ''));
        const total = Number(state.total || 0);
        const percent = total ? Math.min(100, Math.round((done.length / total) * 100)) : (state.success ? 100 : 0);
        progress.style.width = `${percent}%`;
        const events = state.events || [];
        if (events.length < seenEvents) { eventsBox.innerHTML = ''; seenEvents = 0; }
        events.slice(seenEvents).forEach(item => {
          const line = document.createElement('div');
          line.className = `automation-event ${item.level === 'error' ? 'error' : (item.state === 'completed' ? 'completed' : '')}`;
          const time = document.createElement('time'); time.textContent = item.time || '';
          const text = document.createElement('span'); text.textContent = item.message || '';
          line.append(time, text); eventsBox.appendChild(line);
        });
        seenEvents = events.length;
        if (state.finished && !state.success && state.error) {
          message.textContent = `Automation stopped: ${state.error}`;
        }
      } catch (_) { /* The dashboard remains usable if a status poll is briefly missed. */ }
    }
    refreshAutomationStatus();
    window.setInterval(refreshAutomationStatus, 1800);
  }

})();
