from dataclasses import dataclass


@dataclass(frozen=True)
class CueOccurrence:
    cue: int
    beat: int
    text: str
    source_position: int


def sequence_cues(lines):
    ordered = sorted(lines, key=lambda line: (line.beat, line.source_position))
    return tuple(
        CueOccurrence(cue, line.beat, line.text, line.source_position)
        for cue, line in enumerate(ordered, start=1)
    )
