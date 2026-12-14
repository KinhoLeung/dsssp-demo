"""Bounded spectrum helpers, not a DSP, RPC scheduler, or transport SDK.

Input messages must have passed Record CRC/session and common Sample-id filtering.
All signal analysis has already been performed by the device.
"""
from protobuf_payload import PB, validate_message


def frequency_page(spectrum_id, frequencies, offset, limit, record_limit):
    """Serve a bounded page from a validated fixed model table; never invent bins."""
    if (not 1 <= spectrum_id <= 65535 or not 1 <= len(frequencies) <= 4096 or
            any(not 0 <= value <= 0xFFFFFFFF for value in frequencies) or
            any(a >= b for a, b in zip(frequencies, frequencies[1:])) or
            not 0 <= offset < len(frequencies) or not 1 <= limit <= 128 or
            not 512 <= record_limit <= 4096):
        raise ValueError("frequency table/page bounds")
    for count in range(min(limit, len(frequencies) - offset), 0, -1):
        end = offset + count
        response = PB.ReadSpectrumFrequenciesResponse(
            spectrum_id=spectrum_id, offset=offset,
            frequencies_millihz=frequencies[offset:end],
            next_offset=end if end < len(frequencies) else 0)
        if response.ByteSize() + 24 <= record_limit:
            validate_message(response)
            return response
    raise ValueError("no frequency page fits")


def choose_chunk_points(descriptor, record_limit):
    """Conservative protobuf bound including future IDs/timestamps and extremes."""
    validate_message(descriptor)
    if not 512 <= record_limit <= 4096:
        raise ValueError("record limit")
    def zigzag(value):
        return (value << 1) ^ (value >> 31)
    worst = max((descriptor.min, descriptor.max), key=zigzag)
    for count in range(min(128, descriptor.point_count), 0, -1):
        # Deliberately use the maximum possible offset independently of count;
        # this is an upper bound, not an actual frame block to be transmitted.
        upper = PB.SpectrumSample(
            spectrum_id=descriptor.spectrum_id, subscription_id=0xFFFFFFFF,
            frame_id=0xFFFFFFFF, captured_at_ms=0xFFFFFFFF,
            first_bin=descriptor.point_count - 1, levels=[worst] * count)
        if upper.ByteSize() + 24 <= record_limit:
            return count
    raise ValueError("no spectrum block fits")


class SpectrumAssembler:
    """One current subscription, one frame buffer, monotonic host time in seconds.

    Call expire() from a timer as well as feed(). UI holds only the latest returned
    complete frame. Replace this object after subscription changes/reconnection.
    """
    def __init__(self, descriptor, subscription, enabling_request_id):
        validate_message(descriptor)
        validate_message(subscription)
        if (not subscription.enabled or
                subscription.spectrum_id != descriptor.spectrum_id or
                subscription.subscription_id != enabling_request_id or
                subscription.chunk_points > descriptor.point_count or
                subscription.actual_interval_ms < descriptor.min_interval_ms):
            raise ValueError("subscription/model mismatch")
        self.spectrum_id = descriptor.spectrum_id
        self.subscription_id = subscription.subscription_id
        self.count, self.minimum, self.maximum = descriptor.point_count, descriptor.min, descriptor.max
        self.chunk = subscription.chunk_points
        self.timeout = max(2.0, 3 * subscription.actual_interval_ms / 1000)
        self.highest_frame = 0
        self.last_complete_at = None
        self._drop()

    def _drop(self):
        self.buffer = []
        self.started = None
        self.captured = None

    def expire(self, now):
        if self.started is not None and now - self.started >= self.timeout:
            self._drop()  # highest_frame remains retired; late blocks cannot restart it.

    def feed(self, sample, now):
        self.expire(now)
        if (sample.spectrum_id != self.spectrum_id or
                sample.subscription_id != self.subscription_id):
            return None
        if sample.frame_id < self.highest_frame:
            return None
        new_frame = sample.frame_id > self.highest_frame
        if new_frame:
            self.highest_frame = sample.frame_id
            self._drop()
        elif self.started is None:
            return None
        try:
            validate_message(sample)
            expected = min(self.chunk, self.count - sample.first_bin)
            if (sample.first_bin >= self.count or sample.first_bin % self.chunk or
                    len(sample.levels) != expected or
                    any(not self.minimum <= value <= self.maximum for value in sample.levels)):
                raise ValueError("spectrum block/model mismatch")
            if new_frame:
                if sample.first_bin != 0:
                    raise ValueError("missing first block")
                self.started, self.captured = now, sample.captured_at_ms
            if sample.first_bin != len(self.buffer) or sample.captured_at_ms != self.captured:
                raise ValueError("missing/overlapping block or mixed snapshot")
        except ValueError:
            self._drop()
            return None
        self.buffer.extend(sample.levels)
        if len(self.buffer) != self.count:
            return None
        result = self.buffer
        self.last_complete_at = now
        self._drop()
        return result
