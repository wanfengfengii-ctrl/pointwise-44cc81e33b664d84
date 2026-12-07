from dataclasses import dataclass

from program.screenings import get_or_register_screening
from program.scripts import parse_script, script_input_key
from program.sequence import CueOccurrence, sequence_cues
from service_core import BusinessError, require_id, require_ordinal, transaction


@dataclass(frozen=True)
class ProgramManifest:
    screening: str
    cues: tuple[CueOccurrence, ...]


def ensure_manifest_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS program_manifests (
            screening TEXT PRIMARY KEY NOT NULL REFERENCES screenings (screening),
            input_key TEXT NOT NULL
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS frozen_cues (
            screening TEXT NOT NULL REFERENCES program_manifests (screening),
            cue INTEGER NOT NULL,
            beat TEXT NOT NULL,
            text TEXT NOT NULL,
            source_position INTEGER NOT NULL,
            PRIMARY KEY (screening, cue)
        )
    ''')


def _cue_from_row(row):
    return CueOccurrence(row['cue'], int(row['beat']), row['text'], row['source_position'])


def get_frozen_manifest(db, screening):
    require_id(screening, 'screening')
    rows = db.execute('''
        SELECT cue, beat, text, source_position FROM frozen_cues
        WHERE screening = ? ORDER BY cue
    ''', (screening,)).fetchall()
    if not rows:
        return None
    return ProgramManifest(screening, tuple(_cue_from_row(row) for row in rows))


def get_frozen_cue(db, screening, cue):
    require_id(screening, 'screening')
    require_ordinal(cue, 'cue')
    row = db.execute('''
        SELECT cue, beat, text, source_position FROM frozen_cues
        WHERE screening = ? AND cue = ?
    ''', (screening, cue)).fetchone()
    if row is None:
        raise BusinessError('unknown_cue', status=404)
    return _cue_from_row(row)


def freeze_program(db, screening, script):
    require_id(screening, 'screening')
    lines = parse_script(script)
    key = script_input_key(lines)
    with transaction(db):
        existing = db.execute(
            'SELECT input_key FROM program_manifests WHERE screening = ?', (screening,)
        ).fetchone()
        if existing is not None:
            if existing['input_key'] != key:
                raise BusinessError('manifest_conflict', status=409)
            return get_frozen_manifest(db, screening)
        get_or_register_screening(db, screening)
        db.execute(
            'INSERT INTO program_manifests (screening, input_key) VALUES (?, ?)',
            (screening, key),
        )
        cues = sequence_cues(lines)
        # Sort before storage so integer beats retain their full range.
        db.executemany('''
            INSERT INTO frozen_cues (screening, cue, beat, text, source_position)
            VALUES (?, ?, ?, ?, ?)
        ''', ((screening, cue.cue, str(cue.beat), cue.text, cue.source_position) for cue in cues))
        return ProgramManifest(screening, cues)
