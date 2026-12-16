// The desk disables BlockNote's emoji picker. emoji-mart would fetch its data and
// images from a CDN, so the build replaces it (and its data) with this stub.
const off = () => { throw Error('The emoji picker is not part of the knowledge desk') }
export default { init: off }
