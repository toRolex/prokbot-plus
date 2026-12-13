import assert from 'node:assert/strict';
import test from 'node:test';
import { setImmediate as tick } from 'node:timers/promises';
import { createModelSession } from '../runtime/model-session.mjs';
import { awaitToolCallTurn, recordToolCallOrder } from '../runtime/reliability/tool-order.mjs';
import { frames } from './model-fixtures.mjs';

const call = id => ({ toolName: 'SendToUser', toolCallId: id });

test('abandoning a streamed tool batch releases only undelivered calls', async () => {
  const ids = ['delivered-first', 'delivered-second', 'never-delivered'], ac = new AbortController(), releases = [];
  const data = { choices: [{ delta: { tool_calls: ids.map((id, index) => (
    { id, index, function: { name: 'SendToUser', arguments: '{}' } }
  )) }, finish_reason: 'tool_calls' }] };
  const result = createModelSession({
    model: 'fixture', baseUrl: 'http://127.0.0.1', fetchImpl: () => new Response(frames([data, '[DONE]'])),
  }).getExecutor([{ role: 'user', content: 'fixture' }]).stream({ signal: ac.signal }, 'turn', []);
  try {
    for (let i = 0; i < 2; i++) {
      assert.equal((await result.fullStream.next()).value.type, 'tool-call-streaming-start');
      assert.equal((await result.fullStream.next()).value.type, 'tool-call-delta');
      assert.equal((await result.fullStream.next()).value.toolCallId, ids[i]);
    }
    assert.equal((await result.fullStream.next()).value.type, 'tool-call-streaming-start');
    ac.abort();
    await result.fullStream.return();
    const ready = [false, false];
    const waiters = [1, 2].map((idx, pos) => awaitToolCallTurn(ids[idx], undefined, { maxWaitMs: 1000 })
      .then(r => { ready[pos] = true; releases.push(r); }));
    await tick();
    const before = [...ready];
    (await awaitToolCallTurn(ids[0]))();
    await Promise.all(waiters);
    assert.deepEqual(before, [false, true]);
  } finally {
    releases.forEach(r => r());
    await result.fullStream.return();
  }
});

test('unclaimed entries expire during idle and concurrent responses cannot hijack live IDs', async t => {
  recordToolCallOrder(['before-shared', 'live-shared'].map(call));
  recordToolCallOrder(['new-head', 'live-shared'].map(call));
  const releaseHead = await awaitToolCallTurn('before-shared'), started = Date.now();
  (await awaitToolCallTurn('live-shared', undefined, { maxWaitMs: 5000 }))();
  assert.ok(Date.now() - started < 1000);
  releaseHead();
  (await awaitToolCallTurn('new-head'))();
  recordToolCallOrder([call('live-shared')]);
  (await awaitToolCallTurn('live-shared'))();

  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1000 });
  recordToolCallOrder(['idle-first', 'idle-next'].map(call));
  t.mock.timers.tick(10 * 60_000 + 1);
  let ready = false;
  const waiting = awaitToolCallTurn('idle-next', undefined, { maxWaitMs: 500 }).then(r => { ready = true; r(); });
  await tick();
  assert.equal(ready, true);
  (await awaitToolCallTurn('idle-first'))();
  await waiting;
});

test('numeric provider tool-call IDs normalize to strings and preserve SendToUser ordering across formats', async () => {
  const cases = [
    ['openai', [0, 1], [
      { choices: [{ delta: { tool_calls: [
        { index: 0, id: 0, function: { name: 'SendToUser', arguments: '{"type":"text","content":"first"}' } },
        { index: 1, id: 1, function: { name: 'SendToUser', arguments: '{"type":"text","content":"second"}' } },
      ] }, finish_reason: 'tool_calls' }] },
      '[DONE]',
    ]],
    ['openai-responses', [101, 102], [
      { type: 'response.created', response: { id: 'r-num', model: 'fixture' } },
      { type: 'response.output_item.added', output_index: 0, item: { type: 'function_call', id: 'fc_1', call_id: 101, name: 'SendToUser', arguments: '{"type":"text","content":"first"}' } },
      { type: 'response.output_item.added', output_index: 1, item: { type: 'function_call', id: 'fc_2', call_id: 102, name: 'SendToUser', arguments: '{"type":"text","content":"second"}' } },
      { type: 'response.completed', response: { id: 'r-num', status: 'completed' } },
    ]],
    ['anthropic', [201, 202], [
      { type: 'message_start', message: { id: 'm-num', model: 'fixture' } },
      { type: 'content_block_start', index: 0, content_block: { type: 'tool_use', id: 201, name: 'SendToUser', input: { type: 'text', content: 'first' } } },
      { type: 'content_block_stop', index: 0 },
      { type: 'content_block_start', index: 1, content_block: { type: 'tool_use', id: 202, name: 'SendToUser', input: { type: 'text', content: 'second' } } },
      { type: 'content_block_stop', index: 1 },
      { type: 'message_delta', delta: { stop_reason: 'tool_use' } },
      { type: 'message_stop' },
    ]],
  ];
  for (const [apiFormat, [first, second], evs] of cases) {
    const result = createModelSession({
      model: 'fixture', apiFormat, baseUrl: 'http://127.0.0.1',
      fetchImpl: () => new Response(frames(evs), { headers: { 'content-type': 'text/event-stream' } }),
    }).getExecutor([{ role: 'user', content: 'fixture' }]).stream({}, `num-${apiFormat}`, []);
    const calls = (await Array.fromAsync(result.fullStream)).filter(part => part.type === 'tool-call');
    assert.deepEqual(calls.map(c => c.toolCallId), [String(first), String(second)], apiFormat);
    let secondReady = false;
    const waitSecond = awaitToolCallTurn(String(second), undefined, { maxWaitMs: 1000 })
      .then(release => { secondReady = true; release(); });
    await tick();
    assert.equal(secondReady, false, `${apiFormat}: second SendToUser must wait for first`);
    (await awaitToolCallTurn(String(first)))();
    await waitSecond;
    assert.equal(secondReady, true, apiFormat);
  }
});
