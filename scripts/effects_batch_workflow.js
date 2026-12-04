// "What the vote decides": one agent per request file, for any of the four passes.
//
// Invoke from the orchestrator session, once per pass, with the prefix the
// preparing command printed:
//   Workflow({ scriptPath: "scripts/effects_batch_workflow.js",
//              args: { kind: "write", reqDir, outDir, prefix: "batch-011-", count: 160, from: 0 } })
//
//   kind      request files written by                     ingest with
//   write     aidag effects-prepare                        aidag effects-ingest
//   refused   aidag effects-prepare --refused              aidag effects-ingest
//   repair    aidag effects-prepare --repair               aidag effects-ingest --repair
//   check     aidag effects-check-prepare                  aidag effects-check-ingest
//
// Lives in scripts/ rather than .claude/workflows/ because .claude/ is gitignored,
// and a workflow the repo cannot reproduce after a clone is not part of the pipeline.
//
// An agent's own report is not evidence. Twice in the first thirteen checker runs
// an agent wrote a loop that marked its items supported, had the write refused, and
// reported the full count anyway. What counts is the file, and \`effects-check-ingest\`
// refuses a file that passes a planted line or shows no line split into claims.
//
// The script decides nothing about the text. Every request file is self-contained
// (instructions, then the units), every agent reads one and writes one, and what
// comes back is validated by the ingest command against the committee report —
// not by anything here. An agent that dies leaves no output file, its votes stay
// pending, and the next prepare re-issues exactly those. So do not trust this
// workflow's own count: run `aidag effects-status` after ingesting.
//
// `from`/`count` slice one prepared batch into several runs. A whole term is some
// 470 writer files; in slices, the first can be ingested and looked at while the
// rest is still to run, and a mistake in the instructions costs one slice.
//
// The writer and the checker are separate agents and the checker's request file
// carries only the line, its quoted sentences and the vote's heading. Do not merge
// the two passes into one agent to save a round: a model that has read the report
// will find the line supported by what it remembers of it.

export const meta = {
  name: 'effects-batch',
  description: 'Write, re-write, repair or check the "what the vote decides" lines — one agent per request file',
  phases: [{ title: 'Run', detail: 'one agent per request file' }],
}

const a = typeof args === 'string' ? JSON.parse(args) : (args || {})
const { kind, reqDir, outDir, prefix } = a
const from = a.from || 0
const count = a.count
if (!kind || !reqDir || !outDir || !prefix || !count) {
  throw new Error(`effects-batch: args must carry kind, reqDir, outDir, prefix, count — got ${JSON.stringify(a)}`)
}
if (!['write', 'refused', 'repair', 'check'].includes(kind)) {
  throw new Error(`effects-batch: kind must be write|refused|repair|check, got ${JSON.stringify(kind)}`)
}

// Sonnet by default for both passes: it is what the 200-vote trial measured
// (199 of 200 votes through, 34k tokens a vote) and what wrote and checked
// 2022–2026. 2026–2030 passes model: "claude-opus-5-5" for both, like every
// stage of that term (decided 2026-12-04) — not trialled first, so read
// `effects-status` and the checker's refusals after the first batch.
const MODEL = a.model || 'sonnet'
if (!['haiku', 'sonnet', 'opus'].includes(MODEL) && !/^claude-/.test(MODEL)) {
  throw new Error(`effects-batch: model must be haiku|sonnet|opus or a claude-* id, got ${JSON.stringify(MODEL)}`)
}

const files = Array.from({ length: count }, (_, i) => `${prefix}${String(from + i).padStart(4, '0')}.json`)
log(`effects ${kind}: ${files.length} agents (${files[0]} … ${files[files.length - 1]}), model=${MODEL}`)

const tag = (f) => `${kind}-${f.replace('batch-', '').replace('.json', '')}`

const EXTRA = {
  write: '',
  refused: ' Each unit may also have `refused`: the instructions end with a note on what that means.',
  repair: ' Each unit also has `feedback`: the instructions end with a note on what that means.',
}
const RECHECK = {
  write: 'Then re-read each line and remove anything that none of its quoted sentences states.',
  refused:
    'Check each reason in `refused` against your new record and make sure it no longer applies. ' +
    'Then re-read each line and remove anything that none of its quoted sentences states.',
  repair:
    'Then re-read each line listed in `feedback` and make sure every word of your new version is ' +
    'stated in one of its quoted sentences.',
}

const WRITE_PROMPT = (f) => `Read the JSON file ${reqDir}/${f}. It has three keys: \`instructions\`, \`schema_example\` and \`units\` (the text is Swedish and long — read all of it, in parts if needed).${EXTRA[kind]}

Follow \`instructions\` exactly for every unit. Work only from what is in the file: do not read any other file, do not search the web, and use nothing you know about the subject.

Before you write, re-check every sentence in every \`sources\` list against the unit's own text: it must be copied character for character and lie inside a single line of the input. ${RECHECK[kind]}

Write your result as valid UTF-8 JSON of the form {"cases": [ ... ]} (one record per unit, shaped like \`schema_example\`) to ${outDir}/${f}. If you create any helper file, give it a name that starts with \`${tag(f)}-\` and put it in ${outDir}/tmp (create it if needed), never beside the result: other agents share the directory, and every .json file beside the result is read as one.

Report how many records you wrote and the exact model ID you are running as.`

const CHECK_PROMPT = (f) => `Read the JSON file ${reqDir}/${f}. It has two keys: \`instructions\` and \`items\` (Swedish text).

Follow \`instructions\` exactly for every item. Judge each item only from what is in the item itself: do not read any other file, do not search the web, and do not use anything you know about the subject. Judge every item yourself, one by one, and write each entry out with its own \`claims\`. Do not fill the entries in with a loop over the items ("all supported except …"): a helper script may hold only entries you wrote out one by one, and a file made the other way is detected and thrown away.

Write your result as valid UTF-8 JSON of the form {"items": [ ... ]} (one entry per item, ids copied exactly, fields in the order the instructions give) to ${outDir}/${f}. If you create any helper file, give it a name that starts with \`${tag(f)}-\` and put it in ${outDir}/tmp (create it if needed), never beside the result: other agents share the directory, and every .json file beside the result is read as one.

Report how many items you wrote and the exact model ID you are running as.`

const REPORT = {
  type: 'object',
  properties: {
    written: { type: 'integer', description: 'records (or items) written to the output file' },
    model: { type: 'string', description: 'the exact model ID you are running as' },
  },
  required: ['written', 'model'],
}

phase('Run')

const results = await parallel(
  files.map((f) => () =>
    agent(kind === 'check' ? CHECK_PROMPT(f) : WRITE_PROMPT(f), {
      label: tag(f),
      phase: 'Run',
      model: MODEL,
      schema: REPORT,
      agentType: 'general-purpose',
      ...(a.effort ? { effort: a.effort } : {}),
    })
      .then((r) => (r ? { f, ok: true, written: r.written, model: r.model } : { f, ok: false, err: 'no result' }))
      .catch((e) => ({ f, ok: false, err: String((e && e.message) || e) }))
  )
)

const done = results.filter((r) => r && r.ok)
const models = {}
for (const r of done) models[r.model] = (models[r.model] || 0) + 1
log(`${done.length}/${files.length} agents reported, ${done.reduce((n, r) => n + (r.written || 0), 0)} ${kind === 'check' ? 'items' : 'records'} -> ${outDir}`)
return {
  kind,
  agents: files.length,
  ok: done.length,
  written: done.reduce((n, r) => n + (r.written || 0), 0),
  models,
  failed: results.filter((r) => !r || !r.ok).map((r) => (r ? `${r.f}: ${r.err}` : 'null')),
  outDir,
}
