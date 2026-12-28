// What the main page and Listen share: small helpers and the services' logos. Nothing here needs an
// element to be there when it loads.
'use strict';

// ── Small helpers ───────────────────────────────────────────────────────

const $ = id => document.getElementById(id);
const SVGNS = 'http://www.w3.org/2000/svg';

// Explicit element construction — no HTML parsing, direct node references,
// and nothing user- or file-derived ever goes through innerHTML.
function mk(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined && text !== null) el.textContent = text;
  return el;
}
function icon(name, cls) {
  const svg = document.createElementNS(SVGNS, 'svg');
  svg.setAttribute('class', 'icon' + (cls ? ' ' + cls : ''));
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(SVGNS, 'use');
  use.setAttribute('href', '#i-' + name);
  svg.appendChild(use);
  return svg;
}
function setIcon(svg, name) {
  const use = svg && svg.firstChild;
  const href = '#i-' + name;
  if (use && use.getAttribute('href') !== href) use.setAttribute('href', href);
}
function setText(el, v) { if (el && el.textContent !== v) el.textContent = v; }
function setAttr(el, k, v) { if (el && el.getAttribute(k) !== v) el.setAttribute(k, v); }
function setWidth(el, pct) { const w = pct + '%'; if (el && el.style.width !== w) el.style.width = w; }

async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {} };
  if (opts.file) init.body = opts.file;                // as it is
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  let r;
  try { r = await fetch(path, init); } catch (_) {     // the browser's own words: "Failed to fetch"
    throw new Error('Can’t reach the server. Check that the app is still running.');
  }
  let data = null;
  try { data = await r.json(); } catch (_) { /* empty body */ }
  if (!r.ok) {
    const err = new Error(r.status === 401 ? 'You’re signed out. Reload the page to sign in again.'
      : (data && typeof data.detail === 'string' && data.detail) || `Something went wrong in the app (error ${r.status}). If it keeps happening, the window it runs in says why.`);
    err.status = r.status;
    err.data = data;
    throw err;
  }
  return data;
}

// What went wrong stays until it is closed: 8 seconds was too short to read a long
// one, and the only place it was said (#205).
// With an `action` it stays three times as long, and for as long as somebody is at it.
function toast(message, kind, action) {
  const root = $(kind === 'bad' ? 'errors' : 'toasts');
  for (const old of [...root.children]) if (old.firstChild.textContent === message) old.remove();
  const el = mk('div', 'toast' + (kind ? ' ' + kind : ''));
  el.appendChild(mk('span', '', message));
  if (kind === 'bad') {
    const close = mk('button', 'icon-btn');
    close.type = 'button';
    close.setAttribute('aria-label', 'Close this message');
    close.appendChild(icon('x'));
    close.addEventListener('click', () => el.remove());
    el.appendChild(close);
    while (root.children.length > 2) root.firstChild.remove();
  } else if (action) {
    const button = mk('button', 'btn btn-sm', action.label);
    button.type = 'button';
    button.setAttribute('aria-label', action.name);
    button.addEventListener('click', () => { el.remove(); action.run(); });
    el.appendChild(button);
    let timer;
    const leave = () => { clearTimeout(timer); timer = setTimeout(() => el.matches(':hover, :focus-within') ? leave() : el.remove(), 15000); };
    for (const over of ['mouseleave', 'focusout']) el.addEventListener(over, leave);
    leave();
    while (root.children.length > 2) root.firstChild.remove();
  } else {
    setTimeout(() => el.remove(), 5000);
  }
  root.appendChild(el);
}
// Emptied first: the same words twice in a row are no change, and weren't said again.
let announceTimer = null;
function announce(message) {
  $('announcer').textContent = '';
  clearTimeout(announceTimer);
  announceTimer = setTimeout(() => { $('announcer').textContent = message; }, 60);
}
function extLink(href, text, cls) {
  const a = mk('a', cls || '', text);
  a.href = href;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  return a;
}

function confirmDialog({ title, body, ok = 'OK' }) {
  const dlg = $('confirm');
  setText($('confirm-title'), title);
  setText($('confirm-body'), body);
  setText($('confirm-ok'), ok);
  // The dialog keeps the last answer. Escape doesn't give a new one, so after one
  // OK, closing the next question with it counted as OK too (#147).
  dlg.returnValue = '';
  return new Promise(resolve => {
    dlg.addEventListener('close', () => resolve(dlg.returnValue === 'ok'), { once: true });
    dlg.showModal();
  });
}

function fmtBytes(n) {
  if (!n) return '0 MB';
  const gb = n / 1024 ** 3;
  return gb >= 1 ? gb.toFixed(1) + ' GB' : Math.round(n / 1024 ** 2) + ' MB';
}
function fmtDuration(sec) {
  if (sec == null || sec < 0) return '—';
  // Rounded before it is split: rounding what's left over printed "1m 60s".
  sec = Math.round(sec);
  if (sec < 60) return sec + 's';
  const m = Math.floor(sec / 60), s = sec % 60;
  return m < 60 ? `${m}m ${String(s).padStart(2, '0')}s` : `${Math.floor(m / 60)}h ${m % 60}m`;
}
function fmtClock(ms) {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}
// What the service said, out of yt-dlp's "ERROR: [soundcloud] 123: Unable to …: HTTP Error 429: Too Many Requests"
function saidWhy(reason) {
  const http = /HTTP Error (\d+)(?:: ([A-Za-z ]+))?/.exec(reason || '');
  const text = http ? http.slice(1).filter(Boolean).join(' ').trim() : (reason || '').replace(/^ERROR: /, '').replace(/^\[[^\]]+\] [^:\s]+: /, '');
  return text ? ` (${text.length > 80 ? text.slice(0, 79) + '…' : text})` : '';
}
function fmtWhen(seconds) {
  const d = new Date(seconds * 1000), year = d.getFullYear() === new Date().getFullYear() ? undefined : 'numeric';
  return d.toLocaleString([], { month: 'short', day: 'numeric', year, hour: 'numeric', minute: '2-digit' });
}
function plural(n, word) { return `${n} ${word}${n === 1 ? '' : 's'}`; }
function shortUrl(url) {
  try {
    const u = new URL(url);
    const host = u.hostname.replace(/^www\.|^open\.|^m\./, '');
    // watch?v=…&list=… — the list id is what names the playlist.
    const list = u.searchParams.get('list');
    if (host.includes('youtube') && list) return `${host}/playlist?list=${list}`;
    return (host + u.pathname).replace(/\/$/, '');
  } catch (_) { return url; }
}

// ── Provider marks ──────────────────────────────────────────────────────
// Real brand marks (simple-icons paths), not lookalike emoji: a TV for
// YouTube and a speaker for SoundCloud read as "some media thing" rather
// than naming the service a playlist actually came from.
const PROVIDER_BRANDS = {
  youtube: {
    label: 'YouTube', color: '#FF0000',
    path: 'M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z',
  },
  soundcloud: {
    label: 'SoundCloud', color: '#FF5500',
    path: 'M23.999 14.165c-.052 1.796-1.612 3.169-3.4 3.169h-8.18a.68.68 0 0 1-.675-.683V7.862a.747.747 0 0 1 .452-.724s.75-.513 2.333-.513a5.364 5.364 0 0 1 2.763.755 5.433 5.433 0 0 1 2.57 3.54c.282-.08.574-.121.868-.12.884 0 1.73.358 2.347.992s.948 1.49.922 2.373ZM10.721 8.421c.247 2.98.427 5.697 0 8.672a.264.264 0 0 1-.53 0c-.395-2.946-.22-5.718 0-8.672a.264.264 0 0 1 .53 0ZM9.072 9.448c.285 2.659.37 4.986-.006 7.655a.277.277 0 0 1-.55 0c-.331-2.63-.256-5.02 0-7.655a.277.277 0 0 1 .556 0Zm-1.663-.257c.27 2.726.39 5.171 0 7.904a.266.266 0 0 1-.532 0c-.38-2.69-.257-5.21 0-7.904a.266.266 0 0 1 .532 0Zm-1.647.77a26.108 26.108 0 0 1-.008 7.147a.272.272 0 0 1-.542 0a27.955 27.955 0 0 1 0-7.147a.275.275 0 0 1 .55 0Zm-1.67 1.769c.421 1.865.228 3.5-.029 5.388a.257.257 0 0 1-.514 0c-.21-1.858-.398-3.549 0-5.389a.272.272 0 0 1 .543 0Zm-1.655-.273c.388 1.897.26 3.508-.01 5.412-.026.28-.514.283-.54 0-.244-1.878-.347-3.54-.01-5.412a.283.283 0 0 1 .56 0Zm-1.668.911c.4 1.268.257 2.292-.026 3.572a.257.257 0 0 1-.514 0c-.241-1.262-.354-2.312-.023-3.572a.283.283 0 0 1 .563 0Z',
  },
  applemusic: {
    label: 'Apple Music', color: '#FA243C',
    path: 'M23.994 6.124a9.23 9.23 0 00-.24-2.19c-.317-1.31-1.062-2.31-2.18-3.043a5.022 5.022 0 00-1.877-.726 10.496 10.496 0 00-1.564-.15c-.04-.003-.083-.01-.124-.013H5.986c-.152.01-.303.017-.455.026-.747.043-1.49.123-2.193.4-1.336.53-2.3 1.452-2.865 2.78-.192.448-.292.925-.363 1.408-.056.392-.088.785-.1 1.18 0 .032-.007.062-.01.093v12.223c.01.14.017.283.027.424.05.815.154 1.624.497 2.373.65 1.42 1.738 2.353 3.234 2.801.42.127.856.187 1.293.228.555.053 1.11.06 1.667.06h11.03a12.5 12.5 0 001.57-.1c.822-.106 1.596-.35 2.295-.81a5.046 5.046 0 001.88-2.207c.186-.42.293-.87.37-1.324.113-.675.138-1.358.137-2.04-.002-3.8 0-7.595-.003-11.393zm-6.423 3.99v5.712c0 .417-.058.827-.244 1.206-.29.59-.76.962-1.388 1.14-.35.1-.706.157-1.07.173-.95.045-1.773-.6-1.943-1.536a1.88 1.88 0 011.038-2.022c.323-.16.67-.25 1.018-.324.378-.082.758-.153 1.134-.24.274-.063.457-.23.51-.516a.904.904 0 00.02-.193c0-1.815 0-3.63-.002-5.443a.725.725 0 00-.026-.185c-.04-.15-.15-.243-.304-.234-.16.01-.318.035-.475.066-.76.15-1.52.303-2.28.456l-2.325.47-1.374.278c-.016.003-.032.01-.048.013-.277.077-.377.203-.39.49-.002.042 0 .086 0 .13-.002 2.602 0 5.204-.003 7.805 0 .42-.047.836-.215 1.227-.278.64-.77 1.04-1.434 1.233-.35.1-.71.16-1.075.172-.96.036-1.755-.6-1.92-1.544-.14-.812.23-1.685 1.154-2.075.357-.15.73-.232 1.108-.31.287-.06.575-.116.86-.177.383-.083.583-.323.6-.714v-.15c0-2.96 0-5.922.002-8.882 0-.123.013-.25.042-.37.07-.285.273-.448.546-.518.255-.066.515-.112.774-.165.733-.15 1.466-.296 2.2-.444l2.27-.46c.67-.134 1.34-.27 2.01-.403.22-.043.442-.088.663-.106.31-.025.523.17.554.482.008.073.012.148.012.223.002 1.91.002 3.822 0 5.732z',
  },
  spotify: {
    label: 'Spotify', color: '#1DB954',
    path: 'M12 0C5.4 0 0 5.4 0 12s5.4 12 12 12 12-5.4 12-12S18.66 0 12 0zm5.521 17.34c-.24.359-.66.48-1.021.24-2.82-1.74-6.36-2.101-10.561-1.141-.418.122-.779-.179-.899-.539-.12-.421.18-.78.54-.9 4.56-1.021 8.52-.6 11.64 1.32.42.18.479.659.301 1.02zm1.44-3.3c-.301.42-.841.6-1.262.3-3.239-1.98-8.159-2.58-11.939-1.38-.479.12-1.02-.12-1.14-.6-.12-.48.12-1.021.6-1.141C9.6 9.9 15 10.561 18.72 12.84c.361.181.54.78.241 1.2zm.12-3.36C15.24 8.4 8.82 8.16 5.16 9.301c-.6.179-1.2-.181-1.38-.721-.18-.601.18-1.2.72-1.381 4.26-1.26 11.28-1.02 15.721 1.621.539.3.719 1.02.419 1.56-.299.421-1.02.599-1.559.3z',
  },
};
const PROVIDER_ORDER = ['youtube', 'soundcloud', 'spotify', 'applemusic'];

function brandMark(p, size) {
  const b = PROVIDER_BRANDS[p];
  const svg = document.createElementNS(SVGNS, 'svg');
  const s = String(size || 16);
  svg.setAttribute('class', 'brand-svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', s);
  svg.setAttribute('height', s);
  if (!b) return svg;
  svg.setAttribute('fill', b.color);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', b.label);
  const path = document.createElementNS(SVGNS, 'path');
  path.setAttribute('d', b.path);
  svg.appendChild(path);
  return svg;
}
