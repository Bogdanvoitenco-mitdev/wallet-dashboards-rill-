// Renders a Vega-Lite spec headless and prints the text of every text mark (JSON list).
// usage: echo '{"spec":{...},"data":{"query1":[...],"query2":[...]}}' | VEGA_DIR=<dir with node_modules vega@5.30.0 vega-lite@5.21.0> node render_vega.js
const path = require('path'), req = (m) => require(require.resolve(m, { paths: [process.env.VEGA_DIR || '.'] }));
const vega = req('vega'), vl = req('vega-lite');
const { spec, data } = JSON.parse(require('fs').readFileSync(0, 'utf8'));
spec.width = 600; spec.height = spec.height && spec.height.step ? spec.height : 200;  // the canvas gives width/height "container"; a fixed size is enough for the text
const view = new vega.View(vega.parse(vl.compile(spec).spec), { renderer: 'none' });
for (const [k, v] of Object.entries(data)) view.insert(k, v);
view.runAsync().then(() => view.toSVG()).then((svg) => {
  const dec = (s) => s.replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>');
  console.log(JSON.stringify([...svg.matchAll(/<text[^>]*>([^<]*)<\/text>/g)].map((m) => dec(m[1])).filter((t) => t !== '')));
}).catch((e) => { console.error(String(e)); process.exit(1); });
