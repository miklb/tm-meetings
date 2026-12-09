// Which Geocodio result becomes an agenda item's map pin — run with `npm test`.
// Pure logic only: no network. Result shapes follow Geocodio API v2.2.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const { geocodeAddress, pickResult, ADDRESS_LEVEL, STREET_LEVEL } = require('../lib/geocode');

const result = (label, lat, lng, accuracyType, accuracy = 1) => ({
  formatted_address: label,
  location: { lat, lng },
  accuracy,
  accuracy_type: accuracyType,
});

const ROOFTOP = result('2105 N Nebraska Ave, Tampa, FL 33602', 27.963554, -82.450963, 'rooftop');
const INTERPOLATED = result('231 Bosphorous Ave, Tampa, FL 33606', 27.924424, -82.457104, 'range_interpolation');
const STREET = result('N Nebraska Ave, Tampa, FL 33602', 27.9636, -82.451, 'street_center', 0.9);
const CITY_CENTROID = result('Tampa, FL', 27.9506, -82.4572, 'place', 0.9);
const NEBRASKA = result('N Rd, Nebraska City, NE 68410', 40.595263, -95.897556, 'street_center', 0.63);
const ST_PETE = result('100 Central Ave, St. Petersburg, FL 33701', 27.7713, -82.6382, 'rooftop');
const WEAK = result('5000 W Gandy Blvd, Tampa, FL 33611', 27.892964, -82.530693, 'rooftop', 0.6);

test('takes the first address-level match inside the city', () => {
  assert.deepEqual(pickResult([NEBRASKA, ROOFTOP, INTERPOLATED], ADDRESS_LEVEL), {
    lat: 27.963554, lng: -82.450963, accuracyType: 'rooftop', label: '2105 N Nebraska Ave, Tampa, FL 33602',
  });
  assert.equal(pickResult([INTERPOLATED], ADDRESS_LEVEL).accuracyType, 'range_interpolation');
});

test('street centers count only on the fallback pass', () => {
  assert.equal(pickResult([STREET], ADDRESS_LEVEL), null);
  assert.equal(pickResult([STREET], STREET_LEVEL).accuracyType, 'street_center');
});

test('a city centroid is never a pin', () => {
  assert.equal(pickResult([CITY_CENTROID], STREET_LEVEL), null);
});

test('results outside the city box are dropped (Geocodio has no location bias)', () => {
  assert.equal(pickResult([NEBRASKA], STREET_LEVEL), null);
  assert.equal(pickResult([ST_PETE], ADDRESS_LEVEL), null);
});

test('a low-accuracy match is not taken', () => {
  assert.equal(pickResult([WEAK], ADDRESS_LEVEL), null);
});

test('no results, or results without a location, give no pin', () => {
  assert.equal(pickResult([], ADDRESS_LEVEL), null);
  assert.equal(pickResult(undefined, ADDRESS_LEVEL), null);
  assert.equal(pickResult([{ accuracy: 1, accuracy_type: 'rooftop' }], ADDRESS_LEVEL), null);
});

test('without GEOCODIO_API_KEY nothing is geocoded (the nightly in CI)', async () => {
  const saved = process.env.GEOCODIO_API_KEY;
  delete process.env.GEOCODIO_API_KEY;
  try {
    assert.equal(await geocodeAddress('2105 N Nebraska Ave'), null);
  } finally {
    if (saved !== undefined) process.env.GEOCODIO_API_KEY = saved;
  }
});
