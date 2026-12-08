/* PrintOS tablet UI. Talks only to this system's API. Nothing is saved to the tablet:
   previews are held in memory and released when the screen changes. */
'use strict';

const IC = {
  home: '<path d="M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  scan: '<path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M3 12h18"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
  print: '<path d="M7 9V3h10v6M7 17H5a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1h-2"/><rect x="7" y="14" width="10" height="7"/>',
  ink: '<path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/>',
  setup: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/>',
  redo: '<path d="M20 12a8 8 0 1 1-3-6.2M20 4v5h-5"/>',
  recent: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  chev: '<path d="M9 6l6 6-6 6"/>'
};
const svg = (n) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${IC[n]}</svg>`;
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const NAMES = { home: 'Home', scan: 'Scan', copy: 'Copy', print: 'Print', recent: 'Recent', ink: 'Ink', setup: 'Setup' };
const PRESETS = {
  doc: { source: 'auto', sides: '1', res: '300', colour: 'color' },
  photo: { source: 'glass', sides: '1', res: '600', colour: 'color' },
  receipt: { source: 'glass', sides: '1', res: '300', colour: 'gray' }
};

const S = {
  view: 'home',
  status: null,        // /api/status
  caps: null,          // /api/capabilities: only what the printer reports
  supplies: [],        // /api/supplies
  favs: [],
  activity: [],
  queue: [],
  scans: [],           // Recent, only while unlocked
  settings: null,      // /api/settings (with "cached" when the server is down)
  unlock: null,        // PIN session token for the Recent screen
  scanTokens: {},      // scanId -> token for the scan just made
  previews: {},        // "scanId:page" -> blob URL, released on leave
  scan: { source: 'auto', sides: '1', res: '300', colour: 'color', preset: 'doc', phase: 'idle',
          draft: null, scanId: null, pages: [], order: 'reverse', waiting: false, name: '' },
  copy: { copies: 1, colour: 'color', source: 'auto' },
  print: { copies: 1, sides: 'one', colour: 'color' },
  modal: null,         // {type, ...}
  toast: null,
  homeMore: false,
  closed: {},          // Setup section id -> true when collapsed by the user
  pin: { entry: '', err: '', msg: '' },
  setupMsg: ''
};

// ---------------------------------------------------------------- API

async function api(path, { method = 'GET', body, headers = {}, raw = false } = {}) {
  const opts = { method, headers: { ...headers } };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(path, opts);
  if (raw) return r;
  let data = null;
  try { data = await r.json(); } catch (e) { /* no body */ }
  if (!r.ok) {
    if (r.status === 401 && headers['X-Unlock']) {
      S.unlock = null;
      S.scans = [];
    }
    const err = new Error((data && data.error) || `Something went wrong (${r.status}).`);
    err.status = r.status;
    err.retryAfter = data && data.retry_after;
    throw err;
  }
  return data;
}

const unlockHeaders = () => (S.unlock ? { 'X-Unlock': S.unlock } : {});
const scanHeaders = (scanId) => (S.scanTokens[scanId] ? { 'X-Scan-Token': S.scanTokens[scanId] } : unlockHeaders());

// ---------------------------------------------------------------- helpers

let toastTimer;
function toast(text) {
  S.toast = text;
  render();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { S.toast = null; render(); }, 2800);
}

const reported = (v) => v !== undefined && v !== null;
const lowInk = () => S.supplies.filter((s) => s.level <= 10).map((s) => s.name);
const feederReported = () => reported(S.status?.printer?.feeder_loaded);
const feederLoaded = () => S.status?.printer?.feeder_loaded === true;
const hasFeeder = () => !!S.caps?.scanner?.feeder;
const printerDuplex = () => S.caps?.printer?.duplex;   // undefined when not reported
const printerColour = () => S.caps?.printer?.colour;
const shareName = () => S.status?.share_name || S.settings?.share_name || 'PrintOS';
const serverUp = () => S.status?.server?.reachable !== false;

function timeAgo(epoch) {
  const d = new Date(epoch * 1000);
  return d.toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}
function hoursLeft(epoch) {
  return Math.max(0, Math.round((epoch - Date.now() / 1000) / 3600));
}

function statusPill() {
  const state = S.status?.printer?.state;
  if (!S.status) return '<span class="pill"><i class="dot"></i>Connecting…</span>';
  if (state === 'offline') return '<span class="pill warn"><i class="dot"></i>Printer not answering</span>';
  if (state === 'sleeping') return '<span class="pill warn"><i class="dot"></i>Sleeping · wakes on use</span>';
  const low = lowInk();
  if (low.length) return `<span class="pill warn"><i class="dot"></i>${esc(low.join(', '))} low</span>`;
  return '<span class="pill"><i class="dot"></i>Ready</span>';
}

function head(title, sub) {
  return `<header class="top"><div><h1>${title}</h1>${sub ? `<div class="sub">${sub}</div>` : ''}</div>
  <div class="chips">${statusPill()}<button class="pill" data-act="printerinfo" style="cursor:pointer;min-height:2.75rem" aria-haspopup="dialog">Printer connected via: USB ›</button></div></header>`;
}

const seg = (group, key, opts) => `<div class="seg" role="group">${opts.map(([v, l]) =>
  `<button data-set="${group}.${key}" data-val="${v}" aria-pressed="${String(S[group][key] === v)}">${l}</button>`).join('')}</div>`;

const stepper = (group) => `<div class="stepper"><button data-act="step" data-g="${group}" data-d="-1" aria-label="Fewer copies">−</button><output>${S[group].copies}</output><button data-act="step" data-g="${group}" data-d="1" aria-label="More copies">+</button></div>`;

function queueList() {
  const q = S.queue;
  return `<ul class="list">${q.length ? q.map((j) => `<li style="align-items:center"><span style="min-width:0;overflow-wrap:anywhere">${esc(j.name)}</span><span style="display:flex;gap:0.625rem;align-items:center"><span class="t">Waiting</span><button class="preset" data-act="jobcancel" data-id="${esc(j.id)}">Cancel</button></span></li>`).join('') : '<li><span class="sub">No print jobs.</span></li>'}</ul>`;
}

// ---------------------------------------------------------------- views

function vHome() {
  const L = S.supplies;
  const bars = L.length ? L.slice(0, 4).map((s) => `<b style="height:${Math.max(s.level, 4) * 0.0275}rem;background:${esc(s.colour || 'var(--accent)')}"></b>`).join('') : '';
  const low = lowInk();
  const rows = [];
  if (feederReported()) rows.push(`<dt>Document feeder</dt><dd>${feederLoaded() ? 'Loaded' : 'Empty · the glass will be used'}</dd>`);
  if (hasFeeder()) rows.push('<dt>Two-sided scan</dt><dd>Manual: you flip the pages</dd>');
  rows.push(`<dt>Storage server</dt><dd>${serverUp() ? 'Connected' : `Unreachable · holding ${S.status?.server?.waiting_scans || 0} new scan(s)`}</dd>`);
  rows.push(`<dt>Shown to devices as</dt><dd>${esc(shareName())}</dd>`);
  if (S.status?.network) rows.push(`<dt>Network</dt><dd>${esc(S.status.network)}</dd>`);
  const reasons = S.status?.printer?.reasons || [];
  if (reasons.length) rows.push(`<dt>Printer reports</dt><dd>${esc(reasons.join(', '))}</dd>`);
  const summary = [low.length ? `${low.join(', ')} low` : null, serverUp() ? null : 'Storage server unreachable',
    S.status?.printer?.state === 'offline' ? 'Printer not answering' : null].filter(Boolean).join(' · ');
  return head(esc(S.status?.printer?.model || 'Printer'), `PrintOS connected to: ${esc(S.status?.network || 'this network')}`) + `
  <div class="grid home">
   <div class="tiles">
    <button class="tile primary wide" data-go="scan">${svg('scan')}<div><b>Scan</b><span>Feeder or glass, then send it to email or your phone</span></div></button>
    <button class="tile" data-go="copy">${svg('copy')}<div><b>Copy</b><span>Scan and print in one tap</span></div></button>
    <button class="tile" data-go="print">${svg('print')}<div><b>Print</b><span>Pick a file, choose options</span></div></button>
   </div>
   <div class="card"><h2>Print queue</h2>${queueList()}</div>
  </div>
  <button class="morebtn" data-act="togglemore" aria-expanded="${S.homeMore}" aria-controls="more">
   <span><b>Status, ink and recent</b><span class="sub">${esc(summary || 'Everything is working')}</span></span>${svg('chev')}</button>
  <div class="more" id="more" ${S.homeMore ? '' : 'hidden'}>
    <div class="card"><h2>Status</h2><dl class="kv">${rows.join('')}</dl></div>
    <button class="card" data-go="ink" style="text-align:left;display:flex;gap:1.125rem;align-items:flex-end;justify-content:space-between">
     <div><h2>Ink</h2><div class="sub">${S.supplies.length ? (low.length ? esc(low.join(', ')) + ' low' : 'All reported levels above 10%') : 'The printer reports no ink levels'}</div></div><div class="mini">${bars}</div></button>
    <div class="card"><h2>Recent activity</h2><ul class="list">${S.activity.length ? S.activity.slice(0, 5).map((a) => `<li><span>${esc(a.text)}</span><span class="t">${timeAgo(a.at)}</span></li>`).join('') : '<li><span class="sub">Nothing yet.</span></li>'}</ul></div>
  </div>`;
}

function scanOptions() {
  const s = S.scan;
  const hints = [];
  if (s.source === 'feeder' && feederReported() && !feederLoaded()) hints.push('<div class="hint warn">The feeder is empty. Load pages or choose Glass.</div>');
  if (s.source === 'auto') hints.push(`<div class="hint">${feederLoaded() ? 'Pages are in the feeder, so the feeder will be used.' : 'The glass will be used.'}</div>`);
  if (s.sides === '2') hints.push('<div class="hint warn">You will be asked to flip the pages. They are merged in order.</div>');
  const sourceOpts = [['auto', 'Auto']];
  if (hasFeeder()) sourceOpts.push(['feeder', 'Feeder']);
  sourceOpts.push(['glass', 'Glass']);
  const srcName = { auto: 'Auto', feeder: 'Feeder', glass: 'Glass' }[s.source];
  const colName = { color: 'Colour', gray: 'Grey', bw: 'B&W' }[s.colour];
  const summary = [srcName, hasFeeder() ? (s.sides === '2' ? '2-sided' : '1-sided') : null, `${s.res} dpi`, colName].filter(Boolean).join(' · ');
  return `<div class="card${secCls('scanopts')}">${secHead('scanopts', `Options <span class="opt-sum">${esc(summary)}</span>`)}
   <div class="field"><span class="lbl">Presets</span><div class="presets">${[['doc', 'Document'], ['photo', 'Photo'], ['receipt', 'Receipt']].map(([k, l]) => `<button class="preset" data-act="preset" data-val="${k}" aria-pressed="${s.preset === k}">${l}</button>`).join('')}</div></div>
   <div class="field"><span class="lbl">Source</span>${seg('scan', 'source', sourceOpts)}${hints.join('')}</div>
   ${hasFeeder() ? `<div class="field"><span class="lbl">Sides</span>${seg('scan', 'sides', [['1', '1-sided'], ['2', '2-sided']])}</div>` : ''}
   <div class="field"><span class="lbl">Resolution</span>${seg('scan', 'res', [['150', '150'], ['300', '300'], ['600', '600 dpi']])}
     ${s.res === '600' ? '<div class="hint warn">600 dpi works, but it is slow.</div>' : ''}</div>
   <div class="field" style="margin-bottom:0"><span class="lbl">Colour</span>${seg('scan', 'colour', [['color', 'Colour'], ['gray', 'Grey'], ['bw', 'B&amp;W']])}</div>
  </div>`;
}

function vScan() {
  const s = S.scan;
  let stage = '';
  if (s.phase === 'idle') {
    const blocked = s.source === 'feeder' && feederReported() && !feederLoaded();
    stage = `<div class="empty">${svg('scan')}<b style="color:var(--ink);font-size:1.1875rem">Ready to scan</b>
     <span>${feederLoaded() ? 'Paper detected in the feeder' : 'Place the page on the glass'}</span></div>
     <button class="btn primary block" data-act="startscan" ${blocked ? 'disabled' : ''}>${svg('scan')}Start scan</button>`;
  } else if (s.phase === 'scanning') {
    stage = `<div class="empty"><b style="color:var(--ink);font-size:1.1875rem">Scanning…</b><span>This takes a few seconds per page.</span></div>`;
  } else if (s.phase === 'review') {
    stage = `<div class="lbl">Ready to save</div>
     <div class="field"><span class="lbl">Order of the second side</span>${seg('scan', 'order', [['reverse', 'Reverse (flipped stack)'], ['same', 'Same order']])}</div>
     <div class="hint">Check the order matches the paper. Front and back pages are paired in turn.</div>
     <div class="actions"><button class="btn primary" data-act="finishscan">Save scan</button><button class="btn" data-act="cancelscan">Cancel</button></div>`;
  } else if (s.phase === 'done') {
    const previews = s.pages.map((p) => {
      const url = S.previews[`${s.scanId}:${p.page_no}`];
      return `<div class="pg ${s.preset === 'photo' ? 'photo' : ''}" style="padding:0;overflow:hidden">${url ? `<img alt="Page ${p.page_no}" src="${url}" style="width:100%;height:100%;object-fit:cover">` : '<i></i><i></i><i></i>'}<em>${p.page_no}${p.side ? (p.side === 'back' ? 'b' : 'a') : ''}</em></div>`;
    }).join('');
    stage = `<div class="lbl">${s.pages.length} page${s.pages.length === 1 ? '' : 's'} · ${esc(s.res)} dpi</div>
     <div class="pages">${previews}</div>
     <div class="hint">${s.waiting ? 'The storage server is unreachable. This scan is held on this system and saved when the server is back.' : 'Saved to Recent. It is locked with your PIN.'} The tablet only shows a preview. It keeps no copy.</div>
     <div class="actions"><button class="btn primary" data-act="emailscan">${svg('mail')}Email</button>
      <button class="btn" data-act="phonelink">Get on phone (QR)</button>
      <button class="btn" data-act="discard">${svg('redo')}Delete now</button></div>`;
  }
  return head('Scan', 'Scans are kept for 48 hours in Recent, locked with your PIN') +
    `<div class="grid two">${scanOptions()}<div class="card stage">${stage}</div></div>`;
}

function vCopy() {
  const c = S.copy;
  return head('Copy', 'Scans the pages, then prints the copies') + `<div class="grid two"><div class="card">
   <div class="field"><span class="lbl">Copies</span>${stepper('copy')}</div>
   <div class="field"><span class="lbl">Colour</span>${seg('copy', 'colour', [['color', 'Colour'], ['gray', 'Grey']])}</div>
   <div class="field" style="margin-bottom:0"><span class="lbl">Source</span>${seg('copy', 'source', [['auto', 'Auto'], ['glass', 'Glass']].concat(hasFeeder() ? [['feeder', 'Feeder']] : []))}</div>
   <div class="hint" style="margin-top:1rem">One-sided copies only for now. Two-sided copying is not built yet.</div></div>
   <div class="card stage"><div class="empty">${svg('copy')}<b style="color:var(--ink);font-size:1.1875rem">${c.copies} ${c.copies === 1 ? 'copy' : 'copies'}</b><span>${feederLoaded() && c.source !== 'glass' ? 'Paper detected in the feeder' : 'Place the page on the glass'}</span></div>
   <button class="btn primary block" data-act="docopy">${svg('copy')}Start copy</button></div></div>`;
}

function vPrint() {
  const p = S.print;
  const sidesShown = reported(printerDuplex());
  const colourShown = reported(printerColour());
  const sideOpts = [['one', '1-sided']];
  if (printerDuplex()) sideOpts.push(['long', '2-sided']);
  return head('Print', 'Uploaded files are deleted as soon as they have printed') + `<div class="grid two">
   <div class="card${secCls('howprint')}">${secHead('howprint', 'How printing works')}
     <ol style="margin:0;padding-left:1.25rem;display:flex;flex-direction:column;gap:0.75rem;font-size:1rem">
      <li>Easiest: on any phone, tablet or computer, open the normal print dialog and choose <b>${esc(shareName())}</b>.</li>
      <li>Or set the options here and tap <b>Print</b> to get a QR code for a one-time upload.</li>
      <li>Either way, the file is deleted once it has printed.</li></ol>
     <p class="note" style="margin:1rem 0 0">PrintOS keeps no files to print from. QR links work for one upload and expire after 5 minutes.</p>
   </div>
   <div style="display:flex;flex-direction:column;gap:1rem;min-width:0"><div class="card">
    <div class="field"><span class="lbl">Copies</span>${stepper('print')}</div>
    ${sidesShown ? `<div class="field"><span class="lbl">Sides</span>${seg('print', 'sides', sideOpts)}</div>` : ''}
    ${colourShown ? `<div class="field"><span class="lbl">Colour</span>${seg('print', 'colour', [['color', 'Colour'], ['gray', 'Grey']])}</div>` : ''}
    <button class="btn primary block" data-act="doprint">${svg('print')}Get QR code${p.copies > 1 ? ' · ' + p.copies + ' copies' : ''}</button></div>${`<div class="card"><h2>Print queue</h2>${queueList()}</div>`}</div></div>`;
}

function vInk() {
  const L = S.supplies;
  const low = lowInk();
  return head('Ink', 'Levels come from the printer over USB') + `<div class="grid two"><div class="card"><h2>Tanks</h2>
   ${L.length ? `<div class="tanks">${L.map((s) => `<div class="tank"><div class="tube"><i style="height:${s.level}%;background:${esc(s.colour || 'var(--accent)')}"></i></div><b class="mono">${s.level}%</b><span class="sub">${esc(s.name)}</span></div>`).join('')}</div>` : '<div class="hint">The printer reports no ink levels.</div>'}
   ${low.length ? `<div class="hint warn" style="margin-top:1rem">${esc(low.join(', '))} is low. Refill soon.</div>` : ''}</div>
   <div class="card"><h2>Maintenance</h2><div class="note" style="line-height:1.5">Cleaning and alignment appear here only when the printer reports them over USB. This printer does not report them to PrintOS.</div>
   <div class="note" style="margin-top:0.75rem">Levels are estimates reported by the printer. Check the tanks too.</div></div></div>`;
}

function pinPad() {
  const d = [0, 1, 2, 3].map((i) => `<i class="${i < S.pin.entry.length ? 'on' : ''}"></i>`).join('');
  return `<div class="lbl" role="status">${S.pin.err ? esc(S.pin.err) : (S.pin.msg || 'Enter PIN')}</div><div class="dots">${d}</div>
     <div class="keys">${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => `<button data-act="pin" data-val="${n}">${n}</button>`).join('')}<button data-act="pinclear" aria-label="Clear">C</button><button data-act="pin" data-val="0">0</button><button data-act="pinback" aria-label="Delete last digit">⌫</button></div>`;
}

function vRecent() {
  if (!serverUp()) return head('Recent scans', 'Storage server unreachable') + `<div class="card"><div class="hint warn">Recent scans live on your storage server, which this system cannot reach right now. New scans are held here and saved when it is back. Printing is not affected.</div></div>`;
  if (!S.unlock) {
    const setNeeded = S.status && S.pinSet === false;
    return head('Recent scans', 'Kept for 48 hours. Enter your PIN to open them.') + `<div class="card" style="max-width:26.25rem;margin:0 auto;width:100%;display:flex;flex-direction:column;gap:1.125rem;align-items:center">
     ${setNeeded ? '<div class="hint">No PIN is set yet. Enter a new four-digit PIN. You will need it to open Recent.</div>' : ''}
     ${pinPad()}</div>`;
  }
  const rows = S.scans.length ? S.scans.map((r) => `<li style="align-items:center;gap:0.875rem;flex-wrap:wrap">
    <div class="pg" style="width:3rem;flex:none;padding:0.5rem 0.375rem"><i></i><i></i><i></i></div>
    <div style="flex:1;min-width:9.375rem"><b>${esc(r.name)}</b><div class="sub">${r.page_count} page${r.page_count === 1 ? '' : 's'} · ${esc(r.colour_mode || '')} · ${timeAgo(r.created_at)}</div>
     <div class="note">Deletes in about ${hoursLeft(r.expires_at)} h</div></div>
    <div class="actions" style="gap:0.5rem"><button class="btn" style="min-height:3rem;padding:0 1rem;font-size:0.9375rem" data-act="rmail" data-id="${esc(r.id)}">Email</button>
     <button class="btn" style="min-height:3rem;padding:0 1rem;font-size:0.9375rem" data-act="rphone" data-id="${esc(r.id)}">Phone QR</button>
     <button class="btn" style="min-height:3rem;padding:0 1rem;font-size:0.9375rem" data-act="rdel" data-id="${esc(r.id)}">Delete</button></div></li>`).join('')
    : '<li><span class="sub">No scans in the last 48 hours.</span></li>';
  return head('Recent scans', 'Unlocked. It locks again when you leave this screen.') + `<div class="card"><div style="display:flex;justify-content:space-between;align-items:center;gap:0.75rem;flex-wrap:wrap;margin-bottom:0.5rem">
    <h2 style="margin:0">Last 48 hours</h2><button class="btn" style="min-height:3rem;padding:0 1rem" data-act="lock">Lock now</button></div>
    <ul class="list">${rows}</ul></div>`;
}

// Setup sections collapse on phones so the screen needs little scrolling. PC keeps them open.
const isWide = () => window.matchMedia('(min-width:900px) and (pointer:fine)').matches;
const closedSec = (id) => (S.closed[id] !== undefined ? S.closed[id] : !isWide());
const secCls = (id) => (closedSec(id) ? ' closed' : '');
const secHead = (id, title) => `<h2 data-act="sec" data-id="${id}" aria-expanded="${!closedSec(id)}">${title}</h2>`;

function vSetup() {
  const st = S.settings || {};
  const favRows = S.favs.length ? S.favs.map((f) => `<li style="align-items:center"><span><b>${esc(f.name)}</b><div class="sub">${esc(f.email)}</div></span><button class="preset" data-act="favdel" data-id="${f.id}">Remove</button></li>`).join('') : '<li><span class="sub">No favourites yet.</span></li>';
  const emailOn = !!S.status?.email?.configured;
  const pinSet = S.pinSet;
  return head('Setup', 'Connection, email and storage') + `<div class="grid two">
   <div style="display:flex;flex-direction:column;gap:1rem;min-width:0">
   <div class="card${secCls('conn')}">${secHead('conn', 'Printer connection')}<dl class="kv">
     <dt>Link</dt><dd>USB</dd><dt>Printer</dt><dd>${esc(S.status?.printer?.model || 'Not reported')}</dd>
     <dt>Network</dt><dd>${esc(S.status?.network || 'Not reported')}</dd></dl></div>
   <div class="card${secCls('maint')}">${secHead('maint', 'Maintenance mode')}<div class="note" style="font-size:0.875rem;line-height:1.5">To update firmware, turn the printer's Wi-Fi on from its own touchscreen, install the update, then turn it off again. Keep the printer's Wi-Fi and automatic updates off the rest of the time. PrintOS cannot check these for you.</div></div>
   <div class="card${secCls('fav')}">${secHead('fav', 'Favourite email recipients')}<ul class="list">${favRows}</ul>
    <div class="field" style="margin-top:0.75rem"><label for="favName">Name</label><input id="favName" type="text" placeholder="Anna"></div>
    <div class="field"><label for="favEmail">Email</label><input id="favEmail" type="email" placeholder="anna@example.com"></div>
    <button class="btn" data-act="favadd">Add favourite</button></div>
   </div>
   <div style="display:flex;flex-direction:column;gap:1rem;min-width:0">
   <div class="card${secCls('devices')}">${secHead('devices', 'Other devices')}
    <div class="field"><label for="sname">Name shown on other devices</label><input id="sname" type="text" value="${esc(shareName())}"></div>
    <button class="btn" data-act="savename">Save name</button>
    <ul class="list" style="margin-top:1rem">
     <li><span>AirPrint and Bonjour<div class="sub">iPhone, iPad, Mac</div></span><span class="t">Printer discovery</span></li>
     <li><span>Mopria and IPP Everywhere<div class="sub">Android, Windows, Linux</div></span><span class="t">Printer discovery</span></li>
     <li><span>Scanner sharing (AirScan)<div class="sub">Scan from Mac, iPhone, Android</div></span><span class="t">Not set up yet</span></li></ul></div>
   <div class="card${secCls('email')}">${secHead('email', 'Email')}<div class="hint ${emailOn ? '' : 'warn'}">${emailOn ? 'Email is set up.' : 'Email is not set up yet. It needs the mail server settings from the installer.'}</div></div>
   <div class="card${secCls('storage')}">${secHead('storage', 'Storage server')}
    <div class="hint ${serverUp() ? '' : 'warn'}">${serverUp() ? 'Connected' : 'Unreachable. New scans are held here until it is back.'}</div>
    <div class="field" style="margin-top:0.75rem"><label for="hold">Keep recent scans for</label><select id="hold" data-setting="retention_hours">${[24, 48, 72].map((h) => `<option value="${h}" ${st.retention_hours == h ? 'selected' : ''}>${h} hours</option>`).join('')}</select></div>
    <div class="field"><label for="cap">Storage limit</label><select id="cap" data-setting="storage_limit_mb">${[[1024, '1 GB'], [2048, '2 GB'], [4096, '4 GB']].map(([v, l]) => `<option value="${v}" ${st.storage_limit_mb == v ? 'selected' : ''}>${l}</option>`).join('')}</select>
     <div class="note">Scans are removed after the time above, or sooner (oldest first) if the limit is reached.</div></div>
    <button class="btn" data-act="savestorage">Save storage settings</button>
    <div class="note" style="margin-top:0.75rem">Changing these needs the PIN.</div></div>
   <div class="card${secCls('pin')}">${secHead('pin', 'Recent scans PIN')}
    <div class="note">${pinSet ? 'Change the PIN. You need the current PIN, or the unlock screen, to do this.' : 'No PIN is set yet. Set one before using Recent.'}</div>
    <button class="btn" data-act="pinchange" style="margin-top:0.75rem">${pinSet ? 'Change PIN' : 'Set PIN'}</button></div>
   </div></div>`;
}

const VIEWS = { home: vHome, scan: vScan, copy: vCopy, print: vPrint, recent: vRecent, ink: vInk, setup: vSetup };

// ---------------------------------------------------------------- modals

function modalHtml() {
  const m = S.modal;
  if (!m) return '';
  if (m.type === 'flip') return `<div class="scrim"><div class="modal" role="dialog" aria-modal="true"><h3>Flip the pages</h3>
    <p style="margin:0;color:var(--muted)">Turn the stack over, keep the same order, and load it ${feederLoaded() ? 'in the feeder' : 'on the glass'} for the second side.</p>
    <button class="btn primary block" data-act="flipgo">Scan the other side</button>
    <button class="btn block" data-act="cancelscan">Cancel</button></div></div>`;
  if (m.type === 'email') {
    const list = parseList(m.text);
    const favChips = S.favs.map((f) => `<button class="preset" data-act="favtoggle" data-val="${esc(f.email)}" aria-pressed="${list.includes(f.email)}">${esc(f.name)}</button>`).join('');
    return `<div class="scrim"><div class="modal" role="dialog" aria-modal="true"><h3>Email this scan</h3>
    <div class="field" style="margin:0"><label class="lbl" for="to">To</label><input id="to" type="text" inputmode="email" value="${esc(m.text)}" placeholder="Pick a favourite or type an address"></div>
    <div class="presets">${favChips || '<span class="sub">Add favourites in Setup to tap them here.</span>'}</div>
    ${!S.status?.email?.configured ? '<div class="hint warn">Email is not set up yet.</div>' : ''}
    <button class="btn primary block" data-act="sendmail" ${S.status?.email?.configured ? '' : 'disabled'}>${svg('mail')}Send</button>
    <button class="btn block" data-act="closemodal">Cancel</button></div></div>`;
  }
  if (m.type === 'qr') return `<div class="scrim"><div class="modal" role="dialog" aria-modal="true"><h3>${esc(m.title)}</h3>
    <p style="margin:0;color:var(--muted)">${esc(m.help)}</p>
    <div class="qrbox">${m.svg}</div>
    <div class="url">${esc(m.url)}</div>
    <div class="note" style="text-align:center">${esc(m.note)}</div>
    ${m.fallback ? '<button class="btn block" data-act="pickup">Choose a file on this tablet instead</button><input id="up" type="file" accept="application/pdf,image/jpeg,image/png" hidden>' : ''}
    <button class="btn block" data-act="closemodal">Done</button></div></div>`;
  if (m.type === 'pin') return `<div class="scrim"><div class="modal" role="dialog" aria-modal="true"><h3>Enter PIN</h3>
    ${pinPad()}
    <button class="btn block" data-act="closemodal">Cancel</button></div></div>`;
  if (m.type === 'printer') {
    const p = S.status?.printer || {};
    const c = S.caps || {};
    const row = (k, v) => (v === undefined || v === null || v === '' ? '' : `<dt>${k}</dt><dd>${esc(v)}</dd>`);
    return `<div class="scrim"><div class="modal" role="dialog" aria-modal="true"><h3>${esc(p.model || 'Printer')}</h3>
     <div><div class="lbl" style="margin-bottom:0.5rem">CONNECTION</div><dl class="kv">${row('Connected via', 'USB')}${row('Status', p.state)}</dl></div>
     <div><div class="lbl" style="margin-bottom:0.5rem">PRINTING</div><dl class="kv">${row('Colour', c.printer ? (c.printer.colour ? 'Yes' : 'No') : undefined)}${row('Two-sided', c.printer ? (c.printer.duplex ? 'Yes' : 'No') : undefined)}${row('Paper', c.printer?.paper_sizes?.join(', '))}</dl></div>
     <div><div class="lbl" style="margin-bottom:0.5rem">SCANNING</div><dl class="kv">${row('Glass', c.scanner ? (c.scanner.glass ? 'Yes' : 'No') : undefined)}${row('Feeder', c.scanner ? (c.scanner.feeder ? 'Yes' : 'No') : undefined)}${row('Resolution', c.scanner?.resolutions?.length ? 'Up to ' + Math.max(...c.scanner.resolutions) + ' dpi' : undefined)}</dl></div>
     <div class="note">Read from the printer. Only what the printer reports is shown.</div>
     <button class="btn primary block" data-act="closemodal">Close</button></div></div>`;
  }
  if (m.type === 'pinchange') return `<div class="scrim"><div class="modal" role="dialog" aria-modal="true"><h3>${S.pinSet ? 'Change PIN' : 'Set PIN'}</h3>
    <p style="margin:0;color:var(--muted)">${S.pinSet ? 'Enter the current PIN first.' : 'Choose four digits.'}</p>
    <div class="field" style="margin:0"><label class="lbl" for="pinOld">${S.pinSet ? 'Current PIN' : 'New PIN'}</label><input id="pinOld" type="password" inputmode="numeric" maxlength="4" pattern="[0-9]{4}"></div>
    ${S.pinSet ? '<div class="field" style="margin:0"><label class="lbl" for="pinNew">New PIN</label><input id="pinNew" type="password" inputmode="numeric" maxlength="4" pattern="[0-9]{4}"></div>' : ''}
    <button class="btn primary block" data-act="pinsave">Save</button>
    <button class="btn block" data-act="closemodal">Cancel</button></div></div>`;
  return '';
}

function parseList(text) {
  return String(text || '').split(',').map((s) => s.trim()).filter(Boolean);
}

// ---------------------------------------------------------------- render

function render() {
  const app = document.getElementById('app');
  // Only the <main> content area scrolls. Keep its position across re-renders.
  const y = app.querySelector('main')?.scrollTop || 0;
  const view = VIEWS[S.view]();
  app.innerHTML = `<nav aria-label="Main"><div class="brand">PRINTOS</div>${Object.keys(NAMES).map((k) => `<button class="nb" data-go="${k}" ${S.view === k ? 'aria-current="page"' : ''}>${svg(k)}${NAMES[k]}</button>`).join('')}</nav>
   <main>${view}</main>${modalHtml()}${S.toast ? `<div class="toast" role="status">${esc(S.toast)}</div>` : ''}`;
  const main = app.querySelector('main');
  if (main) main.scrollTop = y;
}

// ---------------------------------------------------------------- navigation and data

function lockNow() {
  if (S.unlock) api('/api/pin/lock', { method: 'POST', headers: unlockHeaders() }).catch(() => {});
  S.unlock = null;
  S.scans = [];
  revokePreviews();
}

function revokePreviews() {
  for (const url of Object.values(S.previews)) URL.revokeObjectURL(url);
  S.previews = {};
}

function go(view) {
  const main = document.querySelector('main');
  if (main && view !== S.view) main.scrollTop = 0;  // a new screen starts at the top
  if (S.view === 'recent' && view !== 'recent') lockNow();
  if (S.view === 'scan' && view !== 'scan' && S.scan.phase === 'done') resetScan();
  S.view = view;
  S.modal = null;
  S.pin = { entry: '', err: '', msg: '' };
  if (view === 'setup') loadSetup();
  if (view === 'recent' && S.unlock) loadScans();
  render();
}

function resetScan() {
  S.scan.phase = 'idle';
  S.scan.pages = [];
  S.scan.scanId = null;
  S.scan.draft = null;
  revokePreviews();
}

function busyTyping() {
  const el = document.activeElement;
  return !!(S.modal || (el && ['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName)));
}

function renderIfIdle() {
  if (!busyTyping()) render();
}

async function refresh() {
  try { S.status = await api('/api/status'); } catch (e) { /* keep the last good status */ }
  try { S.queue = (await api('/api/print/queue')).jobs; } catch (e) { /* ignore */ }
  try { S.pinSet = (await api('/api/pin/state')).set; } catch (e) { /* ignore */ }
  try { S.activity = (await api('/api/activity')).activity; } catch (e) { /* ignore */ }
  try { S.supplies = (await api('/api/supplies')).supplies; } catch (e) { /* ignore */ }
  if (S.unlock) await loadScans();
  renderIfIdle();
}

async function loadScans() {
  try { S.scans = (await api('/api/scans', { headers: unlockHeaders() })).scans.filter((s) => !s.waiting); } catch (e) { /* 401 handled in api() */ }
}

async function loadSetup() {
  try { S.favs = (await api('/api/favourites')).favourites; } catch (e) { /* ignore */ }
  try { S.settings = await api('/api/settings'); } catch (e) { /* ignore */ }
  try { const st = await api('/api/pin/state'); S.pinSet = st.set; } catch (e) { /* ignore */ }
  render();
}

async function loadCaps() {
  try { S.caps = await api('/api/capabilities'); } catch (e) { /* ignore */ }
  try { S.settings = await api('/api/settings'); } catch (e) { /* ignore */ }
  render();
}

// Something that needs the PIN: ask for it, then carry on.
function pinGate(next) {
  if (S.unlock) return next();
  S.pendingAfterPin = next;
  S.modal = { type: 'pin' };
  S.pin = { entry: '', err: '', msg: 'Enter PIN' };
  render();
}

// ---------------------------------------------------------------- scanning

async function startScan() {
  const s = S.scan;
  s.phase = 'scanning';
  render();
  try {
    const body = { source: s.source, colour: s.colour, dpi: Number(s.res), duplex: s.sides === '2' ? 'manual' : 'none' };
    const r = await api('/api/scan', { method: 'POST', body });
    if (r.stage === 'front_done') {
      s.draft = r.draft_id;
      s.phase = 'idle';
      S.modal = { type: 'flip' };
    } else {
      setScanDone(r.scan, r.scan_token);
    }
  } catch (e) {
    s.phase = 'idle';
    toast(e.message);
  }
  render();
}

async function scanBackSide() {
  S.modal = null;
  S.scan.phase = 'scanning';
  render();
  try {
    const r = await api(`/api/scan/${S.scan.draft}/back`, { method: 'POST' });
    S.scan.phase = 'review';
    if (!r.counts_match) toast('The two sides do not match in count. Check the order before saving.');
  } catch (e) {
    S.scan.phase = 'idle';
    S.scan.draft = null;
    toast(e.message);
  }
  render();
}

async function finishScan() {
  try {
    const r = await api(`/api/scan/${S.scan.draft}/finish`, { method: 'POST', body: { back_order: S.scan.order } });
    S.scan.draft = null;
    setScanDone(r.scan, r.scan_token);
    if (r.warning) toast(r.warning);
  } catch (e) {
    toast(e.message);
  }
  render();
}

function setScanDone(scan, token) {
  const s = S.scan;
  s.phase = 'done';
  s.scanId = scan.id;
  s.pages = scan.pages;
  s.waiting = !!scan.waiting;
  s.name = scan.name;
  S.scanTokens[scan.id] = token;
  revokePreviews();
  for (const p of scan.pages) loadPreview(scan.id, p.page_no, token);
}

async function loadPreview(scanId, pageNo, token) {
  try {
    const headers = token ? { 'X-Scan-Token': token } : unlockHeaders();
    const r = await api(`/api/scans/${scanId}/pages/${pageNo}`, { headers, raw: true });
    if (!r.ok) return;
    const url = URL.createObjectURL(await r.blob());
    S.previews[`${scanId}:${pageNo}`] = url;
    render();
  } catch (e) { /* preview is optional */ }
}

async function discardScan() {
  const id = S.scan.scanId;
  try {
    await api(`/api/scans/${id}`, { method: 'DELETE', headers: unlockHeaders() });
  } catch (e) {
    toast(e.message);
    return;
  }
  delete S.scanTokens[id];
  resetScan();
  toast('Scan deleted');
  render();
}

// ---------------------------------------------------------------- email, phone links, printing

function openEmail(scanId) {
  S.modal = { type: 'email', scanId, text: '' };
  render();
}

async function sendEmail() {
  const m = S.modal;
  const to = parseList(m.text);
  if (!to.length) { toast('Add an address first'); return; }
  try {
    await api(`/api/scans/${m.scanId}/email`, { method: 'POST', headers: scanHeaders(m.scanId), body: { to } });
    S.modal = null;
    toast(`Sent to ${to.join(', ')}`);
    loadActivity();
  } catch (e) {
    toast(e.message);
  }
  render();
}

async function loadActivity() {
  try { S.activity = (await api('/api/activity')).activity; } catch (e) { /* ignore */ }
}

async function scanPhoneLink(scanId) {
  try {
    const r = await api(`/api/scans/${scanId}/phone-link`, { method: 'POST', headers: scanHeaders(scanId) });
    S.modal = { type: 'qr', title: 'Get this scan on your phone', help: 'Scan the code with your phone camera. The phone downloads the pages.', svg: r.qr_svg, url: r.url, note: 'Works once for each page · expires in 5 minutes' };
  } catch (e) {
    toast(e.message);
    return;
  }
  render();
}

async function printQr() {
  const p = S.print;
  const body = { copies: p.copies, duplex: p.sides === 'long' ? 'long' : 'none', colour: p.colour === 'gray' ? 'gray' : 'color', name: 'Phone upload' };
  try {
    const r = await api('/api/print/qr', { method: 'POST', body });
    S.modal = { type: 'qr', title: 'Print from your phone', help: 'Scan this code with your phone camera, then choose a file to print.', svg: r.qr_svg, url: r.url, note: `One upload · expires in 5 minutes · ${p.copies} ${p.copies === 1 ? 'copy' : 'copies'}`, fallback: true, options: body };
  } catch (e) {
    toast(e.message);
    return;
  }
  render();
}

async function uploadFromTablet(file) {
  // Open question in the design: keep or remove this fallback. It works for now.
  try {
    const r = await api('/api/print/qr', { method: 'POST', body: S.modal.options });
    const token = r.url.split('/').pop();
    const form = new FormData();
    form.append('file', file, file.name);
    const res = await fetch(`/api/upload/${token}`, { method: 'POST', body: form });
    const text = await res.text();
    const ok = /Sent to the printer/.test(text);
    S.modal = null;
    toast(ok ? 'Sent to the printer' : 'The file was not sent. Check its type and size.');
  } catch (e) {
    toast(e.message);
  }
  render();
}

async function copyNow() {
  const c = S.copy;
  try {
    const r = await api('/api/copy', { method: 'POST', body: { copies: c.copies, colour: c.colour, source: c.source } });
    toast(`Sent ${r.pages} page${r.pages === 1 ? '' : 's'} to the printer`);
  } catch (e) {
    toast(e.message);
  }
  render();
}

// ---------------------------------------------------------------- setup actions

async function addFavourite() {
  const name = document.getElementById('favName').value.trim();
  const email = document.getElementById('favEmail').value.trim();
  try {
    await api('/api/favourites', { method: 'POST', body: { name, email } });
    toast('Favourite added');
    loadSetup();
  } catch (e) {
    toast(e.message);
  }
}

async function removeFavourite(id) {
  try {
    await api(`/api/favourites/${id}`, { method: 'DELETE' });
    loadSetup();
  } catch (e) {
    toast(e.message);
  }
}

async function saveSettings(values, done) {
  pinGate(async () => {
    try {
      S.settings = await api('/api/settings', { method: 'PUT', headers: unlockHeaders(), body: values });
      toast(done);
    } catch (e) {
      toast(e.message);
    }
    render();
  });
}

// ---------------------------------------------------------------- PIN

async function enterPinDigit(value) {
  if (S.pin.entry.length >= 4) return;
  S.pin.entry += value;
  S.pin.err = '';
  if (S.pin.entry.length < 4) { render(); return; }
  const pin = S.pin.entry;
  S.pin.entry = '';
  if (S.pinSet === false) {
    try {
      await api('/api/pin/set', { method: 'POST', body: { pin } });
      S.pinSet = true;
    } catch (e) {
      S.pin.err = e.message;
      render();
      return;
    }
  }
  try {
    const r = await api('/api/pin/unlock', { method: 'POST', body: { pin } });
    S.unlock = r.token;
    S.pin = { entry: '', err: '', msg: '' };
    if (S.modal?.type === 'pin') S.modal = null;
    const next = S.pendingAfterPin;
    S.pendingAfterPin = null;
    if (next) { await next(); } else { await loadScans(); }
  } catch (e) {
    S.pin.err = e.retryAfter ? `Locked. Try again in ${Math.ceil(e.retryAfter / 60)} min.` : e.message;
  }
  render();
}

// ---------------------------------------------------------------- events

document.addEventListener('click', (e) => {
  const g = e.target.closest('[data-go]');
  if (g) { go(g.dataset.go); return; }
  const st = e.target.closest('[data-set]');
  if (st) {
    const [grp, key] = st.dataset.set.split('.');
    S[grp][key] = st.dataset.val;
    if (grp === 'scan' && key !== 'order') S.scan.preset = '';
    render();
    return;
  }
  const a = e.target.closest('[data-act]');
  if (!a) return;
  const v = a.dataset.val;
  switch (a.dataset.act) {
    case 'step': {
      const o = S[a.dataset.g];
      o.copies = Math.min(99, Math.max(1, o.copies + Number(a.dataset.d)));
      render();
      break;
    }
    case 'preset':
      Object.assign(S.scan, PRESETS[v], { preset: v });
      render();
      break;
    case 'startscan': startScan(); break;
    case 'flipgo': scanBackSide(); break;
    case 'finishscan': finishScan(); break;
    case 'cancelscan':
      S.modal = null;
      if (S.scan.draft) api(`/api/scan/${S.scan.draft}`, { method: 'DELETE' }).catch(() => {});
      S.scan.draft = null;
      S.scan.phase = 'idle';
      render();
      break;
    case 'emailscan': openEmail(S.scan.scanId); break;
    case 'phonelink': scanPhoneLink(S.scan.scanId); break;
    case 'discard': pinGate(discardScan); break;
    case 'docopy': copyNow(); break;
    case 'doprint': printQr(); break;
    case 'pickup': document.getElementById('up')?.click(); break;
    case 'pin': enterPinDigit(v); break;
    case 'pinback': S.pin.entry = S.pin.entry.slice(0, -1); render(); break;
    case 'pinclear': S.pin = { entry: '', err: '', msg: '' }; render(); break;
    case 'lock': lockNow(); render(); break;
    case 'rmail': {
      const r = S.scans.find((x) => x.id === a.dataset.id);
      if (r) { S.modal = { type: 'email', scanId: r.id, text: '' }; render(); }
      break;
    }
    case 'rphone': scanPhoneLink(a.dataset.id); break;
    case 'rdel':
      api(`/api/scans/${a.dataset.id}`, { method: 'DELETE', headers: unlockHeaders() })
        .then(() => { S.scans = S.scans.filter((x) => x.id !== a.dataset.id); toast('Scan deleted'); render(); })
        .catch((err) => toast(err.message));
      break;
    case 'sendmail': sendEmail(); break;
    case 'favtoggle': {
      const m = S.modal;
      const list = parseList(m.text);
      const i = list.indexOf(v);
      if (i > -1) list.splice(i, 1); else list.push(v);
      m.text = list.join(', ');
      render();
      break;
    }
    case 'favadd': addFavourite(); break;
    case 'favdel': removeFavourite(a.dataset.id); break;
    case 'jobcancel':
      api(`/api/print/queue/${encodeURIComponent(a.dataset.id)}`, { method: 'DELETE' })
        .then(() => refresh()).catch((err) => toast(err.message));
      break;
    case 'savename':
      saveSettings({ share_name: document.getElementById('sname').value.trim() }, 'Name saved');
      break;
    case 'savestorage':
      saveSettings({
        retention_hours: Number(document.getElementById('hold').value),
        storage_limit_mb: Number(document.getElementById('cap').value)
      }, 'Storage settings saved');
      break;
    case 'pinchange':
      S.modal = { type: 'pinchange' };
      render();
      break;
    case 'pinsave': savePin(); break;
    case 'closemodal':
      if (S.modal?.type === 'pin') S.pendingAfterPin = null;
      S.modal = null;
      render();
      break;
    case 'togglemore': S.homeMore = !S.homeMore; render(); break;
    case 'sec': S.closed[a.dataset.id] = !closedSec(a.dataset.id); render(); break;
    case 'printerinfo': S.modal = { type: 'printer' }; render(); break;
    default: break;
  }
});

async function savePin() {
  const oldPin = document.getElementById('pinOld').value.trim();
  const newPin = document.getElementById('pinNew') ? document.getElementById('pinNew').value.trim() : oldPin;
  try {
    if (S.pinSet) {
      await api('/api/pin/change', { method: 'POST', headers: unlockHeaders(), body: { old: oldPin, new: newPin } });
    } else {
      await api('/api/pin/set', { method: 'POST', body: { pin: oldPin } });
      S.pinSet = true;
    }
    S.modal = null;
    toast('PIN saved');
  } catch (e) {
    toast(e.message);
  }
  render();
}

document.addEventListener('input', (e) => {
  if (e.target.id === 'to' && S.modal) S.modal.text = e.target.value;
});

document.addEventListener('change', (e) => {
  if (e.target.id === 'up' && e.target.files[0]) uploadFromTablet(e.target.files[0]);
});

// ---------------------------------------------------------------- start

(async function start() {
  render();
  await loadCaps();
  await refresh();
  setInterval(refresh, 5000);
  setInterval(() => { api('/api/supplies').then((r) => { S.supplies = r.supplies; }).catch(() => {}); }, 30000);
})();
