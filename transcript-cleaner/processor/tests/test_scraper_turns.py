#!/usr/bin/env python3
"""Transcript page parsing: the header block, and turns (an unnamed ">>" turn is
its own segment, never the last speaker's words).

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


def test_untimed_turns():
    assert parse(
        '(CAPTIONING TEXT PRODUCED FROM AUDIO RECORDING.)',
        '>>THE CHAIR: I CALL THIS DISCUSSION',
        'TO ORDER.',
        '>>JANE DOE: HERE.',
        '>> THE TIME IS 9:30.',
    ) == [
        (None, 'THE CHAIR', 'I CALL THIS DISCUSSION TO ORDER.'),
        (None, 'JANE DOE', 'HERE.'),
        (None, '', 'THE TIME IS 9:30.'),
    ]


def test_untimed_turn_inside_a_timed_transcript_takes_the_time_before_it():
    assert parse('10:11:50AM   >>THE CHAIR:', 'ANY QUESTIONS?', '>>JANE DOE: YES, ONE.', '10:12:30AM >>JOHN ROE:', 'OK.') == [
        ('10:11:50AM', 'THE CHAIR', 'ANY QUESTIONS?'),
        ('10:11:50AM', 'JANE DOE', 'YES, ONE.'),
        ('10:12:30AM', 'JOHN ROE', 'OK.'),
    ]


def test_name_and_words_split_over_two_lines_of_the_same_second():
    assert parse('5:42:47PM  >>JANE DOE:', '5:42:47PM  >> CAN I MAKE A STATEMENT?', '5:42:51PM  >> YES.') == [
        ('5:42:47PM', 'JANE DOE', 'CAN I MAKE A STATEMENT?'),
        ('5:42:51PM', '', 'YES.'),
    ]
    # A later second is someone else answering
    assert parse('5:42:47PM  >>JANE DOE:', '5:42:49PM  >> SECOND.') == [('5:42:49PM', '', 'SECOND.')]


def test_turns_without_am_or_pm_are_turns_of_their_own():
    assert parse(
        '11:58:40AM >>THE CHAIR:',
        'ANY OPPOSED?',
        '11:59:58   >>JANE DOE:',
        'NAY.',
        '12:00:03   >> THE MOTION CARRIES.',
        '12:59:59>> THANK YOU.',
        '01:00:04   >>THE CHAIR:',
        'WE ARE IN RECESS.',
        '01:00:01   >>> ONE MORE THING.',
        '01:30:00PM >>THE CHAIR:',
        'WE ARE BACK.',
    ) == [
        ('11:58:40AM', 'THE CHAIR', 'ANY OPPOSED?'),
        ('11:59:58AM', 'JANE DOE', 'NAY.'),
        ('12:00:03PM', '', 'THE MOTION CARRIES.'),
        ('12:59:59PM', '', 'THANK YOU.'),
        ('01:00:04PM', 'THE CHAIR', 'WE ARE IN RECESS.'),
        ('01:00:01PM', '', 'ONE MORE THING.'),
        ('01:30:00PM', 'THE CHAIR', 'WE ARE BACK.'),
    ]


def test_first_turn_without_am_or_pm_goes_by_the_header():
    assert parse('09:02:10   >>THE CHAIR:', 'GOOD MORNING.') == [('09:02:10AM', 'THE CHAIR', 'GOOD MORNING.')]


def test_turns_without_am_or_pm_past_midnight():
    assert [t for t, _, _ in parse('11:59:50PM >> ONE.', '12:00:10   >> TWO.', '01:05:00   >> THREE.')] == [
        '11:59:50PM', '12:00:10AM', '01:05:00AM']


def test_a_clock_time_in_the_words_does_not_open_a_turn():
    assert parse('09:05:00AM >> IT WAS CLEARED AT', '20:34:20, FOUR MINUTES LATER.', '10:37:40AM TO WRITE DOWN') == [
        ('09:05:00AM', '', 'IT WAS CLEARED AT 20:34:20, FOUR MINUTES LATER. 10:37:40AM TO WRITE DOWN')]


def test_header_shapes():
    def header(*lines):
        page = ['Tampa City Council - Meeting Transcription Detail', '\u2190 All Transcripts', *lines, 'DISCLAIMER:']
        return TranscriptScraper(Path(mkdtemp()))._parse_header(page)

    assert header('TAMPA CITY COUNCIL', 'THURSDAY, JUNE 12, 2025, 5:01 P.M.') == (
        'TAMPA CITY COUNCIL', 'THURSDAY, JUNE 12, 2025, 5:01 P.M.')
    assert header('Tampa CRA', 'Thursday, July 20, 2023', '9:00 a.m.') == (
        'TAMPA CRA', 'THURSDAY, JULY 20, 2023, 9:00 A.M.')
    assert header('TAMPA CITY COUNCIL', 'THURSDAY, MAY 25, 2023', '9:00 A.M. WORKSHOPS') == (
        'TAMPA CITY COUNCIL WORKSHOPS', 'THURSDAY, MAY 25, 2023, 9:00 A.M.')
    assert header('TAMPA CITY COUNCIL', 'AUGUST 8, 2024, 5:01 P.M.') == (
        'TAMPA CITY COUNCIL', 'AUGUST 8, 2024, 5:01 P.M.')


def test_a_page_that_carries_the_meeting_twice_keeps_one_copy():
    copy = [f'9:{m:02d}:00AM >>SPEAKER {m % 3}: LINE {m}.' for m in range(12)]
    once = parse(*copy)
    assert len(once) == 12
    # The page's footer runs on from the last turn of the second copy
    assert parse(*copy, *copy, 'CITY OF TAMPA (813) 555-0100') == once


def test_turns_that_only_look_repetitive_are_all_kept():
    votes = ['9:00:00AM >> AYE.'] * 8
    assert len(parse(*votes)) == 8
    copy = [f'9:{m:02d}:00AM >>SPEAKER {m % 3}: LINE {m}.' for m in range(12)]
    later = [line.replace('9:', '10:', 1) for line in copy]
    assert len(parse(*copy, *later)) == 24
