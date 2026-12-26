'''Console channel adapter — the 'channel' layer of the architecture on stdin/stdout.

Design idea: a channel is a thin adapter between one human and the durable
core, exercising the same seams a real channel would. Each incoming line is
normalized first: slash commands stay local to the channel, and any free text
becomes exactly one customer turn. That turn travels the durable path — the
line is enqueued as a job (``queue.jobs.enqueue_job``), claimed and processed
by the engine (``engine.turn.process_jobs``), and the reply lands on the
idempotent delivery queue, so one ``OutboxWorker.run_once`` drain prints it
through this channel's sender. The channel owns its seams: one SQLite
connection from ``storage.connect``, a ``tools.Toolbox``, an
``engine.TurnPipeline`` and the ``queue.workers.OutboxWorker``.

Slash commands: ``/help`` lists the commands, ``/state`` prints the stored
lifecycle stage (``stages.apply.stage_of``) plus the open concern count,
``/trace`` prints the latest recorded turn trace (the last ``turn_decisions``
row plus its ``turn_steps`` spans with timings and outcome), and ``/quit`` or
``/exit`` ends the session. Any other line is treated as one customer turn;
the delivered reply text is also returned for programmatic use.

Note on the provider seam: ``provider`` is accepted and stored, but the
durable job path (``engine.turn.process_jobs``) owns the provider choice and
runs on the engine's built-in offline default, so the stored provider is the
injection seam for richer pipelines rather than an active setting here.

Runs both ways:
- ``PYTHONPATH=src python -m conversation_agent.demo.channel``
- ``python src/conversation_agent/demo/channel.py`` — the tiny documented
  bootstrap below puts the repo's ``src`` directory on ``sys.path`` first.
'''

import json
import sys
from pathlib import Path

# Direct-run bootstrap (2 lines, documented): when this file is executed as a
# plain script the package is not importable yet, so the repo's src directory
# (two levels above this file) is added to sys.path before the imports below.
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from conversation_agent import configuration, storage
from conversation_agent.concerns import open_concerns
from conversation_agent.engine import TurnPipeline, process_jobs
from conversation_agent.queue.jobs import enqueue_job
from conversation_agent.queue.workers import OutboxWorker
from conversation_agent.stages.apply import stage_of
from conversation_agent.tools import Toolbox

USER_ID = 'console-user'

HELP_TEXT = '''[channel] commands:
  /help   - show this command list
  /state  - show the lifecycle stage and the open concern count
  /trace  - show the latest recorded turn trace (decision plus step spans)
  /quit   - end the session (also /exit)
  any other line is treated as one customer message'''


class ConsoleChannel:
    '''Interactive console channel adapter over the durable conversation core.'''

    def __init__(self, db_path=None, provider=None):
        '''Open storage and hold the toolbox, pipeline and outbox seams.

        ``db_path`` defaults to ``configuration.env_settings()['db_path']``;
        ``provider`` is stored as the injection seam (see module docstring).
        '''
        self.db_path = str(db_path) if db_path is not None else configuration.env_settings()['db_path']
        self.c = storage.connect(self.db_path)
        self.provider = provider
        self.toolbox = Toolbox()
        self.user_id = USER_ID
        self.pipeline = TurnPipeline()
        self.outbox = OutboxWorker(sender=self.sender, connection=self.c)
        self._last_delivery = ''

    # ------------------------------------------------------------------
    # channel adapter halves: deliver out, normalize in
    # ------------------------------------------------------------------
    def sender(self, payload):
        '''Delivery sender: print one delivered message and acknowledge it.'''
        payload = payload if isinstance(payload, dict) else {}
        text = str(payload.get('text') or '')
        self._last_delivery = text
        print(f'[assistant] {text}', flush=True)
        return {'ok': True, 'status_code': 200}

    def handle_line(self, line):
        '''Normalize one input line; return the reply text, or None to stop.'''
        text = '' if line is None else str(line)
        stripped = text.strip()
        if stripped in ('/quit', '/exit'):
            return None
        if stripped == '/help':
            return self._print_and_return(HELP_TEXT)
        if stripped == '/state':
            return self._print_and_return(self._state_text())
        if stripped == '/trace':
            return self._print_and_return(self._trace_text())
        return self._customer_turn(text)

    def run(self):
        '''REPL loop over stdin lines; EOF, /quit or /exit ends the session.'''
        print('=' * 62)
        print('[console channel] conversation_agent offline demo')
        print(f'[channel] db: {self.db_path}')
        print(HELP_TEXT)
        while True:
            try:
                line = input('you> ')
            except EOFError:
                print()
                return None
            except KeyboardInterrupt:
                print()
                return None
            if self.handle_line(line) is None:
                return None

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    def _customer_turn(self, text):
        '''Enqueue one turn job, process it, drain the outbox, return the reply.'''
        self._last_delivery = ''
        enqueue_job(self.c, self.user_id, 'turn', {'text': text})
        process_jobs(self.c, self.pipeline, limit=1)
        self.outbox.run_once()
        return self._last_delivery

    def _state_text(self):
        '''Render the stored lifecycle stage plus the open concern count.'''
        stage = stage_of(self.c, self.user_id)
        count = open_concerns(self.c, self.user_id)
        return f'[channel] user={self.user_id} stage={stage} open_concerns={count}'

    def _trace_text(self):
        '''Render the latest turn trace: last decision row plus its step spans.'''
        row = self.c.execute('SELECT * FROM turn_decisions ORDER BY id DESC LIMIT 1').fetchone()
        if row is None:
            return '[channel] no turn trace recorded yet'
        try:
            decision = json.loads(row['decision'] or '{}')
        except (TypeError, ValueError):
            decision = {}
        lines = [
            f"[channel] trace id={row['id']} seq={row['seq']} session={row['session_id']}"
            f" stage {row['stage_from']} -> {row['stage_to']} outcome={row['outcome']}",
            f"  action={decision.get('action', '')} tools={row['tools_used']}",
            f"  rationale={decision.get('rationale', '')}",
        ]
        steps = self.c.execute(
            'SELECT name, payload FROM turn_steps WHERE trace_id = ? ORDER BY id',
            (row['id'],),
        ).fetchall()
        lines.append(f'  steps ({len(steps)}):')
        for step in steps:
            lines.append(f'    - {step["name"]} {step["payload"]}')
        return '\n'.join(lines)

    def _print_and_return(self, text):
        '''Print a channel report and also return it for programmatic use.'''
        print(text)
        return text


def main():
    '''Run the interactive console channel.'''
    ConsoleChannel().run()


if __name__ == '__main__':
    main()
