// Real Cordis and DSH SkillRegistry in an unshared, synthetic-only process.
import { Context } from '/stage/node_modules/@deepseek-ai/cordis/lib/index.js'
import SkillRegistry from '/stage/node_modules/@deepseek-ai/dsh-skill/lib/index.js'
import { strict as assert } from 'node:assert'

const ctx = new Context()
await ctx.plugin(SkillRegistry)
const name = 'verify-synthetic-archive'
const content = 'Read the original page R1 with read_source_witness once. Include [R1] after its code.'
const contributions = []
await ctx.plugin({
  name: 'synthetic-archive',
  inject: ['skills'],
  apply(scope) {
    contributions.push(scope.skills.register({
      name, source: 'runtime', description: 'Check a synthetic archive code.', content,
    }))
  },
})
assert.equal(contributions.length, 1)
assert.deepEqual((await ctx.skills.list()).map(x => x.name), [name])
const found = await ctx.skills.get(name)
assert.equal(found.content, content)
assert.equal(found.provider, 'runtime')
assert.equal(await ctx.skills.get('foreign-archive'), undefined)
const ac = new AbortController()
ac.abort()
await assert.rejects(ctx.skills.get(name, { signal: ac.signal }))
contributions.pop()()
assert.equal(await ctx.skills.get(name), undefined)
assert.equal((await ctx.skills.list()).length, 0)
await ctx.fiber.dispose()
process.stdout.write(JSON.stringify({ name, content: found.content, disposed: true }))
