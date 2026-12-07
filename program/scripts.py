from dataclasses import dataclass
import json

from service_core import BusinessError, require_object, require_text


@dataclass(frozen=True)
class ScriptLine:
    beat: int
    text: str
    source_position: int


def parse_script(script):
    if not isinstance(script, (list, tuple)) or not script:
        raise BusinessError('empty_script')
    parsed = []
    for position, entry in enumerate(script, start=1):
        row = require_object(entry)
        beat = row.get('beat')
        if type(beat) is not int or beat < 0:
            raise BusinessError('invalid_beat', details=position)
        text = require_text(row.get('text'), 'text')
        parsed.append(ScriptLine(beat, text, position))
    return tuple(parsed)


def script_input_key(lines):
    return json.dumps([[line.beat, line.text] for line in lines], ensure_ascii=False)
