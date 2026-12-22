/** Independent cloud timer. Keep the token ONLY in private Script Properties. */
const FOOTBALL_REPO = 'TiffanyX22/football-daily';
const FOOTBALL_ZONE = 'America/Los_Angeles';

function dueDay(now) {
  const local = Utilities.formatDate(now, FOOTBALL_ZONE, 'yyyy-MM-dd');
  const hour = Number(Utilities.formatDate(now, FOOTBALL_ZONE, 'H'));
  if (hour >= 16) return local;
  const parts = local.split('-').map(Number);
  return new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] - 1)).toISOString().slice(0, 10);
}

function github(path, payload) {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('Configure a repository-only GitHub token in private Script Properties.');
  const options = {method: payload ? 'post' : 'get', muteHttpExceptions: true,
    headers: {Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}};
  if (payload) { options.contentType = 'application/json'; options.payload = JSON.stringify(payload); }
  const response = UrlFetchApp.fetch('https://api.github.com/repos/' + FOOTBALL_REPO + path, options);
  const status = response.getResponseCode();
  if (status < 200 || status >= 300) throw new Error('GitHub API HTTP ' + status + ' for ' + path.split('?')[0]);
  return response.getContentText() ? JSON.parse(response.getContentText()) : null;
}

function stateFile(name, folder = 'data/') {
  const file = github('/contents/' + folder + name);
  return JSON.parse(Utilities.newBlob(Utilities.base64Decode(file.content)).getDataAsString());
}

function dispatch(workflow, inputs, now) {
  const props = PropertiesService.getScriptProperties();
  const key = 'dispatch_' + workflow;
  if (now.getTime() - Number(props.getProperty(key) || 0) < 10 * 60000) return false;
  const runs = github('/actions/workflows/' + workflow + '/runs?per_page=10').workflow_runs;
  if (runs.some(run => ['queued', 'in_progress', 'pending', 'waiting', 'requested'].includes(run.status))) return false;
  github('/actions/workflows/' + workflow + '/dispatches', {ref: 'main', inputs: inputs || {}});
  props.setProperty(key, String(now.getTime()));
  return true;
}

function lateNotice(day, entry, now) {
  // GitHub sends one detailed, durably deduplicated missing-material notice.
  // Keep this hook as a no-op so the independent timer never sends a second email.
}

function translateName(id, english) {
  // Retry unchanged Latin output with source detection, preserving the ESPN identity.
  for (const source of ['en', '']) {
    const value = LanguageApp.translate(english, source, 'zh-CN').trim();
    if (value.length <= 100 && /[\u4e00-\u9fff]/.test(value) && !/[<>\r\n]/.test(value)) return value;
  }
  console.warn('No Chinese result for player ' + id);
  return '';
}

function resolveNameRequests(now) {
  const requests = stateFile('player-name-requests.json');
  if (!Object.keys(requests).length) return;
  const props = PropertiesService.getScriptProperties();
  if (now.getTime() - Number(props.getProperty('name_attempt') || 0) < 600000) return;
  props.setProperty('name_attempt', String(now.getTime()));

  const manual = stateFile('player-names.json', '');
  const cache = stateFile('player-name-cache.json');
  const names = new Map();
  for (const request of Object.values(requests)) {
    for (const [id, english] of Object.entries(request.players)) {
      if (manual[id]) continue;
      if (cache[id]) {
        if (cache[id].english !== english) console.warn('Cache identity conflict for player ' + id);
        continue;
      }
      names.set(id, names.has(id) && names.get(id) !== english ? null : english);
    }
  }
  const entries = Array.from(names).filter(([id, english]) => {
    if (!english) console.warn('Conflicting or empty player name for ' + id);
    return Boolean(english);
  });
  if (!entries.length) return;
  // Rotate large queues so unresolved names cannot monopolize every batch.
  const start = Number(props.getProperty('name_offset') || 0) % entries.length;
  const batch = entries.slice(start).concat(entries.slice(0, start)).slice(0, 100);
  props.setProperty('name_offset', String((start + batch.length) % entries.length));
  const translations = [];
  for (const [id, english] of batch) {
    try {
      const chinese = translateName(id, english);
      if (chinese) translations.push({id, english, chinese});
    } catch (error) {
      console.warn('Translation unavailable for player ' + id);
    }
  }
  if (translations.length) dispatch('player-names.yml', {translations: JSON.stringify(translations)}, now);
  console.log('Player names attempted: ' + batch.length + '; ready: ' + translations.length);
}

function footballTick() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;
  try {
    const now = new Date();
    const day = dueDay(now);
    const deliveries = stateFile('daily-delivery.json');
    const entry = deliveries[day] || {};
    lateNotice(day, entry, now);
    if (!entry.status || entry.status === 'waiting') dispatch('daily.yml', {report_date: day}, now);
    // Google egress may be blocked by ESPN. GitHub performs the lightweight
    // match check itself; the Google timer only uses the GitHub API.
    dispatch('real-madrid.yml', {}, now);
    // Dispatch time-sensitive checks before any potentially slow translation calls.
    resolveNameRequests(now);
  } finally { lock.releaseLock(); }
}

function installFootballTimer() {
  // Check API permissions before installing, without printing any credentials.
  github('/actions/workflows/daily.yml');
  stateFile('daily-delivery.json');
  ScriptApp.getProjectTriggers().filter(trigger => trigger.getHandlerFunction() === 'footballTick')
    .forEach(trigger => ScriptApp.deleteTrigger(trigger));
  ScriptApp.newTrigger('footballTick').timeBased().everyMinutes(5).create();
  footballTick();
  console.log('Independent cloud timer installed. This is not a strict delivery SLA.');
}
