'use strict';
// Address geocoding for agenda items the City's dev-coord feed doesn't
// locate (TA/CPA packets, SU1 and VAC titles), via Geocodio
// (https://www.geocod.io/docs/). Needs GEOCODIO_API_KEY in .env; without it
// (the nightly in CI) nothing is geocoded and scrape-guard carries the stored
// coordinates forward.
//
// Geocodio has no proximity or bounding-box parameter, so every query is
// scoped by text (", Tampa, FL") and results outside the city box are
// dropped. A neighborhood name in the query changes nothing, so it isn't sent.

const axios = require('axios');
const { inCityBounds } = require('./dev-coord');
require('dotenv').config();

const GEOCODIO_URL = 'https://api.geocod.io/v2.2/geocode';

// Matches that place the address itself. 'street_center' (the middle of the
// named street) is the fallback; a city or county centroid never counts:
// a pin in the middle of Tampa is worse than no pin.
const ADDRESS_LEVEL = new Set([
  'rooftop', 'point', 'range_interpolation', 'nearest_rooftop_match', 'intersection',
]);
const STREET_LEVEL = new Set([...ADDRESS_LEVEL, 'street_center']);
const MIN_ACCURACY = 0.8;

/**
 * First Geocodio result inside the city whose accuracy type is in `accepted`.
 * Geocodio sorts results by accuracy, best first.
 * @param {object[]} results - Geocodio `results`
 * @param {Set<string>} accepted - accuracy types to accept
 * @returns {{lat: number, lng: number, accuracyType: string, label: string}|null}
 */
function pickResult(results, accepted) {
  for (const r of results || []) {
    const lat = r.location && r.location.lat;
    const lng = r.location && r.location.lng;
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) continue;
    if (!inCityBounds(lng, lat)) continue;
    if (!accepted.has(r.accuracy_type) || (r.accuracy || 0) < MIN_ACCURACY) continue;
    return { lat, lng, accuracyType: r.accuracy_type, label: r.formatted_address };
  }
  return null;
}

let warnedNoKey = false;

/**
 * Geocode a street address in Tampa.
 * @param {string} address - e.g. "2105 N Nebraska Ave"
 * @returns {Promise<{lat: number, lng: number}|null>} coordinates or null
 */
async function geocodeAddress(address) {
  if (!address) return null;
  const key = process.env.GEOCODIO_API_KEY;
  if (!key) {
    if (!warnedNoKey) console.log('[Geocoder] No GEOCODIO_API_KEY; skipping geocoding');
    warnedNoKey = true;
    return null;
  }

  const query = `${address}, Tampa, FL`;
  let results;
  try {
    const response = await axios.get(GEOCODIO_URL, {
      params: { q: query, limit: 5, api_key: key },
      timeout: 8000,
      // 422 = Geocodio couldn't parse the input as an address: no match, not a fault
      validateStatus: (s) => (s >= 200 && s < 300) || s === 422,
    });
    results = response.data.results || [];
  } catch (error) {
    // axios puts the request URL (with the key) on the error; log the message only
    console.error(`[Geocoder] Error geocoding "${query}":`, error.message);
    return null;
  }

  const hit = pickResult(results, ADDRESS_LEVEL) || pickResult(results, STREET_LEVEL);
  if (!hit) {
    console.log(`[Geocoder] No results for "${address}"`);
    return null;
  }
  console.log(`[Geocoder] "${query}" -> ${hit.lat}, ${hit.lng} (${hit.accuracyType}: ${hit.label})`);
  return { lat: hit.lat, lng: hit.lng };
}

module.exports = { geocodeAddress, pickResult, ADDRESS_LEVEL, STREET_LEVEL };
