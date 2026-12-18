#!/usr/bin/env python3
"""Turn parsing: an unnamed ">>" turn is its own segment, never the last speaker's words.

Fixture lines are synthetic but follow the shapes on the City's transcript pages.
"""

from pathlib import Path
from tempfile import mkdtemp

from src.scraper import TranscriptScraper

HEADER = ['TAMPA CITY COUNCIL', 'THURSDAY, MAY 11, 2023, 9:00 A.M.', 'DISCLAIMER:', 'UNEDITED CAPTIONING.']


def parse(*lines):
    scraper = TranscriptScraper(Path(mkdtemp()))
    result = scraper._parse_transcript_lines(HEADER + list(lines), '1', 'http://example.test')
    return [(s['timestamp'], s['speaker'], s['text']) for s in result['segments']]


def test_unnamed_turn_is_kept_and_not_credited_to_the_previous_speaker():
    assert parse(
        '09:23:11AM >>THE CHAIR:',
        'ANY OTHER PUBLIC COMMENT?',
        '09:23:17AM >> HI, GOOD MORNING, I AM WITH',
        'THE NEIGHBORHOOD ASSOCIATION.',
        '09:24:40AM >>THE CHAIR:',
        'THANK YOU.',
    ) == [
        ('09:23:11AM', 'THE CHAIR', 'ANY OTHER PUBLIC COMMENT?'),
        ('09:23:17AM', '', 'HI, GOOD MORNING, I AM WITH THE NEIGHBORHOOD ASSOCIATION.'),
        ('09:24:40AM', 'THE CHAIR', 'THANK YOU.'),
    ]


def test_unnamed_turn_before_any_named_speaker_is_kept():
    assert parse('2:04:21PM   >> WE HAVE A QUORUM.') == [('2:04:21PM', '', 'WE HAVE A QUORUM.')]


def test_clock_time_at_the_end_of_a_line_is_not_a_speaker():
    assert parse('10:08:59PM   >> I DON\'T MIND STAYING HERE TILL 1:', '00 IN THE MORNING.') == [
        ('10:08:59PM', '', "I DON'T MIND STAYING HERE TILL 1: 00 IN THE MORNING."),
    ]


def test_label_with_a_space_after_the_arrows_is_still_a_name():
    assert parse('9:50:56AM   >> JANE DOE:', 'THANK YOU.') == [('9:50:56AM', 'JANE DOE', 'THANK YOU.')]


def test_triple_arrow_and_empty_turns():
    assert parse('12:54:42PM >>> YES.', '12:54:43PM >>JANE DOE:', '12:54:44PM >>JOHN ROE:', 'OK.') == [
        ('12:54:42PM', '', 'YES.'),
        ('12:54:44PM', 'JOHN ROE', 'OK.'),
    ]
