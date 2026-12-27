"""Prepare full readings and original-speed phrases without changing the source."""

import hashlib
import re
from typing import NamedTuple


MIN_SECONDS = 3.0
SPEED = 1.18
RETAKE_SPEED = 1.65
RETAKE_INTRO_SECONDS = 1.2
PHRASE_MIN_SECONDS = 1.30
PHRASE_MAX_SECONDS = 2.06
MIN_PAUSE_SECONDS = .15
LEAD_SECONDS = .03
TAIL_SECONDS = .06


# Aligned word boundaries for the default voice: normalized words -> (MP3
# duration, cue in seconds). Decoders can drop a final 24 ms MP3 frame.
# Store only timing information, without the lesson text or any audio.
_WORD_CUES = {
    '5cd204e2bd194842': (4.248, 1.330),
    '412fee26e39ef013': (4.464, 1.647),
    '2044b889f0d6f3aa': (4.632, 2.020),
    '072e2d1d576143a0': (3.768, 1.552),
    '620a7b4588ee10b9': (4.608, 1.583),
    '9157bb2399858604': (4.584, 1.360),
    '90210f677d82384d': (3.336, 1.684),
    'fae6f652b2964f98': (4.728, 2.046),
}
_WEAK_WORDS = frozenset('a an the at to for of this is and on in it be or by with your'.split())


def _words(text):
    normalized = re.sub(r'\b100\s*ml\b', '100 ml', text.lower())
    return re.findall(r"\b100 ml\b|[a-z0-9]+(?:[-'][a-z0-9]+)*", normalized)


def _estimates(words, start, end, suffix, pauses):
    """Rank 4–6 words first. Two long words can also fill a whole phrase."""
    ordered = words[::-1] if suffix else words
    weights = [(len(w) + 1) * (.65 if w in _WEAK_WORDS else 1.) for w in ordered]
    total = sum(weights)
    spoken = end - start - sum(b - a for a, b in pauses)
    candidates = []
    for count in range(2, min(7, len(words))):
        # A long sentence break is not time spent pronouncing words. Put it
        # back only if the candidate crosses it, measured from the chosen end.
        span = spoken * sum(weights[:count]) / total
        for a, b in (reversed(pauses) if suffix else pauses):
            if span <= (end - b if suffix else a - start):
                break
            span += b - a
        if PHRASE_MIN_SECONDS <= span + LEAD_SECONDS + TAIL_SECONDS <= PHRASE_MAX_SECONDS:
            cue = end - span if suffix else start + span
            candidates.append((count < 4, ordered[count - 1] in _WEAK_WORDS, abs(span - 1.5), cue))
    return [(seconds, suffix, False) for *_, seconds in sorted(candidates)]


def _word_marks(words, duration, start, end, pauses=()):
    if len(words) < 4:
        return
    suffix = '100 ml' in words
    key = hashlib.sha256(' '.join(words).encode()).hexdigest()[:16]
    calibrated = False
    if key in _WORD_CUES:
        expected, cue = _WORD_CUES[key]
        if abs(expected - duration) <= .030:
            calibrated = True
            yield cue, suffix, True

    # Cached speech has no word timestamps. Estimate them from the voiced
    # span, then find a nearby low-energy cut. Never synthesize a second file.
    if suffix and not calibrated:
        index = words.index('100 ml')
        if len(words) - index - 1 < 4 or words.count('100 ml') != 1:
            return
        # The spoken quantity alone takes about 1.2 s in the default voice.
        weights = [(len(w) + 1) * (.65 if w in _WEAK_WORDS else 1.) for w in words]
        before = sum(weights[:index]) / (sum(weights) - weights[index])
        cue = start + 1.2 + (end - start - 1.2) * before
        yield cue, True, False
    if not suffix:
        yield from _estimates(words, start, end, False, pauses)
    yield from _estimates(words, start, end, True, pauses)


def _phrase_cue(text, duration, start, end):
    """Return (seconds, keep suffix, calibrated) for the primary word-based cut."""
    return next(_word_marks(_words(text), duration, start, end), None)


def _quiet_cut(frames, lo, hi, fade, calibrated):
    """Find a quiet 12 ms window and minimize the jump at the cut."""
    import numpy as np

    # Measure both channels so opposite polarities cannot cancel each other.
    power = np.mean(frames[lo-fade:hi+fade+1].astype(np.float64) ** 2, axis=1)
    energy = np.r_[0., np.cumsum(power)]
    k = np.arange(fade, len(power) - fade)
    local = (energy[k+fade] - energy[k-fade]) / (2 * fade)
    index = int(np.argmin(local + (power[k] + power[k-1])))
    if not calibrated and local[index] > .5 * power.mean():
        return None
    return lo + index


class PhraseCut(NamedTuple):
    start: int
    end: int
    suffix: bool
    kind: str

    @property
    def key(self):
        # On identical PCM, the side and the inner boundary identify the audio.
        return -self.start if self.suffix else self.end


def _pauses(frames, hz):
    """Return internal pauses only, measured on both channels in 5 ms windows."""
    import numpy as np

    hop = round(.005 * hz)
    blocks = frames[:len(frames) // hop * hop].reshape(-1, hop * frames.shape[1])
    power = np.mean(blocks.astype(np.float64) ** 2, axis=1)
    quiet = power < 32768 ** 2 * 1e-5  # -50 dBFS
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False])).reshape(-1, 2)
    voiced = np.r_[0, np.cumsum(~quiet)] * hop
    for a, b in edges:
        if ((b - a) * hop >= round(MIN_PAUSE_SECONDS * hz)
                and min(voiced[a], voiced[-1] - voiced[b]) >= .4 * hz):
            yield int(a * hop), int(b * hop)


def phrase_cuts(samples, sample_rate, text):
    """List safe, distinct cuts in preferred order. Recheck even remembered cuts."""
    import numpy as np

    hz = sample_rate
    if (hz < 8000 or samples.dtype != np.int16 or samples.ndim not in (1, 2)
            or not samples.size or len(samples) < MIN_SECONDS * hz):
        return []
    words = _words(text)
    if len(words) < 4:
        return []
    frames = samples.reshape(len(samples), -1)
    active = np.flatnonzero(frames.any(axis=1))
    if len(active) < .7 * hz:
        return []
    lead, tail, fade = (round(t * hz) for t in (LEAD_SECONDS, TAIL_SECONDS, .006))
    left = max(0, int(active[0]) - lead)
    right = min(len(frames), int(active[-1]) + 1 + tail)
    start, end = active[0] / hz, active[-1] / hz
    gaps = list(_pauses(frames, hz))
    marks = list(_word_marks(words, len(frames) / hz, start, end,
                            [(a / hz, b / hz) for a, b in gaps]))
    quantity = '100 ml' in words
    if quantity and not marks:
        return []
    low, high = round(PHRASE_MIN_SECONDS * hz), round(PHRASE_MAX_SECONDS * hz)
    cuts = []

    def add(cut, suffix, kind):
        if cut is None or not left < cut < right:
            return
        if quantity and (not suffix or cut < round((marks[0][0] - .10) * hz)):
            return
        if kind == 'estimate' and any(a <= cut <= b for a, b in gaps):
            # Already considered both sides of this pause with the correct padding.
            return
        a, b = (cut, right) if suffix else (left, cut)
        size = b - a + (lead if suffix else tail)
        if not low <= size <= high or active.searchsorted(b) - active.searchsorted(a) < .4 * hz:
            return
        for old in cuts:
            if old.suffix == suffix:
                # Moving the cut within a pause does not give a new reading.
                x, y = sorted((abs(old.key), cut))
                if y - x < .15 * hz or active.searchsorted(y) - active.searchsorted(x) < .10 * hz:
                    return
        cuts.append(PhraseCut(a, b, suffix, kind))

    def word_cut(seconds, suffix, calibrated):
        cut = round(seconds * hz)
        if not (suffix and calibrated):
            radius = round((.024 if calibrated else .10) * hz)
            lo, hi = ((right + lead - high, right + lead - low) if suffix
                      else (left + low - tail, left + high - tail))
            lo = max(lo, cut - radius, left + round(.3 * hz))
            hi = min(hi, cut + radius, right - round(.3 * hz))
            if lo > hi:
                return
            cut = _quiet_cut(frames, lo, hi, fade, calibrated)
        add(cut, suffix, 'calibrated' if calibrated else 'estimate')

    if marks and marks[0][2]:
        word_cut(*marks[0])
    # Pick the complete side closest to the middle of the target duration.
    pauses = []
    for a, b in gaps:
        for size, cut, suffix in ((a - left + tail, a, False), (right - b + lead, b, True)):
            pauses.append((abs(size - 1.65 * hz), a - b, cut, suffix))
    for _, _, cut, suffix in sorted(pauses):
        add(cut, suffix, 'pause')
    for mark in marks:
        if not mark[2]:
            word_cut(*mark)
    return cuts


def render_phrase(samples, sample_rate, cut):
    """Render only the selected cut, keeping original speech and channels."""
    import numpy as np

    lead, tail, fade = (round(t * sample_rate) for t in (LEAD_SECONDS, TAIL_SECONDS, .006))
    frames = samples.reshape(len(samples), -1)
    suffix = cut.suffix
    pad = lead if suffix else tail
    a, b = cut.start, cut.end
    if cut.kind == 'pause':
        # Fade inside the pause, not over the consonant adjacent to it.
        a, b = (a - lead, b) if suffix else (a, b + tail)
        pad = 0
    part = frames[a:b].copy()
    silence = np.zeros((pad, frames.shape[1]), dtype=np.int16)
    if suffix:
        part[:fade] = np.rint(part[:fade] * np.linspace(0, 1, fade)[:, None])
        clip = np.concatenate((silence, part))
    else:
        part[-fade:] = np.rint(part[-fade:] * np.linspace(1, 0, fade)[:, None])
        clip = np.concatenate((part, silence))
    return clip.reshape((-1,) + samples.shape[1:])


def phrase_clip(samples, sample_rate, text):
    """Default choice for callers without account history."""
    cuts = phrase_cuts(samples, sample_rate, text)
    if cuts:
        cut = cuts[0]
        return render_phrase(samples, sample_rate, cut), cut.suffix, cut.kind == 'calibrated'


def speed_up(samples, sample_rate, speed=SPEED):
    """Change the tempo of a full-length reading."""
    if len(samples) < MIN_SECONDS * sample_rate:
        raise ValueError("Unsupported speech buffer")
    return _wsola(samples, sample_rate, speed)


def _wsola(samples, sample_rate, speed):
    """Pitch-preserving stretch of a whole reading or its tail, with aligned channels."""
    import numpy as np

    if (samples.dtype != np.int16 or samples.ndim not in (1, 2)
            or sample_rate < 8000 or len(samples) < .1 * sample_rate
            or not 1.0 <= speed <= RETAKE_SPEED):
        raise ValueError("Unsupported speech buffer")
    # At each join, find a similar waveform within 8 ms of the desired position.
    # Sliding the splice instead of changing the sample rate preserves voice pitch.
    hop = round(sample_rate * .020)
    window = 2 * hop
    radius = round(sample_rate * .008)
    frames = samples.reshape(len(samples), -1).astype(np.float32)
    target = round(len(frames) / speed)
    out = np.empty((target, frames.shape[1]), dtype=np.float32)
    out[:window] = frames[:window]
    guide = frames.mean(axis=1)
    # A stereo downmix can cancel opposite-polarity channels. Align both
    # channels to the stronger one when the average loses the waveform.
    if frames.shape[1] > 1:
        power = (frames * frames).mean(axis=0)
        if (guide * guide).mean() < .01 * power.max():
            guide = frames[:, power.argmax()]
    energy = np.empty(len(guide) + 1)
    energy[0] = 0
    np.cumsum(guide * guide, dtype=np.float64, out=energy[1:])

    # Spread the fractional hop across the clip. Anchor both ends so the last
    # consonant is kept even when the original has no trailing silence.
    steps = round((target - window) / hop)
    previous = pos = 0
    for i in range(1, steps + 1):
        end = pos + window
        pos = round(i * (target - window) / steps)
        overlap = end - pos
        start = round(i * (len(frames) - window) / steps)
        if i != steps:
            ref = guide[previous + window - overlap:previous + window]
            lo, hi = start - radius, start + radius + 1
            # Minimize squared differences. The reference's energy is constant.
            corr = np.correlate(guide[lo:hi + overlap - 1], ref, mode="valid")
            cost = energy[lo + overlap:hi + overlap] - energy[lo:hi] - 2 * corr
            if cost[radius] > cost.min():
                start = lo + int(cost.argmin())
        incoming = frames[start:start + window]
        fade = np.linspace(0, 1, overlap, dtype=np.float32)[:, None]
        out[pos:end] += (incoming[:overlap] - out[pos:end]) * fade
        out[end:pos + window] = incoming[overlap:]
        previous = start
    return np.rint(out).clip(-32768, 32767).astype(np.int16).reshape((target,) + samples.shape[1:])


def retake_bounds(samples, sample_rate):
    """Trim leading zeros before counting the 1.2 seconds the listener hears."""
    audible = samples.reshape(len(samples), -1).any(axis=1)
    left = max(0, int(audible.argmax()) - round(.03 * sample_rate))
    return left, left + round(RETAKE_INTRO_SECONDS * sample_rate)


def scoring_clip(samples, sample_rate, failed_recordings=0):
    """Return PCM, tail tempo and trimmed silent frames. Never modify the source."""
    import numpy as np

    def standard():
        return speed_up(samples, sample_rate), SPEED, 0

    if not failed_recordings or len(samples) < MIN_SECONDS * sample_rate:
        return standard()

    left, split = retake_bounds(samples, sample_rate)
    minimum = int(np.ceil(1.8 * sample_rate))
    if split - left + round((len(samples) - split) / RETAKE_SPEED) < minimum:
        return standard()
    # WSOLA copies the beginning of the suffix unaltered, so the splice joins
    # consecutive original samples. Play the two parts as a single sound.
    tail = _wsola(samples[split:], sample_rate, RETAKE_SPEED)
    clip = np.concatenate((samples[left:split], tail))
    # Keep every nonzero sample in either channel, including quiet consonants.
    active = np.flatnonzero(clip.reshape(len(clip), -1).any(axis=1))
    if active.size <= .4 * sample_rate or len(clip) - 1 - active[-1] < .34 * sample_rate:
        return standard()
    # On shorter retakes keep enough of the original silence to reach 1.8 s.
    right = max(minimum, int(active[-1]) + 1 + round(.06 * sample_rate))
    return clip[:right], RETAKE_SPEED, left + len(clip) - right
