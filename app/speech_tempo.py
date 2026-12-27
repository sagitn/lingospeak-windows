"""Prepare full readings and original-speed phrases without changing the source."""

import hashlib
import re


MIN_SECONDS = 3.0
SPEED = 1.18
RETAKE_SPEED = 1.65
RETAKE_INTRO_SECONDS = 1.2
PHRASE_MIN_SECONDS = 1.30
PHRASE_MAX_SECONDS = 2.06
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


def _phrase_cue(text, duration, start, end):
    """Return (seconds, keep suffix, calibrated) or None for a full reading."""
    normalized = re.sub(r'\b100\s*ml\b', '100 ml', text.lower())
    words = re.findall(r"\b100 ml\b|[a-z0-9]+(?:[-'][a-z0-9]+)*", normalized)
    if len(words) < 5:
        return None
    suffix = '100 ml' in words
    key = hashlib.sha256(' '.join(words).encode()).hexdigest()[:16]
    if key in _WORD_CUES:
        expected, cue = _WORD_CUES[key]
        if abs(expected - duration) <= .030:
            return cue, suffix, True

    # Cached speech has no word timestamps. Estimate them from the voiced
    # span, then find a nearby low-energy cut. Never synthesize a second file.
    weights = [(len(w) + 1) * (.65 if w in _WEAK_WORDS else 1.) for w in words]
    total = sum(weights)
    if suffix:
        index = words.index('100 ml')
        if len(words) - index - 1 < 4 or words.count('100 ml') != 1:
            return None
        # The spoken quantity alone takes about 1.2 s in the default voice.
        before = sum(weights[:index]) / (total - weights[index])
        cue = start + 1.2 + (end - start - 1.2) * before
        return cue, True, False

    candidates = []
    for count in range(4, min(7, len(words))):
        cue = start + (end - start) * sum(weights[:count]) / total
        # Include both pads when choosing the word, before refining the cut.
        if PHRASE_MIN_SECONDS <= cue - start + LEAD_SECONDS + TAIL_SECONDS <= PHRASE_MAX_SECONDS:
            candidates.append((words[count - 1] in _WEAK_WORDS, abs(cue - start - 1.5), cue))
    if candidates:
        return min(candidates)[2], False, False
    return None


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


def phrase_clip(samples, sample_rate, text):
    """Cut a partial retake in memory. Return None when a safe cut isn't available."""
    import numpy as np

    hz = sample_rate
    if (hz < 8000 or samples.dtype != np.int16 or samples.ndim not in (1, 2)
            or len(samples) < MIN_SECONDS * hz):
        return None
    frames = samples.reshape(len(samples), -1)
    active = np.flatnonzero(frames.any(axis=1))
    if len(active) < .7 * hz:
        return None
    lead, tail, fade = (round(t * hz) for t in (LEAD_SECONDS, TAIL_SECONDS, .006))
    left = max(0, int(active[0]) - lead)
    right = min(len(frames), int(active[-1]) + 1 + tail)
    mark = _phrase_cue(text, len(frames) / hz, active[0] / hz, active[-1] / hz)
    if mark is None:
        return None
    seconds, suffix, calibrated = mark
    cut = round(seconds * hz)
    low, high = round(PHRASE_MIN_SECONDS * hz), round(PHRASE_MAX_SECONDS * hz)
    if not (suffix and calibrated):
        radius = round((.024 if calibrated else .10) * hz)
        # Limit the search to the target playback length, including silence.
        lo, hi = ((right + lead - high, right + lead - low) if suffix
                  else (left + low - tail, left + high - tail))
        lo = max(lo, cut - radius, left + round(.3 * hz))
        hi = min(hi, cut + radius, right - round(.3 * hz))
        if lo > hi:
            return None
        cut = _quiet_cut(frames, lo, hi, fade, calibrated)
    if cut is None or not left < cut < right:
        return None
    part = frames[cut:right].copy() if suffix else frames[left:cut].copy()
    pad = lead if suffix else tail
    if not low <= len(part) + pad <= high or np.count_nonzero(part.any(axis=1)) < .4 * hz:
        return None
    silence = np.zeros((pad, frames.shape[1]), dtype=np.int16)
    if suffix:
        part[:fade] = np.rint(part[:fade] * np.linspace(0, 1, fade)[:, None])
        clip = np.concatenate((silence, part))
    else:
        part[-fade:] = np.rint(part[-fade:] * np.linspace(1, 0, fade)[:, None])
        clip = np.concatenate((part, silence))
    return clip.reshape((-1,) + samples.shape[1:]), suffix, calibrated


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
