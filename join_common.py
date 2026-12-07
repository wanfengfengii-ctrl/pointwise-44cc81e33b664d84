"""Shared rules for headset sentence-joining (接句).

The venue desk (``reconciliation.join``) and the playback/headset service
(``playback.joins``) both use the same word format, policy vocabulary and
reference shape so that the two SQLite stores agree on the contract described
in ``JOIN.md``.
"""

import os

from service_core import BusinessError

#: The two published calibers (口径). A deployment publishes exactly one;
#: ``submit_join`` carries the effective policy with each registration so the
#: headset renders every accepted join under the desk-published caliber.
POLICY_COMBINE = 'combine'
POLICY_SEPARATE = 'separate'
POLICIES = (POLICY_COMBINE, POLICY_SEPARATE)

#: Fallback caliber when nothing is configured. The worked example in JOIN.md
#: presents the combined rendering first.
DEFAULT_JOIN_POLICY = POLICY_COMBINE

#: Environment knobs accepted by both the desk and the headset service.
POLICY_ENV_VARS = ('QINGHE_JOIN_POLICY', 'JOIN_POLICY')


def parse_join_words(text):
    """Split a join candidate sentence into its words.

    Join candidates use a single half-width space between non-empty words and
    contain at least two words. Ordinary cues keep their original body format
    and never pass through this parser.
    """
    if not isinstance(text, str):
        raise BusinessError('join_word_format', status=409, details='text')
    words = text.split(' ')
    if len(words) < 2 or any(word == '' for word in words):
        raise BusinessError('join_word_format', status=409, details=text)
    return tuple(words)


def words_to_text(words):
    return ' '.join(words)


def resolve_join_policy(policy=None):
    """Resolve the published caliber from an explicit value or environment."""
    if policy is None:
        for name in POLICY_ENV_VARS:
            value = os.environ.get(name)
            if value:
                policy = value
                break
    if policy is None:
        # Read the module global at call time so configuration knobs and
        # test monkeypatching keep working.
        policy = DEFAULT_JOIN_POLICY
    if policy not in POLICIES:
        raise BusinessError('invalid_join_policy', status=400, details=policy)
    return policy


def normalize_word_refs(value):
    """Validate and normalize a ``word_refs`` payload.

    Each element is ``[实声序, 词位]`` with positive integers; positions are
    one-based. Returns a tuple of ``(sequence, position)`` pairs.
    """
    if not isinstance(value, (list, tuple)) or not value:
        raise BusinessError('join_word_refs_format', status=409)
    refs = []
    for element in value:
        if not isinstance(element, (list, tuple)) or len(element) != 2:
            raise BusinessError('join_word_refs_format', status=409)
        sequence, position = element
        if type(sequence) is not int or type(position) is not int:
            raise BusinessError('join_word_refs_format', status=409)
        if sequence < 1 or position < 1:
            raise BusinessError('join_word_refs_format', status=409)
        refs.append((sequence, position))
    return tuple(refs)


def combine_word_refs(first_words, second_words, sequence):
    """Word refs for both orders under the combined (合播) caliber.

    The merged utterance is ``first_words + second_words[1:]`` because the
    boundary word (last of the first sentence == first of the second) sounds
    exactly once at its merged position.
    """
    first_count = len(first_words)
    first_refs = tuple((sequence, index + 1) for index in range(first_count))
    second_refs = tuple(
        (sequence, first_count + index)
        for index in range(len(second_words))
    )
    return first_refs, second_refs


def combined_text(first_words, second_words):
    return words_to_text(tuple(first_words) + tuple(second_words[1:]))


def separate_immediate_refs(first_words, second_words, first_sequence, second_sequence):
    """Refs for the second order when it immediately follows the first sound.

    The shared boundary word is not spoken again for the second sentence; its
    first word cites the first segment's last word position. The remaining
    words are the tail spoken on the new segment, at tail positions 1..n-1.
    """
    boundary_position = len(first_words)
    refs = [(first_sequence, boundary_position)]
    for index in range(1, len(second_words)):
        refs.append((second_sequence, index))
    return tuple(refs)


def separate_full_refs(second_words, sequence):
    """Refs for a complete second sentence spoken after a same-headset break."""
    return tuple((sequence, index + 1) for index in range(len(second_words)))
