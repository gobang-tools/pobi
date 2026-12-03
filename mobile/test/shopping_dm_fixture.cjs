'use strict';

// Run the installed plugin's handlers against the fixture's loopback service.
// Button delivery and the Discord interaction context are entirely local.
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {client, createSurface} = require('../../discord/index.cjs');

async function main() {
  const {port, key, commands, statuses} = JSON.parse(readFileSync(0, 'utf8'));
  const ownerId = '12345';
  const dm = {channel: 'discord', senderId: ownerId, accountId: 'default'};
  const command = {...dm, from: 'discord:' + ownerId, to: 'user:' + ownerId,
    channelId: 'discord', isAuthorizedSender: true};
  const request = client(port, key);
  let token;
  const surface = createSurface({ownerId, key, request, panel: async (_ctx, _op, value) => { token = value; }});
  if (statuses) {
    for (const {id, state, label} of statuses) {
      assert.deepEqual(await request('GET', 'tasks/' + id), {id, state});
      const reply = await surface.command.handler({...command, args: '상태 ' + id});
      assert.equal(reply.text, id + ' · ' + label);
    }
    return;
  }
  const ids = [];
  for (const args of commands) {
    token = undefined;
    await surface.command.handler({...command, args});
    assert.ok(token, 'The shopping command must offer a confirmation button');
    const replies = [];
    const click = {...dm, conversationId: 'user:' + ownerId, auth: {isAuthorizedSender: true},
      interaction: {kind: 'button', namespace: 'pobitask', payload: token},
      respond: {followUp: async ({text}) => { replies.push(text); }}};
    await surface.interactiveHandler.handler(click);
    await surface.interactiveHandler.handler(click);
    assert.equal(replies.length, 2);
    assert.equal(replies[1], replies[0], 'Replaying the same button must retain the task ID');
    const match = /^([0-9a-f-]{36}) · 접수$/.exec(replies[0]);
    assert.ok(match, 'DM receipt must contain only the ID and state');
    ids.push(match[1]);
  }
  assert.equal(new Set(ids).size, commands.length);
  process.stdout.write(JSON.stringify(ids));
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
