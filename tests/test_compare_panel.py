"""The "Compare with person" panel and the message after a GEDCOM import: the shipped app.js in Node.js against the real local server.

Node.js has no page, so the few parts of one that app.js uses are written out below. How it looks and a click with a
mouse are covered by scripts/browser_smoke_online.py.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from kinship.online import _normalize
from kinship.web import Workbench

PAGE = r"""
const [base, appPath, record] = JSON.parse(require('fs').readFileSync(0, 'utf-8'));
class Element extends EventTarget {
  constructor(tag) {
    super(); Object.assign(this, {tag, childNodes: [], parent: null, className: '', dataset: {}, style: {}, files: []});
    this.classList = {add() {}, remove() {}, toggle() {}};
  }
  append(...nodes) { for (const n of nodes) { n.parent = this; this.childNodes.push(n); } }
  replaceChildren(...nodes) { this.childNodes = []; this.append(...nodes); }
  remove() { if (this.parent) this.parent.childNodes = this.parent.childNodes.filter(n => n !== this); this.parent = null; }
  setAttribute(name, value) { this[name] = value; }
  removeAttribute(name) { delete this[name]; }
  scrollIntoView() {}
  set textContent(text) { this.childNodes = []; this.text = text; }
  get textContent() { return (this.text || '') + this.childNodes.map(n => n.textContent).join('\n'); }
  set value(v) { this.chosen = v; }
  get value() { return this.chosen ?? (this.tag === 'select' ? this.childNodes[0]?.value : ''); }
  all() { return this.childNodes.flatMap(n => [n, ...n.all()]); }
  querySelectorAll(selector) {
    const name = selector.replace('.', '');
    return this.all().filter(n => selector.startsWith('.') ? n.className.split(' ').includes(name) : n.tag === name);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
const page = new Element('body');
const byId = new Map();
globalThis.document = Object.assign(new EventTarget(), {
  body: page, createElement: tag => new Element(tag),
  getElementById(id) {
    if (!byId.has(id)) { byId.set(id, new Element(id.endsWith('select') ? 'select' : 'div')); page.append(byId.get(id)); }
    return byId.get(id);
  },
  querySelector: s => page.querySelector(s), querySelectorAll: s => page.querySelectorAll(s),
});
globalThis.window = {innerWidth: 1440, scrollTo() {}};
const send = fetch;
globalThis.fetch = (path, options) => send(base + path, options);
const run = code => require('vm').runInThisContext(code);
async function until(ready, what) {
  for (let i = 0; i < 400; i++) { if (ready()) return; await new Promise(r => setTimeout(r, 10)); }
  throw new Error('Did not happen: ' + what);
}
function openPanel() {
  const article = new Element('article');
  document.getElementById('online-results').append(article);
  document.dispatchEvent(new CustomEvent('kinship-compare-archive-lead', {detail: {record, article}}));
  return article;
}
async function compare(article, personId) {
  article.querySelector('select').value = personId;
  article.querySelector('button').dispatchEvent(new Event('click'));
  const output = article.querySelector('.catalog-compare-result');
  await until(() => /No identity or family|unavailable/.test(output.textContent), 'a result for ' + personId);
  return output.textContent;
}
(async () => {
  run(require('fs').readFileSync(appPath, 'utf-8'));
  await until(() => run('state.case'), 'the demo case');
  console.log(JSON.stringify(await SCENARIO()));
})().catch(error => { console.error(error); process.exit(1); });
"""

OTHER_CASE = """
  const other = JSON.parse(JSON.stringify(run('state.case')));
  other.people[0].names = [{original: 'Entirely Different Person'}];
"""


@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class ComparePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Workbench(("127.0.0.1", 0))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def scenario(self, steps):
        record = _normalize({"id": "https://www.loc.gov/item/synthetic-compare/", "title": "Synthetic manuscript"})
        settings = [f"http://127.0.0.1:{self.server.server_port}", str(ROOT / "src/kinship/static/app.js"), record]
        done = subprocess.run([shutil.which("node"), "-e", PAGE.replace("SCENARIO", "(async () => {" + steps + "})")],
                              input=json.dumps(settings), capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return json.loads(done.stdout)

    def test_loading_another_case_closes_open_panels(self):
        # Both cases have a person P1, so an old list would silently compare somebody else.
        result = self.scenario("const first = openPanel(), second = openPanel();" + OTHER_CASE + """
          const before = document.querySelectorAll('.catalog-compare-panel').length;
          await run('useCase')(other, 'Other case');
          const after = document.querySelectorAll('.catalog-compare-panel').length;
          return {before, after, names: openPanel().querySelectorAll('option').map(o => o.textContent)};""")
        self.assertEqual((result["before"], result["after"]), (2, 0))
        self.assertEqual(result["names"][0], "Entirely Different Person")

    def test_result_shows_the_source_groups_already_cited(self):
        texts = self.scenario("""
          const text = {};
          for (const id of ['P1', 'P2', 'P3']) text[id] = await compare(openPanel(), id);
          const bare = JSON.parse(JSON.stringify(run('state.case'))); bare.claims = [];
          await run('useCase')(bare, 'No claims');
          text.none = await compare(openPanel(), 'P2');
          return text;""")
        self.assertIn("Independent source groups already cited for this person in your case: 2 (G1, G2).", texts["P2"])
        self.assertIn("already cited for this person in your case: 2 (G1, G2).", texts["P1"])
        self.assertIn("already cited for this person in your case: 1 (G2).", texts["P3"])
        self.assertIn("already cited for this person in your case: none.", texts["none"])
        for text in texts.values():
            self.assertIn("Independent source groups added: 0.", text)

    def test_other_reading_of_a_name_is_shown_and_compared(self):
        result = self.scenario("""
          const other = JSON.parse(JSON.stringify(run('state.case')));
          other.people[0].names = [{original: 'Synthetic Manu Script', other_readings: ['Synthetic manuscript']}];
          await run('useCase')(other, 'Other case');
          await run('openRecord')('people', 'P1');
          return {detail: document.getElementById('detail-body').textContent, compared: await compare(openPanel(), 'P1')};""")
        self.assertIn("Also searched and compared as: Synthetic manuscript", result["detail"])
        self.assertIn("literal_name_mention: ", result["compared"])
        self.assertIn("this is another reading of the name", result["compared"])

    def test_message_after_a_gedcom_import_says_that_something_was_left_out(self):
        said = self.scenario("""
          const said = [], head = '0 HEAD\\n1 GEDC\\n2 VERS 5.5.1\\n1 CHAR UTF-8\\n0 @I1@ INDI\\n1 NAME A /B/\\n';
          for (const rest of ['', '1 OCCU smith\\n', '1 OCCU smith\\n0 @N1@ NOTE x\\n']) {
            const input = document.getElementById('gedcom-file'), toast = document.getElementById('toast');
            toast.textContent = '';
            const bytes = new TextEncoder().encode(head + rest + '0 TRLR\\n');
            input.files = [{size: bytes.length, arrayBuffer: async () => bytes.buffer}];
            input.dispatchEvent(new Event('change'));
            await until(() => toast.textContent, 'a message');
            said.push(toast.textContent);
          }
          return said;""")
        self.assertTrue(said[0].endswith("verify each original source."), said[0])
        self.assertTrue(said[1].endswith("under import_metadata.warnings (1 note)."), said[1])
        self.assertTrue(said[2].endswith("What was left out or is missing is listed in the downloaded case JSON, "
                                         "under import_metadata.warnings (2 notes)."), said[2])


if __name__ == "__main__":
    unittest.main()
