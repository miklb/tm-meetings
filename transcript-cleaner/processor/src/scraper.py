"""
Scraper

Web scraper for fetching transcripts from Tampa City Council website.
"""

import requests
from bs4 import BeautifulSoup
from pathlib import Path
import logging
from typing import Optional, Dict, Any
import time
import re
import json
from datetime import datetime

logger = logging.getLogger(__name__)


class TranscriptScraper:
    """Scrape transcripts from Tampa Gov website."""
    
    BASE_URL = "https://apps.tampagov.net/cttv_cc_webapp"

    # "9:04:21AM   >>ALAN CLENDENIN:" opens a named turn; "9:04:30AM >> SECOND."
    # opens an unnamed one. Some pages stop writing AM and PM partway through
    # ("03:32:43   >>GUIDO MANISCALCO:"); see _full_time.
    TURN_RE = re.compile(r'^(\d{1,2}:\d{2}:\d{2})([AP]M)?\s*>>+(.*)$')
    # A label is all its line holds and ends in a colon. A digit before the colon
    # is a clock time the page broke in two ("STAYING HERE TILL 1:" / "00").
    SPEAKER_LABEL_RE = re.compile(r'^([^:>]*[^:>\d]):$')
    # Audio-only meetings are captioned without timestamps, the name and the
    # words on one line: ">>LYNN HURTAK: HERE." A few such lines also turn up
    # inside timed transcripts.
    UNTIMED_TURN_RE = re.compile(r'^>>(?:([A-Za-z][^:\d]*):)?(.*)$')
    HEADER_DATE_RE = re.compile(
        r'\b(?:JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER)'
        r'\s+\d{1,2},\s*\d{4}')
    
    def __init__(self, output_dir: Path = None):
        """
        Initialize the scraper.
        
        Args:
            output_dir: Directory to save scraped transcripts
        """
        self.output_dir = output_dir or Path("data/transcripts")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        logger.info("TranscriptScraper initialized")
    
    def fetch_transcript(self, meeting_id: str) -> Optional[Dict[str, Any]]:
        """
        Fetch and parse transcript for a specific meeting.
        
        Args:
            meeting_id: Meeting ID (e.g., "2639")
            
        Returns:
            Dictionary with meeting info and transcript segments
        """
        url = f"{self.BASE_URL}/Agenda.aspx?pkey={meeting_id}"
        
        try:
            response = self.session.get(url, timeout=30)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.content, 'html.parser')
            
            # Extract all text
            all_text = soup.get_text()
            lines = [l.strip() for l in all_text.split('\n') if l.strip()]
            
            # Parse transcript
            result = self._parse_transcript_lines(lines, meeting_id, url)
            
            logger.info(f"Fetched transcript for meeting {meeting_id}: {len(result['segments'])} segments")
            return result
            
        except requests.RequestException as e:
            logger.error(f"Failed to fetch transcript {meeting_id}: {e}")
            return None
    
    def _parse_header(self, lines: list) -> tuple:
        """
        Read the block above the disclaimer: title line(s), then the date, with
        the time on the same line or the next. Words that share the time's line
        ("9:00 A.M. WORKSHOPS") belong to the title.

        Returns:
            (meeting title, date and time), upper-cased; None for a missing part
        """
        start = next((i + 1 for i, l in enumerate(lines[:20]) if 'All Transcripts' in l), 0)
        end = next((i for i, l in enumerate(lines[:20]) if l.upper().startswith('DISCLAIMER')), start + 4)
        header = [l.upper() for l in lines[start:end]]

        date_at = next((i for i, l in enumerate(header) if self.HEADER_DATE_RE.search(l)), None)
        if date_at is None:
            return None, None

        title, when = header[:date_at], [header[date_at]]
        for line in header[date_at + 1:]:
            time = re.match(r'\d{1,2}:\d{2}(?:\s*[AP]\.?M\.?)?', line)
            if time:
                when.append(time.group(0))
                line = line[time.end():]
            title.append(line.strip())
        return ' '.join(filter(None, title)) or None, ', '.join(when)

    def _parse_transcript_lines(self, lines: list, meeting_id: str, url: str) -> Dict[str, Any]:
        """
        Parse transcript lines into structured data.
        
        Args:
            lines: List of text lines from the page
            meeting_id: Meeting ID
            url: Source URL
            
        Returns:
            Dictionary with meeting info and segments
        """
        meeting_title, meeting_date_time = self._parse_header(lines)
        disclaimer = None

        for i, line in enumerate(lines[:20]):
            if 'DISCLAIMER:' in line:
                # Collect disclaimer text
                disclaimer_lines = []
                for j in range(i+1, min(i+10, len(lines))):
                    if self.TURN_RE.match(lines[j]) or lines[j].startswith('>>'):
                        break
                    disclaimer_lines.append(lines[j])
                disclaimer = ' '.join(disclaimer_lines)
                break

        # Parse transcript segments. Every ">>" in the captions marks a change of
        # speaker; the name is often missing. An unnamed turn is kept with an
        # empty speaker, never folded into the turn before it: until 2026-12-18
        # its first line was dropped and the rest credited to whoever had spoken
        # last, usually the chair.
        segments = []
        in_turn = False
        current_timestamp = None
        current_speaker = ''
        current_text = []

        # The time a turn without AM or PM is read against: the last turn's, or
        # the header's for the first
        header_time = re.search(r'(\d{1,2}):(\d{2})\s*([AP])', meeting_date_time or '')
        last_time = '{}:{}:00{}M'.format(*header_time.groups()) if header_time else '9:00:00AM'

        def close_turn():
            if current_text:
                segments.append({
                    'timestamp': current_timestamp,
                    'speaker': current_speaker,
                    'text': ' '.join(current_text)
                })

        for line in lines:
            turn = self.TURN_RE.match(line)
            untimed = self.UNTIMED_TURN_RE.match(line)

            if untimed:
                close_turn()
                in_turn = True
                # Keeps the time of the turn before it, the closest there is
                # (None when the whole transcript is untimed)
                current_speaker = (untimed.group(1) or '').strip()
                current_text = [untimed.group(2).strip()] if untimed.group(2).strip() else []

            elif turn:
                close_turn()
                last_time = self._full_time(turn.group(1), turn.group(2), last_time)
                rest = turn.group(3).strip()
                label = self.SPEAKER_LABEL_RE.match(rest)
                # "5:42:47PM >>JANE DOE:" with no words, then "5:42:47PM >> MAY I
                # SPEAK?": one turn split over two lines, so the name carries over
                split_turn = (in_turn and not label and current_speaker and not current_text
                              and last_time == current_timestamp)
                in_turn = True
                current_timestamp = last_time
                if not split_turn:
                    current_speaker = label.group(1).strip() if label else ''
                current_text = [rest] if rest and not label else []

            elif in_turn:
                # Skip lines that are clearly not transcript content
                if line and not line.startswith('Tampa City Council') and not line.startswith('Skip to'):
                    current_text.append(line)

        close_turn()
        segments = self._drop_repeat(segments, meeting_id)

        return {
            'meeting_id': meeting_id,
            'url': url,
            'meeting_title': meeting_title,
            'meeting_date_time': meeting_date_time,
            'disclaimer': disclaimer,
            'segments': segments,
            'segment_count': len(segments)
        }
    
    @staticmethod
    def _full_time(clock: str, meridiem: Optional[str], before: str) -> str:
        """
        A turn's time with its AM or PM. Where the page left it off, take the
        one closer to the time before it, on either side: captions can step back
        a few seconds. Until 2026-12-23 such turns were folded into the last one
        that had it, two hours of 6/6/24 in a single segment.
        """
        if meridiem:
            return clock + meridiem

        def seconds(value):
            t = datetime.strptime(value, '%I:%M:%S%p')
            return t.hour * 3600 + t.minute * 60 + t.second

        def apart(value):
            gap = abs(seconds(value) - seconds(before))
            return min(gap, 86400 - gap)

        return min((clock + 'AM', clock + 'PM'), key=apart)

    @staticmethod
    def _drop_repeat(segments: list, meeting_id: str) -> list:
        """
        Keep one copy when the page carries the whole meeting twice, as the
        City's page for Oct. 23, 2025 (2639) does. Every turn has to come round
        again exactly, except for the words of the last: the page's footer runs
        on from the second copy.
        """
        half, odd = divmod(len(segments), 2)
        first, second = segments[:half], segments[half:]
        if odd or half < 10 or first[:-1] != second[:-1] or any(
                first[-1][k] != second[-1][k] for k in ('timestamp', 'speaker')):
            return segments
        logger.warning(f"Transcript {meeting_id} is on its page twice; kept one copy ({half} turns)")
        return first

    def save_transcript(self, transcript_data: Dict[str, Any], 
                       meeting_date: Optional[str] = None) -> Path:
        """
        Save transcript to JSON file.
        
        Args:
            transcript_data: Transcript dictionary from fetch_transcript
            meeting_date: Optional date in YYYY-MM-DD format (for filename)
            
        Returns:
            Path to saved file
        """
        meeting_id = transcript_data['meeting_id']
        
        # Use provided date or extract from meeting_date_time
        if meeting_date:
            date_str = meeting_date
        else:
            date_str = "unknown_date"
        
        filename = f"transcript_{meeting_id}_{date_str}.json"
        output_path = self.output_dir / filename
        
        # Add metadata
        transcript_data['scraped_at'] = datetime.now().isoformat()
        
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(transcript_data, f, indent=2, ensure_ascii=False)
        
        logger.info(f"Saved transcript to {output_path}")
        return output_path
    
    def fetch_and_save(self, meeting_id: str, meeting_date: Optional[str] = None) -> Optional[Path]:
        """
        Fetch and save transcript in one operation.
        
        Args:
            meeting_id: Meeting ID
            meeting_date: Optional date in YYYY-MM-DD format (for filename)
            
        Returns:
            Path to saved file or None if failed
        """
        transcript_data = self.fetch_transcript(meeting_id)
        
        if transcript_data:
            return self.save_transcript(transcript_data, meeting_date)
        
        return None
    
    def list_available_meetings(self) -> list:
        """
        Scrape the main transcript page to get list of available meetings.
        
        Returns:
            List of dictionaries with meeting info (pkey, date, title)
        """
        try:
            logger.info("Fetching list of available meetings")
            response = self.session.get(self.BASE_URL, timeout=30)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.content, 'html.parser')
            meetings = []
            
            # Find all links to transcript pages
            # Pattern: Agenda.aspx?pkey=####
            for link in soup.find_all('a', href=True):
                href = link['href']
                if 'pkey=' in href:
                    # Extract pkey
                    match = re.search(r'pkey=(\d+)', href)
                    if match:
                        pkey = match.group(1)
                        # Get link text (usually contains date/title)
                        title = link.get_text(strip=True)
                        meetings.append({
                            'pkey': pkey,
                            'title': title,
                            'url': f"{self.BASE_URL}/Agenda.aspx?pkey={pkey}"
                        })
            
            logger.info(f"Found {len(meetings)} available meetings")
            return meetings
            
        except requests.RequestException as e:
            logger.error(f"Failed to list meetings: {e}")
            return []
    
    def batch_fetch(self, meetings: list, delay: float = 2.0) -> list:
        """
        Fetch multiple transcripts with rate limiting.
        
        Args:
            meetings: List of meeting_id strings or (meeting_id, meeting_date) tuples
            delay: Seconds to wait between requests
            
        Returns:
            List of successfully saved file paths
        """
        results = []
        
        for i, meeting in enumerate(meetings):
            # Handle both formats: "meeting_id" or ("meeting_id", "date")
            if isinstance(meeting, tuple):
                meeting_id, meeting_date = meeting
            else:
                meeting_id = meeting
                meeting_date = None
            
            logger.info(f"Fetching {i+1}/{len(meetings)}: {meeting_id}")
            
            path = self.fetch_and_save(meeting_id, meeting_date)
            if path:
                results.append(path)
            
            # Rate limiting
            if i < len(meetings) - 1:
                time.sleep(delay)
        
        logger.info(f"Successfully fetched {len(results)}/{len(meetings)} transcripts")
        return results


if __name__ == "__main__":
    # Example usage
    import sys
    
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )
    
    scraper = TranscriptScraper()
    
    if len(sys.argv) > 1:
        meeting_id = sys.argv[1]
        meeting_date = sys.argv[2] if len(sys.argv) > 2 else None
        
        print(f"Fetching transcript for meeting {meeting_id}...")
        path = scraper.fetch_and_save(meeting_id, meeting_date)
        
        if path:
            print(f"✅ Saved to {path}")
            
            # Show summary
            with open(path) as f:
                data = json.load(f)
                print(f"\nMeeting: {data.get('meeting_title', 'N/A')}")
                print(f"Date/Time: {data.get('meeting_date_time', 'N/A')}")
                print(f"Segments: {data.get('segment_count', 0)}")
                print(f"\nSample speakers:")
                speakers = set(s['speaker'] for s in data['segments'][:20])
                for speaker in sorted(speakers)[:5]:
                    print(f"  - {speaker}")
        else:
            print("❌ Failed to fetch transcript")
            sys.exit(1)
    else:
        print("Usage: python scraper.py <meeting_id> [meeting_date]")
        print("Example: python scraper.py 2639 2025-10-23")
