"""The spectrum the visual core reacts to is measured from the PCM the device accepted."""

import math
import sys
import unittest
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.observability.core_signals import CoreSignals, pcm_bands  # noqa: E402
from jarvis.observability.event_hub import EventHub  # noqa: E402

RATE = 24000
SLICE = int(RATE * 0.04)  # what StreamRenderer writes per step


def tone(hz: float, amplitude: float = 1.0, samples: int = SLICE, start: int = 0) -> bytes:
    return array("h", (int(32767 * amplitude * math.sin(2 * math.pi * hz * (start + n) / RATE)) for n in range(samples))).tobytes()


class PcmBandsTests(unittest.TestCase):
    def test_silence_measures_nothing(self) -> None:
        bands, flux, _ = pcm_bands(bytes(SLICE * 2), RATE)
        self.assertEqual(bands, [0.0, 0.0, 0.0, 0.0])
        self.assertEqual(flux, 0.0)

    def test_empty_or_odd_input_is_safe(self) -> None:
        self.assertEqual(pcm_bands(b"", RATE)[0], [0.0, 0.0, 0.0, 0.0])
        self.assertEqual(pcm_bands(b"\x01", RATE)[0], [0.0, 0.0, 0.0, 0.0])
        self.assertEqual(pcm_bands(tone(440), 0)[0], [0.0, 0.0, 0.0, 0.0])

    def test_each_tone_lands_in_its_own_band(self) -> None:
        for index, hz in enumerate((160, 500, 1500, 5000)):
            bands, _, _ = pcm_bands(tone(hz), RATE)
            self.assertAlmostEqual(bands[index], 1.0, delta=0.12, msg=f"{hz} Hz")
            for other, value in enumerate(bands):
                if other != index:
                    self.assertLess(value, 0.08, msg=f"{hz} Hz leaked into band {other}")

    def test_amplitude_is_monotonic_and_linear(self) -> None:
        values = [pcm_bands(tone(500, a), RATE)[0][1] for a in (0.1, 0.25, 0.5, 1.0)]
        self.assertEqual(values, sorted(values))
        self.assertAlmostEqual(values[2] / values[0], 5.0, delta=0.3)

    def test_bands_stop_at_half_the_sample_rate(self) -> None:
        bands, _, _ = pcm_bands(tone(3000, samples=int(8000 * 0.04)), 8000)  # aliases; only the cap matters here
        self.assertTrue(all(0.0 <= b <= 1.0 for b in bands))

    def test_stereo_is_measured_as_its_mean(self) -> None:
        mono = array("h")
        mono.frombytes(tone(500, 0.5))
        stereo = array("h", (s for sample in mono for s in (sample, sample))).tobytes()
        self.assertAlmostEqual(pcm_bands(stereo, RATE, 2)[0][1], 0.5, delta=0.06)

    def test_flux_marks_an_onset_and_fades_on_a_steady_tone(self) -> None:
        _, first, spectrum = pcm_bands(tone(500, 0.5), RATE)
        self.assertGreater(first, 0.9)  # sound out of nothing
        _, steady, spectrum = pcm_bands(tone(500, 0.5, start=SLICE), RATE, previous=spectrum)
        self.assertLess(steady, 0.1)
        _, changed, _ = pcm_bands(tone(3000, 0.5, start=2 * SLICE), RATE, previous=spectrum)
        self.assertGreater(changed, 0.4)

    def test_flux_ignores_a_previous_spectrum_of_another_shape(self) -> None:
        _, flux, _ = pcm_bands(tone(500, 0.5), RATE, previous=[1.0, 2.0])
        self.assertGreater(flux, 0.9)


class OutputSpectrumTests(unittest.TestCase):
    def setUp(self) -> None:
        self.events: list[dict] = []
        hub = EventHub()
        hub.subscribe(self.events.append)
        self.signals = CoreSignals(hub=hub, session="s1")

    def outputs(self) -> list[dict]:
        return [e for e in self.events if e.get("kind") == "output"]

    def test_output_carries_the_measured_spectrum(self) -> None:
        bands, flux, _ = pcm_bands(tone(1500, 0.5), RATE)
        self.assertTrue(self.signals.output("t1", 0.35, 0.5, bands=bands, flux=flux))
        event = self.outputs()[0]
        self.assertEqual(len(event["bands"]), 4)
        self.assertAlmostEqual(event["bands"][2], 0.5, delta=0.06)
        self.assertGreater(event["flux"], 0.9)

    def test_output_without_spectrum_is_unchanged(self) -> None:
        self.signals.output("t1", 0.35, 0.5)
        self.assertNotIn("bands", self.outputs()[0])
        self.assertNotIn("flux", self.outputs()[0])

    def test_invalid_spectrum_is_dropped_but_the_level_is_kept(self) -> None:
        for bad in ([0.1, 0.2], [0.1, float("nan"), 0.2, 0.3], "loud", 3):
            self.assertTrue(self.signals.output("t1", 0.35, 0.5, bands=bad, flux=0.5))
        self.assertEqual(len(self.outputs()), 4)
        self.assertTrue(all("bands" not in e and e["level"] == 0.35 for e in self.outputs()))

    def test_spectrum_is_clamped(self) -> None:
        self.signals.output("t1", 0.35, 0.5, bands=[-1, 0.5, 2, 1], flux=9)
        self.assertEqual(self.outputs()[0]["bands"], [0.0, 0.5, 1.0, 1.0])
        self.assertEqual(self.outputs()[0]["flux"], 1.0)


if __name__ == "__main__":
    unittest.main()
