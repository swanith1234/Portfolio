/* Minimal UA parsing. Good enough for "what device hit my link", and
   deliberately dependency-free — we are not building an ad-tech stack. */

export function parseUA(ua) {
  const s = String(ua || '');

  let device = 'desktop';
  if (/iPad|Tablet|PlayBook|Silk|Android(?!.*Mobile)/i.test(s)) device = 'tablet';
  else if (/Mobi|iPhone|iPod|Android.*Mobile|Windows Phone|BlackBerry/i.test(s)) device = 'mobile';

  let os = 'Other';
  if (/Windows NT 10\.0/i.test(s)) os = 'Windows 10/11';
  else if (/Windows/i.test(s)) os = 'Windows';
  else if (/iPhone|iPad|iPod/i.test(s)) os = 'iOS';
  else if (/Android/i.test(s)) os = 'Android';
  else if (/Mac OS X|Macintosh/i.test(s)) os = 'macOS';
  else if (/CrOS/i.test(s)) os = 'ChromeOS';
  else if (/Linux/i.test(s)) os = 'Linux';

  // Order matters: Edge and Samsung both claim to be Chrome, Chrome claims Safari.
  let browser = 'Other';
  if (/Edg\//i.test(s)) browser = 'Edge';
  else if (/OPR\/|Opera/i.test(s)) browser = 'Opera';
  else if (/SamsungBrowser/i.test(s)) browser = 'Samsung Internet';
  else if (/Firefox|FxiOS/i.test(s)) browser = 'Firefox';
  else if (/CriOS|Chrome\//i.test(s)) browser = 'Chrome';
  else if (/Safari\//i.test(s)) browser = 'Safari';

  const major = (s.match(/(?:Chrome|Firefox|Edg|OPR|Version|Safari)\/(\d+)/i) || [])[1];

  return { device, os, browser, browserMajor: major || null };
}

/** Short human label: "iPhone · Safari" style. */
export function deviceLabel(info) {
  const shortOs =
    info.os === 'Windows 10/11' ? 'Windows' : info.os === 'ChromeOS' ? 'ChromeOS' : info.os;
  return `${info.device === 'mobile' ? 'Mobile' : info.device === 'tablet' ? 'Tablet' : 'Desktop'} · ${shortOs} · ${info.browser}`;
}
