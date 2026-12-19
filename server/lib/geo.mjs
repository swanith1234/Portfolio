/* Approximate location from CDN edge headers.
   No GeoIP database, no third-party lookup, no coordinates — country/city only,
   which is the most detail a visit notification needs. */

export function geoFromHeaders(headers) {
  const h = headers || {};

  const country =
    h['cf-ipcountry'] ||
    h['x-vercel-ip-country'] ||
    h['x-country-code'] ||
    h['x-geo-country'] ||
    null;

  const rawCity = h['x-vercel-ip-city'] || h['x-geo-city'] || null;
  let city = null;
  if (rawCity) {
    try {
      city = decodeURIComponent(String(rawCity));
    } catch {
      city = String(rawCity);
    }
  }

  const region = h['x-vercel-ip-country-region'] || h['x-geo-region'] || null;

  return {
    country: country ? String(country).toUpperCase().slice(0, 2) : null,
    city: city ? String(city).slice(0, 64) : null,
    region: region ? String(region).slice(0, 64) : null,
  };
}

const NAMES = {
  IN: 'India', US: 'United States', GB: 'United Kingdom', CA: 'Canada', AU: 'Australia',
  DE: 'Germany', FR: 'France', NL: 'Netherlands', SG: 'Singapore', AE: 'UAE',
  JP: 'Japan', KR: 'South Korea', BR: 'Brazil', ES: 'Spain', IT: 'Italy',
  SE: 'Sweden', CH: 'Switzerland', IE: 'Ireland', NZ: 'New Zealand', ZA: 'South Africa',
  PK: 'Pakistan', BD: 'Bangladesh', LK: 'Sri Lanka', NP: 'Nepal', ID: 'Indonesia',
  MY: 'Malaysia', PH: 'Philippines', VN: 'Vietnam', TH: 'Thailand', CN: 'China',
  PL: 'Poland', PT: 'Portugal', TR: 'Turkey', NG: 'Nigeria', KE: 'Kenya', EG: 'Egypt',
  SA: 'Saudi Arabia', QA: 'Qatar', IL: 'Israel', MX: 'Mexico', AR: 'Argentina', CL: 'Chile',
  CO: 'Colombia', RU: 'Russia', UA: 'Ukraine', RO: 'Romania', CZ: 'Czechia', AT: 'Austria',
  BE: 'Belgium', DK: 'Denmark', NO: 'Norway', FI: 'Finland', HU: 'Hungary', GR: 'Greece',
};

export function flag(code) {
  if (!code || code.length !== 2) return '';
  return String.fromCodePoint(...[...code.toUpperCase()].map((c) => 127397 + c.charCodeAt(0)));
}

export function placeLabel(geo) {
  if (!geo) return 'Unknown';
  if (geo.city && geo.country) return `${geo.city}, ${NAMES[geo.country] || geo.country}`;
  if (geo.country) return NAMES[geo.country] || geo.country;
  return 'Unknown location';
}

export function countryName(code) {
  if (!code || code === 'unknown') return 'Unknown';
  return NAMES[String(code).toUpperCase()] || String(code).toUpperCase();
}
