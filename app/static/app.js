const $ = (id) => document.getElementById(id);
let settings = {};
let latencyChart, hourChart, durationChart, starlinkChart, obstructionChart;

const i18n = {
  ru: {
    subtitle: 'Мониторинг микропадений Starlink',
    uptimeToday: 'Аптайм сегодня', outagesToday: 'Обрывы сегодня', downtimeToday: 'Недоступность сегодня', longestOutage: 'Самый длинный обрыв',
    currentTargets: 'Текущие цели', liveChecks: 'Живые проверки', outageEvents: 'События обрывов', outagesByHour: 'Обрывы по часам',
    patterns: 'Найденные закономерности', settings: 'Настройки', runSpeedtest: 'Запустить speedtest сейчас', enableTelemetry: 'Обновлять телеметрию',
    telemetryHint: 'Если включено, DishPulse регулярно опрашивает локальные диагностические данные Starlink.', fetchStarlinkNow: 'Получить данные Starlink сейчас',
    starlinkTelemetry: 'Телеметрия Starlink', slState: 'Состояние', slLatency: 'Задержка', slObstruction: 'Заслонение', slUptime: 'Аптайм', dishDirection: 'Направление тарелки',
    obstructionQuality: 'Качество канала', starlinkTrend: 'Тренд Starlink', deviceInfo: 'Информация об устройстве', linkMetrics: 'Параметры связи', powerUsage: 'Питание и использование',
    activeAlerts: 'Активные алерты', rawTelemetry: 'Сырая телеметрия', durationDistribution: 'Распределение длительности', weeklyHeatmap: 'Тепловая карта по неделе', obstructionFocus: 'Фокус на заслонении'
  },
  en: {
    subtitle: 'Starlink outage monitor',
    uptimeToday: 'Uptime today', outagesToday: 'Outages today', downtimeToday: 'Downtime today', longestOutage: 'Longest outage',
    currentTargets: 'Current targets', liveChecks: 'Live checks', outageEvents: 'Outage events', outagesByHour: 'Outages by hour',
    patterns: 'Detected patterns', settings: 'Settings', runSpeedtest: 'Run speedtest now', enableTelemetry: 'Enable telemetry updates',
    telemetryHint: 'If enabled, DishPulse polls local Starlink diagnostic data.', fetchStarlinkNow: 'Fetch Starlink now',
    starlinkTelemetry: 'Starlink telemetry', slState: 'State', slLatency: 'Latency', slObstruction: 'Obstruction', slUptime: 'Uptime', dishDirection: 'Dish direction',
    obstructionQuality: 'Link quality', starlinkTrend: 'Starlink trend', deviceInfo: 'Device info', linkMetrics: 'Link metrics', powerUsage: 'Power & usage',
    activeAlerts: 'Active alerts', rawTelemetry: 'Raw telemetry', durationDistribution: 'Duration distribution', weeklyHeatmap: 'Weekly heatmap', obstructionFocus: 'Obstruction focus'
  }
};

function t(key){ return (i18n[settings.language || 'ru'] || i18n.ru)[key] || key; }
function applyLang(){ document.querySelectorAll('[data-i18n]').forEach(el => el.textContent = t(el.dataset.i18n)); $('subtitle').textContent = t('subtitle'); $('langSelect').value = settings.language || 'ru'; }
function applyTheme(){ const theme = settings.theme || 'dark'; document.body.classList.toggle('light', theme === 'light'); $('themeToggle').textContent = theme === 'light' ? '☀️' : '🌙'; }
function ms(v){ if(v == null) return '—'; if(v < 1000) return `${v} ms`; return `${(v/1000).toFixed(1)} s`; }
function secHuman(sec){ if(sec == null) return '—'; sec = Math.round(sec); const d=Math.floor(sec/86400), h=Math.floor((sec%86400)/3600), m=Math.floor((sec%3600)/60); return `${d?d+'d ':''}${h?h+'h ':''}${m}m`.trim(); }
function num(v, d=2){ return v == null ? '—' : Number(v).toFixed(d); }
function mbpsFromBps(v){ return v == null ? '—' : `${(v/1_000_000).toFixed(2)} Mbps`; }
function normalizeDeg(deg){ if(deg == null) return null; return ((Number(deg)%360)+360)%360; }
function toCompass(deg){ if(deg == null) return '—'; const dirs=['N','NE','E','SE','S','SW','W','NW']; return dirs[Math.round(normalizeDeg(deg)/45)%8]; }
function escapeHtml(s){ return String(s ?? '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m])); }
function parseJsonSafe(s){ try { return typeof s === 'string' ? JSON.parse(s) : s; } catch { return null; } }
async function getJson(url, opts){ const r = await fetch(url, opts); return await r.json(); }

function setupTabs(){ document.querySelectorAll('.tab').forEach(btn => btn.onclick = () => { document.querySelectorAll('.tab').forEach(x => x.classList.remove('active')); document.querySelectorAll('.panel').forEach(x => x.classList.remove('active')); btn.classList.add('active'); $(btn.dataset.tab).classList.add('active'); }); }

function setupCharts(){
  latencyChart = new Chart($('latencyChart'), {type:'line', data:{labels:[], datasets:[{label:'avg latency ms', data:[]}]}, options:{animation:false, scales:{y:{beginAtZero:true}}}});
  hourChart = new Chart($('hourChart'), {type:'bar', data:{labels:[], datasets:[{label:'outages', data:[]}]}, options:{animation:false}});
  durationChart = new Chart($('durationChart'), {type:'bar', data:{labels:[], datasets:[{label:'count', data:[]}]}, options:{animation:false, scales:{y:{beginAtZero:true}}}});
  starlinkChart = new Chart($('starlinkChart'), {type:'line', data:{labels:[], datasets:[{label:'Latency ms', data:[], yAxisID:'y'}, {label:'Obstruction %', data:[], yAxisID:'y1'}]}, options:{animation:false, interaction:{mode:'index', intersect:false}, scales:{y:{beginAtZero:true, title:{display:true, text:'ms'}}, y1:{beginAtZero:true, max:100, position:'right', grid:{drawOnChartArea:false}, title:{display:true, text:'%'}}}}});
  obstructionChart = new Chart($('obstructionChart'), {type:'line', data:{labels:[], datasets:[{label:'Obstruction %', data:[], fill:true, tension:0.25}, {label:'Ping drop %', data:[], tension:0.25}]}, options:{animation:false, interaction:{mode:'index', intersect:false}, scales:{y:{beginAtZero:true, max:100}}}});
}

function updateLatencyChart(batch){ const vals=(batch||[]).filter(x => x.success && x.latency_ms != null).map(x => x.latency_ms); const avg = vals.length ? vals.reduce((a,b)=>a+b,0)/vals.length : null; latencyChart.data.labels.push(new Date().toLocaleTimeString()); latencyChart.data.datasets[0].data.push(avg); if(latencyChart.data.labels.length > 120){ latencyChart.data.labels.shift(); latencyChart.data.datasets[0].data.shift(); } latencyChart.update(); }

function qualityAssessment(tel, status){
  const obstructionPct = tel?.obstruction == null ? null : tel.obstruction * 100;
  const dropRatePct = status?.pop_ping_drop_rate == null ? 0 : status.pop_ping_drop_rate * 100;
  const latency = tel?.latency_ms == null ? 0 : Number(tel.latency_ms);
  if (obstructionPct == null) return { klass:'unknown', label: settings.language==='ru' ? 'Нет данных' : 'No data', score:null };
  let klass='excellent', label=settings.language==='ru' ? 'Отлично' : 'Excellent';
  if (obstructionPct >= 20 || dropRatePct >= 2 || latency >= 60) { klass='bad'; label=settings.language==='ru' ? 'Плохо' : 'Poor'; }
  else if (obstructionPct >= 12 || dropRatePct >= 0.5 || latency >= 40) { klass='warn'; label=settings.language==='ru' ? 'Требует внимания' : 'Needs attention'; }
  else if (obstructionPct >= 5 || latency >= 30) { klass='good'; label=settings.language==='ru' ? 'Нормально' : 'Good'; }
  const score = Math.max(0, Math.round(100 - obstructionPct*2.5 - dropRatePct*10 - Math.max(0, latency-20)*0.5));
  return { klass, label, score };
}

function buildRecommendation(tel, status, qa){
  if(!tel) return settings.language==='ru' ? 'Телеметрия Starlink пока не получена. Нажми Fetch Starlink now или включи автообновление.' : 'No Starlink telemetry yet. Click Fetch Starlink now or enable automatic updates.';
  const obstructionPct = tel.obstruction == null ? null : tel.obstruction * 100;
  const dir = toCompass(status.direction_azimuth);
  const az = status.direction_azimuth == null ? null : normalizeDeg(status.direction_azimuth).toFixed(1);
  const el = status.direction_elevation == null ? null : Number(status.direction_elevation).toFixed(1);
  const bits = [];
  if (settings.language === 'ru') {
    if (qa.klass === 'excellent') bits.push('Связь выглядит очень хорошо, явных проблем по телеметрии не видно.');
    else if (qa.klass === 'good') bits.push('Связь в целом нормальная, но видны небольшие признаки неидеального обзора неба.');
    else if (qa.klass === 'warn') bits.push('Есть заметные признаки помех. Короткие обрывы действительно могут быть связаны с деревьями или частично закрытым небом.');
    else if (qa.klass === 'bad') bits.push('Проблема выглядит существенной: препятствия или условия линии обзора, вероятно, реально влияют на качество связи.');
    if (obstructionPct != null) bits.push(`Заслонение: ${obstructionPct.toFixed(1)}%. ${obstructionPct < 5 ? 'Это хороший уровень.' : obstructionPct < 12 ? 'Это умеренный уровень — стоит наблюдать.' : 'Желательно улучшить обзор неба.'}`);
    if (dir !== '—') bits.push(`Ориентируйся на сектор ${dir}${az ? ` (азимут ${az}°)` : ''}${el ? ` и высоту около ${el}°` : ''}: именно там полезно освободить больше неба от деревьев и веток.`);
    if (tel.currently_obstructed) bits.push('Сейчас система прямо фиксирует помеху в линии обзора.');
  } else {
    if (qa.klass === 'excellent') bits.push('The link looks very healthy and telemetry does not show an obvious issue.');
    else if (qa.klass === 'good') bits.push('The link is mostly fine, but there are small signs of a less-than-ideal sky view.');
    else if (qa.klass === 'warn') bits.push('There are visible signs of obstruction. Your short outages may indeed be caused by trees or a partially blocked sky view.');
    else if (qa.klass === 'bad') bits.push('The issue looks significant: obstacles or line-of-sight conditions are likely affecting the link quality.');
    if (obstructionPct != null) bits.push(`Obstruction: ${obstructionPct.toFixed(1)}%. ${obstructionPct < 5 ? 'That is a healthy level.' : obstructionPct < 12 ? 'That is moderate and worth watching.' : 'Opening more sky is recommended.'}`);
    if (dir !== '—') bits.push(`Focus on the ${dir}${az ? ` sector (azimuth ${az}°)` : ''}${el ? ` around ${el}° elevation` : ''}: that is the part of the sky you want to keep clearer from trees and branches.`);
    if (tel.currently_obstructed) bits.push('The system currently reports an active obstruction.');
  }
  return bits.join(' ');
}

function renderDashboardStarlink(tel){
  const box = $('dashStarlinkSummary');
  const rec = $('dashRecommendation');
  if(!box || !rec) return;
  if(!tel){ box.innerHTML = '<div class="mini-stat"><span>Starlink</span><b>—</b></div>'; rec.textContent = settings.language==='ru' ? 'Телеметрия Starlink пока не получена.' : 'No Starlink telemetry yet.'; return; }
  const raw = parseJsonSafe(tel.raw_json) || {};
  const status = raw.status || {};
  const alertsObj = parseJsonSafe(tel.alerts) || raw.alerts || {};
  const qa = qualityAssessment(tel, status);
  const alertCount = Object.entries(alertsObj).filter(([_,v]) => !!v).length;
  const dir = toCompass(status.direction_azimuth);
  const culpritScore = Math.max(0, Math.min(100, Math.round((tel.obstruction||0)*300 + (tel.currently_obstructed ? 20 : 0) + ((status.pop_ping_drop_rate||0)*800))));
  const culpritLabel = culpritScore >= 70 ? (settings.language==='ru' ? 'Высокая вероятность' : 'High likelihood') : culpritScore >= 40 ? (settings.language==='ru' ? 'Средняя вероятность' : 'Medium likelihood') : (settings.language==='ru' ? 'Низкая вероятность' : 'Low likelihood');
  box.innerHTML = `
    <div class="mini-stat quality-tile ${qa.klass}"><span>${settings.language==='ru'?'Качество':'Quality'}</span><b>${qa.label}</b><small>${qa.score == null ? '—' : qa.score + '/100'}</small></div>
    <div class="mini-stat culprit-tile"><span>${settings.language==='ru'?'Вклад деревьев':'Tree impact'}</span><div class="gauge" style="--p:${culpritScore}; --gaugeColor:${culpritScore>=70?'#ef4444':culpritScore>=40?'#f59e0b':'#22c55e'}"><div class="gauge-inner"><b>${culpritScore}%</b><small>${culpritLabel}</small></div></div></div>
    <div class="mini-stat"><span>${settings.language==='ru'?'Состояние':'State'}</span><b>${escapeHtml(tel.state||'—')}</b><small>${tel.reachable ? (settings.language==='ru'?'Доступно':'Reachable') : (settings.language==='ru'?'Недоступно':'Unavailable')}</small></div>
    <div class="mini-stat"><span>${settings.language==='ru'?'Задержка':'Latency'}</span><b>${tel.latency_ms == null ? '—' : num(tel.latency_ms,1)+' ms'}</b><small>${settings.language==='ru'?'Текущая':'Current'}</small></div>
    <div class="mini-stat"><span>${settings.language==='ru'?'Заслонение':'Obstruction'}</span><b>${tel.obstruction == null ? '—' : (tel.obstruction*100).toFixed(1)+'%'}</b><small>${tel.currently_obstructed ? (settings.language==='ru'?'Есть помеха сейчас':'Obstructed now') : (settings.language==='ru'?'Сейчас чисто':'Clear now')}</small></div>
    <div class="mini-stat"><span>${settings.language==='ru'?'Направление':'Direction'}</span><b>${dir}</b><small>${status.direction_azimuth == null ? '—' : num(normalizeDeg(status.direction_azimuth),1)+'° / '+num(status.direction_elevation,1)+'°'}</small></div>
    <div class="mini-stat"><span>${settings.language==='ru'?'Алерты':'Alerts'}</span><b>${alertCount}</b><small>${alertCount ? (settings.language==='ru'?'Есть активные':'Active') : (settings.language==='ru'?'Нет активных':'No active')}</small></div>`;
  rec.innerHTML = `<div class="recommendation-title">${settings.language==='ru'?'Что это значит':'What this means'}</div><div>${escapeHtml(buildRecommendation(tel, status, qa))}</div>`;
}

function kvRows(obj){ return Object.entries(obj).map(([k,v]) => `<tr><th>${escapeHtml(k)}</th><td>${escapeHtml(v)}</td></tr>`).join(''); }

function renderOrientation(azimuth, elevation, obstruction, currentlyObstructed){
  const dir = toCompass(azimuth);
  const percent = obstruction == null ? '—' : (obstruction*100).toFixed(1) + '%';
  $('orientationCard').innerHTML = `
    <div class="orientation-wrap">
      <div class="compass">
        <div class="compass-label north">N</div><div class="compass-label east">E</div><div class="compass-label south">S</div><div class="compass-label west">W</div>
        <div class="compass-arrow" style="transform: translateX(-50%) rotate(${azimuth ?? 0}deg)"></div>
        <div class="compass-center"></div>
      </div>
      <div class="orientation-stats">
        <div><span>Azimuth</span><b>${azimuth==null?'—':num(azimuth,1)+'°'} ${dir}</b></div>
        <div><span>Elevation</span><b>${elevation==null?'—':num(elevation,1)+'°'}</b></div>
        <div><span>Obstruction</span><b>${percent}</b></div>
      </div>
    </div>`;
  $('orientationNote').textContent = azimuth == null ? 'No direction data yet.' : (settings.language==='ru' ? `Тарелка сама наводится, поэтому для установки главное открыть небо в секторе ${dir} (азимут ${num(azimuth,1)}°) и по высоте около ${num(elevation,1)}°. Текущее заслонение: ${percent}${currentlyObstructed ? ', сейчас есть помеха.' : '.'}` : `The dish self-orients, so the main installation hint is to keep open sky in the ${dir} sector (azimuth ${num(azimuth,1)}°) and around ${num(elevation,1)}° elevation. Current obstruction: ${percent}${currentlyObstructed ? ', obstruction is happening right now.' : '.'}`);
}

function renderQuality(tel, status, pingSummary){
  const obstructionPct = tel.obstruction == null ? null : tel.obstruction * 100;
  const qa = qualityAssessment(tel, status);
  const klass = qa.klass === 'unknown' ? 'good' : qa.klass;
  $('qualityBox').innerHTML = `
    <div class="quality-header ${klass}">${qa.label}</div>
    <div class="progress-wrap"><div class="progress-label">Obstruction</div><div class="progress"><div class="progress-bar ${klass}" style="width:${Math.max(0, Math.min(100, obstructionPct || 0))}%"></div></div><div class="progress-value">${obstructionPct == null ? '—' : obstructionPct.toFixed(1)+'%'}</div></div>
    <div class="mini-grid">
      <div class="mini-stat"><span>Current latency</span><b>${tel.latency_ms == null ? '—' : num(tel.latency_ms,1)+' ms'}</b></div>
      <div class="mini-stat"><span>Mean latency 60s</span><b>${pingSummary.mean_all_ping_latency == null ? '—' : num(pingSummary.mean_all_ping_latency,1)+' ms'}</b></div>
      <div class="mini-stat"><span>Ping drop rate</span><b>${status.pop_ping_drop_rate == null ? '—' : num(status.pop_ping_drop_rate*100,2)+'%'}</b></div>
      <div class="mini-stat"><span>Obstructed now</span><b>${tel.currently_obstructed ? 'Yes' : 'No'}</b></div>
    </div>`;
}

function renderTelemetry(tel){
  if(!tel){ $('telemetryRaw').textContent = 'No telemetry yet'; return; }
  $('slState').textContent = tel.state || '—';
  $('slLatency').textContent = tel.latency_ms == null ? '—' : num(tel.latency_ms,1)+' ms';
  $('slObstruction').textContent = tel.obstruction == null ? '—' : (tel.obstruction*100).toFixed(1)+'%';
  $('slUptime').textContent = secHuman(tel.uptime_seconds);
  $('telemetryRaw').textContent = JSON.stringify(tel, null, 2);
  const raw = parseJsonSafe(tel.raw_json) || {};
  const status = raw.status || {};
  const alertsObj = parseJsonSafe(tel.alerts) || raw.alerts || {};
  const history = Array.isArray(raw.history) ? raw.history : [];
  const pingSummary = history[3] || {};
  const usage = history[5] || {};
  const power = history[6] || {};
  renderOrientation(normalizeDeg(status.direction_azimuth), status.direction_elevation, tel.obstruction, tel.currently_obstructed);
  renderQuality(tel, status, pingSummary);
  $('deviceInfoBody').innerHTML = kvRows({'Source': raw.source || '—', 'Dish ID': status.id || '—', 'Hardware': status.hardware_version || '—', 'Software': status.software_version || '—', 'GPS ready': status.gps_ready, 'GPS enabled': status.gps_enabled, 'GPS sats': status.gps_sats ?? '—'});
  $('linkMetricsBody').innerHTML = kvRows({'State': tel.state || '—', 'Latency': tel.latency_ms == null ? '—' : num(tel.latency_ms,1)+' ms', 'Ping drop rate': status.pop_ping_drop_rate == null ? '—' : num(status.pop_ping_drop_rate*100,2)+'%', 'Currently obstructed': tel.currently_obstructed ? 'Yes' : 'No', 'Obstruction fraction': tel.obstruction == null ? '—' : num(tel.obstruction*100,2)+'%', 'Downlink throughput': mbpsFromBps(status.downlink_throughput_bps), 'Uplink throughput': mbpsFromBps(status.uplink_throughput_bps), 'Mean latency (60s)': pingSummary.mean_all_ping_latency == null ? '—' : num(pingSummary.mean_all_ping_latency,2)+' ms', 'Latency stdev (60s)': pingSummary.stdev_full_ping_latency == null ? '—' : num(pingSummary.stdev_full_ping_latency,2)+' ms'});
  $('powerUsageBody').innerHTML = kvRows({'Download usage': usage.download_usage ?? '—', 'Upload usage': usage.upload_usage ?? '—', 'Latest power': power.latest_power == null ? '—' : num(power.latest_power,2)+' W', 'Mean power': power.mean_power == null ? '—' : num(power.mean_power,2)+' W', 'Max power': power.max_power == null ? '—' : num(power.max_power,2)+' W', 'Total energy': power.total_energy == null ? '—' : num(power.total_energy,6)});
  const activeAlerts = Object.entries(alertsObj).filter(([_,v]) => !!v);
  $('alertsBox').innerHTML = activeAlerts.length ? activeAlerts.map(([k]) => `<div class="alert-item bad">${escapeHtml(k)}</div>`).join('') : '<div class="alert-item ok">No active alerts</div>';
}

function renderSpeed(rows){ $('speedRows').innerHTML = rows.map(r => `<tr><td>${new Date(r.ts).toLocaleString()}</td><td>${r.download_mbps ?? '—'} Mbps</td><td>${r.upload_mbps ?? '—'} Mbps</td><td>${r.ping_ms ?? '—'} ms</td><td>${escapeHtml(r.error || '')}</td></tr>`).join(''); }
function safeJoin(x){ try { return JSON.parse(x || '[]').map(escapeHtml).join('<br>'); } catch { return escapeHtml(x || ''); } }

function renderDurationDistribution(durations){
  const bins = [[0,1000,'<1s'],[1000,3000,'1-3s'],[3000,5000,'3-5s'],[5000,10000,'5-10s'],[10000,30000,'10-30s'],[30000,60000,'30-60s'],[60000,120000,'1-2m'],[120000,300000,'2-5m'],[300000,Infinity,'5m+']];
  const counts = bins.map(() => 0);
  (durations || []).forEach(v => { const idx = bins.findIndex(([a,b]) => v >= a && v < b); counts[idx === -1 ? counts.length-1 : idx] += 1; });
  durationChart.data.labels = bins.map(x => x[2]); durationChart.data.datasets[0].data = counts; durationChart.update();
}

function renderHeatmap(map){
  const weekdays = settings.language==='ru' ? ['Пн','Вт','Ср','Чт','Пт','Сб','Вс'] : ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
  const hours = [...Array(24).keys()].map(h => String(h).padStart(2,'0'));
  let max = 0; Object.values(map || {}).forEach(v => { if(v > max) max = v; }); max = max || 1;
  let html = '<div class="heatmap-wrap"><table class="heatmap-table"><thead><tr><th></th>' + hours.map(h => `<th>${h}</th>`).join('') + '</tr></thead><tbody>';
  for(let d=0; d<7; d++){
    html += `<tr><th>${weekdays[d]}</th>`;
    for(const h of hours){ const key = `${d}-${h}`; const val = map[key] || 0; const level = Math.round((val/max)*5); html += `<td class="heat lv${level}" title="${weekdays[d]} ${h}:00 → ${val}">${val || ''}</td>`; }
    html += '</tr>';
  }
  html += '</tbody></table></div>';
  $('heatmapBox').innerHTML = html;
}

async function refreshStatus(){
  const data = await getJson('/api/status');
  $('statusBadge').textContent = data.status; $('statusBadge').className = 'badge ' + data.status;
  $('uptimeToday').textContent = num(data.summary.today_uptime_percent,2) + '%';
  $('outagesToday').textContent = data.summary.today_outages;
  $('downtimeToday').textContent = ms(data.summary.today_downtime_ms);
  $('longestOutage').textContent = ms(data.summary.today_longest_outage_ms);
  $('lastBatch').textContent = JSON.stringify(data.last_batch, null, 2);
  renderTargets(data.last_batch || []); renderSpeed(data.speedtests || []); updateLatencyChart(data.last_batch || []); renderTelemetry(data.telemetry || null); renderDashboardStarlink(data.telemetry || null);
}

function renderTargets(batch){ $('targetsGrid').innerHTML = batch.map(c => `<div class="target ${c.success?'ok':'fail'}"><div class="target-main"><div class="target-type">${c.target_type.toUpperCase()}</div><div class="target-url">${escapeHtml(c.target)}</div><div class="target-status">${c.success?'OK':'FAIL'} ${c.latency_ms ?? '—'} ms</div></div>${c.error ? `<small>${escapeHtml(c.error)}</small>` : ''}</div>`).join(''); }

async function refreshOutages(){ const rows = await getJson('/api/outages?limit=100'); $('outageRows').innerHTML = rows.map(o => `<tr><td>${new Date(o.started_at).toLocaleString()}</td><td>${o.ended_at ? new Date(o.ended_at).toLocaleString() : 'OPEN'}</td><td>${ms(o.duration_ms)}</td><td>${safeJoin(o.failed_targets)}</td></tr>`).join(''); }

async function refreshAnalytics(){
  const a = await getJson('/api/analytics');
  hourChart.data.labels = Object.keys(a.outages_by_hour); hourChart.data.datasets[0].data = Object.values(a.outages_by_hour); hourChart.update();
  renderDurationDistribution(a.duration_ms || []); renderHeatmap(a.weekday_hour_heatmap || {});
  $('patternsBox').innerHTML = (a.recurring_windows || []).length ? a.recurring_windows.map(p => `<div class="target"><b>${p.window}</b><br>${p.count} outages / ${p.share_percent}%</div>`).join('') : '<p>No recurring windows yet. Need more data.</p>';
}

async function refreshStarlinkHistory(){
  const rows = await getJson('/api/starlink/history?limit=60');
  const labels=[], lat=[], obs=[], drop=[];
  rows.forEach(r => { labels.push(new Date(r.ts).toLocaleTimeString()); lat.push(r.latency_ms ?? null); obs.push(r.obstruction == null ? null : r.obstruction*100); const raw = parseJsonSafe(r.raw_json) || {}; const status = raw.status || {}; drop.push(status.pop_ping_drop_rate == null ? null : status.pop_ping_drop_rate*100); });
  starlinkChart.data.labels = labels; starlinkChart.data.datasets[0].data = lat; starlinkChart.data.datasets[1].data = obs; starlinkChart.update();
  obstructionChart.data.labels = labels; obstructionChart.data.datasets[0].data = obs; obstructionChart.data.datasets[1].data = drop; obstructionChart.update();
}

async function loadSettings(){
  settings = await getJson('/api/settings'); applyLang(); applyTheme();
  ['timeout_ms','check_interval_seconds','outage_start_fail_cycles','outage_recovery_success_cycles','speedtest_frequency_hours','telegram_bot_token','telegram_chat_id'].forEach(k => $(k).value = settings[k] ?? '');
  ['starlink_telemetry_enabled','starlink_telemetry_enabled_page','speedtest_enabled','telegram_enabled','tg_outage_started','tg_outage_recovered','tg_include_duration','tg_include_targets','tg_include_starlink','tg_speedtest','tg_daily_summary','autostart_enabled'].forEach(k => { const settingKey = k === 'starlink_telemetry_enabled_page' ? 'starlink_telemetry_enabled' : k; if($(k)) $(k).checked = !!settings[settingKey]; });
  $('ping_targets').value = (settings.ping_targets || []).join('\n'); $('http_targets').value = (settings.http_targets || []).join('\n');
}

async function saveSettings(extra={}){
  const payload = { language:$('langSelect').value, theme:settings.theme || 'dark', timeout_ms:+$('timeout_ms').value, check_interval_seconds:+$('check_interval_seconds').value, outage_start_fail_cycles:+$('outage_start_fail_cycles').value, outage_recovery_success_cycles:+$('outage_recovery_success_cycles').value, speedtest_frequency_hours:+$('speedtest_frequency_hours').value, ping_targets:$('ping_targets').value.split('\n').map(x=>x.trim()).filter(Boolean), http_targets:$('http_targets').value.split('\n').map(x=>x.trim()).filter(Boolean) };
  ['starlink_telemetry_enabled','speedtest_enabled','telegram_enabled','tg_outage_started','tg_outage_recovered','tg_include_duration','tg_include_targets','tg_include_starlink','tg_speedtest','tg_daily_summary','autostart_enabled'].forEach(k => payload[k] = $(k).checked);
  payload.telegram_bot_token = $('telegram_bot_token').value; payload.telegram_chat_id = $('telegram_chat_id').value; Object.assign(payload, extra);
  settings = await getJson('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)}); applyLang(); applyTheme(); $('starlink_telemetry_enabled_page').checked = !!settings.starlink_telemetry_enabled; $('settingsSaved').textContent = 'Saved'; setTimeout(() => $('settingsSaved').textContent = '', 2000);
}

async function setTelemetryEnabled(enabled){ settings.starlink_telemetry_enabled = enabled; $('starlink_telemetry_enabled').checked = enabled; await saveSettings({starlink_telemetry_enabled:enabled}); }
async function runSpeedtest(){ $('speedtestStatus').textContent = 'Running... this can take a minute.'; const r = await getJson('/api/speedtest/run', {method:'POST'}); $('speedtestStatus').textContent = r.error ? ('Error: ' + r.error) : `Done: ${r.download_mbps} / ${r.upload_mbps} Mbps`; refreshStatus(); }
async function fetchStarlinkNow(){ const r = await getJson('/api/starlink/fetch', {method:'POST'}); renderTelemetry(r); renderDashboardStarlink(r); refreshStarlinkHistory(); }

async function init(){
  setupTabs(); setupCharts(); await loadSettings();
  $('saveSettings').onclick = () => saveSettings(); $('langSelect').onchange = () => saveSettings({language:$('langSelect').value}); $('themeToggle').onclick = () => { settings.theme = (settings.theme || 'dark') === 'dark' ? 'light' : 'dark'; saveSettings({theme:settings.theme}); };
  $('starlink_telemetry_enabled_page').onchange = e => setTelemetryEnabled(e.target.checked); $('fetchStarlinkNow').onclick = fetchStarlinkNow; $('runSpeedtest').onclick = runSpeedtest; $('testTelegram').onclick = () => getJson('/api/telegram/test', {method:'POST'}).then(() => $('settingsSaved').textContent = 'Telegram test requested');
  await refreshStatus(); await refreshOutages(); await refreshAnalytics(); await refreshStarlinkHistory();
  setInterval(refreshStatus, 1500); setInterval(refreshOutages, 5000); setInterval(refreshAnalytics, 10000); setInterval(refreshStarlinkHistory, 10000);
}

init();
