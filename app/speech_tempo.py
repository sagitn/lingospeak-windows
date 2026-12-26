"""Speed up a decoded reading in memory, keeping the original sample rate."""


MIN_SECONDS = 3.0
SPEED = 1.18
RETAKE_SPEED = 1.65
RETAKE_INTRO_SECONDS = 1.2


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
