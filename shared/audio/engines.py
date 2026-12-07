"""Voices for chapter audio: `say` (English); Chinese through the local tts-gateway when
configured, else Siri Voice 4.

No engine may fall back to another voice silently: Siri must list the voice, the gateway
must know it, and every run first matches a reference clip recorded when the owner approved it.
"""
import hashlib
import json
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import NamedTuple, Protocol

REFERENCE_TEXT = {
    'en': 'Reading is to the mind what exercise is to the body.',
    'zh': '读书之于心灵，犹如运动之于身体。',
}
SAY_SAMPLE_RATE = 48000  # the voice has real detail above the default 22 kHz's 11 kHz ceiling
ATTEMPTS = 3  # per text part; macOS voices occasionally hang or drop their helper
# Siri stops at about 26 s of speech per sentence (roughly 130 Chinese characters) and
# still reports success, so a long sentence loses its end. Keep every piece well under.
SIRI_CHUNK_CHARS = 90
SIRI_CUTOFF_MS = 25500  # a piece this long has probably been cut off
SIRI_CHUNK_GAP_MS = 150
_CLOSERS = '”"’）」』】》'
_SENTENCE = re.compile(rf'.+?(?:[。！？；!?;…]+[{_CLOSERS}]*|$)', re.S)
_CLAUSE = re.compile(rf'.+?(?:[，、：,:—]+[{_CLOSERS}]*|$)', re.S)


def _timeout(text: str) -> float:
    """Seconds a voice may take for `text` before the call counts as hung."""
    return 60 + len(text) / 4
DURATION_TOLERANCE = 0.02


class Rendered(NamedTuple):
    wav: Path
    duration_ms: int
    sample_rate: int


class VoiceUnavailable(RuntimeError):
    pass


class VoiceMismatch(RuntimeError):
    pass


class RenderFailed(RuntimeError):
    pass


class Engine(Protocol):
    name: str
    lang: str
    repeatable: bool  # byte-identical output for identical input

    def voice_id(self) -> str: ...

    def render(self, text: str, out_wav: Path) -> Rendered: ...


def _wav_info(path: Path) -> Rendered:
    with wave.open(str(path), 'rb') as audio:
        rate = audio.getframerate()
        return Rendered(path, round(audio.getnframes() * 1000 / rate), rate)


def _run(cmd, what, timeout=60, input=None):
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=input)
    except subprocess.TimeoutExpired:
        raise RenderFailed(f'{what} hung for {timeout:.0f}s')
    if result.returncode != 0:
        raise RenderFailed(f'{what} failed: {(result.stderr or result.stdout).strip()[:300]}')
    return result


def split_for_siri(text: str, limit: int = SIRI_CHUNK_CHARS) -> list:
    """Cut text into pieces of at most `limit` characters, at sentence ends if possible."""
    atoms = []
    for sentence in _SENTENCE.findall(text):
        if len(sentence) <= limit:
            atoms.append(sentence)
            continue
        for clause in _CLAUSE.findall(sentence):
            atoms.extend(clause[i:i + limit] for i in range(0, len(clause), limit))
    chunks = []
    for atom in atoms:
        if chunks and (len(chunks[-1]) + len(atom) <= limit or not re.search(r'\w', atom)):
            chunks[-1] += atom  # a piece of bare punctuation would be unspeakable
        else:
            chunks.append(atom)
    return chunks


class SayEngine:
    """The Mac's system voice (Siri Voice 2), which `say -v` cannot name."""
    name, lang, repeatable = 'say', 'en', True

    def voice_id(self) -> str:
        return 'say:system'

    def render(self, text: str, out_wav: Path) -> Rendered:
        error = None
        for _ in range(ATTEMPTS):
            with tempfile.TemporaryDirectory(prefix='distill-say-') as tmp:
                source, aiff = Path(tmp) / 'text.txt', Path(tmp) / 'speech.aiff'
                source.write_text(text, encoding='utf-8')
                try:
                    _run(['say', f'--data-format=BEI16@{SAY_SAMPLE_RATE}', '-o', str(aiff), '-f', str(source)], 'say', timeout=_timeout(text))
                    _run(['afconvert', '-f', 'WAVE', '-d', 'LEI16', str(aiff), str(out_wav)], 'afconvert to WAV')
                    return _wav_info(out_wav)
                except RenderFailed as failure:
                    error = failure
        raise RenderFailed(f'say failed {ATTEMPTS} times: {error}')


class SiriEngine:
    """Siri Voice 4 through InkChinese's private SiriTTSService exporter, run in
    InkChinese's venv (it needs PyObjC, which this repo's venv does not have)."""
    name, lang = 'siri', 'zh'
    repeatable = False  # 2026-11-07: two renders differed (3500 vs 3520 ms); match by duration

    def __init__(self, tts_path: Path, python: Path, voice: str = 'zh-CN-D', rate: float = 1.0):
        self.tts_path, self.python, self.voice, self.rate = Path(tts_path), Path(python), voice, rate
        self._voice_checked = False

    def voice_id(self) -> str:
        return f'siri:{self.voice}@{self.rate}+split'

    def _script(self, body: str) -> list:
        prelude = f'import sys, json; sys.path.insert(0, {str(self.tts_path)!r}); import siri_tts; '
        return [str(self.python), '-c', prelude + body]

    def _check_voice(self):
        if self._voice_checked:
            return
        listed = json.loads(_run(self._script('print(json.dumps(siri_tts.voices()))'), 'Siri voice list').stdout)
        if self.voice not in {v.get('name') for v in listed}:
            raise VoiceUnavailable(f'Siri voice {self.voice} is not downloaded on this Mac')
        self._voice_checked = True

    def render(self, text: str, out_wav: Path) -> Rendered:
        self._check_voice()
        chunks = split_for_siri(text)
        if len(chunks) == 1:
            return self._render_chunk(chunks[0], out_wav)
        with tempfile.TemporaryDirectory(prefix='distill-siri-') as tmp:
            pcm, rate = [], None
            for index, chunk in enumerate(chunks):
                piece = self._render_chunk(chunk, Path(tmp) / f'{index}.wav')
                rate = piece.sample_rate
                with wave.open(str(piece.wav), 'rb') as audio:
                    pcm.append(audio.readframes(audio.getnframes()))
        with wave.open(str(out_wav), 'wb') as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes((b'\x00\x00' * int(rate * SIRI_CHUNK_GAP_MS / 1000)).join(pcm))
        return _wav_info(out_wav)

    def _render_chunk(self, text: str, out_wav: Path) -> Rendered:
        body = (f'siri_tts.VOICE_NAME = {self.voice!r}; '
                f'siri_tts.synthesize(sys.stdin.read(), "zh-CN", {str(out_wav)!r}, rate={self.rate!r})')
        error = None
        for _ in range(ATTEMPTS):
            try:
                _run(self._script(body), 'Siri', timeout=_timeout(text), input=text)
                rendered = _wav_info(out_wav)
                if rendered.duration_ms >= SIRI_CUTOFF_MS:
                    raise RenderFailed(f'Siri reached its {SIRI_CUTOFF_MS} ms limit and probably cut off: {text[:30]}')
                return rendered
            except RenderFailed as failure:
                error = failure
        raise RenderFailed(f'Siri failed {ATTEMPTS} times: {error}')


class GatewayEngine:
    """A narrator voice served by the local tts-gateway (~/Documents/dev/tts-gateway): Qwen3-TTS
    cloning a fixed reference clip. The gateway normalizes, splits and paces the text itself, and
    seeds its sampling, so identical text gives identical audio."""
    name, lang, repeatable = 'gateway', 'zh', True

    def __init__(self, url: str, voice: str = 'warm-a'):
        self.url, self.voice = url.rstrip('/'), voice

    def voice_id(self) -> str:
        return f'gateway:{self.voice}'

    def render(self, text: str, out_wav: Path) -> Rendered:
        body = json.dumps({'text': text, 'voice': self.voice}).encode('utf-8')
        error = None
        for _ in range(ATTEMPTS):
            request = urllib.request.Request(f'{self.url}/synthesize', data=body,
                                             headers={'Content-Type': 'application/json'})
            try:
                with urllib.request.urlopen(request, timeout=_timeout(text) * 3) as response:
                    Path(out_wav).write_bytes(response.read())
                return _wav_info(Path(out_wav))
            except urllib.error.HTTPError as failure:
                if failure.code == 404:
                    raise VoiceUnavailable(f'tts-gateway has no voice {self.voice!r}')
                error = failure
            except (urllib.error.URLError, TimeoutError, ConnectionError, wave.Error) as failure:
                error = failure
        raise RenderFailed(f'tts-gateway failed {ATTEMPTS} times at {self.url}: {error}')


def engine_for(lang: str, settings: dict) -> Engine:
    if lang == 'en':
        return SayEngine()
    if lang == 'zh' and settings.get('DISTILL_TTS_GATEWAY_URL'):
        return GatewayEngine(settings['DISTILL_TTS_GATEWAY_URL'], settings.get('DISTILL_TTS_GATEWAY_VOICE') or 'warm-a')
    if lang == 'zh':
        return SiriEngine(Path(settings['DISTILL_SIRI_TTS_PATH']), Path(settings['DISTILL_SIRI_PYTHON']))
    raise ValueError(f'No audio voice for language {lang!r}')


def _fingerprint(rendered: Rendered) -> dict:
    with wave.open(str(rendered.wav), 'rb') as audio:
        frames = audio.readframes(audio.getnframes())
    return {'sha256': hashlib.sha256(frames).hexdigest(), 'duration_ms': rendered.duration_ms}


def check_reference(engine: Engine, ref_dir: Path, approve: bool = False) -> None:
    """Render the reference sentence and compare it with the approved one."""
    ref_dir = Path(ref_dir)
    ref_file = ref_dir / f'{engine.name}.json'
    with tempfile.TemporaryDirectory(prefix='distill-ref-') as tmp:
        current = _fingerprint(engine.render(REFERENCE_TEXT[engine.lang], Path(tmp) / 'ref.wav'))
    if approve:
        ref_dir.mkdir(parents=True, exist_ok=True)
        ref_file.write_text(json.dumps({**current, 'voice': engine.voice_id()}, indent=2) + '\n')
        return
    if not ref_file.is_file():
        raise VoiceMismatch(f'No approved {engine.name} voice yet: listen to a chapter, then rerun with --approve-voice')
    approved = json.loads(ref_file.read_text())
    if engine.repeatable:
        same = current['sha256'] == approved['sha256']
    else:
        same = abs(current['duration_ms'] - approved['duration_ms']) <= approved['duration_ms'] * DURATION_TOLERANCE
    if not same:
        raise VoiceMismatch(f'The {engine.name} voice no longer matches the approved reference; '
                            'check System Settings > Spoken Content, then re-approve if intended')
