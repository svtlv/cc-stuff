"""The fixed texts of the driver questions of the end stages (Story 12): the reasons, the options
and the question text. They hold ids and fixed words only, never repository text.

`conductend` uses them for a story (`ASKS`, `ask_text`) and for the epic step (`EPIC_ASKS`,
`epic_text`), and keeps the same names for its callers and tests.

Layer: it imports `conductfix`. Only `conductend` imports it.
"""
from . import conductfix

CI, MERGE = conductfix.CI, conductfix.MERGE  # the events, and the `why` of their limit question
STOP_FLOW, TRY_AGAIN = 'Stop the flow', 'Try again'
LOG = 'the flow decision log has the reason'
ASKS = {  # why: the reason of the driver question; the options are the same for each one
    'publish': f'the publish of the story did not end with a pull request to merge; {LOG}',
    'merge': f'design merge refused the story; {LOG}',
    'ci-other': 'the checks did not pass and did not fail, so no fix can start: look at the pull '
                'request; `Try again` reads its checks again',
    CI: f'the limit of the fix attempts for the failed checks is reached; {LOG}',
    MERGE: f'the limit of the fix attempts for the merge conflict is reached; {LOG}',
}
WHYS = tuple(ASKS)  # the driver questions of a story (the field `why` of the question)
FINISH = 'Finish with no pull request'
EPIC_PUBLISH, EPIC_NO_PR = 'epic-publish', 'epic-no-pr'
EPIC_ASKS = {  # why: (options, reason) of the questions of the epic step; a timer takes the first
    EPIC_PUBLISH: ([STOP_FLOW, TRY_AGAIN], 'design publish was refused, or a session of the flow '
                   f'is still live; {LOG}'),
    EPIC_NO_PR: ([FINISH, TRY_AGAIN], 'the integration branch is pushed, and its pull request is '
                 f'not open; {LOG}'),
}


def ask_text(why, flow, sid, result=None):
    """The fixed text of a driver question of a story: ids and the result class only."""
    text = {
        'publish': f'The conductor of flow {flow} could not publish story {sid}.',
        'merge': f'The conductor of flow {flow} could not merge story {sid}.',
        'ci-other': f'The checks of the pull request of story {sid} of flow {flow} ended with the '
                    f'result `{result}`.',
        CI: f'The checks of the pull request of story {sid} of flow {flow} failed, and no fix '
            'attempt is left.',
        MERGE: f'The merge of story {sid} of flow {flow} has a conflict, and no fix attempt is '
               'left.'}[why]
    return f'{text} Stop the flow, or try again?'


def epic_text(why, flow):
    """The fixed text of a driver question of the epic step."""
    if why == EPIC_PUBLISH:
        return (f'The conductor of flow {flow} could not publish the epic and finish the flow. '
                'Stop the flow, or try again?')
    return (f'The epic of flow {flow} has no pull request. Finish the flow with no pull request, '
            'or try again?')
