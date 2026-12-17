import {readFileSync} from 'node:fs'
import {candidates} from './wiki-links.mjs'

// Only return one bit per candidate. No material in process arguments or logs.
process.stdout.write(candidates(readFileSync(0,'utf8')).map(m=>m.link?'1':'0').join(''))
