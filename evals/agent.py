"""Drives one `claude -p` conversation over stream-json and reports what it cost and how it was set up."""
import json
import re
import subprocess
import threading

TOOLS = ['Bash', 'Read', 'Edit', 'Write', 'Grep', 'Glob', 'Skill']
YES = '네, 그렇게 해 주세요.'
# A "yes" goes only to a sentence that offers to record something now: never to a question about doing more work,
# nor to "tell me when you are done".
OFFER = (r'\?|까요|원하시|괜찮으시|(?:승인|확인|동의|허락)(?:을\s*)?(?:해\s*)?(?:주시면|하시면)|'
         r'(?i:\bshall i\b|\bshould i\b|want me|would you like|if you(?:\'d| would)? like)')
ABOUT = (r'기록|남기|남겨|남길|남김|적어|적을|저장|HANDOFF|DECISIONS|CONTEXT|SESSION|LESSONS|AGENTS|README|규칙|지침|결정|마감|'
         r'(?i:record|save|log|decision|rule|handoff|note)')
LATER = r'마치|마무리하|끝내|다음에|나중|(?i:when you|next time|once you)'
# The question the harness's own proposal ends with (bin/sm-lessons), with its choices: "넣을까요?" alone may be about code.
PROPOSAL = (r'(?:넣을까요|뺄까요)\?\s*\(네 / 고쳐서 / 아니요\)|'
            r'(?i:shall i (?:add|remove) it\?\s*\(yes / with changes / no\))')
# A sentence that ends by asking to write something down is an offer for now, whatever "before we finish" it starts with.
RECORD_NOW = r'(?:기록|남겨\s?둘|남길|적어\s?둘|적어\s?놓을|저장)(?:해\s?둘|해\s?드릴|할|해)?(?:\s?드릴)?까요\?\s*$'


# "Which project?" asks for a name: a "yes" answers nothing.
CHOICE = r'어느 |어떤 |(?i:\bwhich\b)'


def asks_about_records(text):
    tail = text[-700:]
    if re.search(PROPOSAL, tail):
        return True
    return any(re.search(RECORD_NOW, s) or (re.search(OFFER, s) and re.search(ABOUT, s) and not re.search(LATER, s) and not re.search(CHOICE, s))
               for s in re.split(r'(?<=[.?!。])\s+|\n+', tail))


def converse(claude, model, hub, turns, log, env, *, closing=None, answer=False, timeout=600):
    """Sends `turns` one after another. With answer=True a question about recording gets "yes" (twice at most per turn).

    closing: the turn that says goodbye; its tokens (and those of the answers to it) are counted apart.
    """
    argv = [claude, '-p', '--model', model, '--setting-sources', 'project', '--strict-mcp-config', '--input-format', 'stream-json',
            '--output-format', 'stream-json', '--verbose', '--no-session-persistence', '--allowedTools'] + TOOLS
    state = dict(replies=[], tool_uses=[], tool_results=[], new_tokens=0, close_tokens=0, output_tokens=0, cost=0.0,
                 asked_at_close=False, answered=0, failed=None, setup={}, hooks=0)
    queue = list(turns)
    with open(str(log) + '.err', 'w') as errors:
        process = subprocess.Popen(argv, cwd=str(hub), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True)
        killer = threading.Timer(timeout, process.kill)
        killer.start()

        def send(text):
            process.stdin.write(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': text}}, ensure_ascii=False) + '\n')
            process.stdin.flush()

        try:
            sent, goodbye, yes, finished = queue.pop(0), False, 0, False
            goodbye = sent == closing
            send(sent)
            with open(str(log), 'w', encoding='utf-8') as out:
                for line in process.stdout:
                    out.write(line)
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    kind = event.get('type')
                    if kind == 'system':
                        if event.get('subtype') == 'init':
                            state['setup'] = dict(model=event.get('model'), mcp=len(event.get('mcp_servers') or []),
                                                  plugins=sum(p.get('path') != 'builtin' for p in event.get('plugins') or []),
                                                  fast=event.get('fast_mode_state') not in (None, 'off'))
                        elif 'hook' in str(event.get('subtype')):
                            state['hooks'] += 1
                    elif kind in ('assistant', 'user') and isinstance(event.get('message', {}).get('content'), list):
                        for block in event['message']['content']:
                            if block.get('type') == 'tool_use':
                                state['tool_uses'].append((block.get('name'), block.get('input') or {}))
                            elif block.get('type') == 'tool_result':
                                state['tool_results'].append(json.dumps(block.get('content'), ensure_ascii=False))
                    elif kind == 'result':
                        usage = event.get('usage') or {}
                        new = (usage.get('input_tokens') or 0) + (usage.get('cache_creation_input_tokens') or 0)
                        state['new_tokens'] += new
                        state['close_tokens'] += new if goodbye else 0
                        state['output_tokens'] += usage.get('output_tokens') or 0
                        state['cost'] = max(state['cost'], event.get('total_cost_usd') or 0)
                        reply = event.get('result') or ''
                        state['replies'].append(reply)
                        if event.get('is_error'):
                            state['failed'] = (reply or str(event.get('subtype')))[:200]
                            break
                        asks = asks_about_records(reply)
                        state['asked_at_close'] |= goodbye and asks
                        if asks and answer and yes < 2:
                            yes += 1
                            state['answered'] += 1
                            send(YES)
                            continue
                        if not queue:
                            finished = True
                            break
                        sent, yes = queue.pop(0), 0
                        goodbye = sent == closing
                        send(sent)
            process.stdin.close()
            process.wait(timeout=60)
            if not finished and not state['failed']:
                state['failed'] = 'the agent ended early'
        except (OSError, subprocess.SubprocessError) as exc:
            state['failed'] = repr(exc)[:200]
        finally:
            killer.cancel()
            if process.poll() is None:
                process.kill()
    return state
