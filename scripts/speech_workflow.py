"""Speech workflow state helpers. Generated previews never own user decisions."""
import copy
from platform_support import lock_file
from contextlib import contextmanager
from pathlib import Path
from media_common import read_json, write_json, identity, key


@contextmanager
def edit_state(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('a+b') as lock:
        lock_file(lock)
        state = read_json(path) if path.exists() else {}
        yield state
        write_json(path, state)


def merge_defaults(current, initial):
    """Only fill missing keys, including unknown legacy/user-defined fields."""
    for name, value in initial.items():
        if name not in current:
            current[name] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(current[name], dict):
            merge_defaults(current[name], value)


def update_preview(path, initial, inputs):
    """Refresh build evidence without resetting choices, approvals or history.

    A changed dependency invalidates its confirmation binding, not the user's
    historical decision. Callers must consult needs_review before reusing it.
    """
    evidence = {name: identity(value) for name, value in inputs.items()}
    signature = key(evidence)
    with edit_state(path) as state:
        merge_defaults(state, initial)
        prior = state.get('preview_build', {})
        changed = bool(prior and prior.get('signature') != signature)
        if changed:
            state.setdefault('preview_history', []).append(copy.deepcopy(prior))
        state['preview_build'] = {
            'signature': signature, 'inputs': evidence,
            'needs_review': changed or prior.get('needs_review', False),
        }
        if changed:
            state['preview_build']['stale_stages'] = ['styles', 'demo', 'full', 'review']
        # Leave initial candidate notes intact; record current selection separately.
        if state.get('style_selection'):
            state.setdefault('creative', {})['current_proposals_are'] = (
                'candidates retained; active selection is recorded in style_selection')
        return copy.deepcopy(state)
