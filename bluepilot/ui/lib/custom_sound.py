"""Custom engage/disengage sound packs (ported concept from bp-7.1).

Instead of shipping extra binary WAV assets, the three sound packs are
synthesised procedurally at 48 kHz (same format as the stock soundd files):
  * Comma 4 : short rising two-note chime / falling two-note chime
  * Comma 3x: crisp double-beep / lower double-beep
  * Tesla   : soft rising major arpeggio / falling arpeggio
Purely audio-side; no control path involvement.
"""

from __future__ import annotations

from enum import IntEnum

import numpy as np

from openpilot.bluepilot.ui.lib.int_enum_param import get_int_enum_param

CUSTOM_SOUNDS_ENABLED_PARAM = "BPUseCustomSounds"
CUSTOM_SOUNDS_SELECTION_PARAM = "BPCustSoundsSelection"


class CustomSoundSelection(IntEnum):
  COMMA_4 = 0
  COMMA_3X = 1
  TESLA = 2


def get_custom_sound_selection(params) -> CustomSoundSelection:
  return get_int_enum_param(params, CUSTOM_SOUNDS_SELECTION_PARAM, CustomSoundSelection, CustomSoundSelection.COMMA_4)


# (frequency Hz, duration s, gap after s)
_PACKS: dict[CustomSoundSelection, dict[str, list[tuple[float, float, float]]]] = {
  CustomSoundSelection.COMMA_4: {
    "engage": [(523.25, 0.11, 0.0), (659.25, 0.18, 0.0)],
    "disengage": [(659.25, 0.11, 0.0), (440.0, 0.21, 0.0)],
  },
  CustomSoundSelection.COMMA_3X: {
    "engage": [(880.0, 0.07, 0.045), (880.0, 0.09, 0.0)],
    "disengage": [(660.0, 0.075, 0.04), (520.0, 0.12, 0.0)],
  },
  CustomSoundSelection.TESLA: {
    "engage": [(392.0, 0.085, 0.0), (523.25, 0.085, 0.0), (659.25, 0.20, 0.0)],
    "disengage": [(659.25, 0.085, 0.0), (523.25, 0.085, 0.0), (392.0, 0.22, 0.0)],
  },
}


def _synth_notes(notes, sample_rate: int = 48000, gain: float = 0.42, bright: float = 0.22) -> np.ndarray:
  chunks: list[np.ndarray] = []
  for freq, dur, gap in notes:
    n = max(1, int(sample_rate * dur))
    t = np.arange(n, dtype=np.float32) / float(sample_rate)
    omega = 2.0 * np.pi * float(freq)
    wave = np.sin(omega * t) + bright * np.sin(2.0 * omega * t) + 0.08 * np.sin(3.0 * omega * t)
    attack = np.clip(t / 0.006, 0.0, 1.0)
    release = np.clip((dur - t) / 0.03, 0.0, 1.0)
    envelope = attack * release * np.exp(-t * (2.2 / max(dur, 0.05)))
    chunks.append((wave * envelope * gain).astype(np.float32))
    if gap > 0:
      chunks.append(np.zeros(max(1, int(sample_rate * gap)), dtype=np.float32))
  if not chunks:
    return np.zeros(1, dtype=np.float32)
  return np.clip(np.concatenate(chunks), -1.0, 1.0).astype(np.float32)


def synth_custom_sounds(selection: CustomSoundSelection, sample_rate: int = 48000) -> dict[str, np.ndarray]:
  pack = _PACKS.get(selection, _PACKS[CustomSoundSelection.COMMA_4])
  return {name: _synth_notes(notes, sample_rate) for name, notes in pack.items()}
