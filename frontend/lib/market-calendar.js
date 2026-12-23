const SPECIAL_MARKET_CLOSURES = new Set(['2025-01-09']);

const nyFormatter = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  weekday: 'short',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
  timeZoneName: 'longOffset',
});

function getNyParts(epochMs) {
  const parts = {};
  for (const part of nyFormatter.formatToParts(new Date(epochMs))) {
    if (part.type !== 'literal') parts[part.type] = part.value;
  }
  const offsetMatch = /GMT([+-]\d{2}:\d{2})/.exec(parts.timeZoneName || '');
  const offset = offsetMatch ? offsetMatch[1] : '-05:00';
  return {
    year: Number(parts.year),
    month: Number(parts.month),
    day: Number(parts.day),
    weekday: parts.weekday,
    hour: Number(parts.hour),
    minute: Number(parts.minute),
    second: Number(parts.second),
    dateStr: `${parts.year}-${parts.month}-${parts.day}`,
    offset,
  };
}

export function formatNyTimestamp(epochMs) {
  const p = getNyParts(epochMs);
  const pad = n => String(n).padStart(2, '0');
  return `${p.year}-${pad(p.month)}-${pad(p.day)}T${pad(p.hour)}:${pad(p.minute)}:${pad(p.second)}${p.offset}`;
}

function observedHoliday(year, month, day) {
  const d = new Date(Date.UTC(year, month - 1, day));
  const wd = d.getUTCDay();
  if (wd === 6) d.setUTCDate(d.getUTCDate() - 1);
  else if (wd === 0) d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
}

function nthWeekday(year, month, weekday, n) {
  const first = new Date(Date.UTC(year, month - 1, 1));
  const offset = (weekday - first.getUTCDay() + 7) % 7;
  first.setUTCDate(1 + offset + (n - 1) * 7);
  return first.toISOString().slice(0, 10);
}

function lastWeekday(year, month, weekday) {
  const last = new Date(Date.UTC(year, month, 0));
  const offset = (last.getUTCDay() - weekday + 7) % 7;
  last.setUTCDate(last.getUTCDate() - offset);
  return last.toISOString().slice(0, 10);
}

function goodFriday(year) {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31);
  const day = ((h + l - 7 * m + 114) % 31) + 1;
  const easter = new Date(Date.UTC(year, month - 1, day));
  easter.setUTCDate(easter.getUTCDate() - 2);
  return easter.toISOString().slice(0, 10);
}

export function getUsMarketHolidays(year) {
  const holidays = new Set([
    nthWeekday(year, 1, 1, 3),
    nthWeekday(year, 2, 1, 3),
    goodFriday(year),
    lastWeekday(year, 5, 1),
    observedHoliday(year, 7, 4),
    nthWeekday(year, 9, 1, 1),
    nthWeekday(year, 11, 4, 4),
    observedHoliday(year, 12, 25),
  ]);
  // Under NYSE Rule 7.2, when Jan 1 falls on Saturday the exchange stays open on Dec 31.
  const newYears = new Date(Date.UTC(year, 0, 1));
  const nyWeekday = newYears.getUTCDay();
  if (nyWeekday === 0) holidays.add(`${year}-01-02`);
  else if (nyWeekday !== 6) holidays.add(`${year}-01-01`);
  if (year >= 2022) holidays.add(observedHoliday(year, 6, 19));
  for (const special of SPECIAL_MARKET_CLOSURES) {
    if (special.startsWith(`${year}-`)) holidays.add(special);
  }
  return holidays;
}

function closeHour(dateStr) {
  const day = new Date(dateStr + 'T12:00:00Z');
  const isThanksgivingFriday = day.getUTCMonth() === 10 && day.getUTCDay() === 5
    && day.getUTCDate() >= 23 && day.getUTCDate() <= 29;
  return dateStr.endsWith('-07-03') || dateStr.endsWith('-12-24') || isThanksgivingFriday ? 13 : 16;
}

export function sessionCloseMs(dateStr) {
  const noon = Date.parse(dateStr + 'T17:00:00Z');
  if (!Number.isFinite(noon)) return NaN;
  const p = getNyParts(noon);
  if (p.dateStr !== dateStr || p.weekday === 'Sat' || p.weekday === 'Sun'
      || getUsMarketHolidays(p.year).has(dateStr)) return NaN;
  return Date.parse(dateStr + 'T' + closeHour(dateStr) + ':00:00' + p.offset);
}

export function detectMarketSession(epochMs) {
  const p = getNyParts(epochMs);
  if (p.weekday === 'Sat' || p.weekday === 'Sun') return 'weekend';
  if (getUsMarketHolidays(p.year).has(p.dateStr)) return 'closed';
  const mins = p.hour * 60 + p.minute;
  if (mins >= 240 && mins < 570) return 'pre_market';
  const close = closeHour(p.dateStr) * 60;
  if (mins >= 570 && mins < close) return 'regular';
  if (mins >= close && mins < 1200) return 'after_hours';
  return 'closed';
}
