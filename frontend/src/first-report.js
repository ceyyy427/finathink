import {readLocalJSON, userErrorMessage} from './local-request.js';

const states = {queued: '已排队', running: '正在计算', retryable: '等待后台重试',
  completed: '已完成', failed: '运行失败', cancelled: '已取消'};
const identifier = /^[A-Za-z0-9_-]{1,128}$/;
const digest = /^[a-f0-9]{64}$/;

export function mountFirstReport(root) {
  const el = name => root.querySelector('#start-' + name);
  const token = root.querySelector('[name=_csrf]').value;
  const trial = root.dataset.trial;
  let snapshot, instrument, readiness, source, jobId, retry;
  let version = 0;
  let timer;
  function post(path, values) {
    return readLocalJSON(fetch, path, {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...values, _csrf: token})});
  }
  function remember(selection) {
    const query = new URLSearchParams(trial ? {trial, ...selection} : selection);
    history.replaceState(null, '', '/start' + (query.size ? '?' + query : ''));
  }
  function state(value, status) {
    root.dataset.state = value;
    if (status !== el('status').textContent) el('status').textContent = status;
  }
  function busy(on) {
    el('sources').disabled = on;
    el('review').setAttribute('aria-busy', String(on));
    el('submit').disabled = on || !readiness?.can_submit || Boolean(jobId);
    el('refresh').disabled = on;
  }
  function newAction() {
    window.clearTimeout(timer);
    version++;
    el('error').hidden = true;
    el('refresh').hidden = true;
    retry = null;
    return version;
  }
  function reset() {
    newAction();
    snapshot = instrument = readiness = source = jobId = null;
    for (const id of ['facts','checks','open','download','download-help','job']) el(id).hidden = true;
    el('checks').open = false;
    el('submit').hidden = false;
    busy(false);
    remember({});
    state('EMPTY', '选择数据后将检查来源、时间与记录数。');
  }
  function failure(error, recovery) {
    busy(false);
    el('error').textContent = userErrorMessage(error);
    el('error').hidden = false;
    state('ERROR', jobId ? '任务仍可从本页或研究任务记录中重新读取。' : '请按提示修正后再继续。');
    retry = recovery;
    el('refresh').hidden = !retry;
    el('error').focus();
  }
  function facts(scope) {
    el('facts').hidden = false;
    el('origin').textContent = source[0];
    el('declaration').textContent = source[1];
    el('declaration').hidden = !source[1];
    el('scope').textContent = scope;
    el('fingerprint').textContent = snapshot.snapshot_ref;
    const meta = snapshot.conventions || {};
    el('conventions').textContent = '价格币种 ' + (meta.price_currency || 'UNKNOWN') +
      ' · 成交量 ' + (meta.volume_unit || 'UNKNOWN') + ' · 价格口径 ' + (meta.adjustment || 'UNKNOWN') +
      (meta.retrieved_at ? ' · 取得时间 ' + meta.retrieved_at : '');
  }
  function inputs() {
    return {snapshot_ref: snapshot.snapshot_ref, instrument, as_of: snapshot.as_of.slice(0, 10),
      question: root.dataset.question, model_config_ref: 'offline'};
  }
  function ready(result, focus) {
    if (!Array.isArray(result?.checks) || !digest.test(result?.input_digest) || typeof result.can_submit !== 'boolean') {
      throw new Error('输入检查返回的数据不完整，请重新读取。');
    }
    readiness = result;
    const {records, start, end} = result.coverage;
    facts(instrument + ' · ' + records + ' 条观测' + (start && end ? ' · ' + start.slice(0,10) + ' 至 ' + end.slice(0,10) : ''));
    const list = el('checks').querySelector('ul');
    list.replaceChildren(...result.checks.filter(item => item.status !== 'PASS').map(item => {
      const row = document.createElement('li');
      row.textContent = item.title + ' · ' + item.message;
      return row;
    }));
    el('checks').hidden = !list.children.length;
    el('checks').open = !result.can_submit;
    state(result.can_submit ? 'READY' : 'BLOCKED', result.can_submit
      ? '输入已检查。核对来源和已列出的限制后，可以生成本地纸面报告。'
      : '输入检查发现阻断。请查看下方原因，修正后重新准备数据。');
    busy(false);
    if (focus) el('review-title').focus();
  }
  async function check(focus = true) {
    const current = newAction();
    readiness = null;
    busy(true);
    state('CHECKING', '正在核对行情字段、可用时间和研究范围…');
    try {
      const result = await post('/api/research/readiness', inputs());
      if (current === version) ready(result, focus);
    } catch (error) {
      if (current === version) failure(error, check);
    }
  }
  async function prepare(getSnapshot, selected) {
    reset();
    const current = version;
    busy(true);
    state('PREPARING', '正在准备本地行情快照…');
    try {
      const result = await getSnapshot();
      if (current !== version) return;
      if (!digest.test(result?.snapshot_ref) || !Array.isArray(result.instruments) || !result.instruments.length ||
          typeof result.as_of !== 'string' || !Array.isArray(result.source) || result.source.length !== 2 ||
          (selected && !result.instruments.includes(selected))) {
        throw new Error('快照缺少所选标的或时间范围，请核对来源后重试。');
      }
      snapshot = result;
      instrument = selected || result.instruments[0];
      source = result.source;
      remember({snapshot: result.snapshot_ref, instrument});
      await check();
    } catch (error) {
      if (current === version) failure(error);
    }
  }
  async function readJob() {
    const current = newAction();
    try {
      const result = await readLocalJSON(fetch, '/api/research/jobs/' + jobId);
      if (current === version) showJob(result);
    } catch (error) {
      if (current === version) failure(error, readJob);
    }
  }
  function showJob(job) {
    if (typeof job?.job_id !== 'string' || !identifier.test(job.job_id) ||
        typeof job.run_id !== 'string' || !identifier.test(job.run_id) ||
        (jobId && job.job_id !== jobId) || !Object.hasOwn(states, job.status)) {
      throw new Error('任务记录格式异常，请重新读取原任务。');
    }
    jobId = job.job_id;
    el('submit').hidden = true;
    el('checks').hidden = true;
    el('job').href = '/research/jobs?job_id=' + jobId;
    el('job').hidden = false;
    facts(job.instrument + ' · 截止 ' + job.as_of);
    busy(false);
    remember({job: jobId});
    if (job.status === 'completed' && job.report_status === 'AVAILABLE' &&
        job.report_url === '/research/' + job.run_id + '/report/complete') {
      for (const id of ['open','download']) {
        el(id).href = job.report_url;
        el(id).hidden = false;
      }
      el('download').download = 'finathink-' + job.run_id + '.html';
      el('download-help').hidden = false;
      state('COMPLETED', '报告已生成。打开核对结论，或下载独立 HTML。');
    } else if (['completed','failed','cancelled'].includes(job.status)) {
      state('STOPPED', states[job.status] + '，暂时没有可下载的报告。打开完整任务记录，查看原因与恢复操作。');
    } else {
      state('RUNNING', states[job.status] + '。可以刷新本页继续查看同一任务。');
      timer = window.setTimeout(readJob, 850);
    }
  }
  async function submit() {
    if (!readiness?.can_submit || jobId || el('submit').disabled) return;
    const current = newAction();
    busy(true);
    state('SUBMITTING', '正在提交已检查的输入…');
    const values = inputs();
    try {
      let result;
      if (trial) {
        delete values.model_config_ref;
        result = await post('/start/trial/submit', {...values, trial});
      } else {
        result = await post('/api/research/jobs', {...values, idempotency_key: 'first-report-v1-' + readiness.input_digest});
      }
      if (current === version) {
        showJob(result);
        el('review-title').focus();
      }
    } catch (error) {
      if (current === version) failure(error);
    }
  }
  el('sample').addEventListener('click', () => prepare(
    () => post('/api/research/snapshots/sample?view=first-report', {instrument: 'AAA'}), 'AAA'));
  el('file-form').addEventListener('submit', event => {
    event.preventDefault();
    const file = el('file').files[0];
    prepare(async () => {
      if (!file || file.size === 0 || file.size > 256 * 1024) throw new Error('请选择非空且不超过 256 KiB 的 JSON 文件。');
      let fileDocument;
      try { fileDocument = JSON.parse(await file.text()); }
      catch { throw new Error('无法解析这个文件。请按页面的 JSON 格式保存 UTF-8 文本后重试。'); }
      return post('/api/research/snapshots/import-local', {document: fileDocument});
    });
  });
  el('connection-form')?.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.currentTarget));
    prepare(() => post('/api/research/snapshots/capture?view=first-report', {...data, as_of: data.end}), data.instrument.trim());
  });
  el('sources').addEventListener('input', () => { if (snapshot || jobId) reset(); });
  el('submit').addEventListener('click', submit);
  el('refresh').addEventListener('click', () => retry?.());
  window.addEventListener('pagehide', () => { version++; window.clearTimeout(timer); });
  window.addEventListener('pageshow', event => {
    if (!event.persisted) return;
    switch (root.dataset.state) {
      case 'RUNNING':
        readJob();
        break;
      case 'CHECKING':
        // The immutable snapshot is already in the URL. Restore its read-only check.
        window.location.reload();
        break;
      case 'PREPARING':
        failure(new Error('上次准备数据时离开了页面。请确认来源，再次准备所选行情。'));
        break;
      case 'SUBMITTING':
        failure(new Error('上次提交的回执尚未收到。再次点击生成离线报告会找回同一笔提交。'));
        break;
    }
  });
  try {
    const initial = JSON.parse(root.dataset.initial);
    snapshot = initial.snapshot;
    source = snapshot?.source;
    if (initial.job) showJob(initial.job);
    else if (initial.snapshot) {
      instrument = initial.instrument;
      ready(initial.readiness, false);
    } else {
      state('EMPTY', '还没有选择数据。准备样例或导入自己的行情后，先核对来源和检查结果。');
      busy(false);
    }
  } catch (error) { failure(error); }
}
