const clock = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Ho_Chi_Minh', day: '2-digit', month: 'short',
  year: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

export function formatTime(iso) {
  return iso ? clock.format(new Date(iso)) + ' ICT' : 'Unavailable';
}

export function duration(seconds) {
  if (seconds == null) return 'Unavailable';
  if (seconds > 0 && seconds < 0.1) return '<0.1s';
  if (seconds < 60) return Number(seconds.toFixed(1)) + 's';
  const rounded = Math.round(seconds);
  return Math.floor(rounded / 60) + 'm ' + (rounded % 60) + 's';
}

export const stageNames = {
  scheduler: 'Scheduler', collection: 'Collection', classification: 'Classification',
  research: 'Research', snapshot: 'Snapshot', checks: 'Checks', publication: 'Publication',
};

export const capitalize = str => str ? str[0].toUpperCase() + str.slice(1) : 'Unknown';
