const companies = {
  AAPL: {name:'Apple Inc.', closes:[240,243,242,245,244,248,250], ids:['144332090','144331230','144331233'],
    briefs:['Coverage highlights two competing signals for the iPhone Duo: a reported product issue and a narrowing early sales gap with Samsung.','Valuation has entered the discussion alongside the iPhone product issue and early sales comparisons.'],
    trigger:'Look for a company update quantifying the cost of the reported iPhone issue.'},
  MSFT: {name:'Microsoft Corporation', closes:[430,428,431,434,435,433,438], ids:['144332119','144331232'],
    briefs:['Microsoft joined other technology companies in calling for an encryption overhaul.','A shareholder ballot recommendation joins the earlier coverage of encryption policy.'],
    trigger:'Look for a disclosed financial impact or a concrete change in company guidance.'},
  NVDA: {name:'NVIDIA Corporation', closes:[186,184,187,183,180,178,175], ids:['144332105','144331246','144329599'],
    briefs:['Senate testimony and reporting on the use of NVIDIA chips put export policy in focus.','Commentary on the CEO’s position follows Senate testimony and reporting on chip exports.'],
    trigger:'Revisit the case when the company quantifies its exposure to export restrictions.'}
};
const dates = ['Nov 25','Nov 27','Nov 30','Dec 1','Dec 2','Dec 3','Dec 4'];
const el = id => document.getElementById(id);
const params = new URLSearchParams(location.search);
let ticker = Object.hasOwn(companies, params.get('ticker')) ? params.get('ticker') : 'AAPL';
if (params.get('day') === '3') el('day').value = '3';
const money = n => n.toLocaleString('en-US',{style:'currency',currency:'USD'});
function list() {
  const nav = el('companies');
  nav.replaceChildren();
  const query = el('search').value.trim().toLowerCase();
  for (const [symbol, company] of Object.entries(companies)) {
    if (!(symbol+' '+company.name).toLowerCase().includes(query)) continue;
    const button = document.createElement('button');
    button.textContent = symbol;
    const name = document.createElement('span');
    name.textContent = company.name;
    button.append(name);
    button.setAttribute('aria-current', String(symbol === ticker));
    button.onclick = () => { ticker = symbol; render(); };
    nav.append(button);
  }
  if (!nav.children.length) nav.textContent = 'No matching company.';
}
function chart(values, end) {
  const period = Number(el('range').value);
  const series = values.slice(end-period,end+1);
  const min = Math.min(...series), max = Math.max(...series);
  const points = series.map((v,i) => [4+i*492/period,112-(v-min)*99/(max-min || 1)]);
  const line = points.map(p => p.join(',')).join(' ');
  const net = (series.at(-1)/series[0]-1)*100;
  el('plot').innerHTML = `<svg viewBox="0 0 500 125" preserveAspectRatio="none" role="img" aria-label="Illustrative closing prices from ${money(series[0])} to ${money(series.at(-1))}"><path d="M0 15H500 M0 62H500 M0 112H500" stroke="#dbe4d9" stroke-dasharray="4 5"/><polygon points="4,125 ${line} 496,125" fill="#d8e8d7" opacity=".7"/><polyline points="${line}" fill="none" stroke="#3e7155" stroke-width="3"/>${points.map(([x,y],i)=>`<circle cx="${x}" cy="${y}" r="3" fill="#315d48"><title>${dates[end-period+i]} · ${money(series[i])}</title></circle>`).join('')}</svg>`;
  el('start').textContent = dates[end-period];
  el('finish').textContent = dates[end];
  el('chartnote').textContent = `${period}-session change: ${net.toFixed(2)}% · Illustrative USD closes`;
}
function story(row) {
  const details = document.createElement('details');
  const title = document.createElement('summary');
  title.textContent = row.title;
  const meta = document.createElement('small');
  meta.textContent = `${row.publisher} · ${row.pubDate} ICT · ${row.sentiment}`;
  const excerpt = document.createElement('p');
  excerpt.textContent = row.summary;
  const source = document.createElement('a');
  source.textContent = 'Open publisher source ↗';
  source.href = row.link;
  source.target = '_blank';
  source.rel = 'noopener noreferrer';
  details.append(title, meta, excerpt, source);
  return details;
}
function render() {
  list();
  const c = companies[ticker];
  const day = Number(el('day').value), end = day+2;
  const price = c.closes[end], prior = c.closes[end-1], delta = price-prior;
  el('identity').textContent = ticker+'  /  NASDAQ  /  USD';
  el('company').textContent = c.name;
  el('price').textContent = money(price);
  el('change').className = delta >= 0 ? 'up' : 'down';
  el('change').textContent = `${delta >= 0 ? '↑ Up' : '↓ Down'} ${money(Math.abs(delta))} (${Math.abs(delta/prior*100).toFixed(2)}%) vs previous close`;
  chart(c.closes,end);
  const brief = c.briefs[day-3];
  el('digest').textContent = brief;
  const rows = c.ids.map(id=>archive.find(r=>r.id===id)).filter(r=>r.pubDate.slice(0,10)<=`2026-12-0${day}`);
  el('stories').replaceChildren(...rows.map(story));
  el('stance').textContent = ticker === 'NVDA' ? 'Avoid buying' : 'Wait';
  const view = ticker === 'NVDA' ? 'The illustrative close fell while export exposure remained unresolved.' :
    ticker === 'AAPL' ? 'The illustrative close rose, but the cost of the reported product issue is unclear.' :
    'The coverage identifies policy developments with uncertain earnings implications.';
  el('reason').textContent = view;
  el('trigger').textContent = c.trigger;
  if (location.protocol !== 'file:') history.replaceState(null,'', '?ticker='+ticker+'&day='+day);
}
el('search').oninput = list;
el('day').onchange = render;
el('range').onchange = render;
render();
