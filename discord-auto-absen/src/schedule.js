import { config } from './config.js';

const WEEKDAY_SHORT = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
export const DAY_NAMES = ['minggu', 'senin', 'selasa', 'rabu', 'kamis', 'jumat', 'sabtu'];

const formatterCache = new Map();

function getFormatter(timeZone) {
  let formatter = formatterCache.get(timeZone);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat('en-US', {
      timeZone,
      weekday: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    });
    formatterCache.set(timeZone, formatter);
  }
  return formatter;
}

export function wibParts(date = new Date(), timeZone = config.timezone) {
  const parts = Object.fromEntries(
    getFormatter(timeZone).formatToParts(date).map((part) => [part.type, part.value]),
  );
  const dayIndex = WEEKDAY_SHORT[parts.weekday];
  return {
    dayIndex,
    dayName: DAY_NAMES[dayIndex],
    minutes: (Number(parts.hour) % 24) * 60 + Number(parts.minute),
  };
}

export function parseTimeMinutes(text) {
  const match = /^(\d{1,2})[:.](\d{2})$/.exec(String(text || '').trim());
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours > 23 || minutes > 59) return null;
  return hours * 60 + minutes;
}

export function parseCourseSchedule(course) {
  if (!course) return null;
  const dayRaw = String(course.hari || course.jadwal?.hari || '').trim().toLowerCase();
  const jamRaw = String(course.jam || course.jadwal?.jam || '').trim();
  const day = DAY_NAMES.includes(dayRaw) ? dayRaw : null;
  const match = /^(\d{1,2}[:.]\d{2})\s*[-–—]\s*(\d{1,2}[:.]\d{2})$/.exec(jamRaw);
  if (!day || !match) return null;
  const startMin = parseTimeMinutes(match[1]);
  const endMin = parseTimeMinutes(match[2]);
  if (startMin === null || endMin === null || endMin <= startMin) return null;
  return { day, startMin, endMin };
}

export function isCourseActiveNow(course, now = new Date(), options = {}) {
  const schedule = parseCourseSchedule(course);
  if (!schedule) return true;
  const before = options.beforeMin ?? config.classWindowBeforeMin;
  const after = options.afterMin ?? config.classWindowAfterMin;
  const current = wibParts(now);
  if (current.dayName !== schedule.day) return false;
  return current.minutes >= schedule.startMin - before && current.minutes <= schedule.endMin + after;
}
