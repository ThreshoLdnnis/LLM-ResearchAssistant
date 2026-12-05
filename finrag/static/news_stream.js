(() => {
  const stream = document.getElementById('live-news');
  if (!stream) return;

  const list = document.getElementById('live-news-list');
  const prototype = document.getElementById('live-news-card');
  const status = document.getElementById('live-news-status-text');
  const lastFetch = document.getElementById('live-news-last-fetch');
  const empty = document.getElementById('live-news-empty');
  const gap = document.getElementById('live-news-gap');
  const failures = document.getElementById('live-news-failures');
  const formatTime = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit',
    minute: '2-digit', second: '2-digit', hourCycle: 'h23'
  });
  const labels = {
    ok: '持续更新中',
    partial: '部分资讯源暂未取回',
    fetching: '正在取回报道',
    error: '资讯源暂不可用',
    idle: '准备连接',
    waiting: '准备连接',
    reconnecting: '连接暂时中断，正在重试'
  };

  let cursor = Number(stream.dataset.cursor) || 0;
  const seen = new Set([...list.children].map(card => card.dataset.newsId || card.dataset.seq));
  let pending = [];
  let pollTimer;
  let revealTimer;
  let fetching = false;
  let more = false;
  let retryDelay = 5000;

  function showTime(element, value, fallback = '') {
    const date = value ? new Date(value) : null;
    if (date && Number.isFinite(date.getTime())) {
      element.dateTime = value;
      element.textContent = formatTime.format(date) + ' 北京时间';
      element.hidden = false;
    } else {
      element.removeAttribute('datetime');
      element.textContent = fallback;
      element.hidden = !fallback;
    }
  }

  function updateStatus(name) {
    status.textContent = labels[name] || labels.waiting;
    status.parentElement.dataset.state = name;
  }

  function showFailures(entries) {
    const container = failures.querySelector('ul');
    const items = entries.map(entry => {
      const node = document.createElement('li');
      node.textContent = [entry.source, entry.error].filter(Boolean).join(' · ');
      return node;
    });
    container.replaceChildren(...items);
    failures.hidden = items.length === 0;
  }

  function sourceUrl(value) {
    if (typeof value !== 'string' || !value.startsWith('https://')) return null;
    try {
      const url = new URL(value);
      return url.protocol === 'https:' && !url.username && !url.password ? url.href : null;
    } catch {
      return null;
    }
  }

  function preserveReadingPosition(update) {
    const oldFirst = list.firstElementChild;
    const topbar = document.querySelector('.topbar');
    const topbarHeight = topbar && getComputedStyle(topbar).position === 'sticky'
      ? topbar.offsetHeight : 0;
    const maintainViewport = oldFirst && list.getBoundingClientRect().top < topbarHeight;
    const before = maintainViewport ? oldFirst.getBoundingClientRect().top : 0;
    update();
    if (maintainViewport) {
      const shift = oldFirst.getBoundingClientRect().top - before;
      if (shift) window.scrollBy(0, shift);
    }
  }

  function reveal(item) {
    const card = prototype.content.firstElementChild.cloneNode(true);
    card.dataset.seq = item.seq;
    card.dataset.newsId = item.id || '';
    seen.add(item.id || String(item.seq));
    const title = String(item.title || '');
    const link = card.querySelector('[data-live-link]');
    const url = sourceUrl(item.url);
    if (url) {
      link.href = url;
      link.textContent = title;
    } else {
      link.replaceWith(document.createTextNode(title));
    }
    card.querySelector('[data-live-source]').textContent = item.source || '';
    showTime(card.querySelector('[data-live-published]'), item.published);
    const summary = card.querySelector('[data-live-summary]');
    summary.textContent = item.summary || item.description || '';
    card.querySelector('[data-live-summary-row]').hidden = !summary.textContent || summary.textContent === title;
    card.querySelector('[data-live-summary-kind]').textContent = item.summary_kind === 'deepseek' ? 'DeepSeek 摘要' : '报道要点';
    card.classList.add('live-news-arrived');

    preserveReadingPosition(() => {
      empty.hidden = true;
      list.prepend(card);
    });
  }

  function schedulePoll(delay = 5000) {
    clearTimeout(pollTimer);
    if (!document.hidden) pollTimer = setTimeout(poll, delay);
  }

  function showNextArticle() {
    revealTimer = undefined;
    if (document.hidden) return;
    if (pending.length) reveal(pending.shift());
    if (pending.length) revealTimer = setTimeout(showNextArticle, 420);
    else schedulePoll(more ? 0 : 5000);
  }

  async function requestSnapshot(after, signal) {
    const url = new URL(stream.dataset.pollUrl, location.origin);
    if (after !== null) url.searchParams.set('after', after);
    url.searchParams.set('limit', 30);
    const response = await fetch(url, { cache: 'no-store', signal });
    if (!response.ok) throw new Error('Live feed unavailable');
    const payload = await response.json();
    if (!Array.isArray(payload.items)) throw new Error('Invalid live feed');
    return payload;
  }

  async function poll() {
    if (fetching || document.hidden) return;
    fetching = true;
    const controller = new AbortController();
    const deadline = setTimeout(() => controller.abort(), 10000);
    try {
      let payload = await requestSnapshot(cursor, controller.signal);
      const restored = payload.retention_gap;
      if (restored) {
        payload = await requestSnapshot(null, controller.signal);
        cursor = 0;
      }
      const unique = new Map();
      for (const item of payload.items) {
        const key = item.id || String(item.seq);
        if (Number.isSafeInteger(item.seq) && item.seq > cursor && !seen.has(key)) unique.set(key, item);
      }
      pending = [...unique.values()].sort((first, second) => first.seq - second.seq);
      cursor = Math.max(cursor, ...pending.map(item => item.seq), Number.isSafeInteger(payload.cursor) ? payload.cursor : 0);
      more = Boolean(payload.has_more) && pending.length > 0;
      preserveReadingPosition(() => {
        if (restored) gap.hidden = false;
        updateStatus(payload.status);
        if (payload.last_fetch) showTime(lastFetch, payload.last_fetch, '—');
        showFailures(Array.isArray(payload.sources_failed) ? payload.sources_failed : []);
      });
      retryDelay = 5000;
      showNextArticle();
    } catch (error) {
      preserveReadingPosition(() => updateStatus('reconnecting'));
      schedulePoll(retryDelay);
      retryDelay = Math.min(retryDelay * 2, 30000);
    } finally {
      clearTimeout(deadline);
      fetching = false;
    }
  }

  for (const stamp of list.querySelectorAll('time[datetime]')) showTime(stamp, stamp.dateTime);
  showTime(lastFetch, lastFetch.dateTime, '—');
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      clearTimeout(pollTimer);
      clearTimeout(revealTimer);
      revealTimer = undefined;
    } else if (pending.length && revealTimer === undefined) {
      showNextArticle();
    } else {
      schedulePoll(0);
    }
  });
  schedulePoll(0);
})();
