"""Speed up a decoded reading in memory, keeping the original sample rate."""


MIN_SECONDS = 3.0
SPEED = 1.18


def speed_up(samples, sample_rate):
    """WSOLA for signed 16-bit mono or stereo speech. Align both channels together."""
    import numpy as np

    if (samples.dtype != np.int16 or samples.ndim not in (1, 2)
            or sample_rate < 8000 or len(samples) < MIN_SECONDS * sample_rate):
        raise ValueError("Unsupported speech buffer")
    # At each join, find a similar waveform within 8 ms of the desired position.
    # Sliding the splice instead of changing the sample rate preserves voice pitch.
    hop = round(sample_rate * .020)
    window = 2 * hop
    radius = round(sample_rate * .008)
    frames = samples.reshape(len(samples), -1).astype(np.float32)
    target = round(len(frames) / SPEED)
    out = np.empty((target, frames.shape[1]), dtype=np.float32)
    out[:window] = frames[:window]
    guide = frames.mean(axis=1)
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
